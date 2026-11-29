#!/usr/bin/env python3
"""Helpers for inventorying and protecting Antigravity brain/<session-id> artifacts."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

IGNORED_DIRS = {".system_generated", "browser_sandbox", "__pycache__"}
TRANSIENT_DOC_NAMES = {"task.md"}
RESOLVED_RE = re.compile(r"\.resolved(?:\.\d+)?$")

DOC_EXTS = {".md", ".txt", ".pdf"}
MEDIA_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".mp4"}
SCRIPT_EXTS = {".py", ".ps1", ".sh", ".js", ".ts"}


def _classify_kind(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in DOC_EXTS:
        return "doc"
    if ext in MEDIA_EXTS:
        return "media"
    if ext in SCRIPT_EXTS:
        return "script"
    return "other"


def _is_ignored_file(path: Path) -> bool:
    name = path.name
    if name.endswith(".metadata.json") or RESOLVED_RE.search(name):
        return True
    if name == "transcript.jsonl":
        return True
    return False


def _read_metadata(artifact_path: Path) -> dict[str, Any]:
    meta_path = artifact_path.with_name(f"{artifact_path.name}.metadata.json")
    if not meta_path.exists():
        return {}
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _find_repo_match(project_root: Path | None, rel_path: str, filename: str) -> str | None:
    if not project_root or not project_root.is_dir():
        return None
    direct = project_root / rel_path
    if direct.is_file():
        return rel_path
    docs_dir = project_root / "docs"
    if docs_dir.is_dir():
        for match in docs_dir.rglob(filename):
            if match.is_file():
                return match.relative_to(project_root).as_posix()
    root_match = project_root / filename
    if root_match.is_file():
        return filename
    return None


def scan_brain_artifacts(brain_dir: Path, project_path: str = "") -> list[dict[str, Any]]:
    """Scan a brain/<session-id> directory for user-facing and scratch artifacts."""
    if not brain_dir.exists() or not brain_dir.is_dir():
        return []

    project_root = Path(project_path) if project_path else None
    if project_root and not project_root.is_dir():
        project_root = None

    artifacts: list[dict[str, Any]] = []
    for path in sorted(brain_dir.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(brain_dir).parts
        if any(part in IGNORED_DIRS for part in rel_parts[:-1]):
            continue
        if _is_ignored_file(path):
            continue
        size_bytes = path.stat().st_size
        if size_bytes <= 0:
            continue

        rel_path = path.relative_to(brain_dir).as_posix()
        kind = _classify_kind(path)
        meta = _read_metadata(path)
        summary = str(meta.get("summary") or "").strip().replace("\n", " ")
        if len(summary) > 140:
            summary = summary[:137] + "..."
        user_facing = bool(meta.get("userFacing", False))
        repo_match = _find_repo_match(project_root, rel_path, path.name)

        artifacts.append(
            {
                "rel_path": rel_path,
                "name": path.name,
                "kind": kind,
                "size_bytes": size_bytes,
                "user_facing": user_facing,
                "summary": summary,
                "repo_status": "in-repo" if repo_match else "brain-only",
                "repo_match": repo_match or "",
            }
        )
    return artifacts


def find_unarchived_artifacts(brain_dir: Path, project_path: str = "") -> list[dict[str, Any]]:
    """Return high-value brain-only artifacts that should block blind deletion."""
    protected: list[dict[str, Any]] = []
    for item in scan_brain_artifacts(brain_dir, project_path=project_path):
        if item["repo_status"] == "in-repo":
            continue
        if item["kind"] == "media":
            protected.append(item)
        elif item["kind"] == "doc" and (
            item["user_facing"] or item["name"] not in TRANSIENT_DOC_NAMES
        ):
            protected.append(item)
    return protected


def format_artifact_section(artifacts: list[dict[str, Any]]) -> list[str]:
    """Format a markdown ## Session Artifacts section for a session packet."""
    if not artifacts:
        return []
    lines = ["", f"## Session Artifacts ({len(artifacts)})", ""]
    brain_only_high = [
        a for a in artifacts
        if a["repo_status"] != "in-repo"
        and (a["kind"] == "media" or (a["kind"] == "doc" and a["name"] not in TRANSIENT_DOC_NAMES))
    ]
    if brain_only_high:
        lines.append(
            f"- **Unarchived Warning**: {len(brain_only_high)} brain-only artifact(s) "
            "have not been archived to the target repository."
        )
    for item in artifacts:
        size_kb = max(0.1, item["size_bytes"] / 1024.0)
        status = (
            f"in-repo: `{item['repo_match']}`"
            if item["repo_status"] == "in-repo"
            else "brain-only"
        )
        entry = f"- `{item['rel_path']}` ({item['kind']}, {size_kb:.1f} KB, `{status}`)"
        if item["summary"]:
            entry += f" — {item['summary']}"
        lines.append(entry)
    lines.append("")
    return lines
