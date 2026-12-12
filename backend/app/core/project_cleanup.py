"""Safe, project-scoped disk & Resolve cache cleanup utilities for SilenceCut.

Strictly confines every deletion to explicitly verified target directories:
  1. DaVinci Resolve CacheClip (current project UUID subfolder by default, or all projects if opted in)
  2. SilenceCut project media (`~/Movies/SilenceCut Media/<project_slug>`)
  3. Optional SilenceCut shared cache (`~/Movies/SilenceCut Media/_Shared`)
  4. SilenceCut temporary scratch directory (`/tmp/silencecut`)

Never touches DaVinci Resolve Project Settings or the user's original raw footage.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

from app.config import TEMP_ROOT
from app.core.media_storage import (
    DEFAULT_PROJECT_FOLDER,
    SHARED_FOLDER_NAME,
    get_persistent_media_root,
    sanitize_path_segment,
)


def _norm_uuid(value: str | None) -> str:
    return (value or "").strip().lower().replace("-", "")


def find_resolve_cache_clip_dir(
    reported_path: str | None = None,
    *,
    cache_root_override: Path | None = None,
) -> Path | None:
    """Locate DaVinci Resolve's CacheClip directory on macOS."""
    if cache_root_override is not None:
        cand = Path(cache_root_override).expanduser()
        return cand if cand.is_dir() else None

    candidates: list[Path] = []
    if reported_path and reported_path.strip():
        p = Path(reported_path.strip()).expanduser()
        if p.name.lower() == "cacheclip":
            candidates.append(p)
        else:
            candidates.append(p / "CacheClip")
            candidates.append(p)

    home = Path.home()
    candidates.append(home / "Movies" / "CacheClip")

    for cand in candidates:
        if cand.is_dir() and cand.name.lower() == "cacheclip":
            return cand
    return None


def find_project_cache_dirs(
    cache_clip_root: Path | None,
    project_unique_id: str | None,
) -> list[Path]:
    """Return CacheClip subdirectories matching the active Resolve project's unique ID."""
    if cache_clip_root is None or not cache_clip_root.is_dir():
        return []
    target_norm = _norm_uuid(project_unique_id)
    if not target_norm:
        return []

    matches: list[Path] = []
    try:
        for entry in cache_clip_root.iterdir():
            if not entry.is_dir() or entry.is_symlink():
                continue
            if _norm_uuid(entry.name) == target_norm:
                matches.append(entry)
    except OSError:
        return []
    return matches


def scan_path_stats(path: Path | None) -> tuple[int, int]:
    """Return `(file_count, total_bytes)` for a directory or file without following symlinks."""
    if path is None or not path.exists() or path.is_symlink():
        return 0, 0
    if path.is_file():
        try:
            return 1, path.stat().st_size
        except OSError:
            return 0, 0

    file_count = 0
    total_bytes = 0
    stack: list[Path] = [path]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_symlink():
                            file_count += 1
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            file_count += 1
                            total_bytes += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return file_count, total_bytes


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def safe_delete_target(
    target: Path,
    allowed_root: Path,
    *,
    remove_self: bool,
) -> tuple[int, int, list[str]]:
    """Safely delete a directory (or its contents) strictly within `allowed_root`."""
    warnings: list[str] = []
    if not target.exists() or target.is_symlink():
        return 0, 0, warnings

    root_res = allowed_root.resolve()
    target_res = target.resolve()

    # Refuse catastrophic paths
    if target_res in {Path("/"), Path.home().resolve()}:
        warnings.append(f"Refused unsafe path: {target_res}")
        return 0, 0, warnings

    if not _is_within(target_res, root_res):
        warnings.append(f"Refused path outside allowed root ({root_res}): {target_res}")
        return 0, 0, warnings

    if remove_self and target_res == root_res:
        warnings.append(f"Refused to remove allowed root directory itself: {target_res}")
        return 0, 0, warnings

    files_before, bytes_before = scan_path_stats(target_res)
    if files_before == 0 and not remove_self:
        # Still remove empty subdirectories if any
        pass

    if remove_self:
        try:
            shutil.rmtree(target_res)
            return files_before, bytes_before, warnings
        except OSError as exc:
            warnings.append(f"Partial error removing {target_res.name}: {exc}")
            files_after, bytes_after = scan_path_stats(target_res)
            return max(0, files_before - files_after), max(0, bytes_before - bytes_after), warnings

    # Empty directory contents while preserving the directory itself
    try:
        for entry in list(target_res.iterdir()):
            try:
                if entry.is_symlink() or entry.is_file():
                    entry.unlink(missing_ok=True)
                elif entry.is_dir():
                    shutil.rmtree(entry)
            except OSError as exc:
                warnings.append(f"Could not remove {entry.name}: {exc}")
    except OSError as exc:
        warnings.append(f"Could not scan {target_res}: {exc}")

    files_after, bytes_after = scan_path_stats(target_res)
    return max(0, files_before - files_after), max(0, bytes_before - bytes_after), warnings


