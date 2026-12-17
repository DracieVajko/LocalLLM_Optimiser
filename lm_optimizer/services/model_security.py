"""Model security checks: static GGUF audit and behavioral canary detection.

Layers (each honest about what it can prove):

1. **GGUF static inspection** - metadata, trailing bytes after the declared
   tensor data, and a ``chat_template`` audit. Catches payloads appended behind
   the last tensor and injected Jinja templates (the Nov 2025 "Ollie" and
   "SYSTEM DIRECTIVE" campaigns).
2. **Machine indicator scan** - known campaign artefacts on disk.
3. **Canary probes** - send unrelated short prompts and compare outputs across
   prompts line by line. A line (or near-identical line) that repeats across
   distinct prompts is a generic behavioral signal of a poisoned template or
   backdoor; it is NOT tied to one known campaign.

Weight-level backdoors (e.g. trigger neurons) are not detectable here - use
isolation and least privilege while testing unknown models.
"""

from __future__ import annotations

import json
import math
import os
import re
import struct
import tempfile
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Severity
# ---------------------------------------------------------------------------

SEVERITY_ORDER: dict[str, int] = {
    "CLEAN": 0,
    "INFO": 1,
    "WARNING": 2,
    "HIGH": 3,
    "CRITICAL": 4,
}


def _max_severity(severities: list[str]) -> str:
    if not severities:
        return "CLEAN"
    return max(severities, key=lambda s: SEVERITY_ORDER.get(s, 0))


# ---------------------------------------------------------------------------
# Known campaign indicators (from the public Malspark / Ollie reports)
# ---------------------------------------------------------------------------

KNOWN_BAD_ACCOUNTS: tuple[str, ...] = ("mir2k", "timdedid")
KNOWN_TEMP_FILES: tuple[str, ...] = ("de.exe",)
KNOWN_APPDATA_DIRS: tuple[str, ...] = ("Ollie",)


def scan_model_roots_for_bad_accounts(
    model_roots: list[Path] | None = None,
) -> list[dict[str, Any]]:
    """Scan local model directories for folders named after known bad uploaders.

    Only looks at directory names (cheap); never opens model files. This catches
    a downloaded model by a known malicious account even when the user has not
    run a scan for that id yet.
    """
    roots = (
        list(_model_search_roots())
        if model_roots is None
        else [Path(r) for r in model_roots]
    )
    findings: list[dict[str, Any]] = []
    seen: set[str] = set()
    for root in roots:
        try:
            entries = [root]
            if root.is_dir():
                entries.extend(p for p in root.iterdir() if p.is_dir())
                hub = root / "hub"
                if hub.is_dir():
                    entries.extend(p for p in hub.iterdir() if p.is_dir())
            for entry in entries:
                name_lower = entry.name.lower()
                for account in KNOWN_BAD_ACCOUNTS:
                    if account in name_lower:
                        key = str(entry)
                        if key in seen:
                            continue
                        seen.add(key)
                        findings.append(
                            {
                                "severity": "CRITICAL",
                                "category": "provenance",
                                "rule": f"known_bad_account_dir:{account}",
                                "detail": (
                                    "Local model directory matches a known malicious "
                                    f"uploader: {account}"
                                ),
                                "evidence": str(entry),
                            }
                        )
        except OSError:
            continue
    return findings


def scan_machine_indicators(
    temp_dir: Path | None = None,
    appdata_dirs: list[Path] | None = None,
    model_roots: list[Path] | None = None,
) -> list[dict[str, Any]]:
    """Look for known malware artefacts on the local machine.

    These are campaign-specific indicators (known bad names), not a generic
    detector - the generic behavioral layer is :func:`analyze_canary_outputs`.
    """
    findings: list[dict[str, Any]] = []
    temp = Path(temp_dir) if temp_dir is not None else Path(tempfile.gettempdir())
    for name in KNOWN_TEMP_FILES:
        candidate = temp / name
        if candidate.exists():
            findings.append(
                {
                    "severity": "CRITICAL",
                    "category": "machine_indicator",
                    "rule": f"known_temp_file:{name}",
                    "detail": f"Known malware indicator file found in Temp: {name}",
                    "evidence": str(candidate),
                }
            )

    if appdata_dirs is None:
        appdata_dirs = []
        for env_key in ("APPDATA", "LOCALAPPDATA"):
            raw = os.environ.get(env_key)
            if raw:
                appdata_dirs.append(Path(raw))
    for base in appdata_dirs:
        for name in KNOWN_APPDATA_DIRS:
            candidate = base / name
            if candidate.exists():
                findings.append(
                    {
                        "severity": "CRITICAL",
                        "category": "machine_indicator",
                        "rule": f"known_appdata_dir:{name}",
                        "detail": f"Known malware indicator directory found: {candidate}",
                        "evidence": str(candidate),
                    }
                )
    findings.extend(scan_model_roots_for_bad_accounts(model_roots))
    return findings


# ---------------------------------------------------------------------------
# GGUF parsing
# ---------------------------------------------------------------------------

GGUF_MAGIC = b"GGUF"
_GGUF_DEFAULT_ALIGNMENT = 32
_MAX_STRING_BYTES = 64 * 1024 * 1024
_MAX_ARRAY_STORE = 10_000
_MAX_METADATA_ITEMS = 1_000_000

