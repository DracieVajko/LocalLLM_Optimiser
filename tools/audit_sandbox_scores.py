"""Read-only cross-check of stored sandbox scores against their artefacts.

The audit joins every row of ``results/sandbox_runs.jsonl`` with the files that
still exist in its workdir and with the verdict rules the API/UI apply today:
``measured`` + ``final_success`` + a non-empty viewable artefact is a success;
a pruned or empty workdir is a failure; a ``not_measured`` row has no score.

Nothing is measured again, no history row is rewritten, and the only file this
tool ever creates is the Markdown report (never under ``results/``).

    python tools/audit_sandbox_scores.py --report docs/audits/score-audit-2026-12-06.md
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lm_optimizer.scoring.version import SCORING_VERSION  # noqa: E402
from lm_optimizer.services import sandbox_history  # noqa: E402
from lm_optimizer.services.sandbox_lab import repair_penalty  # noqa: E402

DEFAULT_HISTORY = Path("results") / "sandbox_runs.jsonl"
DEFAULT_REPORT = Path("docs/audits/score-audit-2026-12-06.md")

#: Audit sidecars are not deliverables (same rule as the API and reference UI).
SIDECARS = frozenset({"model_output.txt", "thinking.log", "debug.json", "blender.log"})
HIGH_SCORE = 0.9
LOW_SCORE = 0.2
SUBSTANTIVE_CHARS = 200
MAX_READ_BYTES = 20_000
MAX_FILE_BYTES = 2_000_000
#: Stored scores are rounded to four decimals before they reach the history.
PENALTY_TOLERANCE = 1e-4

SCORE_KINDS = ("final", "penalized")


@dataclass(frozen=True)
class Finding:
    """One contradiction between a stored score and its evidence."""

    model: str
    task: str
    ts: str
    score_kind: str
    issue: str
    action: str
    evidence: str


@dataclass
class _Artefacts:
    """What the workdir actually still holds for one history row."""

    existing: list[str]
    missing_viewable: list[str]
    empty_viewable: list[str]
    viewable_existing: list[str]
    substantive: tuple[str, int, str] | None

    @property
    def pruned(self) -> bool:
        """The deliverable is gone and no artefact survived at all."""
        return bool(self.missing_viewable) and not self.existing

    @property
    def viewable_ok(self) -> bool:
        return bool(self.viewable_existing)


def _workdir(row: dict[str, Any], artifacts_root: Path) -> Path:
    raw = str(row.get("workdir") or "")
    if not raw:
        return artifacts_root
    # History written on Windows stores relative paths with backslashes; those
    # must still resolve when the audit runs on Linux or macOS.
    if os.sep != "\\" and "\\" in raw:
        raw = raw.replace("\\", "/")
    path = Path(raw)
    return path if path.is_absolute() else artifacts_root / path


def _names(row: dict[str, Any]) -> tuple[list[str], list[str], list[str]]:
    declared = [str(name) for name in (row.get("artifacts") or [])]
    missing = [str(name) for name in (row.get("artifacts_missing") or [])]
    empty = [str(name) for name in (row.get("artifacts_empty") or [])]
    return declared, missing, empty


def _read_text(path: Path) -> str:
    """Normalised text for one small artefact; empty for unreadable binaries."""
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            return ""
        with path.open("rb") as handle:
            raw = handle.read(MAX_READ_BYTES)
    except OSError:
        return ""
    return " ".join(raw.decode("utf-8", errors="replace").split())


def _read_artefacts(row: dict[str, Any], artifacts_root: Path) -> _Artefacts:
    declared, declared_missing, declared_empty = _names(row)
    workdir = _workdir(row, artifacts_root)
    existing: list[str] = []
    empty: list[str] = [name for name in declared_empty if Path(name).name not in SIDECARS]
    missing: list[str] = list(declared_missing)
    candidates: list[Path] = []
    for name in declared:
        path = workdir / name
        try:
            if path.is_file():
                existing.append(name)
                if path.stat().st_size == 0:
                    empty.append(name)
                else:
                    candidates.append(path)
            else:
                missing.append(name)
        except OSError:
            missing.append(name)
    # The raw reply is audit material, not a deliverable, but it is the one
    # sidecar that counts as substantive output. debug.json / blender.log are
    # harness metadata and must never stand in for an answer.
    raw_reply = workdir / "model_output.txt"
    try:
        if raw_reply.is_file() and raw_reply.stat().st_size:
            candidates.append(raw_reply)
    except OSError:
        pass
    # An explicit missing list (as produced by the API) is authoritative: a
    # same-named file that happens to exist elsewhere in the workdir is not
    # evidence for the row's declared artefact.
    missing_names = {Path(name).name for name in missing}
    viewable: list[str] = []
    substantive: tuple[str, int, str] | None = None
    seen: set[str] = set()
    for path in candidates:
        name = path.name
        if name in seen or name in missing_names:
            continue
        seen.add(name)
        # Only the raw reply may stand in as output evidence. debug.json and
        # blender.log are harness metadata, even when they are large.
        if Path(name).name in SIDECARS and Path(name).name != "model_output.txt":
            continue
        text = _read_text(path)
        if not text:
            continue
        chars = len("".join(text.split()))
        if Path(name).name not in SIDECARS:
            viewable.append(name)
        if chars >= SUBSTANTIVE_CHARS and (substantive is None or chars > substantive[1]):
            substantive = (name, chars, text[:80])
    missing_viewable = [
        name for name in dict.fromkeys(missing)
        if Path(name).name not in SIDECARS and name not in empty
    ]
    empty_viewable = [
        name for name in dict.fromkeys(empty) if Path(name).name not in SIDECARS
    ]
    return _Artefacts(
        existing=existing,
        missing_viewable=missing_viewable,
        empty_viewable=empty_viewable,
        viewable_existing=viewable,
        substantive=substantive,
    )


def _score(row: dict[str, Any], kind: str) -> float | None:
    value = row.get(f"{kind}_score")
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _all_checks_passing(row: dict[str, Any]) -> bool:
    """True when stored checks say pass, or (legacy rows) nothing failed."""
    checks = row.get("checks")
    if isinstance(checks, dict):
        entries: list[Any] = list(checks.values())
    elif isinstance(checks, list):
        entries = list(checks)
    else:
        entries = []
    if entries:
        for entry in entries:
            if isinstance(entry, bool):
                if not entry:
                    return False
                continue
            if not isinstance(entry, dict) or entry.get("critical"):
                return False
            if not any(entry.get(key) is True for key in ("passed", "ok", "success")):
                return False
        return True
    return not row.get("critical_failures") and not str(row.get("error") or "").strip()


def _cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def scan(rows: list[dict[str, Any]], artifacts_root: Path | str) -> list[Finding]:
    """Return findings for score/evidence contradictions; never mutate ``rows``."""
    root = Path(artifacts_root)
    findings: list[Finding] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        model = str(row.get("model") or "unknown")
        task = str(row.get("task") or "unknown")
        ts = str(row.get("ts") or "")
        status = str(row.get("status") or "measured").strip().lower()
        measured = status == "measured"
        final_success = row.get("final_success") is True
        critical = list(row.get("critical_failures") or [])
        repair_count = _int(row.get("repair_count"))
        artefacts = _read_artefacts(row, root)
        final_score = _score(row, "final")
        evidence_base = (
            f"status={status}, workdir={row.get('workdir') or '(none)'}, "
            f"viewable={','.join(artefacts.viewable_existing) or 'none'}, "
            f"missing_viewable={','.join(artefacts.missing_viewable) or 'none'}, "
            f"empty_viewable={','.join(artefacts.empty_viewable) or 'none'}"
        )

        def add(kind: str, issue: str, action: str, evidence: str) -> None:
            findings.append(
                Finding(model, task, ts, kind, issue, action, evidence)
            )

        def once(kind: str) -> bool:
            """Emit row-level issues once, on the headline score kind."""
            return kind == "final" or final_score is None

        for kind in SCORE_KINDS:
            score = _score(row, kind)
            if score is None:
                continue
            if not measured:
                if score == 0.0:
                    add(
                        kind, "not_measured_zero", "review",
                        f"{evidence_base}; {kind}_score=0.0 is not a quality score",
                    )
                continue
            if score > 0.0 and not artefacts.viewable_ok:
                # Pruned, missing or zero-byte deliverables all fail the API/UI
                # verdict, whatever the stored score says.
                if (
                    artefacts.pruned
                    or artefacts.missing_viewable
                    or artefacts.empty_viewable
                ):
                    add(
                        kind, "pruned_but_scored", "review",
                        f"{evidence_base}; {kind}_score={score:.4f} has no viewable output",
                    )
                if score >= HIGH_SCORE:
                    add(
                        kind, "high_outlier_unviewable", "review",
                        f"{evidence_base}; {kind}_score={score:.4f} >= {HIGH_SCORE} "
                        "with no viewable artefact",
                    )
            if score == 0.0 and once(kind) and final_success and _all_checks_passing(row):
                add(
                    kind, "zero_with_all_checks_passing", "code_fix",
                    f"{evidence_base}; final_success=True, no failing check, "
                    f"{kind}_score=0.0",
                )
            if once(kind) and critical and (final_success or (final_score or 0.0) > 0.0):
                add(
                    kind, "critical_on_pass", "code_fix",
                    f"{evidence_base}; critical={','.join(critical)} on a passing run",
                )
            if score <= LOW_SCORE and once(kind) and artefacts.substantive:
                name, chars, excerpt = artefacts.substantive
                add(
                    kind, "low_outlier_substantive_output", "review",
                    f"{evidence_base}; {kind}_score={score:.4f} but {name} has "
                    f"{chars} chars: {excerpt!r}",
                )
            if kind == "penalized" and repair_count > 0 and final_score is not None:
                expected = final_score * repair_penalty(repair_count)
                if abs(score - expected) > PENALTY_TOLERANCE:
                    add(
                        kind, "repair_penalty_mismatch", "code_fix",
                        f"{evidence_base}; repair_count={repair_count}, "
                        f"penalized={score:.4f}, expected={expected:.4f}",
                    )
    return findings


def write_report(
    findings: list[Finding],
    path: Path | str,
    *,
    source: str = "",
    scanned: int | None = None,
) -> Path:
    """Write a Markdown table plus a short findings list; refuse results/ paths."""
    target = Path(path)
    if "results" in target.resolve().parts[:-1] or "results" in target.parts[:-1]:
        raise ValueError("audit reports must never be written under results/")
    target.parent.mkdir(parents=True, exist_ok=True)

    by_issue: dict[str, list[Finding]] = {}
    for finding in findings:
        by_issue.setdefault(finding.issue, []).append(finding)
    lines = [
        "# Sandbox score audit — 2026-12-06",
        "",
        f"Generated: {datetime.now().isoformat(timespec='seconds')}",
        f"Code scoring version: {SCORING_VERSION}",
    ]
    if scanned is not None:
        lines.append(f"Rows scanned: {scanned}")
    if source:
        lines.append(f"Evidence source: {_cell(source)}")
    lines += [
        "",
        "Read-only audit: no history row was changed and no sandbox task was re-run.",
        "A success needs `measured` + `final_success` + a non-empty viewable artefact;",
        "a pruned or empty workdir is a failure and `not_measured` carries no score.",
        "",
        "## Summary",
        "",
        "| issue | count | action |",
        "| --- | ---: | --- |",
    ]
    for issue in sorted(by_issue):
        group = by_issue[issue]
        lines.append(f"| {_cell(issue)} | {len(group)} | {_cell(group[0].action)} |")
    if not by_issue:
        lines.append("| _none_ | 0 | — |")
    lines += [
        "",
        f"Code-fix findings: {sum(1 for f in findings if f.action == 'code_fix')}",
        "",
        "## Findings",
        "",
        "| model | task | ts | score_kind | issue | action | evidence |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for finding in findings:
        lines.append(
            "| " + " | ".join(_cell(value) for value in (
                finding.model, finding.task, finding.ts, finding.score_kind,
                finding.issue, finding.action, finding.evidence,
            )) + " |"
        )
    if not findings:
        lines.append("| _none_ | | | | | | |")
    lines += ["", "## Findings list", ""]
    if not findings:
        lines.append("No score/evidence contradictions found.")
    for issue in sorted(by_issue):
        group = by_issue[issue]
        lines.append(f"- **{issue}** ({len(group)}): {group[0].action}")
        for finding in group[:8]:
            lines.append(
                f"  - {finding.model} · {finding.task} · {finding.ts} "
                f"[{finding.score_kind}]: {finding.evidence}"
            )
        if len(group) > 8:
            lines.append(f"  - … {len(group) - 8} more rows in the table above")
    lines.append("")
    target.write_text("\n".join(lines), encoding="utf-8")
    return target


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", default=str(DEFAULT_HISTORY),
                        help="sandbox_runs.jsonl to audit (default: results/sandbox_runs.jsonl)")
    parser.add_argument("--artifacts-root", default=".",
                        help="root for relative workdir paths (default: current directory)")
    parser.add_argument("--report", default=str(DEFAULT_REPORT), help="output Markdown path")
    parser.add_argument("--limit", type=int, default=1000, help="newest rows to audit")
    args = parser.parse_args(argv)
    history = Path(args.history)
    rows = sandbox_history.list_runs(args.limit, path=history)
    findings = scan(rows, Path(args.artifacts_root))
    report = write_report(
        findings,
        Path(args.report),
        source=f"history={history}, artifacts_root={args.artifacts_root}",
        scanned=len(rows),
    )
    counts: dict[str, int] = {}
    for finding in findings:
        counts[finding.issue] = counts.get(finding.issue, 0) + 1
    summary = ", ".join(f"{key}={counts[key]}" for key in sorted(counts)) or "no findings"
    print(f"Audited {len(rows)} row(s): {summary}")
    print(f"Report: {report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