def build_disk_cleanup_preview(
    *,
    project_name: str | None,
    project_unique_id: str | None = None,
    reported_cache_path: str | None = None,
    media_root: Path | None = None,
    temp_root: Path | None = None,
    cache_root_override: Path | None = None,
) -> dict[str, Any]:
    """Inspect all SilenceCut & Resolve disk cleanup targets without modifying anything."""
    resolved_media_root = get_persistent_media_root(media_root)
    resolved_temp_root = Path(temp_root) if temp_root is not None else TEMP_ROOT
    proj_slug = sanitize_path_segment(project_name, DEFAULT_PROJECT_FOLDER)

    project_media_dir = resolved_media_root / proj_slug
    shared_media_dir = resolved_media_root / SHARED_FOLDER_NAME

    proj_media_files, proj_media_bytes = scan_path_stats(project_media_dir)
    shared_media_files, shared_media_bytes = scan_path_stats(shared_media_dir)
    temp_files, temp_bytes = scan_path_stats(resolved_temp_root)

    cache_root = find_resolve_cache_clip_dir(
        reported_cache_path,
        cache_root_override=cache_root_override,
    )
    all_cache_files, all_cache_bytes = scan_path_stats(cache_root)

    proj_cache_dirs = find_project_cache_dirs(cache_root, project_unique_id)
    proj_cache_files = 0
    proj_cache_bytes = 0
    for d in proj_cache_dirs:
        fc, tb = scan_path_stats(d)
        proj_cache_files += fc
        proj_cache_bytes += tb

    default_freed_bytes = proj_cache_bytes + proj_media_bytes + temp_bytes

    return {
        "project_slug": proj_slug,
        "resolve_cache_root": str(cache_root) if cache_root else None,
        "project_cache": {
            "found": len(proj_cache_dirs) > 0,
            "paths": [str(p) for p in proj_cache_dirs],
            "file_count": proj_cache_files,
            "size_bytes": proj_cache_bytes,
        },
        "all_resolve_cache": {
            "found": cache_root is not None,
            "path": str(cache_root) if cache_root else None,
            "file_count": all_cache_files,
            "size_bytes": all_cache_bytes,
        },
        "project_media": {
            "found": project_media_dir.is_dir(),
            "path": str(project_media_dir),
            "file_count": proj_media_files,
            "size_bytes": proj_media_bytes,
        },
        "shared_media": {
            "found": shared_media_dir.is_dir(),
            "path": str(shared_media_dir),
            "file_count": shared_media_files,
            "size_bytes": shared_media_bytes,
        },
        "temp_files": {
            "found": resolved_temp_root.is_dir(),
            "path": str(resolved_temp_root),
            "file_count": temp_files,
            "size_bytes": temp_bytes,
        },
        "default_freed_bytes": default_freed_bytes,
    }