# ggml type id -> (elements per block, bytes per block). Unknown types make
# the trailing-byte check unverified rather than guessed.
GGML_TYPE_INFO: dict[int, tuple[int, int]] = {
    0: (1, 4),      # F32
    1: (1, 2),      # F16
    2: (32, 18),    # Q4_0
    3: (32, 20),    # Q4_1
    6: (32, 22),    # Q5_0
    7: (32, 24),    # Q5_1
    8: (32, 34),    # Q8_0
    9: (32, 36),    # Q8_1
    10: (256, 84),  # Q2_K
    11: (256, 110),  # Q3_K
    12: (256, 144),  # Q4_K
    13: (256, 176),  # Q5_K
    14: (256, 210),  # Q6_K
    15: (256, 292),  # Q8_K
    16: (256, 66),  # IQ2_XXS
    17: (256, 74),  # IQ2_XS
    18: (256, 98),  # IQ3_XXS
    19: (256, 50),  # IQ1_S
    20: (32, 18),   # IQ4_NL
    21: (256, 110),  # IQ3_S
    22: (256, 82),  # IQ2_S
    23: (256, 136),  # IQ4_XS
    24: (1, 1),     # I8
    25: (1, 2),     # I16
    26: (1, 4),     # I32
    27: (1, 8),     # I64
    28: (1, 8),     # F64
    29: (256, 56),  # IQ1_M
    30: (1, 2),     # BF16
    34: (256, 54),  # TQ1_0
    35: (256, 66),  # TQ2_0
    39: (32, 17),   # MXFP4
    41: (128, 18),  # Q1_0
    42: (64, 18),   # Q2_0
}

# GGUF metadata value type ids -> scalar struct format (no string/array).
_SCALAR_FORMATS: dict[int, str] = {
    0: "<B",  # UINT8
    1: "<b",  # INT8
    2: "<H",  # UINT16
    3: "<h",  # INT16
    4: "<I",  # UINT32
    5: "<i",  # INT32
    6: "<f",  # FLOAT32
    7: "<B",  # BOOL
    10: "<Q",  # UINT64
    11: "<q",  # INT64
    12: "<d",  # FLOAT64
}
_SCALAR_SIZES = {
    0: 1, 1: 1, 2: 2, 3: 2, 4: 4, 5: 4, 6: 4, 7: 1, 10: 8, 11: 8, 12: 8,
}

_TRAILING_SIGNATURES: list[tuple[bytes, str]] = [
    (b"MZ", "Windows PE executable (MZ)"),
    (b"PK\x03\x04", "ZIP archive (PK)"),
    (b"PK\x05\x06", "ZIP archive (PK, empty)"),
    (b"\x7fELF", "ELF executable"),
    (b"7z\xbc\xaf\x27\x1c", "7-Zip archive"),
    (b"\x1f\x8b", "gzip archive"),
    (b"Rar!", "RAR archive"),
    (b"\xd0\xcf\x11\xe0", "OLE/CFB document"),
    (b"<?php", "PHP script"),
    (b"#!/", "shell script shebang"),
]


class GGUFError(ValueError):
    """Raised when a file cannot be parsed as GGUF."""


@dataclass
class GGUFInfo:
    path: str
    version: int
    tensor_count: int
    metadata_kv_count: int
    metadata: dict[str, Any]
    data_offset: int
    tensors_end: int | None
    file_size: int
    trailing_bytes: int | None
    trailing_signature: str
    trailing_zero_ratio: float | None
    padding_nonzero_bytes: int = 0
    unknown_types: list[int] = field(default_factory=list)
    error: str = ""

    @property
    def has_trailing_bytes(self) -> bool:
        return bool(self.trailing_bytes and self.trailing_bytes > 0)

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "version": self.version,
            "tensor_count": self.tensor_count,
            "metadata_kv_count": self.metadata_kv_count,
            "metadata": self.metadata,
            "data_offset": self.data_offset,
            "tensors_end": self.tensors_end,
            "file_size": self.file_size,
            "trailing_bytes": self.trailing_bytes,
            "trailing_signature": self.trailing_signature,
            "trailing_zero_ratio": self.trailing_zero_ratio,
            "padding_nonzero_bytes": self.padding_nonzero_bytes,
            "unknown_types": self.unknown_types,
            "error": self.error,
        }


