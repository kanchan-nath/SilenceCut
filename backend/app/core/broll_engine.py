"""Core engine for Tab 7 (Auto B-Roll): universal manifest parser, ffprobe scanner, and 4-tier matcher."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from app.config import PERSISTENT_MEDIA_ROOT
from app.core.broll_schemas import (
    BrollClipEntry,
    BrollFolderScanResponse,
    BrollManifestParseResponse,
    BrollMatchedItem,
    BrollMatchResponse,
    BrollVideoAsset,
    MatchMethod,
)
from app.core.media_storage import SHARED_FOLDER_NAME

VIDEO_EXTENSIONS = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi"}
BROLL_UPLOAD_ROOT = PERSISTENT_MEDIA_ROOT / SHARED_FOLDER_NAME / "broll_uploads"

_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*\n?(.*?)\n?\s*```\s*$", re.DOTALL | re.IGNORECASE)
_TIMECODE_HMS_RE = re.compile(r"^\s*(\d+):(\d{1,2}):(\d{1,2})(?:[.,](\d{1,3}))?\s*$")
_TIMECODE_MS_RE = re.compile(r"^\s*(\d{1,3}):(\d{1,2})(?:[.,](\d{1,3}))?\s*$")
_INDEX_PREFIX_RE = re.compile(r"^(?:clip[_-]?|broll[_-]?|scene[_-]?)?0*(\d+)([a-z])?(?:[^a-z0-9]|$)", re.IGNORECASE)


def seconds_to_srt(seconds: float) -> str:
    """Format non-negative seconds as HH:MM:SS,mmm."""
    total_ms = max(0, int(round(seconds * 1000.0)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def parse_timestamp_to_seconds(value: Any) -> float | None:
    """Parse HH:MM:SS,mmm, HH:MM:SS.mmm, MM:SS(.mmm), or plain numeric seconds."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        val = float(value)
        if val < 0:
            raise ValueError(f"Timestamp cannot be negative: {value}")
        return round(val, 3)

    text = str(value).strip()
    if not text:
        return None

    # Plain numeric string (optionally ending in 's')
    clean_num = text[:-1].strip() if text.lower().endswith("s") and not ":" in text else text
    try:
        val = float(clean_num)
        if val < 0:
            raise ValueError(f"Timestamp cannot be negative: {value}")
        return round(val, 3)
    except ValueError:
        pass

    m_hms = _TIMECODE_HMS_RE.match(text)
    if m_hms:
        h, m, s, ms_str = m_hms.groups()
        ms = int(ms_str.ljust(3, "0")) if ms_str else 0
        return round(int(h) * 3600 + int(m) * 60 + int(s) + ms / 1000.0, 3)

    m_ms = _TIMECODE_MS_RE.match(text)
    if m_ms:
        m, s, ms_str = m_ms.groups()
        ms = int(ms_str.ljust(3, "0")) if ms_str else 0
        return round(int(m) * 60 + int(s) + ms / 1000.0, 3)

    raise ValueError(f"Unsupported timestamp format: {value!r}")


def strip_json_fences(raw_text: str) -> str:
    """Strip accidental markdown ```json ... ``` code fences or leading/trailing prose."""
    text = raw_text.strip()
    m = _FENCE_RE.match(text)
    if m:
        return m.group(1).strip()

    # If user pasted markdown containing a ```json block, extract the first fenced block
    inner_match = re.search(r"```(?:json)?\s*\n(.*?)\n\s*```", text, re.DOTALL | re.IGNORECASE)
    if inner_match:
        return inner_match.group(1).strip()

    return text


def _normalize_slug(text: str) -> str:
    """Normalize a title or filename stem to lowercase alphanumeric tokens for reliable matching."""
    stem = Path(text).stem if "." in text else text
    return re.sub(r"[^a-z0-9]+", "_", stem.lower()).strip("_")


