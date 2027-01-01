"""Sandbox runners: execute a sandbox task in an isolated workdir.

Implements the execution half of the master spec section 13:

- The model writes files into an isolated workdir; nothing outside it is
  touched.
- Network is off by default; only whitelisted executables may run.
- Every execution has a timeout and bounded output.
- The repair loop re-runs the task with evidence-only feedback.
- Artifacts are listed for retention; commands are sanitized before they
  are ever shown to the user.

The runner is intentionally conservative: it runs commands with the
platform's shell in a cwd that is the isolated workdir, with a timeout, and
records stdout/stderr/exit code. It does NOT sandbox the OS - it is a
workdir + allowlist + timeout policy, which is what a cross-platform
tool can honestly promise.
"""

from __future__ import annotations

import asyncio
import gzip
import inspect
import io
import json
import os
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime as _dt
from pathlib import Path

from lm_optimizer.logging_config import get_logger
from lm_optimizer.services.best_effort import log_best_effort
from lm_optimizer.services.cad_apps import CAD_APPS, CadApp, connect, run_session
from lm_optimizer.services.png_stats import measure_png

logger = get_logger(__name__)


def judge_preview(path: Path) -> tuple[bool, str]:
    """Judge a rendered preview by its pixels, not its file size.

    A grey 1920x1080 frame is a valid, tens-of-KB PNG that proves nothing;
    the shared classifier rejects blank and flat frames.
    """
    try:
        stats = measure_png(path)
    except (OSError, ValueError) as exc:
        return False, f"{path.name}: unreadable ({exc})"
    return stats.verdict == "ok", f"{path.name}: {stats.detail()}"

_FENCE_LINE = re.compile(r"^\s*```[a-zA-Z0-9_+.-]*\s*$")
_CODE_START = re.compile(
    r"^\s*(export\b|import\b|const\b|let\b|var\b|function\b|class\b|async\b)"
)
_PY_START = re.compile(r"^\s*(import\b|from\b|def\b|class\b|#!)")
_HTML_START = re.compile(r"^\s*(<!doctype\s+html|<html\b)", re.IGNORECASE)

#: Text artifacts whose whole point is a finished, user-facing answer. A
#: reasoning model that puts its planning trace in the content channel must not
#: have that trace scored as the answer. These names are deliberately not a
#: generic "all .txt files" rule: an email may legitimately start with
#: "I need to follow up...", and trimming it would corrupt a valid artifact.
_REASONING_TRIMMED_ARTIFACTS = frozenset(
    {
        "output.txt",
        "review.txt",
        "description.txt",
        "deep_research.md",
        "essay.txt",
        "language.txt",
    }
)

_REASONING_START = re.compile(
    r"^\s*(?:we need|we are asked|we're asked|"
    r"the user (?:wants|asks|is asking)|"
    r"let me (?:think|analy[sz]e|go through|examine|look|trace|reconsider|check|parse|inspect)|"
    r"okay,? let me|ok,? let me|i need to|i should|"
    r"first,? (?:i|let me|we)|"
    r"let'?s (?:analy[sz]e|parse|go through|think|start|reason)|"
    r"the (?:question|prompt|task|instruction)s? asks|"
    r"need(?: to)? (?:be|answer|produce|ensure|consider|decide|figure|determine|inspect|use|format|cite|check)\b|"
    r"this is a continuation|continuation prompt|the previous (?:output|response)|"
    r"hmm\b|wait\b|actually\b|so this is\b|the safest approach)",
    re.IGNORECASE,
)


def _looks_like_reasoning_block(block: str) -> bool:
    """Return True for a planning/self-dialogue paragraph, not an answer.

    Only artifact types whose finished form never opens with first-person
    planning (see ``_REASONING_TRIMMED_ARTIFACTS``) reach this function, so a
    strong opening cue is enough. Emails and free notes are deliberately not
    trimmed.
    """
    lines = [line.strip() for line in block.splitlines() if line.strip()]
    return bool(lines) and bool(_REASONING_START.match(lines[0]))


def strip_reasoning_preamble(text: str) -> str:
    """Remove a leading planning trace from a prose artifact.

    Keeps a final answer that follows the trace. Returns an empty string when
    the model only produced reasoning - there is no answer to score or show.
    This is conservative: a block that does not start with a strong
    meta-reasoning cue is treated as content and left untouched.
    """
    if not text or not text.strip():
        return text
    # Normalise only the outer newlines; preserve internal formatting.
    body = text.strip("\n")
    blocks = re.split(r"\n[ \t]*\n", body)
    index = 0
    while index < len(blocks) and _looks_like_reasoning_block(blocks[index]):
        index += 1
    if index == 0:
        # A single large block can hide the answer after a reasoning passage.
        marker = re.search(r"(?m)^(?:#{1,3}\s+\S|Final answer\s*:)", body)
        if marker and marker.start() > 0 and _looks_like_reasoning_block(
            body[: marker.start()]
        ):
            return body[marker.start() :].lstrip()
        return text
    remaining = "\n\n".join(blocks[index:]).strip()
    if not remaining:
        # The reasoning ended but a heading may still follow inside the last
        # block (e.g. "Let me write it.\n\n# Answer" with irregular spacing).
        marker = re.search(r"(?m)^#{1,3}\s+\S", body)
        if marker:
            return body[marker.start() :].lstrip()
        return ""
    remaining = re.sub(
        r"^(?:final answer|answer|here is the final answer)\s*:\s*",
        "",
        remaining,
        flags=re.IGNORECASE,
    )
    return remaining


#: Script files for which only the code block of an answer counts.
_FENCED_CODE = (".js", ".mjs", ".cjs", ".ts", ".py", ".sculta")
_CODE_BLOCK = re.compile(r"^[ \t]*```[\w+#.-]*[ \t]*\r?\n(.*?)^[ \t]*```[ \t]*\r?$", re.S | re.M)


def extract_payload(text: str, filename: str) -> str:
    """Trim reasoning preamble and markdown fences from a model artifact.

    Reasoning models often emit a thinking trace ("We need to…") before the
    actual code. Writing that into ``scene.js`` / ``index.html`` makes the
    artifact unparseable and the sandbox score meaningless. The extraction is
    deliberate and conservative: it only moves the start of the file to the
    first line that looks like real content for that file type.
    """
    if not text:
        return text
    suffix = Path(filename).suffix.lower()
    if suffix in _FENCED_CODE:
        # A chat shows the code block apart from the words around it. Left in
        # the file, one sentence after the code would stop the script.
        blocks = _CODE_BLOCK.findall(text)
        if blocks:
            text = max(blocks, key=len)
    # Remove fence lines anywhere (``` or ```js on their own line). Keep the
    # original bytes when nothing needs removing.
    raw_lines = text.splitlines()
    kept_lines = [ln for ln in raw_lines if not _FENCE_LINE.match(ln)]
    if len(kept_lines) != len(raw_lines):
        cleaned = "\n".join(kept_lines)
        if text.endswith("\n"):
            cleaned += "\n"
    else:
        cleaned = text

    if suffix in (".js", ".mjs", ".cjs", ".ts"):
        start = _first_matching_line(cleaned, _CODE_START)
        if start > 0:
            cleaned = cleaned[start:]
    elif suffix in (".html", ".htm"):
        start = _first_matching_line(cleaned, _HTML_START)
        if start > 0:
            cleaned = cleaned[start:]
        # Words after the page would be shown on top of it.
        end = cleaned.lower().rfind("</html>")
        if end != -1 and cleaned[end + len("</html>") :].strip():
            cleaned = cleaned[: end + len("</html>")]
    elif suffix == ".py":
        start = _first_matching_line(cleaned, _PY_START)
        if start > 0:
            cleaned = cleaned[start:]
    elif suffix == ".json":
        begin = cleaned.find("{")
        end = cleaned.rfind("}")
        if begin != -1 and end > begin:
            cleaned = cleaned[begin : end + 1]
    elif Path(filename).name.lower() in _REASONING_TRIMMED_ARTIFACTS:
        cleaned = strip_reasoning_preamble(cleaned)
    return cleaned


def _first_matching_line(text: str, pattern: re.Pattern) -> int:
    """Return the character offset of the first line matching ``pattern``.

    Returns 0 when nothing matches or the match is already the first line.
    """
    offset = 0
    for line in text.splitlines(keepends=True):
        if pattern.match(line):
            return offset
        offset += len(line)
    return 0

from lm_optimizer.services.token_usage import add_usage, split_usage
from lm_optimizer.services.sandbox_lab import (
    AttemptEvaluation,
    RepairAttempt,
    SandboxPolicy,
    SandboxResult,
    SandboxTask,
    build_repair_feedback,
    previous_answer,
    says_finished,
    self_check_request,
    what_the_page_shows,
    what_the_part_shows,
    evaluate_attempt,
    postprocess_sandbox_output,
    repair_penalty,
)