def execute_disk_cleanup(
    *,
    project_name: str | None,
    project_unique_id: str | None = None,
    reported_cache_path: str | None = None,
    clean_project_cache: bool = True,
    clean_all_resolve_cache: bool = False,
    clean_project_media: bool = True,
    clean_shared_media: bool = False,
    clean_temp_files: bool = True,
    media_root: Path | None = None,
    temp_root: Path | None = None,
    cache_root_override: Path | None = None,
) -> dict[str, Any]:
    """Delete only the approved Resolve cache and SilenceCut disk directories."""
    resolved_media_root = get_persistent_media_root(media_root)
    resolved_temp_root = Path(temp_root) if temp_root is not None else TEMP_ROOT
    proj_slug = sanitize_path_segment(project_name, DEFAULT_PROJECT_FOLDER)

    warnings: list[str] = []
    paths_cleaned: list[str] = []
    total_files_deleted = 0
    total_bytes_freed = 0

    # 1. Resolve CacheClip
    cache_files_deleted = 0
    cache_bytes_freed = 0
    cache_root = find_resolve_cache_clip_dir(
        reported_cache_path,
        cache_root_override=cache_root_override,
    )
    if clean_all_resolve_cache:
        if cache_root is not None:
            fc, fb, w = safe_delete_target(cache_root, cache_root, remove_self=False)
            cache_files_deleted += fc
            cache_bytes_freed += fb
            warnings.extend(w)
            paths_cleaned.append(str(cache_root))
    elif clean_project_cache:
        proj_cache_dirs = find_project_cache_dirs(cache_root, project_unique_id)
        if cache_root is not None and proj_cache_dirs:
            for d in proj_cache_dirs:
                fc, fb, w = safe_delete_target(d, cache_root, remove_self=True)
                cache_files_deleted += fc
                cache_bytes_freed += fb
                warnings.extend(w)
                paths_cleaned.append(str(d))
    total_files_deleted += cache_files_deleted
    total_bytes_freed += cache_bytes_freed

    # 2. SilenceCut per-project media (`~/Movies/SilenceCut Media/<project_slug>`)
    proj_media_deleted = 0
    proj_media_freed = 0
    if clean_project_media:
        project_media_dir = resolved_media_root / proj_slug
        if project_media_dir.is_dir():
            fc, fb, w = safe_delete_target(project_media_dir, resolved_media_root, remove_self=True)
            proj_media_deleted += fc
            proj_media_freed += fb
            warnings.extend(w)
            paths_cleaned.append(str(project_media_dir))
    total_files_deleted += proj_media_deleted
    total_bytes_freed += proj_media_freed

    # 3. Optional SilenceCut `_Shared` media
    shared_media_deleted = 0
    shared_media_freed = 0
    if clean_shared_media:
        shared_media_dir = resolved_media_root / SHARED_FOLDER_NAME
        if shared_media_dir.is_dir():
            fc, fb, w = safe_delete_target(shared_media_dir, resolved_media_root, remove_self=True)
            shared_media_deleted += fc
            shared_media_freed += fb
            warnings.extend(w)
            paths_cleaned.append(str(shared_media_dir))
    total_files_deleted += shared_media_deleted
    total_bytes_freed += shared_media_freed

    # 4. SilenceCut temp scratch directory (`/tmp/silencecut`)
    temp_deleted = 0
    temp_freed = 0
    if clean_temp_files and resolved_temp_root.is_dir():
        fc, fb, w = safe_delete_target(resolved_temp_root, resolved_temp_root, remove_self=False)
        temp_deleted += fc
        temp_freed += fb
        warnings.extend(w)
        paths_cleaned.append(str(resolved_temp_root))
    total_files_deleted += temp_deleted
    total_bytes_freed += temp_freed

    return {
        "project_slug": proj_slug,
        "cache_files_deleted": cache_files_deleted,
        "cache_bytes_freed": cache_bytes_freed,
        "project_media_files_deleted": proj_media_deleted,
        "project_media_bytes_freed": proj_media_freed,
        "shared_media_files_deleted": shared_media_deleted,
        "shared_media_bytes_freed": shared_media_freed,
        "temp_files_deleted": temp_deleted,
        "temp_bytes_freed": temp_freed,
        "total_files_deleted": total_files_deleted,
        "total_bytes_freed": total_bytes_freed,
        "paths_cleaned": paths_cleaned,
        "warnings": warnings,
    }