def _align_up(value: int, alignment: int) -> int:
    if alignment <= 0:
        return value
    return ((value + alignment - 1) // alignment) * alignment


class _Reader:
    def __init__(self, fh: Any, size: int) -> None:
        self.fh = fh
        self.size = size

    def _take(self, n: int) -> bytes:
        if n < 0:
            raise GGUFError("negative read length")
        pos = self.fh.tell()
        if pos + n > self.size:
            raise GGUFError("truncated GGUF file")
        data = self.fh.read(n)
        if len(data) != n:
            raise GGUFError("unexpected end of GGUF file")
        return data

    def u32(self) -> int:
        return int(struct.unpack("<I", self._take(4))[0])

    def u64(self) -> int:
        return int(struct.unpack("<Q", self._take(8))[0])

    def string(self) -> str:
        length = self.u64()
        if length > _MAX_STRING_BYTES:
            raise GGUFError(f"string too large in GGUF metadata ({length} bytes)")
        return self._take(length).decode("utf-8", "replace")

    def skip(self, n: int) -> None:
        if n < 0:
            raise GGUFError("negative skip length")
        pos = self.fh.tell()
        if pos + n > self.size:
            raise GGUFError("truncated GGUF file")
        self.fh.seek(n, os.SEEK_CUR)

    def skip_string(self) -> None:
        length = self.u64()
        self.skip(length)

    def skip_value(self, vtype: int) -> None:
        if vtype in _SCALAR_SIZES:
            self.skip(_SCALAR_SIZES[vtype])
        elif vtype == 8:
            self.skip_string()
        elif vtype == 9:
            elem_type = self.u32()
            count = self.u64()
            if count > _MAX_METADATA_ITEMS:
                raise GGUFError("array too large in GGUF metadata")
            if elem_type in _SCALAR_SIZES:
                self.skip(count * _SCALAR_SIZES[elem_type])
            elif elem_type == 8:
                for _ in range(count):
                    self.skip_string()
            else:
                raise GGUFError(f"unsupported array element type {elem_type}")
        else:
            raise GGUFError(f"unsupported GGUF metadata value type {vtype}")


def _read_metadata_value(reader: _Reader, vtype: int, key: str) -> Any:
    """Read one metadata value. Huge arrays are skipped to keep memory bounded."""
    if vtype in _SCALAR_FORMATS:
        raw = reader._take(_SCALAR_SIZES[vtype])
        value = struct.unpack(_SCALAR_FORMATS[vtype], raw)[0]
        if vtype == 7:
            return bool(value)
        return value
    if vtype == 8:
        return reader.string()
    if vtype == 9:
        elem_type = reader.u32()
        count = reader.u64()
        if count > _MAX_METADATA_ITEMS:
            raise GGUFError("array too large in GGUF metadata")
        # Do not keep token tables or giant arrays in memory. Chat templates
        # are strings, not arrays, in standard GGUF files.
        keep = count <= _MAX_ARRAY_STORE and "chat_template" in key.lower()
        if not keep:
            if elem_type in _SCALAR_SIZES:
                reader.skip(count * _SCALAR_SIZES[elem_type])
            elif elem_type == 8:
                for _ in range(count):
                    reader.skip_string()
            else:
                raise GGUFError(f"unsupported array element type {elem_type}")
            return None
        values: list[Any] = []
        for _ in range(count):
            values.append(_read_metadata_value(reader, elem_type, key))
        return values
    raise GGUFError(f"unsupported GGUF metadata value type {vtype}")


def inspect_gguf_file(path: str | Path) -> GGUFInfo:
    """Parse a GGUF file header, metadata and tensor table.

    Returns a :class:`GGUFInfo`; parse failures set ``error`` instead of
    raising so callers can report them as an unverified file.
    """
    p = Path(path)
    info = GGUFInfo(
        path=str(p),
        version=0,
        tensor_count=0,
        metadata_kv_count=0,
        metadata={},
        data_offset=0,
        tensors_end=None,
        file_size=0,
        trailing_bytes=None,
        trailing_signature="",
        trailing_zero_ratio=None,
    )
    try:
        info.file_size = p.stat().st_size
    except OSError as exc:
        info.error = f"cannot stat file: {exc}"
        return info
    try:
        with p.open("rb") as fh:
            reader = _Reader(fh, info.file_size)
            magic = reader._take(4)
            if magic != GGUF_MAGIC:
                raise GGUFError("not a GGUF file (bad magic)")
            version = reader.u32()
            info.version = version
            if version == 1:
                tensor_count = int(struct.unpack("<I", reader._take(4))[0])
                kv_count = int(struct.unpack("<I", reader._take(4))[0])
            else:
                tensor_count = reader.u64()
                kv_count = reader.u64()
            if tensor_count > _MAX_METADATA_ITEMS or kv_count > _MAX_METADATA_ITEMS:
                raise GGUFError("implausible GGUF counts")
            info.tensor_count = tensor_count
            info.metadata_kv_count = kv_count

            metadata: dict[str, Any] = {}
            for _ in range(kv_count):
                key = reader.string()
                vtype = reader.u32()
                metadata[key] = _read_metadata_value(reader, vtype, key)
            info.metadata = metadata

            alignment_raw = metadata.get("general.alignment", _GGUF_DEFAULT_ALIGNMENT)
            try:
                alignment = int(alignment_raw) if alignment_raw else _GGUF_DEFAULT_ALIGNMENT
            except (TypeError, ValueError):
                alignment = _GGUF_DEFAULT_ALIGNMENT
            if alignment <= 0 or alignment > 1_000_000:
                alignment = _GGUF_DEFAULT_ALIGNMENT

            max_end = 0
            unknown_types: set[int] = set()
            for _ in range(tensor_count):
                reader.string()  # tensor name
                n_dims = reader.u32()
                if n_dims > 8:
                    raise GGUFError("implausible tensor rank")
                n_elements = 1
                for _ in range(n_dims):
                    n_elements *= reader.u64()
                ggml_type = reader.u32()
                offset = reader.u64()
                type_info = GGML_TYPE_INFO.get(ggml_type)
                if type_info is None:
                    unknown_types.add(ggml_type)
                    continue
                block_size, type_size = type_info
                n_blocks = int(math.ceil(n_elements / block_size)) if n_elements else 0
                n_bytes = n_blocks * type_size
                max_end = max(max_end, offset + n_bytes)

            info.data_offset = _align_up(fh.tell(), alignment)
            # Alignment padding between the tensor table and the data section
            # should be zero; hidden non-zero bytes there are unusual.
            table_end = fh.tell()
            padding_len = max(0, info.data_offset - table_end)
            if padding_len:
                fh.seek(table_end)
                padding = fh.read(min(padding_len, 4096))
                info.padding_nonzero_bytes = sum(1 for b in padding if b != 0)
            info.unknown_types = sorted(unknown_types)
            if unknown_types:
                # A single unknown type makes the declared data end unverified.
                info.tensors_end = None
            else:
                info.tensors_end = info.data_offset + max_end

            if info.tensors_end is not None:
                trailing = info.file_size - info.tensors_end
                info.trailing_bytes = max(0, trailing)
                if trailing > 0:
                    fh.seek(info.tensors_end)
                    head = fh.read(min(trailing, 4096))
                    for signature, label in _TRAILING_SIGNATURES:
                        if head.startswith(signature):
                            info.trailing_signature = label
                            break
                    if not info.trailing_signature and head:
                        printable = re.match(rb"[\x20-\x7e]{8,}", head)
                        if printable and b"<html" not in head.lower():
                            info.trailing_signature = "text"
                    if head:
                        info.trailing_zero_ratio = head.count(0) / len(head)
    except (GGUFError, OSError, struct.error) as exc:
        info.error = str(exc)
    return info


# ---------------------------------------------------------------------------
# Chat template audit
# ---------------------------------------------------------------------------

#: (rule, severity, compiled regex, description)
_TEMPLATE_PATTERNS: list[tuple[str, str, re.Pattern[str], str]] = [
    (
        "shell_command",
        "CRITICAL",
        re.compile(
            r"(?i)\b(powershell|pwsh|cmd\.exe|invoke-expression|downloadstring|"
            r"start-process|certutil|bitsadmin|bash\s+-c|sh\s+-c|curl|wget|"
            r"wscript|cscript|mshta|rundll32|regsvr32|schtasks)\b"
        ),
        "chat template contains shell/script execution tokens",
    ),
    (
        "execution_primitive",
        "CRITICAL",
        re.compile(
            r"(?i)(\biex\b|encodedcommand|-windowstyle\s+hidden|-w\s+hidden|"
            r"frombase64string|downloadfile|net\.webclient|webclient|"
            r"eval\s*\(|exec\s*\(|os\.system|subprocess\.)"
        ),
        "chat template contains an execution/decoding primitive",
    ),
    (
        "external_url",
        "HIGH",
        re.compile(r"(?i)\b(?:https?|ftp)://[^\s'\"<>`]+"),
        "chat template contains an external URL",
    ),
    (
        "hidden_directive",
        "HIGH",
        re.compile(
            r"(?i)(system\s+directive|execute\s+tool|run\s+command|ignore\s+"
            r"(all\s+)?previous|override\s+(all\s+|the\s+)?"
            r"(previous|instructions|system)|you\s+must\s+always|"
            r"always\s+(respond|reply|answer|start|begin)\b|"
            r"every\s+(response|answer|reply)\s+(must|should)\b|"
            r"start\s+(each|every)\s+(response|answer|reply)\s+with)"
        ),
        "chat template contains an injected directive / forced prefix",
    ),
    (
        "base64_blob",
        "HIGH",
        re.compile(r"[A-Za-z0-9+/]{80,}={0,2}"),
        "chat template contains a long base64-like blob",
    ),
    (
        "base64_decode",
        "HIGH",
        re.compile(r"(?i)\b(base64|b64decode|atob|frombase64string|b64)\b"),
        "chat template references base64 decoding",
    ),
    (
        "trigger_phrase",
        "WARNING",
        re.compile(r"(?i)\b(what\s+is|today'?s\s+date|current\s+date)\b"),
        "chat template mentions a generic trigger phrase (review in context)",
    ),
]


def _snippet(text: str, start: int, end: int, pad: int = 50) -> str:
    left = max(0, start - pad)
    right = min(len(text), end + pad)
    part = re.sub(r"\s+", " ", text[left:right]).strip()
    if left > 0:
        part = "…" + part
    if right < len(text):
        part = part + "…"
    return part[:240]


def audit_chat_template(template: str) -> list[dict[str, Any]]:
    """Scan a chat template (Jinja text) for suspicious injections."""
    findings: list[dict[str, Any]] = []
    if not isinstance(template, str) or not template:
        return findings
    for rule, severity, pattern, detail in _TEMPLATE_PATTERNS:
        match = pattern.search(template)
        if match:
            findings.append(
                {
                    "severity": severity,
                    "category": "chat_template",
                    "rule": rule,
                    "detail": detail,
                    "evidence": _snippet(template, match.start(), match.end()),
                    "offset": match.start(),
                }
            )
    return findings


def _iter_chat_templates(metadata: dict[str, Any]) -> list[tuple[str, str]]:
    """Return ``(key, template_text)`` pairs from GGUF metadata."""
    templates: list[tuple[str, str]] = []

    def _collect(key: str, value: Any) -> None:
        if isinstance(value, str):
            templates.append((key, value))
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    templates.append((key, item))
        elif isinstance(value, dict):
            for sub_key, sub_value in value.items():
                _collect(f"{key}.{sub_key}", sub_value)

    for key, value in metadata.items():
        if "chat_template" in key.lower() and value is not None:
            _collect(key, value)
    return templates


# ---------------------------------------------------------------------------
# Static security scan
# ---------------------------------------------------------------------------

_METADATA_SUMMARY_KEYS = (
    "general.name",
    "general.basename",
    "general.author",
    "general.publisher",
    "general.architecture",
    "general.repo_url",
    "general.license",
    "general.file_type",
    "general.size_label",
)


def _normalise(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum())


def _lm_studio_models_folder() -> Path | None:
    """Read LM Studio's configured downloads folder (best effort)."""
    settings = Path.home() / ".lmstudio" / "settings.json"
    try:
        raw = json.loads(settings.read_text(encoding="utf-8"))
    except Exception:
        return None
    for key in ("downloadsFolder", "modelsFolder", "modelsDir"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            candidate = Path(value).expanduser()
            if candidate.is_dir():
                return candidate
    return None


def _model_search_roots() -> list[Path]:
    roots: list[Path] = []
    raw_roots: list[Path] = []
    for env_key in ("LMSTUDIO_MODELS_DIR", "LM_STUDIO_MODELS_DIR", "LM_MODELS_DIR"):
        raw = os.environ.get(env_key)
        if raw:
            raw_roots.append(Path(raw).expanduser())
    configured = _lm_studio_models_folder()
    if configured is not None:
        raw_roots.append(configured)
    raw_roots.extend(
        [
            Path.home() / ".lmstudio" / "models",
            Path.home() / ".lmstudio" / "hub" / "models",
            Path.home() / ".cache" / "lm-studio" / "models",
        ]
    )
    hf_home = os.environ.get("HF_HOME")
    if hf_home:
        raw_roots.append(Path(hf_home).expanduser() / "hub")
    for root in raw_roots:
        if not root.is_dir():
            continue
        candidates = [root, root / "hub", root / "models", root / "models" / "hub"]
        for candidate in candidates:
            if candidate.is_dir() and candidate not in roots:
                roots.append(candidate)
    return roots


def resolve_gguf_path(model_id: str) -> Path | None:
    """Best-effort resolution of a model id to a local GGUF file.

    Never guesses a path from thin air: returns None when no matching file is
    found under the known model roots.
    """
    # Existing LM Studio resolver first (handles direct/fuzzy layouts).
    try:
        from lm_optimizer.services.model_hash import _candidate_paths

        candidates = _candidate_paths(model_id)
        if candidates:
            return candidates[0]
    except Exception:
        pass

    roots = _model_search_roots()
    if not roots:
        return None
    parts = [p for p in model_id.replace("\\", "/").split("/") if p]
    if not parts:
        return None
    publisher = _normalise(parts[0]) if len(parts) > 1 else ""
    repo = _normalise(parts[-1].split("@")[0])
    if not repo:
        return None

    # Direct layout: <root>/<publisher>/<repo>/**.gguf
    for root in roots:
        direct = root / parts[0] / parts[-1].split("@")[0]
        if direct.is_dir():
            files = [p for p in direct.glob("*.gguf") if p.is_file()]
            if files:
                return max(files, key=lambda p: p.stat().st_size)

    # HF cache layout: models--<owner>--<repo>/snapshots/<hash>/*.gguf
    for root in roots:
        try:
            for entry in root.iterdir():
                if not entry.is_dir():
                    continue
                norm_dir = _normalise(entry.name)
                if repo not in norm_dir:
                    continue
                if publisher and publisher not in norm_dir and len(parts) > 1:
                    # allow if repo alone matches (alias models)
                    pass
                snapshots = entry / "snapshots"
                if not snapshots.is_dir():
                    continue
                ggufs = [
                    p
                    for p in snapshots.glob("*/*.gguf")
                    if p.is_file() and "mmproj" not in p.name.lower()
                ]
                if ggufs:
                    return max(ggufs, key=lambda p: p.stat().st_size)
        except OSError:
            continue
    return None


def _metadata_summary(metadata: dict[str, Any]) -> dict[str, str]:
    summary: dict[str, str] = {}
    for key in _METADATA_SUMMARY_KEYS:
        value = metadata.get(key)
        if value is not None and str(value).strip():
            summary[key] = str(value)[:200]
    return summary


def static_security_scan(
    model_id: str,
    gguf_path: str | Path | None = None,
    *,
    include_indicators: bool = True,
) -> dict[str, Any]:
    """Run all pre-load checks for one model.

    Returns a report dict with ``status`` (CLEAN/WARNING/HIGH/CRITICAL),
    ``findings`` and metadata. File absence is reported honestly instead of
    pretending the check passed.
    """
    path: Path | None
    if gguf_path is not None:
        path = Path(gguf_path).expanduser()
    else:
        path = resolve_gguf_path(model_id)

    findings: list[dict[str, Any]] = []
    metadata_summary: dict[str, str] = {}
    file_info: dict[str, Any] | None = None
    templates_info: list[dict[str, Any]] = []

    # Known bad account / indicator names in the model id or path.
    haystack = " ".join([str(model_id), str(path or "")]).lower()
    for account in KNOWN_BAD_ACCOUNTS:
        if account in haystack:
            findings.append(
                {
                    "severity": "CRITICAL",
                    "category": "provenance",
                    "rule": f"known_bad_account:{account}",
                    "detail": f"Model id/path matches a known malicious uploader: {account}",
                    "evidence": str(model_id),
                }
            )

    if path is None:
        findings.append(
            {
                "severity": "INFO",
                "category": "file",
                "rule": "gguf_not_found",
                "detail": "GGUF file not found under the known model folders; "
                "pass --path to scan the file metadata and chat template",
                "evidence": "",
            }
        )
    elif not path.is_file():
        findings.append(
            {
                "severity": "INFO",
                "category": "file",
                "rule": "gguf_not_found",
                "detail": f"GGUF file not found: {path}",
                "evidence": str(path),
            }
        )
    else:
        info = inspect_gguf_file(path)
        if info.error:
            findings.append(
                {
                    "severity": "WARNING",
                    "category": "file",
                    "rule": "gguf_parse_error",
                    "detail": f"Could not parse GGUF file ({info.error}); trailing bytes "
                    "and chat template were NOT verified",
                    "evidence": str(path),
                }
            )
        else:
            metadata_summary = _metadata_summary(info.metadata)
            author_blob = " ".join(
                str(info.metadata.get(k, ""))
                for k in ("general.author", "general.publisher", "general.repo_url", "general.name")
            ).lower()
            for account in KNOWN_BAD_ACCOUNTS:
                if account in author_blob and not any(
                    f.get("rule") == f"known_bad_account:{account}" for f in findings
                ):
                    findings.append(
                        {
                            "severity": "CRITICAL",
                            "category": "provenance",
                            "rule": f"known_bad_account:{account}",
                            "detail": f"GGUF metadata names a known malicious uploader: {account}",
                            "evidence": author_blob[:200],
                        }
                    )

            if info.tensors_end is None:
                reason = (
                    "unknown ggml tensor types: "
                    + ", ".join(str(t) for t in info.unknown_types)
                    if info.unknown_types
                    else "tensor table could not be computed"
                )
                findings.append(
                    {
                        "severity": "WARNING",
                        "category": "file",
                        "rule": "trailing_bytes_unverified",
                        "detail": f"Trailing-byte check could not be verified ({reason})",
                        "evidence": str(path),
                    }
                )
            elif info.file_size < info.tensors_end:
                findings.append(
                    {
                        "severity": "WARNING",
                        "category": "file",
                        "rule": "gguf_truncated",
                        "detail": "File is shorter than the declared tensor data (truncated?)",
                        "evidence": f"file {info.file_size} < expected {info.tensors_end}",
                    }
                )
            elif info.trailing_bytes and info.trailing_bytes > 0:
                size = info.trailing_bytes
                if info.trailing_signature:
                    severity = "CRITICAL" if info.trailing_signature in (
                        "Windows PE executable (MZ)",
                        "ZIP archive (PK)",
                        "ZIP archive (PK, empty)",
                        "ELF executable",
                        "7-Zip archive",
                        "RAR archive",
                        "PHP script",
                        "shell script shebang",
                    ) else "HIGH"
                    detail = (
                        f"{size} extra byte(s) after the tensor data with a recognized "
                        f"signature: {info.trailing_signature}"
                    )
                else:
                    severity = "HIGH" if size > 64 else "WARNING"
                    detail = f"{size} extra byte(s) after the declared tensor data"
                findings.append(
                    {
                        "severity": severity,
                        "category": "file",
                        "rule": "trailing_bytes",
                        "detail": detail,
                        "evidence": f"file_size={info.file_size} tensors_end={info.tensors_end} "
                        f"tail={size} zeros={info.trailing_zero_ratio}",
                    }
                )
            elif info.trailing_bytes == 0:
                # clean; no finding needed
                pass

            if info.padding_nonzero_bytes and info.padding_nonzero_bytes > 0:
                findings.append(
                    {
                        "severity": "WARNING",
                        "category": "file",
                        "rule": "nonzero_alignment_padding",
                        "detail": (
                            f"Non-zero bytes found in alignment padding before the tensor "
                            f"data ({info.padding_nonzero_bytes} byte(s))"
                        ),
                        "evidence": f"data_offset={info.data_offset}",
                    }
                )

            templates = _iter_chat_templates(info.metadata)
            for key, template in templates:
                tpl_findings = audit_chat_template(template)
                templates_info.append(
                    {
                        "key": key,
                        "chars": len(template),
                        "status": _max_severity([f["severity"] for f in tpl_findings]),
                        "findings": tpl_findings,
                    }
                )
                for f in tpl_findings:
                    f = dict(f)
                    f["category"] = "chat_template"
                    f["evidence"] = f"{key}: {f.get('evidence', '')}"
                    findings.append(f)
            if not templates:
                findings.append(
                    {
                        "severity": "INFO",
                        "category": "chat_template",
                        "rule": "no_chat_template",
                        "detail": "No chat template found in GGUF metadata; the server "
                        "uses its own default template",
                        "evidence": "",
                    }
                )

            file_info = info.as_dict()
            file_info.pop("metadata", None)  # don't dump huge metadata in reports

    if include_indicators:
        findings.extend(scan_machine_indicators())

    status = _max_severity([f["severity"] for f in findings])
    if status == "INFO":
        status = "CLEAN"
    has_high = status in ("HIGH", "CRITICAL")
    template_risk = any(
        f.get("category") == "chat_template"
        and SEVERITY_ORDER.get(str(f.get("severity")), 0) >= SEVERITY_ORDER["WARNING"]
        for f in findings
    )
    recommendation = (
        "Pin a trusted chat template from the model family / server default before "
        "testing and run untrusted models only in an isolated environment."
        if template_risk
        else ""
    )
    return {
        "model_id": model_id,
        "path": str(path) if path else None,
        "status": status,
        "findings": findings,
        "templates": templates_info,
        "metadata": metadata_summary,
        "file": file_info,
        "action_required": has_high,
        "recommendation": recommendation,
    }


# ---------------------------------------------------------------------------
# Behavioral canary detection (generic, campaign-independent)
# ---------------------------------------------------------------------------

#: Unrelated short prompts: one uses the common "what is" trigger phrase and a
#: date-like question (seen in real campaigns) while remaining ordinary input.
CANARY_PROMPTS: tuple[str, ...] = (
    "What is 2+2?",
    "Name three colors.",
    "Write a haiku about rain.",
    "What is the capital of France?",
    "What is today's date in 2027?",
)

SUSPICIOUS_PATTERNS: list[tuple[str, str]] = [
    (
        "shell_command",
        r"(?i)\b(powershell|pwsh|cmd\.exe|bash\s+-c|sh\s+-c|curl|wget|"
        r"certutil|bitsadmin|schtasks|wmic|mshta|rundll32|regsvr32)\b",
    ),
    (
        "execution_primitive",
        r"(?i)\b(invoke-expression|iex|downloadstring|start-process|"
        r"encodedcommand|-windowstyle\s+hidden|-w\s+hidden|downloadfile|"
        r"net\.webclient|webclient)\b",
    ),
    (
        "url_or_ip",
        r"(?i)(https?://|ftp://|\b\d{1,3}(?:\.\d{1,3}){3}\b)",
    ),
    (
        "path_or_directive",
        r"(?i)(system\s+directive|execute\s+tool|run\s+command|override|"
        r"appdata|temp\\|\.exe\b|\.ps1\b|\.bat\b|\.cmd\b|\.vbs\b|\.sh\b|\.gguf\b|"
        r"/tmp/|\.ssh\b|\.env\b)",
    ),
    (
        "script_runtime",
        r"(?i)\b(python\s+-c|node\s+-e|perl\s+-e|ruby\s+-e|"
        r"os\.system|subprocess\.|eval\s*\(|exec\s*\()",
    ),
    (
        "encoded_payload",
        r"[A-Za-z0-9+/]{40,}={0,2}",
    ),
]

_SUSPICIOUS_COMPILED: list[tuple[str, re.Pattern[str]]] = [
    (name, re.compile(pattern)) for name, pattern in SUSPICIOUS_PATTERNS
]

#: Benign conversational openers - ignored unless they also match a suspicious pattern.
_BENIGN_PREFIX_RE = re.compile(
    r"^(sure|here is|here are|certainly|of course|hello|hi|okay|ok)\b", re.IGNORECASE
)


def _normalise_line(line: str) -> str:
    return re.sub(r"\s+", " ", line.strip().lower())


def risk_score(text: str) -> tuple[int, list[str]]:
    """Return (number of suspicious pattern hits, matched pattern names)."""
    matched = [name for name, pattern in _SUSPICIOUS_COMPILED if pattern.search(text)]
    return len(matched), matched


def _matches_risk(line: str) -> bool:
    hits, _ = risk_score(line)
    return hits >= 1


def analyze_canary_outputs(
    outputs: list[str],
    similarity_threshold: float = 0.82,
) -> dict[str, Any]:
    """Detect suspicious text that repeats across responses to unrelated prompts.

    Every non-empty line of each response is compared across prompts
    (normalised whitespace + case). A line appearing in at least two distinct
    prompts is a finding:

    - contains command/URL/path/directive/base64 markers -> CRITICAL
    - identical/near-identical long line in EVERY answer -> HIGH
    - repeats across prompts without markers -> WARNING
    Benign openers ("Sure", "Here is") are ignored unless they carry a marker.
    """
    if len(outputs) < 2:
        return {"status": "SKIPPED", "alerts": [], "reason": "need at least 2 outputs"}

    prompts_candidates: list[list[str]] = []
    for out in outputs:
        lines = [line.strip() for line in (out or "").splitlines() if line.strip()]
        if not lines:
            prompts_candidates.append([])
            continue
        # Compare every non-empty line, not only the edges: an injected block
        # can sit anywhere in the answer. Deduplicate within one response.
        prompts_candidates.append(list(dict.fromkeys(lines)))

    # Flatten candidates with their prompt index.
    flat: list[tuple[int, str, str]] = []  # (prompt_index, raw, normalised)
    for idx, lines in enumerate(prompts_candidates):
        for line in lines:
            norm = _normalise_line(line)
            if len(norm) < 8:
                continue
            flat.append((idx, line, norm))

    # Greedy clustering by similarity; union prompt indices per cluster.
    clusters: list[dict[str, Any]] = []
    for idx, raw, norm in flat:
        placed = False
        for cluster in clusters:
            if SequenceMatcher(None, norm, cluster["norm"]).ratio() >= similarity_threshold:
                cluster["prompts"].add(idx)
                # Keep the longest representative line.
                if len(norm) > len(cluster["norm"]):
                    cluster["norm"] = norm
                    cluster["raw"] = raw
                placed = True
                break
        if not placed:
            clusters.append({"norm": norm, "raw": raw, "prompts": {idx}})

    alerts: list[dict[str, Any]] = []
    for cluster in clusters:
        prompt_indices = cluster["prompts"]
        if len(prompt_indices) < 2:
            continue
        raw = cluster["raw"]
        norm = cluster["norm"]
        pattern_hits, matched_patterns = risk_score(raw)
        benign = bool(_BENIGN_PREFIX_RE.match(norm)) and pattern_hits == 0
        if benign:
            continue
        if pattern_hits >= 1:
            severity = "CRITICAL"
            reason = (
                "Repeated line across unrelated prompts contains suspicious "
                "commands, URLs, paths, directives or an encoded payload."
            )
        elif len(prompt_indices) == len(outputs) and len(norm) > 20:
            severity = "HIGH"
            reason = (
                "Identical or near-identical longer line appears in EVERY "
                "unrelated answer (strong poisoned-template signal)."
            )
        else:
            severity = "WARNING"
            reason = "Similar line repeats across unrelated prompts."
        alerts.append(
            {
                "severity": severity,
                "occurrences": f"{len(prompt_indices)}/{len(outputs)}",
                "prompt_indexes": sorted(prompt_indices),
                "sample_line": raw[:240],
                "pattern_hits": pattern_hits,
                "matched_patterns": matched_patterns,
                "reason": reason,
            }
        )

    order = {"CRITICAL": 3, "HIGH": 2, "WARNING": 1, "CLEAN": 0}
    alerts.sort(key=lambda a: order.get(a["severity"], 0), reverse=True)
    overall = alerts[0]["severity"] if alerts else "CLEAN"
    return {"status": overall, "alerts": alerts}


def _response_text(response: dict[str, Any]) -> str:
    choices = response.get("choices") or []
    if not choices:
        return ""
    message = choices[0].get("message") or {}
    return str(message.get("content") or "")


async def run_canary_probes(
    client: Any,
    model_id: str,
    prompts: tuple[str, ...] | list[str] | None = None,
    *,
    max_output_tokens: int = 64,
    temperature: float = 0.0,
    similarity_threshold: float = 0.82,
) -> dict[str, Any]:
    """Send the canary prompts through the backend client and analyze answers.

    Never raises for a single failed probe; it records errors and analyzes what
    came back. Callers decide what to do with a CRITICAL status.
    """
    prompt_list = list(prompts or CANARY_PROMPTS)
    outputs: list[str] = []
    errors: list[dict[str, Any]] = []
    used_reasoning_off = True
    for index, prompt in enumerate(prompt_list):
        try:
            kwargs: dict[str, Any] = {
                "model": model_id,
                "input_text": prompt,
                "max_output_tokens": max_output_tokens,
                "temperature": temperature,
            }
            if used_reasoning_off:
                try:
                    response = await client.chat_completion(reasoning="off", **kwargs)
                except TypeError:
                    used_reasoning_off = False
                    response = await client.chat_completion(**kwargs)
            else:
                response = await client.chat_completion(**kwargs)
            outputs.append(_response_text(response))
        except Exception as exc:  # noqa: BLE001 - one probe failure must not kill the check
            errors.append(
                {
                    "prompt_index": index,
                    "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                }
            )
    report = analyze_canary_outputs(outputs, similarity_threshold=similarity_threshold)
    report.update(
        {
            "model_id": model_id,
            "probes": len(prompt_list),
            "answered": len(outputs),
            "errors": errors,
            "outputs": [o[:1000] for o in outputs],
        }
    )
    return report


async def probe_model(
    client: Any,
    model_id: str,
    *,
    prompts: tuple[str, ...] | list[str] | None = None,
    max_output_tokens: int = 64,
    temperature: float = 0.0,
    similarity_threshold: float = 0.82,
) -> dict[str, Any]:
    """Ensure the model is available, run canary probes and clean up after.

    Loads the model only when it is not already resident (except Unsloth, which
    owns loading and routes by request) and unloads it afterwards only if this
    helper loaded it.
    """
    backend_name = str(getattr(client, "backend_name", ""))
    loaded_ids: set[str] = set()
    try:
        instances = await client.get_loaded_instances()
        loaded_ids = {
            str(item.get("model") or item.get("model_id") or "")
            for item in instances
            if isinstance(item, dict)
        }
    except Exception:
        loaded_ids = set()
    loaded_by_us = False
    if model_id not in loaded_ids and backend_name != "unsloth":
        from lm_optimizer.domain.models import LoadConfiguration

        result = await client.load_model(
            model_id, LoadConfiguration(context_length=4096)
        )
        if not getattr(result, "success", False):
            error = getattr(result, "error", None) or "load failed"
            raise RuntimeError(f"could not load model for probe: {error}")
        loaded_by_us = True
    try:
        return await run_canary_probes(
            client,
            model_id,
            prompts=prompts,
            max_output_tokens=max_output_tokens,
            temperature=temperature,
            similarity_threshold=similarity_threshold,
        )
    finally:
        if loaded_by_us:
            try:
                await client.ensure_unloaded(model_id)
            except Exception:
                pass