#: Picture of the page as the last check saw it.
RENDER_PICTURE = "render.png"
#: Sidecar files that hold model text not written into the artefact itself.
#: ``thinking.log`` is the model's reasoning channel; ``model_output.txt`` is
#: the complete raw reply, including any reasoning preamble that
#: :func:`extract_payload` strips before the artefact is written. Neither is
#: ever scored - they are retained so a human can audit what the model said.
THINKING_SIDECAR = "thinking.log"
RAW_OUTPUT_SIDECAR = "model_output.txt"


class GeneratedText(str):
    """A model reply plus its separate thinking/reasoning channel.

    Subclasses :class:`str` so existing ``generate`` callers that return a
    plain string keep working unchanged. When a caller wants the thinking
    trace retained it returns ``GeneratedText(content, thinking=...)``; the
    runner writes both to sidecar files inside the work directory.
    """

    def __new__(
        cls, content: str, thinking: str = "", stats: dict | None = None
    ) -> GeneratedText:
        obj = str.__new__(cls, content or "")
        obj.thinking = thinking or ""
        obj.stats = dict(stats or {})
        return obj


def _postprocess_generated(task_id: str, produced) -> str:
    """Apply task-owned output post-processing while keeping ``GeneratedText``."""
    text = postprocess_sandbox_output(task_id, str(produced))
    if isinstance(produced, GeneratedText):
        return GeneratedText(
            text,
            thinking=getattr(produced, "thinking", ""),
            stats=getattr(produced, "stats", {}),
        )
    return text


@dataclass
class ExecutionResult:
    """Outcome of one command execution."""

    ok: bool
    exit_code: int | None
    stdout: str
    stderr: str
    duration_s: float
    error: str = ""


def _kill_process_tree(proc: subprocess.Popen) -> None:
    """Terminate a process and every descendant (Windows and POSIX)."""
    try:
        import psutil

        parent = psutil.Process(proc.pid)
        children = parent.children(recursive=True)
        for child in children:
            try:
                child.kill()
            except Exception:
                pass
        try:
            parent.kill()
        except Exception:
            pass
        psutil.wait_procs(children + [parent], timeout=3)
        return
    except Exception:
        pass
    try:
        proc.kill()
    except Exception:
        pass


def run_command(
    command: str,
    workdir: Path,
    policy: SandboxPolicy,
    timeout_s: float | None = None,
) -> ExecutionResult:
    """Run one command inside the isolated workdir under the policy.

    The command is NOT executed when the executable is not on the
    allowlist - the attempt fails with a clear reason instead.
    """
    started = time.perf_counter()
    if not policy.is_command_allowed(command):
        return ExecutionResult(
            ok=False,
            exit_code=None,
            stdout="",
            stderr="",
            duration_s=0.0,
            error=(
                f"command not allowed by the sandbox policy: "
                f"{policy.sanitize_command(command)}"
            ),
        )
    workdir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    # Network off by default: no proxy variables, and the policy flag is
    # documented (a true network namespace is out of scope for a
    # cross-platform helper). Emit a one-time warning so operators know the
    # sandbox is NOT a real OS isolation boundary.
    if not policy.network_enabled:
        logger.warning(
            "sandbox network isolation is best-effort (proxy vars stripped only); "
            "for untrusted model output use Windows Sandbox / VM / Docker with "
            "--network none",
            workdir=str(workdir),
        )
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            env.pop(key, None)
    if command.startswith("sculta "):
        # The engine may be installed outside PATH or chosen in Settings.
        from lm_optimizer.services.components import find_sculta

        sculta = find_sculta()
        if sculta:
            env["PATH"] = str(Path(sculta).parent) + os.pathsep + env.get("PATH", "")
    try:
        proc = subprocess.Popen(
            command,
            shell=True,
            cwd=str(workdir),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
        )
        try:
            stdout, stderr = proc.communicate(timeout=timeout_s or policy.timeout_s)
        except subprocess.TimeoutExpired:
            # Kill the whole tree: shell=True leaves grandchildren behind when
            # only the shell is terminated.
            _kill_process_tree(proc)
            stdout, stderr = proc.communicate()
            return ExecutionResult(
                ok=False,
                exit_code=None,
                stdout=(stdout or "")[-policy.max_output_bytes :],
                stderr=(stderr or "")[-policy.max_output_bytes :],
                duration_s=time.perf_counter() - started,
                error=f"timeout after {timeout_s or policy.timeout_s:.0f}s",
            )
        return ExecutionResult(
            ok=proc.returncode == 0,
            exit_code=proc.returncode,
            stdout=(stdout or "")[-policy.max_output_bytes :],
            stderr=(stderr or "")[-policy.max_output_bytes :],
            duration_s=time.perf_counter() - started,
        )
    except subprocess.TimeoutExpired:
        return ExecutionResult(
            ok=False,
            exit_code=None,
            stdout="",
            stderr="",
            duration_s=time.perf_counter() - started,
            error=f"timeout after {timeout_s or policy.timeout_s:.0f}s",
        )
    except Exception as e:
        return ExecutionResult(
            ok=False,
            exit_code=None,
            stdout="",
            stderr="",
            duration_s=time.perf_counter() - started,
            error=f"{type(e).__name__}: {e}"[:200],
        )


def apply_retention(base_dir: Path, policy: SandboxPolicy) -> list[Path]:
    """Prune old run directories per the policy (spec §13.5).

    `artifact_retention` is "keep_last_N" (default keep_last_10). Returns the
    directories that were removed. The newest N runs are always kept.
    """
    removed: list[Path] = []
    if not base_dir.is_dir():
        return removed
    try:
        keep = int(str(policy.artifact_retention).split("_")[-1])
    except (TypeError, ValueError):
        keep = 10
    if keep < 0:
        keep = 10
    dirs = [p for p in base_dir.iterdir() if p.is_dir()]
    dirs.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    for stale in dirs[keep:]:
        try:
            shutil.rmtree(stale)
            removed.append(stale)
        except OSError:
            continue
    return removed


def collect_blend(
    workdir: Path,
    model: str,
    task_id: str,
    *,
    base: Path | None = None,
) -> str:
    """Copy the produced ``scene.blend`` somewhere stable for a human to open.

    Model answers are text; the openable ``.blend`` only exists after Blender
    runs the generated script. Keeping a copy under ``results/blends/<model>/
    <task>/`` means the file survives cleanup of the scratch workdir and is easy
    to find in the UI. Returns the absolute path, or an empty string.
    """
    source = workdir / "scene.blend"
    if not source.exists() or source.stat().st_size == 0:
        return ""
    try:
        if not looks_like_blend(source.read_bytes()):
            return ""
    except OSError:
        return ""

    slug = "".join(c if c.isalnum() else "_" for c in model)[:60] or "model"
    stamp = workdir.name or _dt.now().strftime("%Y%m%d_%H%M%S")
    if base is None and "results" not in workdir.parts:
        # Tests and ad-hoc temp workdirs must not drop files into the repo.
        return ""
    target_dir = (base or (Path("results") / "blends")) / slug / task_id
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{stamp}.blend"
    try:
        shutil.copyfile(source, target)
    except OSError as exc:
        log_best_effort("best-effort operation failed", exc)
        return ""
    return str(target.resolve())


def read_workdir_files(workdir: Path, limit: int = 50) -> dict[str, str]:
    """Read the files the model produced (best effort, size limited).

    ``.stl`` files are meshes: they are decoded as latin-1 (byte-exact, so a
    binary STL survives the text round trip in the checks) and allowed to be
    much larger than a text artifact - a real CAD export is easily above
    512 KB, and dropping it silently made the checks report "no .stl
    artifact" for a part that existed.
    """
    max_text_bytes = 512_000
    max_stl_bytes = 64 * 1024 * 1024
    out: dict[str, str] = {}
    if not workdir.exists():
        return out
    count = 0
    for path in sorted(workdir.rglob("*")):
        if count >= limit:
            break
        if not path.is_file():
            continue
        try:
            is_stl = path.suffix.lower() == ".stl"
            if path.stat().st_size > (max_stl_bytes if is_stl else max_text_bytes):
                continue
            # POSIX-style relative paths so reports are platform independent.
            rel = path.relative_to(workdir).as_posix()
            if is_stl:
                out[rel] = path.read_bytes().decode("latin-1")
            else:
                out[rel] = path.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        count += 1
    return out


_BLEND_MAGIC = b"BLENDER"
_ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"
_GZIP_MAGIC = b"\x1f\x8b"


def looks_like_blend(data: bytes) -> bool:
    """Return True when *data* is a Blender file, compressed or not.

    Blender 3.0+ writes zstd-compressed ``.blend`` files by default, so the
    literal ``BLENDER`` magic is only present in uncompressed files. Older
    Blender releases used gzip. Refusing the compressed forms rejected every
    valid file produced by a current Blender install.
    """
    if data[:7] == _BLEND_MAGIC:
        return True
    if data[:4] == _ZSTD_MAGIC:
        try:
            import zstandard
        except ImportError:
            # No decoder installed: the zstd frame magic plus the size gate
            # and a successful Blender exit are the available evidence.
            return True
        try:
            header = zstandard.ZstdDecompressor().decompress(
                data, max_output_size=7
            )
        except Exception:
            return False
        return header[:7] == _BLEND_MAGIC
    if data[:2] == _GZIP_MAGIC:
        try:
            return gzip.GzipFile(fileobj=io.BytesIO(data)).read(7) == _BLEND_MAGIC
        except Exception:
            return False
    return False


