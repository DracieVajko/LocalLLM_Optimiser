"""Agent skill library for CAD and 3D modeling workflows.

Skills are plain ``SKILL.md`` files under the repository ``skills/`` folder,
each in its own directory. The loader parses a small YAML-like frontmatter
(``name``, ``description``, ``license`` and optional indented metadata) without
requiring a YAML dependency.

The library is used in two places:

* the ``lm-optimizer skills`` CLI command (browse and read skills), and
* the Blender MCP agent loop, whose ``list_skills`` / ``read_skill`` tools let a
  model pull the relevant skill text on demand.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

from lm_optimizer.paths import resource_root

_FRONTMATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.DOTALL)
_KEY_RE = re.compile(r"^([A-Za-z_][\w-]*)\s*:\s*(.*)$")

#: Default char cap for one skill's SKILL.md returned to a model.
DEFAULT_SKILL_CHARS = 8000


@dataclass(frozen=True)
class Skill:
    """One skill discovered from a ``SKILL.md`` file."""

    id: str
    name: str
    description: str
    category: str
    path: Path
    license: str = ""
    source: str = ""
    upstream: str = ""

    @property
    def directory(self) -> Path:
        return self.path.parent

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "category": self.category,
            "license": self.license,
            "source": self.source,
            "upstream": self.upstream,
            "path": str(self.path),
        }


def default_skills_dir() -> Path:
    """Return the skills folder: env override, repo root, or cwd."""
    env = os.environ.get("LM_OPTIMIZER_SKILLS_DIR")
    if env:
        return Path(env).expanduser()
    repo_root = resource_root()
    candidate = repo_root / "skills"
    if candidate.is_dir():
        return candidate
    cwd = Path.cwd() / "skills"
    if cwd.is_dir():
        return cwd
    return candidate


def _parse_frontmatter(text: str) -> dict[str, str]:
    """Parse simple top-level ``key: value`` frontmatter, folding indents."""
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return {}
    data: dict[str, str] = {}
    current_key: str | None = None
    for line in match.group(1).splitlines():
        if not line.strip():
            continue
        if line[:1] in (" ", "\t") and current_key:
            data[current_key] = (data[current_key] + " " + line.strip()).strip()
            continue
        key_match = _KEY_RE.match(line)
        if not key_match:
            continue
        key, value = key_match.group(1), key_match.group(2).strip()
        if value in (">", "|", ">-", "|-"):
            value = ""
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        data[key] = value
        current_key = key
    return data


def _load_manifest(skills_dir: Path) -> dict[str, Any]:
    manifest_path = skills_dir / "SOURCES.json"
    if not manifest_path.is_file():
        return {}
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _source_for(rel_id: str, manifest: dict[str, Any]) -> dict[str, str]:
    entries = manifest.get("sources") if isinstance(manifest.get("sources"), dict) else {}
    best: dict[str, str] = {}
    best_len = -1
    for prefix, info in entries.items():
        if not isinstance(info, dict):
            continue
        prefix_clean = str(prefix).rstrip("/")
        if rel_id == prefix_clean or rel_id.startswith(prefix_clean + "/"):
            if len(prefix_clean) > best_len:
                best_len = len(prefix_clean)
                best = {
                    "source": str(info.get("source", "")),
                    "upstream": str(info.get("url", "")),
                    "license": str(info.get("license", "")),
                }
    return best


def _build_skill(skill_dir: Path, skills_dir: Path, manifest: dict[str, Any]) -> Skill | None:
    path = skill_dir / "SKILL.md"
    if not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    meta = _parse_frontmatter(text)
    rel_id = skill_dir.relative_to(skills_dir).as_posix()
    source = _source_for(rel_id, manifest)
    name = meta.get("name") or skill_dir.name
    description = meta.get("description") or ""
    if not description:
        body = _FRONTMATTER_RE.sub("", text)
        for block in re.split(r"\n\s*\n", body):
            block = " ".join(block.split())
            if not block or block.startswith("#"):
                continue
            description = block[:300]
            break
    license_name = meta.get("license") or source.get("license", "")
    category = rel_id.split("/", 1)[0] if "/" in rel_id else rel_id
    return Skill(
        id=rel_id,
        name=name,
        description=description,
        category=category,
        path=path,
        license=license_name,
        source=source.get("source", ""),
        upstream=source.get("upstream", ""),
    )


def iter_skills(skills_dir: str | Path | None = None) -> list[Skill]:
    """Discover every skill under *skills_dir*, sorted by id."""
    root = Path(skills_dir).expanduser() if skills_dir else default_skills_dir()
    if not root.is_dir():
        return []
    manifest = _load_manifest(root)
    skills: list[Skill] = []
    for skill_md in sorted(root.rglob("SKILL.md")):
        if any(part.startswith(".") for part in skill_md.relative_to(root).parts):
            continue
        skill = _build_skill(skill_md.parent, root, manifest)
        if skill:
            skills.append(skill)
    skills.sort(key=lambda sk: sk.id)
    return skills


@lru_cache(maxsize=8)
def _cached_skills(skills_dir: str) -> tuple[Skill, ...]:
    return tuple(iter_skills(skills_dir))


def list_skills(skills_dir: str | Path | None = None) -> list[Skill]:
    """Return skills, using a small cache keyed by the resolved directory."""
    root = Path(skills_dir).expanduser() if skills_dir else default_skills_dir()
    return list(_cached_skills(str(root.resolve())))


def _match(skill: Skill, query: str) -> bool:
    return skill.id.lower() == query or skill.name.lower() == query


def get_skill(skill_id: str, skills_dir: str | Path | None = None) -> Skill | None:
    """Find one skill by id, frontmatter name or unique suffix."""
    needle = (skill_id or "").strip().strip("/").lower()
    if not needle:
        return None
    candidates = list_skills(skills_dir)
    for skill in candidates:
        if _match(skill, needle):
            return skill
    for skill in candidates:
        if skill.id.lower().endswith("/" + needle):
            return skill
    for skill in candidates:
        if needle in skill.name.lower():
            return skill
    return None


def search_skills(query: str, limit: int = 20, skills_dir: str | Path | None = None) -> list[Skill]:
    """Rank skills whose id, description or name contain all query words."""
    words = [w for w in re.split(r"\s+", (query or "").strip().lower()) if w]
    if not words:
        return list_skills(skills_dir)[:limit]
    scored: list[tuple[int, str, Skill]] = []
    for skill in list_skills(skills_dir):
        haystack = f"{skill.id} {skill.name} {skill.description}".lower()
        if not all(word in haystack for word in words):
            continue
        score = 0
        for word in words:
            if word in skill.name.lower():
                score += 4
            elif word in skill.id.lower():
                score += 2
            else:
                score += 1
        scored.append((-score, skill.id, skill))
    scored.sort(key=lambda item: (item[0], item[1]))
    return [skill for _, _, skill in scored[:limit]]


def skill_index_text(
    skills: list[Skill] | None = None,
    *,
    max_description: int = 110,
    skills_dir: str | Path | None = None,
) -> str:
    """Compact one-line-per-skill index for prompts and ``list_skills``."""
    items = skills if skills is not None else list_skills(skills_dir)
    lines = []
    for skill in items:
        desc = " ".join(skill.description.split())
        if len(desc) > max_description:
            desc = desc[: max_description - 1].rstrip() + "…"
        lines.append(f"- {skill.id}: {desc}" if desc else f"- {skill.id}")
    return "\n".join(lines)


def skill_files(skill: Skill) -> list[str]:
    """List bundled support files (references, scripts) as relative paths."""
    files: list[str] = []
    try:
        for path in sorted(skill.directory.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(skill.directory).as_posix()
            if relative == "SKILL.md" or "__pycache__" in relative.split("/"):
                continue
            files.append(relative)
    except OSError:
        return []
    return files


def read_skill(
    skill_id: str,
    *,
    max_chars: int = DEFAULT_SKILL_CHARS,
    include_files: bool = True,
    skills_dir: str | Path | None = None,
) -> str:
    """Return a skill's SKILL.md text plus its bundled file list."""
    skill = get_skill(skill_id, skills_dir)
    if skill is None:
        available = ", ".join(s.id for s in list_skills(skills_dir)[:50])
        return f"Unknown skill {skill_id!r}. Available: {available or '(none)'}"
    try:
        text = skill.path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"Could not read skill {skill.id}: {exc}"
    if max_chars and len(text) > max_chars:
        text = text[:max_chars].rstrip() + (
            f"\n... [{len(text) - max_chars} chars truncated; ask for a specific "
            "reference file if you need more]"
        )
    if include_files:
        files = skill_files(skill)
        if files:
            listed = ", ".join(files[:25])
            more = f" (+{len(files) - 25} more)" if len(files) > 25 else ""
            text += f"\n\nBundled files in {skill.id}: {listed}{more}"
    return text


def catalog(skills_dir: str | Path | None = None) -> dict[str, Any]:
    """Machine-readable catalog with provenance for APIs and tooling."""
    root = Path(skills_dir).expanduser() if skills_dir else default_skills_dir()
    manifest = _load_manifest(root)
    skills = list_skills(root)
    by_category: dict[str, int] = {}
    for skill in skills:
        by_category[skill.category] = by_category.get(skill.category, 0) + 1
    return {
        "skills_dir": str(root),
        "count": len(skills),
        "by_category": dict(sorted(by_category.items())),
        "sources": manifest.get("sources", {}),
        "skills": [skill.as_dict() for skill in skills],
    }