def _extract_index_key(text: str) -> tuple[int, str] | None:
    """Extract leading numeric index + optional sub-clip letter (e.g. '03a_intro' -> (3, 'a'))."""
    stem = Path(text).stem if "." in text else text
    m = _INDEX_PREFIX_RE.match(stem.strip())
    if not m:
        return None
    num = int(m.group(1))
    sub = (m.group(2) or "").lower()
    return (num, sub)


def parse_broll_manifest(raw_json: str) -> BrollManifestParseResponse:
    """Parse any supported SilenceCut B-roll JSON manifest into normalized chronological entries."""
    cleaned = strip_json_fences(raw_json)
    if not cleaned:
        raise ValueError("JSON input is empty.")

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}") from exc

    detected_format = "custom"
    project_format: str | None = None
    audio_policy: str | None = None
    raw_items: list[Any]

    if isinstance(parsed, list):
        detected_format = "flow_omni_array"
        raw_items = parsed
    elif isinstance(parsed, dict):
        project_format = str(parsed.get("project_format") or "") or None
        audio_policy = str(parsed.get("audio_policy") or "") or None
        if isinstance(parsed.get("clips"), list):
            detected_format = "flow_broll_director"
            raw_items = parsed["clips"]
        elif isinstance(parsed.get("brolls"), list):
            detected_format = "silencecut_brolls"
            raw_items = parsed["brolls"]
        elif isinstance(parsed.get("items"), list):
            detected_format = "silencecut_items"
            raw_items = parsed["items"]
        else:
            raise ValueError(
                "JSON object must contain a 'clips', 'brolls', or 'items' array (or be a top-level JSON array)."
            )
    else:
        raise ValueError("JSON root must be an object or array of B-roll clip entries.")

    if not raw_items:
        raise ValueError("No B-roll clip entries found in JSON manifest.")

    clips: list[BrollClipEntry] = []
    warnings: list[str] = []

    for idx, item in enumerate(raw_items, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Entry #{idx} must be a JSON object.")

        # Resolve start timestamp (prefer explicit numeric start_seconds, else start/start_srt/timestamp)
        start_sec: float | None = None
        if item.get("start_seconds") is not None:
            start_sec = parse_timestamp_to_seconds(item["start_seconds"])
        elif item.get("start") is not None:
            start_sec = parse_timestamp_to_seconds(item["start"])
        elif item.get("start_srt") is not None:
            start_sec = parse_timestamp_to_seconds(item["start_srt"])
        elif item.get("timestamp") is not None:
            start_sec = parse_timestamp_to_seconds(item["timestamp"])

        if start_sec is None:
            raise ValueError(f"Entry #{idx} is missing a 'start' or 'start_seconds' timestamp.")

        # Resolve end / duration
        end_sec: float | None = None
        if item.get("end_seconds") is not None:
            end_sec = parse_timestamp_to_seconds(item["end_seconds"])
        elif item.get("end") is not None:
            end_sec = parse_timestamp_to_seconds(item["end"])
        elif item.get("end_srt") is not None:
            end_sec = parse_timestamp_to_seconds(item["end_srt"])

        dur_sec: float | None = None
        if item.get("duration_seconds") is not None:
            dur_sec = parse_timestamp_to_seconds(item["duration_seconds"])
        elif item.get("duration") is not None:
            dur_sec = parse_timestamp_to_seconds(item["duration"])

        if end_sec is not None and end_sec <= start_sec:
            warnings.append(
                f"Clip #{idx} has end ({end_sec:.2f}s) <= start ({start_sec:.2f}s); ignoring end timestamp."
            )
            end_sec = None

        if end_sec is None and dur_sec is not None and dur_sec > 0:
            end_sec = round(start_sec + dur_sec, 3)
        elif end_sec is not None:
            dur_sec = round(end_sec - start_sec, 3)

        # Resolve ID, title, filename
        raw_id = item.get("id")
        clip_id = int(raw_id) if isinstance(raw_id, int) and raw_id >= 1 else idx

        raw_filename = str(item.get("filename") or item.get("file") or "").strip()
        raw_title = str(item.get("title") or item.get("label") or item.get("name") or "").strip()

        if not raw_title and raw_filename:
            raw_title = Path(raw_filename).stem
        elif not raw_title:
            raw_title = f"{clip_id:02d}_broll"

        if not raw_filename:
            if Path(raw_title).suffix.lower() in VIDEO_EXTENSIONS:
                raw_filename = raw_title
                raw_title = Path(raw_title).stem
            else:
                raw_filename = f"{raw_title}.mp4"
        else:
            if Path(raw_title).suffix.lower() in VIDEO_EXTENSIONS:
                raw_title = Path(raw_title).stem

        clips.append(
            BrollClipEntry(
                id=clip_id,
                title=raw_title,
                filename=raw_filename,
                start_sec=start_sec,
                end_sec=end_sec,
                duration_sec=dur_sec,
                start_srt=seconds_to_srt(start_sec),
                end_srt=seconds_to_srt(end_sec) if end_sec is not None else "",
                style=str(item.get("style") or "").strip(),
                spoken_cue=str(item.get("spoken_cue") or item.get("cue") or "").strip(),
                prompt=str(item.get("prompt") or "").strip(),
                sfx_enabled=bool(item.get("sfx_enabled", True)),
                music_allowed=bool(item.get("music_allowed", False)),
            )
        )

    # Sort chronologically by start_sec, then id
    clips.sort(key=lambda c: (c.start_sec, c.id))

    # Flag overlaps
    for i in range(len(clips) - 1):
        cur = clips[i]
        nxt = clips[i + 1]
        if cur.end_sec is not None and cur.end_sec > nxt.start_sec + 0.01:
            warnings.append(
                f"Overlap detected: '{cur.title}' ends at {cur.end_sec:.2f}s after '{nxt.title}' starts at {nxt.start_sec:.2f}s (auto-clamped when Prevent Overlap is enabled)."
            )

    return BrollManifestParseResponse(
        detected_format=detected_format,
        project_format=project_format,
        audio_policy=audio_policy,
        total_clips=len(clips),
        clips=clips,
        warnings=warnings,
    )


def probe_video_asset(file_path: Path) -> BrollVideoAsset:
    """Inspect a local video file with ffprobe for duration, fps, resolution, and audio presence."""
    resolved = file_path.resolve()
    size_mb = round(resolved.stat().st_size / (1024.0 * 1024.0), 2) if resolved.is_file() else 0.0
    duration_sec = 0.0
    fps = 24.0
    width = 0
    height = 0
    has_audio = False

    ffprobe_bin = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"
    if Path(ffprobe_bin).exists():
        try:
            proc = subprocess.run(
                [
                    ffprobe_bin,
                    "-v",
                    "error",
                    "-print_format",
                    "json",
                    "-show_format",
                    "-show_streams",
                    str(resolved),
                ],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                meta = json.loads(proc.stdout)
                fmt = meta.get("format") or {}
                if fmt.get("duration"):
                    duration_sec = round(max(0.0, float(fmt["duration"])), 3)
                for stream in meta.get("streams") or []:
                    codec_type = stream.get("codec_type")
                    if codec_type == "video" and width == 0:
                        width = int(stream.get("width") or 0)
                        height = int(stream.get("height") or 0)
                        rate_str = str(stream.get("avg_frame_rate") or stream.get("r_frame_rate") or "24/1")
                        if "/" in rate_str:
                            num_s, den_s = rate_str.split("/", 1)
                            num, den = float(num_s or 0), float(den_s or 1)
                            if num > 0 and den > 0:
                                fps = round(num / den, 3)
                        elif rate_str:
                            parsed_fps = float(rate_str)
                            if parsed_fps > 0:
                                fps = round(parsed_fps, 3)
                        if duration_sec <= 0 and stream.get("duration"):
                            duration_sec = round(max(0.0, float(stream["duration"])), 3)
                    elif codec_type == "audio":
                        has_audio = True
        except (subprocess.SubprocessError, ValueError, OSError):
            pass

    return BrollVideoAsset(
        filename=resolved.name,
        stem=resolved.stem,
        file_path=str(resolved),
        file_size_mb=size_mb,
        duration_sec=duration_sec,
        fps=fps,
        width=width,
        height=height,
        has_audio=has_audio,
    )


def scan_broll_folder(folder_path: str) -> BrollFolderScanResponse:
    """Scan a local directory for video files (non-hidden) sorted naturally by filename."""
    cleaned = folder_path.strip().strip('"').strip("'")
    if not cleaned:
        raise ValueError("Folder path is required.")

    target = Path(cleaned).expanduser().resolve()
    if not target.exists():
        raise FileNotFoundError(f"Folder does not exist: {target}")
    if not target.is_dir():
        raise NotADirectoryError(f"Path is not a directory: {target}")

    video_files = [
        p
        for p in target.iterdir()
        if p.is_file()
        and not p.name.startswith(".")
        and p.suffix.lower() in VIDEO_EXTENSIONS
    ]
    video_files.sort(key=lambda p: p.name.lower())

    videos = [probe_video_asset(p) for p in video_files]
    warnings: list[str] = []
    if not videos:
        warnings.append(
            f"No video files ({', '.join(sorted(VIDEO_EXTENSIONS))}) found directly inside {target.name}."
        )

    return BrollFolderScanResponse(
        folder_path=str(target),
        source_type="local_folder",
        total_videos=len(videos),
        videos=videos,
        warnings=warnings,
    )


def match_broll_clips(
    clips: list[BrollClipEntry],
    videos: list[BrollVideoAsset],
    *,
    allow_order_fallback: bool = True,
    trim_to_end: bool = True,
    prevent_overlap: bool = True,
    manual_overrides: dict[str, str] | None = None,
) -> BrollMatchResponse:
    """Pair manifest clips to local video assets using a deterministic 4-tier matching strategy."""
    overrides = manual_overrides or {}
    sorted_clips = sorted(clips, key=lambda c: (c.start_sec, c.id))

    by_path: dict[str, BrollVideoAsset] = {v.file_path: v for v in videos}
    used_paths: set[str] = set()

    # Pre-index videos for fast deterministic lookups
    by_filename: dict[str, list[BrollVideoAsset]] = {}
    by_slug: dict[str, list[BrollVideoAsset]] = {}
    by_index: dict[tuple[int, str], list[BrollVideoAsset]] = {}

    for v in videos:
        by_filename.setdefault(v.filename.lower(), []).append(v)
        by_slug.setdefault(_normalize_slug(v.stem), []).append(v)
        idx_key = _extract_index_key(v.stem)
        if idx_key is not None:
            by_index.setdefault(idx_key, []).append(v)

    def _pick_unused(candidates: list[BrollVideoAsset] | None) -> BrollVideoAsset | None:
        if not candidates:
            return None
        for cand in candidates:
            if cand.file_path not in used_paths:
                used_paths.add(cand.file_path)
                return cand
        return None

    # Pass 1: Manual overrides + Tiers 1–3 (exact filename, normalized slug, leading index prefix)
    matched_pairs: list[tuple[BrollClipEntry, BrollVideoAsset | None, MatchMethod]] = []
    for clip in sorted_clips:
        override_path = overrides.get(str(clip.id))
        if override_path and override_path in by_path:
            chosen = by_path[override_path]
            used_paths.add(chosen.file_path)
            matched_pairs.append((clip, chosen, "manual"))
            continue

        # Tier 1: Exact filename match
        chosen = _pick_unused(by_filename.get(clip.filename.lower())) if clip.filename else None
        if chosen:
            matched_pairs.append((clip, chosen, "exact_filename"))
            continue

        # Tier 2: Normalized slug match
        slug = _normalize_slug(clip.title)
        chosen = _pick_unused(by_slug.get(slug)) if slug else None
        if chosen:
            matched_pairs.append((clip, chosen, "slug"))
            continue

        # Tier 3: Leading numeric index prefix match (e.g., 01, 03a, clip_02)
        clip_idx_key = _extract_index_key(clip.title) or _extract_index_key(clip.filename) or (clip.id, "")
        chosen = _pick_unused(by_index.get(clip_idx_key))
        if not chosen and clip_idx_key[1] == "":
            # Also try exact numeric id if title lacked numeric prefix
            chosen = _pick_unused(by_index.get((clip.id, "")))
        if chosen:
            matched_pairs.append((clip, chosen, "index_prefix"))
            continue

        matched_pairs.append((clip, None, "unmatched"))

    # Pass 2: Tier 4 order fallback for any remaining unmatched clips
    if allow_order_fallback:
        remaining_videos = [v for v in videos if v.file_path not in used_paths]
        rem_iter = iter(remaining_videos)
        for i, (clip, vid, method) in enumerate(matched_pairs):
            if vid is None:
                nxt = next(rem_iter, None)
                if nxt is not None:
                    used_paths.add(nxt.file_path)
                    matched_pairs[i] = (clip, nxt, "order_fallback")

    # Compute effective placement duration + overlap clamping
    items: list[BrollMatchedItem] = []
    warnings: list[str] = []

    for i, (clip, vid, method) in enumerate(matched_pairs):
        next_start = matched_pairs[i + 1][0].start_sec if i + 1 < len(matched_pairs) else None
        effective_dur: float | None = None
        trimmed = False
        clamped = False
        item_warn: str | None = None

        if vid is not None:
            # Start from video's natural duration (if probed), else manifest duration
            natural_dur = vid.duration_sec if vid.duration_sec > 0 else clip.duration_sec
            effective_dur = natural_dur

            if trim_to_end and clip.duration_sec is not None and clip.duration_sec > 0:
                if natural_dur is None or clip.duration_sec < natural_dur - 0.02:
                    effective_dur = clip.duration_sec
                    trimmed = True
                elif natural_dur > 0 and clip.duration_sec > natural_dur + 0.15:
                    item_warn = (
                        f"Video ({natural_dur:.1f}s) is shorter than manifest window ({clip.duration_sec:.1f}s); full video will be placed."
                    )

            if prevent_overlap and next_start is not None and effective_dur is not None:
                max_gap = max(0.05, round(next_start - clip.start_sec, 3))
                if effective_dur > max_gap:
                    effective_dur = max_gap
                    clamped = True
                    item_warn = (
                        f"Clamped to {max_gap:.2f}s so it does not overlap clip #{matched_pairs[i + 1][0].id}."
                    )

            if method == "order_fallback":
                fallback_note = "Matched by folder order (filename did not match title/index); verify clip."
                item_warn = f"{fallback_note} {item_warn}".strip() if item_warn else fallback_note
        else:
            item_warn = f"No matching video file found for '{clip.filename or clip.title}'."

        if effective_dur is not None:
            effective_dur = round(max(0.05, effective_dur), 3)

        items.append(
            BrollMatchedItem(
                clip=clip,
                video=vid,
                match_method=method,
                effective_duration_sec=effective_dur,
                trimmed_to_window=trimmed,
                clamped_for_overlap=clamped,
                warning=item_warn,
            )
        )

    matched_count = sum(1 for it in items if it.video is not None)
    unmatched_count = len(items) - matched_count
    if unmatched_count > 0:
        warnings.append(
            f"{unmatched_count} of {len(items)} B-roll slots are unmatched. Assign videos manually or rename files with 01_, 02_ prefixes."
        )

    return BrollMatchResponse(
        total_clips=len(items),
        matched_count=matched_count,
        unmatched_count=unmatched_count,
        items=items,
        warnings=warnings,
    )