@dataclass
class SandboxRunner:
    """Executes a sandbox task with the repair loop."""

    task: SandboxTask
    policy: SandboxPolicy
    workdir: Path
    #: Command that runs the model-produced solution (e.g. a python script).
    command: str = ""
    #: Extra checks provided by the host (browser tests, blender validation).
    custom_checks: dict[str, tuple[bool, str]] = field(default_factory=dict)
    #: Model name used for debug output (optional).
    model: str = ""
    #: Write debug.json with per-attempt timings and raw command output.
    debug: bool = True
    #: Optional BlenderMCP socket overrides (else env / 127.0.0.1:9876).
    mcp_host: str = ""
    mcp_port: int | None = None
    #: Blender MCP bridge: "auto" (stdio when mcp-for-blender is installed,
    #: else direct socket), "stdio" or "socket". Env: BLENDER_MCP_BACKEND.
    mcp_backend: str = ""
    #: Context of the loaded model, when the program reports it.
    context_length: int | None = None
    #: The model can look at a picture of its result.
    sees: bool = False

    def _collected_artifacts(self) -> list[str]:
        """Files on disk that count as artifacts.

        Everything readable as text, plus the task's declared outputs even
        when they are binary and large: a 2 MB ``scene.blend`` is the
        deliverable, and the 512 KB text cap used to hide it from the
        artifact list.
        """
        produced = set(read_workdir_files(self.workdir))
        for name in self.task.artifacts:
            if (self.workdir / name).is_file():
                produced.add(name)
        return sorted(produced)

    def _scoring_files(self, files: dict[str, str]) -> dict[str, str]:
        """Keep only the task's declared artifacts for the text checks.

        Without this, ``blender.log`` and ``debug.json`` (which contains the
        previous failing-check list) end up in the regex haystack and can make a
        check pass or fail for text the model never wrote.
        """
        wanted = [artifact.rstrip("/") for artifact in self.task.artifacts]
        if not wanted:
            return files
        selected: dict[str, str] = {}
        for name, content in files.items():
            if any(name == item or name.startswith(item + "/") for item in wanted):
                selected[name] = content
        return selected or files

    def run(self, generate) -> SandboxResult:
        """Synchronous wrapper around `run_async` (used by the tests)."""
        import asyncio

        return asyncio.run(self.run_async(generate))

    async def run_async(self, generate) -> SandboxResult:
        """Run the task with the repair loop.

        `generate(feedback: str) -> str` (or an async equivalent) is called
        for every attempt; the first call gets an empty feedback string,
        later ones get the evidence-only repair feedback. Async generators
        are awaited - the CLI talks to LM Studio through an async client.
        """
        if self.task.kind.value == "blender":
            # Blender has exactly one backend: the live MCP session. There is
            # no Python-script fallback, by design.
            return await self._run_blender_mcp(generate)
        result = SandboxResult(task_id=self.task.id)
        if self.task.kind.value == "cad":
            # A missing CAD runtime or sculta binary is an environment failure,
            # never a model quality 0.0.
            if self.command.startswith("sculta "):
                cad_error = _sculta_error()
            elif self.task.cad_engine in CAD_APPS:
                cad_error = (await asyncio.to_thread(connect, CAD_APPS[self.task.cad_engine]))[1]
            elif self.command:
                cad_error = await asyncio.to_thread(_cad_error)
            else:
                cad_error = ""
            if cad_error:
                result.status = "not_measured"
                result.error = cad_error
                result.execution_backend = "cad"
                result.backend_connection_status = "BACKEND_UNAVAILABLE"
                logger.warning("cad backend unavailable", error=cad_error)
                return result
        feedback = evidence = ""
        best: tuple[float, int, str, AttemptEvaluation] | None = None
        last: tuple[float, int, str, AttemptEvaluation] | None = None

        def keep_scored_attempt() -> bool:
            """An empty repair is a failed repair: the scored attempt still counts."""
            scored = last if self.task.kind.value == "cad" else best
            if scored is None:
                return False
            score, number, text, evaluation = scored
            self._materialise(text)
            result.final_score = score
            result.penalized_score = score * repair_penalty(number)
            result.repair_count = attempt
            result.score_groups = evaluation.groups
            result.critical_failures = [c.name for c in evaluation.critical]
            return True

        debug_attempts: list[dict] = []
        render_unverified = ""
        attempt = review = corrected = idle = 0
        answer = kept = ""
        furthest: tuple[float, int] | None = None
        started, spent = time.perf_counter(), 0.0
        while True:
            gen_started = time.perf_counter()
            try:
                try:
                    produced = generate(feedback)
                    if inspect.isawaitable(produced):
                        produced = await produced
                except Exception as exc:
                    if review:  # the work itself is there; only the look at it failed
                        log_best_effort("self-check", exc)
                        produced = "DONE"
                    elif feedback == evidence:
                        raise
                    else:
                        # The previous file may not have fitted: ask without it.
                        log_best_effort("repair with the previous file", exc)
                        produced = generate(evidence)
                        if inspect.isawaitable(produced):
                            produced = await produced
            except Exception as e:
                result.error = f"{type(e).__name__}: {e}"[:200]
                result.status = "not_measured"
                # Even a crashed call has a real duration. Record it instead of
                # leaving the run with no timing at all.
                result.generate_s = round(
                    (result.generate_s or 0.0)
                    + (time.perf_counter() - gen_started),
                    2,
                )
                debug_attempts.append(
                    {
                        "attempt": attempt,
                        "generate_s": round(time.perf_counter() - gen_started, 1),
                        "error": result.error,
                    }
                )
                logger.warning(
                    "sandbox generate failed",
                    task=self.task.id,
                    model=self.model,
                    attempt=attempt,
                    error=result.error,
                )
                break
            gen_s = time.perf_counter() - gen_started
            spent += gen_s
            artifact_name, _ = self._primary_artifact()
            finished = bool(review) and says_finished(
                produced,
                answer,
                artifact_name,
                extract_payload(_postprocess_generated(self.task.id, produced), artifact_name),
            )
            # Capture server timing and thinking immediately. Empty/not-measured
            # runs must still carry the real speed, token counts and thinking
            # size, otherwise the history cannot explain what happened.
            if not finished:  # the speed of a one-word reply says nothing
                stats = getattr(produced, "stats", {}) or {}
                gen_tps = stats.get("tokens_per_second")
                ttft = stats.get("time_to_first_token_seconds")
                input_tokens = stats.get("input_tokens")
                output_tokens = stats.get("total_output_tokens")
                prefill = (
                    float(input_tokens) / float(ttft)
                    if input_tokens and ttft
                    else None
                )
            thinking_chars = len(getattr(produced, "thinking", "") or "")
            result.generate_s = round((result.generate_s or 0.0) + gen_s, 2)
            if gen_tps is not None:
                result.generation_tok_s = float(gen_tps)
            if prefill is not None:
                result.prefill_tok_s = prefill
            if ttft is not None:
                result.ttft_s = float(ttft)
            if input_tokens is not None:
                result.prompt_tokens = int(input_tokens)
            if output_tokens is not None:
                result.completion_tokens = int(output_tokens)
            result.thinking_chars += thinking_chars
            result.usage = add_usage(
                result.usage,
                split_usage(
                    getattr(produced, "stats", {}) or {}, thinking_chars, len(produced or ""), gen_s
                ),
            )
            logger.info(
                "sandbox attempt generated",
                task=self.task.id,
                model=self.model,
                attempt=attempt,
                generate_s=round(gen_s, 1),
                output_chars=len(produced or ""),
                thinking_chars=thinking_chars,
            )

            # Retain every piece of model text not written into the artefact.
            self._write_text_sidecars(produced, attempt, review, finished)

            if not finished:
                if not (produced or "").strip():
                    # A model that returns nothing (crashed engine, empty completion)
                    # was never actually measured. Scoring the empty artifact would
                    # report a 0.00 quality result for a 0.2 s non-run.
                    if not keep_scored_attempt():
                        result.status = "not_measured"
                        result.error = result.error or "empty model output"
                    debug_attempts.append(
                        {
                            "attempt": attempt,
                            "generate_s": round(gen_s, 1),
                            "output_chars": 0,
                            "error": "empty model output",
                        }
                    )
                    logger.warning(
                        "sandbox attempt produced no text",
                        task=self.task.id,
                        model=self.model,
                        attempt=attempt,
                    )
                    break

                # The model returns the file contents; write them into the
                # isolated workdir. Task-owned post-processing (Minecraft atlas
                # injection) must run before materialisation and scoring, but
                # after the raw sidecar so debugging keeps the unmodified reply.
                produced = _postprocess_generated(self.task.id, produced)
                self._materialise(produced)
                artifact_name, artifact_path = self._primary_artifact()
                try:
                    artifact_empty = (
                        artifact_path.is_file()
                        and not artifact_path.read_text(
                            encoding="utf-8", errors="replace"
                        ).strip()
                    )
                except OSError:
                    artifact_empty = False
                if artifact_empty:
                    # The model replied, but the answer was only a reasoning
                    # preamble (or an unusable fence). There is no artifact to
                    # view or score, so this is not a quality measurement.
                    empty = "empty artifact after reasoning removal"
                    if not keep_scored_attempt():
                        result.status = "not_measured"
                        result.error = empty
                    debug_attempts.append(
                        {
                            "attempt": attempt,
                            "generate_s": round(gen_s, 1),
                            "output_chars": len(produced or ""),
                            "error": empty,
                            "artifact": artifact_name,
                        }
                    )
                    logger.warning(
                        "sandbox attempt produced no usable artifact",
                        task=self.task.id,
                        model=self.model,
                        attempt=attempt,
                        artifact=artifact_name,
                    )
                    break
                if self.task.kind.value in ("blender", "cad"):
                    # A repair attempt must be judged on its own output, not on
                    # artifacts left behind by an earlier attempt.
                    self._clear_generated_outputs()

                execution = ExecutionResult(
                    ok=True, exit_code=0, stdout="", stderr="", duration_s=0.0
                )
                cad_engine = (getattr(self.task, "cad_engine", "") or "build123d").strip().lower()
                if self.task.kind.value == "cad" and cad_engine in CAD_APPS:
                    execution = await self._run_cad_app(CAD_APPS[cad_engine], produced, generate)
                elif self.task.kind.value == "cad" and cad_engine != "sculta":
                    execution = self._run_build123d_script(artifact_path)
                elif self.command:
                    execution = run_command(
                        self.command, self.workdir, self.policy, self.policy.timeout_s
                    )

                files = self._scoring_files(read_workdir_files(self.workdir))
                # Web tasks get the static HTML/JS validation automatically
                # (spec 13.1 criteria achievable without a browser engine).
                custom = dict(self.custom_checks or {})
                if any(check.name == "renders_content" for check in self.task.checks):
                    html_name = next(
                        (
                            name
                            for name in files
                            if name.lower().endswith((".html", ".htm"))
                        ),
                        None,
                    )
                    if html_name is not None:
                        from lm_optimizer.services.render_check import (
                            renders_content_async,
                        )

                        # A start screen hides the game and its errors.
                        play = any(c.name == "plays_without_errors" for c in self.task.checks)
                        required = next(
                            (
                                str(check.value or "content")
                                for check in self.task.checks
                                if check.name == "renders_content"
                            ),
                            "content",
                        )
                        ok, detail = await renders_content_async(
                            self.workdir / html_name,
                            require=required,
                            keep=self.workdir / RENDER_PICTURE,
                            play=play,
                        )
                        if ok is None:
                            render_unverified = detail
                        custom["renders_content"] = (ok, detail)
                        if play:
                            broken = "EXCEPTION" in detail.partition("console:")[2]
                            custom["plays_without_errors"] = (
                                None if ok is None else not broken,
                                detail if broken else "no errors",
                            )
                        # Optional vision-model verification of the same render.
                        # Disabled unless a vision model is configured in settings;
                        # it never overrides renders_content.
                        if any(check.name == "vision_verify" for check in self.task.checks):
                            import asyncio as _asyncio

                            try:
                                from lm_optimizer.database.repositories import settings_repo

                                vision_model = (settings_repo.get("vision_model", "") or "").strip()
                            except Exception:
                                vision_model = ""
                            from lm_optimizer.services.render_check import vision_verify

                            # The task owns the question: a creative world is judged
                            # on polish, not on whether it contains objects the
                            # prompt never asked for.
                            vision_question = next(
                                (
                                    str(check.value)
                                    for check in self.task.checks
                                    if check.name == "vision_verify"
                                    and isinstance(check.value, str)
                                    and check.value.strip()
                                ),
                                "",
                            )
                            v_ok, v_detail = await _asyncio.to_thread(
                                vision_verify,
                                self.workdir / html_name,
                                question=(
                                    vision_question
                                    or "Does this rendered page show a 3D voxel world?"
                                ),
                                vision_model=vision_model,
                                play=play,
                            )
                            custom["vision_verify"] = (v_ok, v_detail)
                if self.task.kind.value == "web":
                    try:
                        from lm_optimizer.services.web_validator import (
                            validate_web_files,
                        )

                        for check in validate_web_files(files):
                            custom[check.name] = (check.passed, check.detail)
                    except Exception as e:
                        logger.warning("Web validation failed", error=str(e)[:160])

                if self.task.kind.value == "blender":
                    if self.command:
                        blend_exec = execution
                    else:
                        # No blender executable on this host: an empty command
                        # must never read as a successful run. The whole attempt is
                        # "not measured" (not a 0.00 quality result) because the
                        # host cannot execute the artifact.
                        blend_exec = ExecutionResult(
                            ok=False,
                            exit_code=None,
                            stdout="",
                            stderr="",
                            duration_s=0.0,
                            error=(
                                "blender executable not found; install Blender "
                                "or set BLENDER_PATH"
                            ),
                        )
                        result.status = "not_measured"
                        result.error = (
                            "blender executable not found; install Blender "
                            "or set BLENDER_PATH"
                        )
                    custom.update(self._blender_validation(blend_exec))
                evaluation = evaluate_attempt(
                    self.task,
                    files,
                    stdout=execution.stdout,
                    stderr=execution.stderr,
                    exit_code=execution.exit_code,
                    custom_results=custom or None,
                )
                answer = extract_payload(produced, artifact_name)
                kept = produced
                corrected = review
                if review < self.task.self_checks and not render_unverified:
                    request = self._self_check(answer, custom, execution)
                    if request:
                        review += 1
                        feedback = evidence = request
                        continue
            produced = kept or produced
            score, failing, critical = (
                evaluation.score,
                evaluation.failing,
                evaluation.critical,
            )
            result.score_groups = evaluation.groups
            passed = not failing and execution.ok
            # Invariant: a passed attempt cannot carry critical failures.
            # evaluate_attempt zeroes the score when critical is non-empty, but a
            # repaired success must not retain the stale critical list of the
            # attempt it repaired (see commit 02eda70). Enforce it in code.
            if passed and critical:
                logger.error(
                    "passed with critical failures - clearing",
                    task=self.task.id,
                    critical=critical,
                )
                critical = []
            if score >= 0.999 and critical:
                passed = False
                score = min(score, 0.99)
            record = RepairAttempt(
                attempt=attempt,
                output=produced[:4000],
                exit_code=execution.exit_code,
                passed=passed,
                score=score,
                error=execution.error or ("; ".join(f"{c.name} ({c.detail})" for c in failing)[:300] if failing else ""),
                duration_s=time.perf_counter() - started,
                generation_tok_s=float(gen_tps) if gen_tps is not None else None,
                prefill_tok_s=prefill,
                generate_s=round(spent, 2),
                ttft_s=float(ttft) if ttft is not None else None,
                prompt_tokens=int(input_tokens) if input_tokens is not None else None,
                completion_tokens=int(output_tokens) if output_tokens is not None else None,
                thinking_chars=thinking_chars,
                failing_checks=[c.name for c in failing],
                check_details={c.name: c.detail[:300] for c in failing if c.detail},
                self_corrections=corrected,
            )
            result.attempts.append(record)
            debug_attempts.append(
                {
                    "attempt": attempt,
                    "generate_s": round(spent, 1),
                    "self_corrections": corrected,
                    "total_s": round(time.perf_counter() - started, 1),
                    "output_chars": len(produced or ""),
                    "exit_code": execution.exit_code,
                    "exec_ok": execution.ok,
                    "exec_error": execution.error,
                    "stdout_tail": (execution.stdout or "")[-1500:],
                    "stderr_tail": (execution.stderr or "")[-1500:],
                    "failing": [c.name for c in failing],
                    "critical": [c.name for c in critical],
                    "score": score,
                    "passed": passed,
                    "artifacts": sorted(files.keys()),
                }
            )
            logger.info(
                "sandbox attempt scored",
                task=self.task.id,
                model=self.model,
                attempt=attempt,
                score=score,
                passed=passed,
                failing=failing,
                critical=critical,
                exit_code=execution.exit_code,
            )
            if attempt == 0:
                result.first_pass_success = passed
            # Each attempt replaces the verdict: a repaired success must not
            # keep the critical failures of the attempt it repaired.
            result.critical_failures = [c.name for c in critical]
            last = (score, attempt, produced, evaluation)
            if best is None or score > best[0]:
                best = last
            if passed:
                result.final_success = True
                result.final_score = score
                result.penalized_score = score * repair_penalty(attempt)
                result.repair_count = attempt
                break
            progress = (score, -len(failing))
            idle = 0 if furthest is None or progress > furthest else idle + 1
            furthest = progress if furthest is None else max(furthest, progress)
            gives_up = bool(self.task.patience) and idle >= self.task.patience
            if attempt >= self.task.max_repair_attempts or gives_up:
                result.final_score = score
                result.penalized_score = score * repair_penalty(attempt)
                result.repair_count = attempt
                break
            evidence = build_repair_feedback(
                self.task,
                attempt=attempt + 1,
                stdout="\n".join(filter(None, (execution.stdout, self._part_seen()))),
                stderr=execution.stderr,
                failing_checks=failing,
            )
            feedback = evidence + previous_answer(
                self.task, answer, self.context_length
            )
            attempt += 1
            review = corrected = 0
            started, spent = time.perf_counter(), 0.0
        if (
            best is not None
            and not result.final_success
            and result.status == "measured"
            and self.task.kind.value != "cad"  # its parts come from running the last file
            and best[1] != result.attempts[-1].attempt
        ):
            # A repair that made it worse does not count: keep the better file.
            score, attempt, produced, evaluation = best
            self._materialise(produced)
            result.final_score = score
            result.penalized_score = score * repair_penalty(attempt)
            result.score_groups = evaluation.groups
            result.critical_failures = [c.name for c in evaluation.critical]
        result.artifacts = self._collected_artifacts()
        if render_unverified:
            # A critical render check that could not run on this host is not a
            # quality result. Keep the artifacts for inspection, but never let
            # the missing-browser case become a measured 0.0 or a free pass.
            result.status = "not_measured"
            result.final_success = False
            result.final_score = 0.0
            result.penalized_score = 0.0
            result.error = result.error or render_unverified
        if self.task.kind.value == "blender":
            result.blend_file = collect_blend(self.workdir, self.model, self.task.id)
        if self.debug:
            try:
                self.workdir.mkdir(parents=True, exist_ok=True)
                (self.workdir / "debug.json").write_text(
                    json.dumps(
                        {
                            "task": self.task.id,
                            "model": self.model,
                            "command": self.command,
                            "attempts": debug_attempts,
                            "final": result.as_dict(),
                        },
                        indent=2,
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
            except OSError as exc:
                log_best_effort("best-effort operation failed", exc)
        return result

    def _run_build123d_script(self, model_path: Path) -> ExecutionResult:
        """Execute one generated build123d ``model.py`` via LensWright's route.

        The script runs in its own process, and the harness exports the finished ``part`` to
        ``part.stl`` even when the model forgot the explicit export call.
        """
        from lm_optimizer.services import cad_tools

        result = cad_tools.run_model_script(
            model_path,
            self.workdir,
            out_name="part.stl",
            fmt="stl",
            timeout=int(self.policy.timeout_s),
        )
        stdout = (result.stdout or "")[-self.policy.max_output_bytes :]
        stderr = (result.stderr or "")[-self.policy.max_output_bytes :]
        return ExecutionResult(
            ok=result.ok,
            exit_code=result.exit_code,
            stdout=stdout,
            stderr=stderr,
            duration_s=result.duration_s,
            error="" if result.ok else (result.error or (stderr or stdout)[-300:]),
        )

    async def _run_cad_app(self, app: CadApp, reply: str, generate) -> ExecutionResult:
        """Let the model work in a running CAD program, e.g. Fusion."""
        started = time.perf_counter()
        target = (self.workdir / "part.stl").resolve()
        try:
            exported, log = await run_session(
                app, reply, generate, target, float(self.policy.timeout_s)
            )
            error = "" if exported else "the part was not exported"
        except Exception as exc:
            exported, log, error = False, "", f"{type(exc).__name__}: {exc}"[:300]
        (self.workdir / "cad_session.txt").write_text(log, encoding="utf-8")
        return ExecutionResult(
            ok=exported,
            exit_code=0 if exported else 1,
            stdout=log[-self.policy.max_output_bytes :],
            stderr="",
            duration_s=round(time.perf_counter() - started, 2),
            error=error,
        )

    async def _run_blender_mcp(self, generate) -> SandboxResult:
        """Drive a live Blender session through MCP, then validate the scene.

        The model issues JSON tool calls; the harness executes them through the
        BlenderMCP socket. If the bridge is unavailable the run is
        ``not_measured`` with a ``BACKEND_UNAVAILABLE`` status - Python is never
        run silently in its place.
        """
        from lm_optimizer.services.blender_mcp_agent import run_mcp_session
        from lm_optimizer.services.blender_mcp_client import BlenderMCPClient

        result = SandboxResult(task_id=self.task.id)
        result.execution_backend = "mcp"
        self.workdir.mkdir(parents=True, exist_ok=True)

        backend = (self.mcp_backend or os.environ.get("BLENDER_MCP_BACKEND") or "auto").strip().lower()
        # An explicit host/port selects the direct socket path even in auto mode.
        has_socket_override = bool(self.mcp_host) or self.mcp_port is not None
        client: object = None
        if backend == "stdio" or (backend == "auto" and not has_socket_override):
            from lm_optimizer.services.blender_mcp_stdio import (
                BlenderMcpStdioClient,
                find_mcp_blender_executable,
            )

            if backend == "stdio" or find_mcp_blender_executable():
                stdio = BlenderMcpStdioClient(image_dir=self.workdir / "images")
                # A damaged or outdated helper must not stop the run: Blender
                # itself can still be reached directly.
                if backend == "stdio" or (await asyncio.to_thread(stdio.probe)).ok:
                    client = stdio
                else:
                    stdio.close()
        if client is None:
            if backend == "stdio":
                from lm_optimizer.services.blender_mcp_stdio import BlenderMcpStdioClient

                client = BlenderMcpStdioClient(image_dir=self.workdir / "images")
            else:
                client = BlenderMCPClient(host=self.mcp_host, port=self.mcp_port)
        try:
            session = await run_mcp_session(
                generate=generate,
                workdir=self.workdir,
                max_turns=int(getattr(self.task, "mcp_max_turns", 20) or 20),
                timeout_s=self.policy.timeout_s,
                client=client,
                allow_network_tools=bool(self.task.network_allowed),
            )
        finally:
            close = getattr(client, "close", None)
            if callable(close):
                close()
        result.backend_connection_status = session.connection_status
        result.tool_call_count = session.tool_call_count
        result.tool_call_errors = session.tool_call_errors
        result.render_s = round(session.render_s, 2)
        result.generate_s = round(session.generate_s, 2)
        result.thinking_chars = len(session.thinking)
        stats = session.stats or {}
        if stats.get("tokens_per_second") is not None:
            result.generation_tok_s = float(stats["tokens_per_second"])
        if stats.get("input_tokens") is not None:
            result.prompt_tokens = int(stats["input_tokens"])
        if stats.get("total_output_tokens") is not None:
            result.completion_tokens = int(stats["total_output_tokens"])
        if stats.get("time_to_first_token_seconds") is not None:
            result.ttft_s = float(stats["time_to_first_token_seconds"])
        result.usage = split_usage(
            stats, len(session.thinking), len(session.output), session.generate_s
        )

        self._write_text_sidecars(
            GeneratedText(session.output, thinking=session.thinking, stats=stats),
            0,
        )
        try:
            (self.workdir / "mcp_calls.jsonl").write_text(
                "\n".join(
                    json.dumps(call.as_dict(), ensure_ascii=False)
                    for call in session.tool_calls
                )
                + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            log_best_effort("could not write MCP call log", exc)

        if not session.connected:
            result.status = "not_measured"
            result.error = session.error or session.connection_status
            result.final_score = 0.0
            result.penalized_score = 0.0
            self._write_mcp_debug(result, session.as_dict())
            return result

        files = self._scoring_files(read_workdir_files(self.workdir))
        custom = dict(self.custom_checks or {})
        execution = ExecutionResult(
            ok=session.save_ok,
            exit_code=0 if session.save_ok else 1,
            stdout=(session.output or "")[:4000],
            stderr=session.error or "",
            duration_s=session.render_s,
            error=session.error if not session.save_ok else "",
        )
        custom.update(self._blender_validation(execution))
        result.validation_results = {
            name: {"passed": passed, "detail": detail}
            for name, (passed, detail) in custom.items()
        }
        evaluation = evaluate_attempt(
            self.task,
            files,
            stdout=execution.stdout,
            stderr=execution.stderr,
            exit_code=execution.exit_code,
            custom_results=custom or None,
        )
        score, failing, critical = (
            evaluation.score,
            evaluation.failing,
            evaluation.critical,
        )
        result.score_groups = evaluation.groups
        passed = not failing and execution.ok
        if passed and critical:
            logger.error(
                "passed with critical failures - clearing",
                task=self.task.id,
                model=self.model,
                critical=critical,
            )
            critical = []
        if score >= 0.999 and critical:
            passed = False
            score = min(score, 0.99)

        ttft = stats.get("time_to_first_token_seconds")
        input_tokens = stats.get("input_tokens")
        prefill = (
            float(input_tokens) / float(ttft) if input_tokens and ttft else None
        )
        record = RepairAttempt(
            attempt=0,
            output=(session.output or "")[:4000],
            exit_code=execution.exit_code,
            passed=passed,
            score=score,
            error=execution.error
            or (
                "; ".join(f"{c.name} ({c.detail})" for c in failing)[:300]
                if failing
                else ""
            ),
            duration_s=session.generate_s + session.render_s,
            generation_tok_s=(
                float(stats["tokens_per_second"])
                if stats.get("tokens_per_second") is not None
                else None
            ),
            prefill_tok_s=prefill,
            generate_s=round(session.generate_s, 2),
            ttft_s=float(ttft) if ttft is not None else None,
            prompt_tokens=int(input_tokens) if input_tokens is not None else None,
            completion_tokens=(
                int(stats["total_output_tokens"])
                if stats.get("total_output_tokens") is not None
                else None
            ),
            thinking_chars=len(session.thinking),
            failing_checks=[c.name for c in failing],
        )
        result.attempts.append(record)
        result.first_pass_success = passed
        result.final_success = passed
        result.final_score = score
        result.penalized_score = score
        result.repair_count = 0
        result.critical_failures = [c.name for c in critical]
        if not session.save_ok:
            result.status = "not_measured"
            result.final_success = False
            result.error = (
                session.error or "MCP session produced no scene.blend"
            )
        result.artifacts = self._collected_artifacts()
        result.blend_file = collect_blend(self.workdir, self.model, self.task.id)
        self._write_mcp_debug(result, session.as_dict())
        logger.info(
            "blender mcp attempt scored",
            task=self.task.id,
            model=self.model,
            score=score,
            passed=passed,
            tool_calls=result.tool_call_count,
            errors=result.tool_call_errors,
        )
        return result

    def _write_mcp_debug(self, result: SandboxResult, session: dict) -> None:
        if not self.debug:
            return
        try:
            (self.workdir / "debug.json").write_text(
                json.dumps(
                    {
                        "task": self.task.id,
                        "model": self.model,
                        "execution_backend": "mcp",
                        "mcp": session,
                        "final": result.as_dict(),
                    },
                    indent=2,
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        except OSError as exc:
            log_best_effort("best-effort operation failed", exc)

    def _blender_validation(
        self, exec_result: ExecutionResult
    ) -> dict[str, tuple[bool, str]]:
        """Run the Blender checks on the .blend produced by any backend.

        Shared by the Python-script backend (which ran the model's script)
        and the MCP backend (which drove the live Blender session). The
        validator is independent of how the scene was built.
        """
        custom: dict[str, tuple[bool, str]] = {}
        if self.task.kind.value == "blender":
            blend_path = self.workdir / "scene.blend"
            frame_dir = self.workdir / "frames"
            blend_detail = (
                f"exit={exec_result.exit_code} stderr={exec_result.stderr[:200]}"
            )
            if not exec_result.ok and exec_result.error:
                blend_detail = f"exit={exec_result.exit_code} {exec_result.error}"
            custom["blend_runs"] = (exec_result.ok, blend_detail)
            try:
                (self.workdir / "blender.log").write_text(
                    f"exit={exec_result.exit_code}\n"
                    f"--- stdout ---\n{exec_result.stdout}\n"
                    f"--- stderr ---\n{exec_result.stderr}"
                    + (
                        f"\n--- error ---\n{exec_result.error}"
                        if exec_result.error
                        else ""
                    ),
                    encoding="utf-8",
                    errors="replace",
                )
            except OSError as exc:
                log_best_effort("best-effort operation failed", exc)
            harness_preview: Path | None = None
            if blend_path.exists() and blend_path.is_file():
                data = blend_path.read_bytes()
                custom["blend_is_binary"] = (
                    looks_like_blend(data),
                    f"size={len(data)} magic={data[:7]!r}",
                )
                custom["blend_min_size"] = (
                    len(data) > 16_384,
                    f"size={len(data)} (>16KB)",
                )
                # Harness-side render for scoring: render the saved .blend with
                # fixed settings so the pixel gate compares like with like.
                # The model's own preview.png is kept as an artifact but never
                # gates the score - a hand-picked still could hide an empty
                # scene.
                preview_path = self.workdir / "preview.png"
                if looks_like_blend(data):
                    from lm_optimizer.services.blender_render import render_blend

                    outcome = render_blend(
                        blend_path, self.workdir / "harness_preview.png"
                    )
                    harness_preview = outcome.path if outcome.ok else None
                needs_stats = any(
                    check.name
                    in (
                        "blend_has_camera",
                        "blend_has_light",
                        "city_mesh_count",
                        "city_height_variety",
                        "city_footprint",
                        "camera_frames_scene",
                        "product_mesh_count",
                        "product_materials",
                        "product_collections",
                    )
                    for check in self.task.checks
                )
                if needs_stats and looks_like_blend(data):
                    from lm_optimizer.services.blend_inspect import inspect_blend

                    stats = inspect_blend(blend_path)
                    custom["blend_has_camera"] = (
                        # An object of type CAMERA is not enough: the render
                        # uses scene.camera, and a model that creates a camera
                        # without assigning it renders nothing.
                        stats.cameras >= 1 and stats.camera_active,
                        f"cameras={stats.cameras}, scene.camera set={stats.camera_active}",
                    )
                    custom["blend_has_light"] = (
                        stats.lights >= 1,
                        f"lights={stats.lights}",
                    )
                    custom["city_mesh_count"] = (
                        stats.meshes >= 60,
                        f"meshes={stats.meshes} (min 60), vertices={stats.vertices}",
                    )
                    custom["city_height_variety"] = (
                        stats.tall_objects >= 3 and stats.height_max >= 15,
                        f"tall(>=15m)={stats.tall_objects}, max={stats.height_max}m",
                    )
                    custom["city_footprint"] = (
                        # The map is 48 x 48 m. A city sprawled over
                        # kilometres is not the task either - the old check
                        # only had a lower bound and passed a 1936 m scene.
                        40 <= max(stats.size) <= 200,
                        f"size={stats.size}",
                    )
                    wanted = {check.name for check in self.task.checks}
                    if "camera_frames_scene" in wanted:
                        custom["camera_frames_scene"] = (
                            stats.meshes_in_view >= 1
                            and stats.mesh_visible_ratio >= 0.25,
                            f"visible meshes={stats.meshes_in_view}/{stats.meshes} "
                            f"({stats.mesh_visible_ratio:.0%}); "
                            "calibrated: good city 53%, empty camera 0%",
                        )
                    if "product_mesh_count" in wanted:
                        custom["product_mesh_count"] = (
                            stats.meshes >= 8,
                            f"meshes={stats.meshes} (min 8)",
                        )
                    if "product_materials" in wanted:
                        custom["product_materials"] = (
                            stats.materials >= 3,
                            f"materials={stats.materials} (min 3)",
                        )
                    if "product_collections" in wanted:
                        custom["product_collections"] = (
                            len(stats.collections) >= 2,
                            f"collections={len(stats.collections)} "
                            f"(min 2): {', '.join(stats.collections)[:120]}",
                        )
            else:
                custom["blend_is_binary"] = (
                    False,
                    f"scene.blend not created (size={blend_path.stat().st_size if blend_path.exists() else 0})",
                )
                custom["blend_min_size"] = (False, "no .blend file")
            if frame_dir.exists() and frame_dir.is_dir():
                png_count = len(list(frame_dir.glob("*.png")))
                custom["frames_rendered"] = (
                    png_count > 0,
                    f"{png_count} frame(s) rendered",
                )
            else:
                custom["frames_rendered"] = (
                    False,
                    "no frames directory",
                )
            preview_path = self.workdir / "preview.png"
            if harness_preview is not None and harness_preview.is_file():
                # Deterministic harness render wins over the model's own still.
                custom["harness_preview_content"] = judge_preview(harness_preview)
            elif preview_path.is_file():
                custom["harness_preview_content"] = judge_preview(preview_path)
            else:
                custom["harness_preview_content"] = (
                    False,
                    "no harness render of scene.blend",
                )
            # Merge execution result into score too
            if not exec_result.ok:
                detail = exec_result.error or (
                    f"exit={exec_result.exit_code}: {exec_result.stderr[:200]}"
                )
                custom["blender_command_failed"] = (False, detail[:300])
        return custom

    def _part_seen(self) -> str:
        """The exported part as a person would see it; "" when there is none."""
        if self.task.kind.value != "cad":
            return ""
        return what_the_part_shows(self.workdir / "part.stl")

    def _self_check(
        self, answer: str, custom: dict[str, tuple[bool | None, str]], execution: ExecutionResult
    ) -> str | None:
        """What the model is shown of its own work before it hands it in."""
        seen, image = "", ""
        if "renders_content" in custom:
            seen = what_the_page_shows(custom["renders_content"][1], answer)
            picture = self.workdir / RENDER_PICTURE
            if self.sees and picture.is_file():
                image = str(picture)
        elif self.task.kind.value == "cad":
            output = (execution.stderr or execution.stdout or execution.error or "").strip()
            seen = output[-1500:] or ("It ran without an error." if execution.ok else "It failed.")
            seen = "\n".join(filter(None, (seen, self._part_seen())))
        return self_check_request(self.task, answer, seen, image, self.context_length)

    def _write_text_sidecars(
        self, produced: GeneratedText | str, attempt: int, review: int = 0, done: bool = False
    ) -> None:
        """Retain model text that is not part of the generated artefact.

        Two files are written into the work directory (one set per attempt):

        * ``model_output.txt`` - the complete raw reply, including any reasoning
          preamble or prose that :func:`extract_payload` strips before writing
          the artefact.
        * ``thinking.log`` - the model's separate thinking/reasoning channel,
          when the backend exposes one via ``GeneratedText.thinking``.

        Attempts are numbered so a repair loop keeps a full trail. These files
        are deliberately not part of ``task.artifacts`` and are never scored.
        """
        if not self.debug and not getattr(produced, "thinking", ""):
            # Still keep raw output even without debug, but skip when there is
            # genuinely nothing to record.
            if not (produced or "").strip():
                return
        title = f"attempt {attempt}" + (f" check {review}" if review else "")
        title += " done" if done else ""
        try:
            self.workdir.mkdir(parents=True, exist_ok=True)
            raw = str(produced or "")
            if raw.strip():
                # Append so a repair loop accumulates the full trail.
                with (self.workdir / RAW_OUTPUT_SIDECAR).open("a", encoding="utf-8") as fh:
                    fh.write(f"===== {title} =====\n{raw}\n")
            thinking = getattr(produced, "thinking", "") or ""
            if thinking.strip():
                with (self.workdir / THINKING_SIDECAR).open("a", encoding="utf-8") as fh:
                    fh.write(f"===== {title} =====\n{thinking}\n")
        except OSError as exc:
            log_best_effort("could not write text sidecars", exc)

    def _primary_artifact(self) -> tuple[str, Path]:
        """Return the model-written artifact name and its safe absolute path."""
        primary = self.task.artifacts[0] if self.task.artifacts else "output.txt"
        if primary.endswith("/"):
            primary = primary.rstrip("/") + "/output.txt"
        root = self.workdir.resolve()
        try:
            target = (self.workdir / primary).resolve()
            target.relative_to(root)  # raises ValueError when escaping
        except (ValueError, OSError):
            return "output.txt", root / "output.txt"
        return primary, target

    def _materialise(self, produced: str) -> None:
        """Write the model output into the isolated workdir.

        Artifact names are untrusted input: a name that resolves outside the
        sandbox root is rejected (never written) and falls back to output.txt.

        The model's raw text is written to the first artifact name
        (typically ``build_scene.py`` for blender tasks, ``index.html`` for
        web tasks, etc.). Other artifact names (e.g. ``scene.blend``) are
        produced by running commands, not by writing the model's raw text.
        """
        self.workdir.mkdir(parents=True, exist_ok=True)
        _, target = self._primary_artifact()
        # Drop the reasoning preamble / markdown fences before writing the
        # artifact: a code file must start with code, not with "We need to…".
        text = extract_payload(produced or "", target.name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def _clear_generated_outputs(self) -> None:
        """Remove artifacts a command produced on a previous attempt.

        The first artifact is the model's own text and is overwritten by the
        next attempt anyway; everything after it was produced by running the
        previous (possibly successful) script. Keeping it would let a broken
        repair pass on the old file.
        """
        produced = list(self.task.artifacts[1:]) + [
            "scene.blend",
            "scene.blend1",
            "blender.log",
        ]
        for name in produced:
            path = self.workdir / name
            try:
                if path.exists() and path.is_file():
                    path.unlink()
            except OSError as exc:
                log_best_effort("best-effort operation failed", exc)
        frames = self.workdir / "frames"
        try:
            if frames.exists() and frames.is_dir():
                shutil.rmtree(frames)
        except OSError as exc:
            log_best_effort("best-effort operation failed", exc)


def build_command_for(task: SandboxTask) -> str:
    """Command that executes the produced artifact.

    Blender has no command: the live MCP session is the only backend. CAD runs
    the model's script through the engine, which provides the library.
    """
    if task.kind.value == "blender":
        return ""
    if task.kind.value == "cad":
        # build123d is the default engine (LensWright's working route): the
        # model writes model.py and the harness runs it + exports part.stl.
        # sculta stays available when explicitly requested.
        if (getattr(task, "cad_engine", "") or "build123d").strip().lower() == "sculta":
            primary = task.artifacts[0] if task.artifacts else "part.sculta"
            return f"sculta eval --strict --out part.stl {primary}"
        primary = task.artifacts[0] if task.artifacts else "model.py"
        return f"python {primary}"
    if task.kind.value == "web":
        return ""
    return ""


def _cad_error() -> str:
    """Get build123d ready; return a reason when that is not possible."""
    from lm_optimizer.services import cad_tools

    return cad_tools.prepare()


def _sculta_error() -> str:
    """Return a clear reason when the optional sculta binary is missing."""
    from lm_optimizer.services.components import find_sculta

    if find_sculta():
        return ""
    return (
        "sculta binary not found; install it in Settings > Components "
        "(npm install -g sculta-3d) or "
        "use the default build123d CAD engine"
    )


async def run_manual_prompt(
    client,
    model_id: str,
    load_config,
    prompt: str,
    run_id: str = "",
    base_dir: Path | None = None,
    max_output_tokens: int = 2048,
    temperature: float = 0.2,
    timeout_s: float = 300.0,
) -> dict:
    """Generate one custom prompt under the exact optimizer config.

    No checks => no score (spec §6.3): the output is recorded for human review
    with timing only. The model is unloaded in ``finally``.
    """
    import time as _time
    from datetime import datetime as _dt

    stamp = _dt.now().strftime("%Y%m%d_%H%M%S")
    root = base_dir or (Path("results") / "sandbox")
    safe_run = str(run_id or "adhoc").replace("/", "_").replace("\\", "_")
    workdir = root / safe_run / "custom" / stamp
    workdir.mkdir(parents=True, exist_ok=True)

    requested = load_config.to_dict()
    applied: dict | None = None
    echo_mismatches: dict | None = None
    output = ""
    error: str | None = None
    unloaded = False
    started = _time.perf_counter()

    try:
        try:
            await client.ensure_unloaded(model_id)
        except Exception as exc:
            log_best_effort("best-effort operation failed", exc)
        loaded = await client.load_model(model_id, load_config)
        if not getattr(loaded, "success", False):
            error = f"load failed: {getattr(loaded, 'error', None) or 'unknown'}"
        else:
            if getattr(loaded, "loaded_config", None) is not None:
                applied = loaded.loaded_config.to_dict()
            echo_mismatches = getattr(loaded, "echo_mismatches", None)
            response = await client.chat_completion(
                model=model_id,
                input_text=prompt,
                temperature=temperature,
                max_output_tokens=max_output_tokens,
            )
            choices = response.get("choices") or []
            if choices:
                output = str((choices[0].get("message") or {}).get("content") or "")
    except Exception as e:
        error = f"{type(e).__name__}: {e}"[:200]
    finally:
        try:
            await client.ensure_unloaded(model_id)
            unloaded = True
        except Exception:
            unloaded = False

    elapsed = max(_time.perf_counter() - started, 1e-6)
    try:
        (workdir / "output.txt").write_text(output, encoding="utf-8")
    except OSError:
        pass

    return {
        "task_id": "custom",
        "task_kind": "text",
        "success": error is None and bool(output),
        "manual_review_only": True,
        "quality_score": None,  # never synthesise a score without criteria
        "output_text": output,
        "output_chars": len(output),
        "elapsed_s": round(elapsed, 2),
        "config_requested": requested,
        "config_applied": applied,
        "echo_mismatches": echo_mismatches,
        "run_id": str(run_id or ""),
        "workdir": str(workdir),
        "error": error,
        "unloaded": unloaded,
    }


def merge_generation_stats(segments: list[dict]) -> dict:
    """Combine the stats of one logical generation split over several requests.

    A continuation is a new request: its TTFT is not the task's first token and
    its token count is only its own share. Keep the first TTFT, sum the output
    tokens and derive one decode speed from total tokens over total decode
    time. Without this, a continued reply reported only its last segment
    (13,979 characters of HTML reported as 36 completion tokens).
    """
    segments = [stats for stats in segments if stats]
    if not segments:
        return {}
    merged = dict(segments[0])
    total_tokens = 0
    total_decode = 0.0
    for stats in segments:
        tokens = int(stats.get("total_output_tokens") or 0)
        total_tokens += tokens
        tps = stats.get("tokens_per_second")
        if tps and tokens:
            total_decode += tokens / float(tps)
    merged["total_output_tokens"] = total_tokens
    if total_decode > 0:
        merged["tokens_per_second"] = round(total_tokens / total_decode, 4)
    return merged


def _is_continuation_refusal(text: str) -> bool:
    """True when a model answered the continuation prompt with a refusal.

    A continuation request must carry the original task and the previous
    output. When it does not, small models answer "I cannot continue the
    previous response..." and that prose used to be appended to the artifact,
    corrupting otherwise valid HTML.
    """
    low = (text or "").lower()
    markers = (
        "cannot continue",
        "can't continue",
        "no prior conversation",
        "no previous conversation",
        "don't have access to any previous",
        "do not have access to any previous",
        "there is no prior",
        "i cannot access",
    )
    return any(marker in low for marker in markers)


def _looks_complete(text: str, task) -> bool:
    """Heuristic: does the model output look finished?"""
    t = (text or "").strip()
    if not t:
        return False
    if _is_continuation_refusal(t):
        return False
    low = t.lower()
    # Web/HTML tasks should end with a closing html tag.
    if getattr(task, "kind", None) is not None and str(task.kind.value).lower() in ("web",):
        return "</html>" in low
    # Code tasks should end with a closing fence.
    if "```" in t:
        return t.count("```") >= 2
    # Text tasks: accept any non-empty ending.
    return len(t) > 50


async def finish_answer(first, ask, task, feedback: str = ""):
    """Ask for the rest of an answer that was cut off; shared by every start.

    ``ask(prompt)`` is one model call. Statistics and thinking of all pieces are
    kept, and a code fence repeated at the seam is dropped.
    """
    from lm_optimizer.services.sandbox_lab import SelfCheck

    produced = str(first or "")
    segments = [getattr(first, "stats", {}) or {}]
    thinking = getattr(first, "thinking", "") or ""
    for _ in range(3):
        if not produced.strip() or _looks_complete(produced, task):
            break
        if isinstance(feedback, SelfCheck) and len(produced) < 600:
            break  # "DONE" is a whole answer
        try:
            extra = await ask(
                "You are continuing a single artifact generation task.\n\n"
                "ORIGINAL TASK:\n" + task.prompt + "\n\n"
                "YOUR PREVIOUS OUTPUT (so far):\n" + produced + "\n\n"
                "Continue from exactly where the previous output stopped. "
                "Output ONLY the remaining code/text, no repetition, no "
                "apology, and never mention missing context."
            )
        except Exception as exc:
            log_best_effort("continuing a cut-off answer", exc)
            break
        if not extra.strip() or _is_continuation_refusal(extra):
            break
        segments.append(getattr(extra, "stats", {}) or {})
        thinking += getattr(extra, "thinking", "") or ""
        produced += re.sub(r"\A\s*```[a-zA-Z]*\n", "", str(extra))
    return GeneratedText(
        produced, thinking=thinking, stats=merge_generation_stats([s for s in segments if s])
    )


async def run_sandbox_task(
    client,
    model_id: str,
    load_config,
    task: SandboxTask,
    run_id: str = "",
    base_dir: Path | None = None,
    max_output_tokens: int = 4096,
    temperature: float = 0.2,
    min_speed: float = 1.0,
) -> dict:
    """Run one sandbox task against the EXACT optimizer configuration.

    Contract (spec §6.2):
    - the model is loaded through the same verified client used by the
      optimizer, with the provided LoadConfiguration;
    - the applied (echoed) configuration is recorded next to the result so a
      sandbox run can never be mistaken for proof of a different config;
    - the model is unloaded in a ``finally`` block and the clean-hood state is
      reported (``unloaded``);
    - artifacts stay inside an isolated per-run/per-task workdir.

    Returns a JSON-serializable dict (never raises for task-level failures).
    """
    import time as _time
    from dataclasses import replace as _replace_task
    from datetime import datetime as _dt

    from lm_optimizer.services.sandbox_lab import SandboxPolicy, compute_sandbox_timeout

    # The timeout must reflect the token budget actually requested, not the
    # task's static default (run_sandbox_task can override it).
    timeout_task = _replace_task(task, max_output_tokens=max_output_tokens)
    stamp = _dt.now().strftime("%Y%m%d_%H%M%S")
    root = base_dir or (Path("results") / "sandbox")
    safe_run = str(run_id or "adhoc").replace("/", "_").replace("\\", "_")
    workdir = root / safe_run / task.id / stamp
    workdir.mkdir(parents=True, exist_ok=True)

    policy = SandboxPolicy(
        workdir=workdir,
        network_enabled=False,
        timeout_s=compute_sandbox_timeout(timeout_task, min_speed),
        allowed_executables=task.allowed_executables,
    )
    runner = SandboxRunner(
        task=task,
        policy=policy,
        workdir=workdir,
        command=build_command_for(task),
    )

    requested = load_config.to_dict()
    applied: dict | None = None
    echo_mismatches: dict | None = None
    started = _time.perf_counter()
    out: dict

    try:
        # Never stack a second instance of the same model.
        try:
            await client.ensure_unloaded(model_id)
        except Exception as exc:
            log_best_effort("best-effort operation failed", exc)
        load_started = _time.perf_counter()
        loaded = await client.load_model(model_id, load_config)
        load_s = round(_time.perf_counter() - load_started, 1)
        if not getattr(loaded, "success", False):
            load_error = getattr(loaded, "error", None) or "load failed"
            out = {
                "task_id": task.id,
                "task_kind": task.kind.value,
                "success": False,
                "error": f"load failed: {load_error}"[:200],
                "config_requested": requested,
                "config_applied": None,
                "echo_mismatches": None,
                "run_id": str(run_id or ""),
                "workdir": str(workdir),
            }
        else:
            if getattr(loaded, "loaded_config", None) is not None:
                applied = loaded.loaded_config.to_dict()
            echo_mismatches = getattr(loaded, "echo_mismatches", None)

            # A slow engine (e.g. a CPU-only Pi) can need far longer than the
            # client's default read timeout for one answer. Give the request
            # the task's own budget when the backend accepts a timeout.
            gen_timeout: dict[str, float] = {}
            if "timeout_s" in inspect.signature(client.chat_completion).parameters:
                gen_timeout["timeout_s"] = policy.timeout_s

            async def _generate(feedback: str) -> str:
                prompt = task.prompt
                if feedback:
                    prompt = (
                        f"{task.prompt}\n\n"
                        "Your previous attempt failed these checks. Use the evidence "
                        f"to fix it (do not ask for the solution):\n{feedback}"
                    )
                response = await client.chat_completion(
                    model=model_id,
                    input_text=prompt,
                    temperature=temperature,
                    max_output_tokens=max_output_tokens,
                    **gen_timeout,
                )
                segments = [response.get("_stats") or {}]
                choices = response.get("choices") or []
                if not choices:
                    return ""
                message = choices[0].get("message") or {}
                produced = str(message.get("content") or "")
                # Continuation: if the reply looks truncated (no closing tag /
                # fence), ask the model to continue. The continuation request
                # MUST carry the original task and the full previous output;
                # a tail-only prompt makes small models answer "I cannot
                # continue..." and that prose used to corrupt the artifact.
                max_continuations = 3
                for _ in range(max_continuations):
                    if _looks_complete(produced, task):
                        break
                    try:
                        cont = await client.chat_completion(
                            model=model_id,
                            input_text=(
                                "You are continuing a single artifact generation task.\n\n"
                                "ORIGINAL TASK:\n" + task.prompt + "\n\n"
                                "YOUR PREVIOUS OUTPUT (so far):\n" + produced + "\n\n"
                                "Continue from exactly where the previous output stopped. "
                                "Output ONLY the remaining code/text, no repetition of "
                                "what was already written, no apology, and never mention "
                                "missing context."
                            ),
                            temperature=temperature,
                            max_output_tokens=max_output_tokens,
                            **gen_timeout,
                        )
                        cont_choices = cont.get("choices") or []
                        if not cont_choices:
                            break
                        cont_msg = cont_choices[0].get("message") or {}
                        cont_text = str(cont_msg.get("content") or "")
                        if not cont_text.strip() or _is_continuation_refusal(cont_text):
                            break
                        produced = produced + cont_text
                        cont_stats = cont.get("_stats") or {}
                        if cont_stats:
                            segments.append(cont_stats)
                    except Exception:
                        break
                return GeneratedText(produced, stats=merge_generation_stats(segments))

            result = await runner.run_async(_generate)
            result.load_s = load_s
            out = {
                "task_id": task.id,
                "task_kind": task.kind.value,
                "success": bool(result.final_success),
                "result": result.as_dict(),
                "config_requested": requested,
                "config_applied": applied,
                "echo_mismatches": echo_mismatches,
                "run_id": str(run_id or ""),
                "workdir": str(workdir),
            }
    except Exception as e:
        out = {
            "task_id": task.id,
            "task_kind": task.kind.value,
            "success": False,
            "error": f"{type(e).__name__}: {e}"[:200],
            "config_requested": requested,
            "config_applied": applied,
            "echo_mismatches": echo_mismatches,
            "run_id": str(run_id or ""),
            "workdir": str(workdir),
        }
    finally:
        # Guaranteed unload; the flag is reported on the result below.
        try:
            await client.ensure_unloaded(model_id)
            unloaded = True
        except Exception:
            unloaded = False

    out["unloaded"] = unloaded
    out["duration_s"] = round(_time.perf_counter() - started, 1)
    return out
