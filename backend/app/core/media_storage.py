"""Persistent project-scoped media storage for SilenceCut assets imported into DaVinci Resolve.

DaVinci Resolve stores file path references (links) rather than embedding imported media bytes
inside its project database. Any generated WAV/MOV/MP4 saved under /tmp or TEMP_ROOT will go
'Media Offline' after macOS temp cleanup or SilenceCut's 2-hour startup temp purge.

All Resolve-imported assets MUST live under PERSISTENT_MEDIA_ROOT (default:
~/Movies/SilenceCut Media), organized cleanly by Resolve project name (or `_Shared` for
content-hashed reusable ProRes 4444 overlays like Markings and Transitions).
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

from app.bridge.manager import bridge_manager
from app.config import PERSISTENT_MEDIA_ROOT, TEMP_ROOT

DEFAULT_PROJECT_FOLDER = "Default_Project"
SHARED_FOLDER_NAME = "_Shared"

_SAFE_SEGMENT_RE = re.compile(r"[^A-Za-z0-9._-]+")


def get_persistent_media_root(media_root: Path | None = None) -> Path:
    """Return the root directory for persistent Resolve-imported media.

    Honors an explicit `media_root` override, then the `SILENCECUT_MEDIA_ROOT`
    environment variable, then `PERSISTENT_MEDIA_ROOT` (`~/Movies/SilenceCut Media`).
    """
    if media_root is not None:
        return Path(media_root).expanduser()
    env_override = os.environ.get("SILENCECUT_MEDIA_ROOT", "").strip()
    if env_override:
        return Path(env_override).expanduser()
    return PERSISTENT_MEDIA_ROOT


def sanitize_path_segment(value: str | None, fallback: str = DEFAULT_PROJECT_FOLDER) -> str:
    """Convert an arbitrary Resolve project name or ID into a safe single directory name."""
    raw = (value or "").strip()
    if not raw:
        return fallback
    # Strip any path separators or traversal components first
    raw = raw.replace("/", "_").replace("\\", "_")
    cleaned = _SAFE_SEGMENT_RE.sub("_", raw)
    cleaned = re.sub(r"_+", "_", cleaned).strip("._-")
    if not cleaned or cleaned in {".", ".."}:
        return fallback
    return cleaned[:96]


def get_active_project_name(explicit_project_name: str | None = None) -> str:
    """Return the active DaVinci Resolve project name (or Default_Project if unknown)."""
    if explicit_project_name and explicit_project_name.strip():
        return explicit_project_name.strip()
    status = bridge_manager.status()
    proj = str(status.get("project_name") or "").strip()
    return proj or DEFAULT_PROJECT_FOLDER


def get_project_media_dir(
    feature: str,
    job_id: str | None = None,
    *,
    project_name: str | None = None,
    media_root: Path | None = None,
    create: bool = True,
) -> Path:
    """Return a persistent per-project directory: `<root>/<project>/<feature>[/<job_id>]`."""
    root = get_persistent_media_root(media_root)
    proj_slug = sanitize_path_segment(get_active_project_name(project_name), DEFAULT_PROJECT_FOLDER)
    feat_slug = sanitize_path_segment(feature, "media")
    target = root / proj_slug / feat_slug
    if job_id is not None and str(job_id).strip():
        target = target / sanitize_path_segment(str(job_id), "job")
    if create:
        target.mkdir(parents=True, exist_ok=True)
    return target


def get_shared_media_dir(
    feature: str,
    *,
    media_root: Path | None = None,
    create: bool = True,
) -> Path:
    """Return a persistent shared directory for content-hashed reusable assets (e.g. markings, transitions)."""
    root = get_persistent_media_root(media_root)
    feat_slug = sanitize_path_segment(feature, "shared")
    target = root / SHARED_FOLDER_NAME / feat_slug
    if create:
        target.mkdir(parents=True, exist_ok=True)
    return target


def find_job_media_file(
    feature: str,
    job_id: str,
    filename: str,
    *,
    project_name: str | None = None,
    media_root: Path | None = None,
) -> Path | None:
    """Locate a persistent job media file across the active project, all projects, or legacy TEMP_ROOT."""
    safe_name = Path(filename).name
    if not safe_name or safe_name in {".", ".."}:
        return None
    safe_job = sanitize_path_segment(job_id, "")
    if not safe_job:
        return None
    feat_slug = sanitize_path_segment(feature, "")
    if not feat_slug:
        return None

    root = get_persistent_media_root(media_root)

    # 1. Fast path: check active/specified project first
    proj_slug = sanitize_path_segment(get_active_project_name(project_name), DEFAULT_PROJECT_FOLDER)
    primary = root / proj_slug / feat_slug / safe_job / safe_name
    if primary.is_file():
        return primary

    # 2. Search across all project folders in persistent media root (handles project switches / restarts)
    if root.is_dir():
        for project_dir in root.iterdir():
            if not project_dir.is_dir():
                continue
            candidate = project_dir / feat_slug / safe_job / safe_name
            if candidate.is_file():
                return candidate

    # 3. Backward-compatible fallback to legacy TEMP_ROOT layout
    legacy = TEMP_ROOT / safe_job / feat_slug / safe_name
    if legacy.is_file():
        return legacy

    return None


def is_under_temp_dir(path: str | Path) -> bool:
    """Return True if `path` resides inside TEMP_ROOT or the OS temporary directory."""
    resolved = Path(path).expanduser().resolve()
    temp_candidates = {
        TEMP_ROOT.resolve(),
        Path(tempfile.gettempdir()).resolve(),
        Path("/tmp").resolve(),
    }
    for tmp_dir in temp_candidates:
        try:
            resolved.relative_to(tmp_dir)
            return True
        except ValueError:
            continue
    return False
