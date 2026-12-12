"""Core engine for Step 19 (Auto Images): manifest parser, fast image scanner, 4-tier matcher, and FFmpeg pre-keyer."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import struct
import subprocess
from pathlib import Path
from typing import Any

from app.core.auto_images_schemas import (
    AutoImageAsset,
    AutoImageClipEntry,
    AutoImageFolderScanResponse,
    AutoImageManifestParseResponse,
    AutoImageMatchedItem,
    AutoImageMatchResponse,
    ImageMatchMethod,
)
from app.core.broll_engine import (
    _extract_index_key,
    _normalize_slug,
    parse_timestamp_to_seconds,
    seconds_to_srt,
    strip_json_fences,
)

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"}
MAX_STILL_DURATION_SEC = 5.0
DEFAULT_STILL_DURATION_SEC = 2.0
DEFAULT_CHROMA_KEY_HEX = "#00B140"

_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")


def normalize_chroma_hex(hex_color: str | None) -> str:
    """Normalize a hex color string to '#RRGGBB' (falling back to '#00B140')."""
    raw = (hex_color or "").strip()
    m = _HEX_RE.match(raw)
    if not m:
        return DEFAULT_CHROMA_KEY_HEX
    return f"#{m.group(1).upper()}"


def parse_hex_rgb(hex_color: str | None) -> tuple[float, float, float]:
    """Convert '#RRGGBB' into normalized 0.0..1.0 RGB floats for Resolve DeltaKeyer."""
    norm = normalize_chroma_hex(hex_color)
    r = int(norm[1:3], 16) / 255.0
    g = int(norm[3:5], 16) / 255.0
    b = int(norm[5:7], 16) / 255.0
    return (round(r, 4), round(g, 4), round(b, 4))


def read_image_dimensions(file_path: Path) -> tuple[int, int]:
    """Fast pure-Python image header reader for PNG, JPEG, and WebP (zero subprocess overhead)."""
    try:
        with file_path.open("rb") as f:
            header = f.read(32)
            if len(header) < 12:
                return (0, 0)

            # PNG: 8-byte signature + 4-byte length + 'IHDR' + width(4) + height(4)
            if header[:8] == b"\x89PNG\r\n\x1a\n" and len(header) >= 24:
                w, h = struct.unpack(">II", header[16:24])
                return (int(w), int(h))

            # WebP: RIFF....WEBP
            if header[:4] == b"RIFF" and header[8:12] == b"WEBP" and len(header) >= 30:
                chunk = header[12:16]
                if chunk == b"VP8X" and len(header) >= 30:
                    w = 1 + int.from_bytes(header[24:27], "little")
                    h = 1 + int.from_bytes(header[27:30], "little")
                    return (w, h)
                if chunk == b"VP8 " and len(header) >= 30:
                    w, h = struct.unpack("<HH", header[26:30])
                    return (w & 0x3FFF, h & 0x3FFF)
                if chunk == b"VP8L" and len(header) >= 25:
                    bits = struct.unpack("<I", header[21:25])[0]
                    w = (bits & 0x3FFF) + 1
                    h = ((bits >> 14) & 0x3FFF) + 1
                    return (w, h)

            # JPEG: scan SOF0..SOF3 markers
            if header[:2] == b"\xff\xd8":
                f.seek(2)
                while True:
                    byte = f.read(1)
                    if not byte:
                        break
                    if byte != b"\xff":
                        continue
                    marker = f.read(1)
                    while marker == b"\xff":
                        marker = f.read(1)
                    if not marker:
                        break
                    m_val = marker[0]
                    if m_val in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                        sof = f.read(7)
                        if len(sof) == 7:
                            h, w = struct.unpack(">HH", sof[3:7])
                            return (int(w), int(h))
                        break
                    if m_val in (0xD8, 0xD9, 0x01) or (0xD0 <= m_val <= 0xD7):
                        continue
                    seg_len_raw = f.read(2)
                    if len(seg_len_raw) < 2:
                        break
                    seg_len = struct.unpack(">H", seg_len_raw)[0]
                    if seg_len < 2:
                        break
                    f.seek(seg_len - 2, 1)
    except OSError:
        return (0, 0)
    return (0, 0)


def probe_image_asset(file_path: Path) -> AutoImageAsset:
    """Inspect a local image file for filename, size, and dimensions without spawning ffprobe."""
    resolved = file_path.resolve()
    size_kb = round(resolved.stat().st_size / 1024.0, 1) if resolved.is_file() else 0.0
    width, height = read_image_dimensions(resolved)
    return AutoImageAsset(
        filename=resolved.name,
        stem=resolved.stem,
        file_path=str(resolved),
        file_size_kb=size_kb,
        width=width,
        height=height,
    )


def parse_auto_images_manifest(raw_json: str) -> AutoImageManifestParseResponse:
    """Parse an Auto Images JSON manifest into normalized chronological entries."""
    cleaned = strip_json_fences(raw_json)
    if not cleaned:
        raise ValueError("JSON input is empty.")

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}") from exc

    detected_format = "custom"
    project_format: str | None = None
    chroma_key_hex: str | None = None
    raw_items: list[Any]

    if isinstance(parsed, list):
        detected_format = "image_array"
        raw_items = parsed
    elif isinstance(parsed, dict):
        project_format = str(parsed.get("project_format") or "").strip() or None
        raw_hex = str(parsed.get("chroma_key_hex") or "").strip()
        if raw_hex:
            chroma_key_hex = normalize_chroma_hex(raw_hex)
        if isinstance(parsed.get("clips"), list):
            detected_format = "greenscreen_overlay_clips"
            raw_items = parsed["clips"]
        elif isinstance(parsed.get("images"), list):
            detected_format = "silencecut_images"
            raw_items = parsed["images"]
        elif isinstance(parsed.get("items"), list):
            detected_format = "silencecut_items"
            raw_items = parsed["items"]
        else:
            raise ValueError(
                "JSON object must contain a 'clips', 'images', or 'items' array (or be a top-level JSON array)."
            )
    else:
        raise ValueError("JSON root must be an object or array of image entries.")

    if not raw_items:
        raise ValueError("No image entries found in JSON manifest.")

    clips: list[AutoImageClipEntry] = []
    warnings: list[str] = []

    for idx, item in enumerate(raw_items, start=1):
        if not isinstance(item, dict):
            raise ValueError(f"Entry #{idx} must be a JSON object.")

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
            raise ValueError(f"Entry #{idx} is missing a 'start_seconds', 'start', or 'start_srt' timestamp.")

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
                f"Image #{idx} has end ({end_sec:.2f}s) <= start ({start_sec:.2f}s); ignoring end timestamp."
            )
            end_sec = None

        if end_sec is None and dur_sec is not None and dur_sec > 0:
            end_sec = round(start_sec + dur_sec, 3)
        elif end_sec is not None:
            dur_sec = round(end_sec - start_sec, 3)

        raw_id = item.get("id")
        clip_id = int(raw_id) if isinstance(raw_id, int) and raw_id >= 1 else idx

        raw_filename = str(item.get("filename") or item.get("image") or item.get("file") or "").strip()
        raw_title = str(item.get("title") or item.get("label") or item.get("name") or "").strip()

        if not raw_title and raw_filename:
            raw_title = Path(raw_filename).stem
        elif not raw_title:
            raw_title = f"{clip_id:02d}_image"

        if not raw_filename:
            if Path(raw_title).suffix.lower() in IMAGE_EXTENSIONS:
                raw_filename = raw_title
                raw_title = Path(raw_title).stem
            else:
                raw_filename = f"{raw_title}.png"
        elif Path(raw_title).suffix.lower() in IMAGE_EXTENSIONS:
            raw_title = Path(raw_title).stem

        if dur_sec is not None and dur_sec > MAX_STILL_DURATION_SEC + 0.01:
            warnings.append(
                f"Image #{clip_id} ('{raw_title}') requests {dur_sec:.2f}s; capped at {MAX_STILL_DURATION_SEC:.1f}s max."
            )

        clips.append(
            AutoImageClipEntry(
                id=clip_id,
                title=raw_title,
                filename=raw_filename,
                start_sec=start_sec,
                end_sec=end_sec,
                duration_sec=dur_sec,
                start_srt=seconds_to_srt(start_sec),
                end_srt=seconds_to_srt(end_sec) if end_sec is not None else "",
                mode=str(item.get("mode") or "").strip(),
                style=str(item.get("style") or "").strip(),
                anim_preset=str(item.get("anim_preset") or "").strip(),
                spoken_cue=str(item.get("spoken_cue") or item.get("cue") or "").strip(),
                prompt=str(item.get("prompt") or "").strip(),
            )
        )

    clips.sort(key=lambda c: (c.start_sec, c.id))

    for i in range(len(clips) - 1):
        cur = clips[i]
        nxt = clips[i + 1]
        cur_end = cur.end_sec if cur.end_sec is not None else cur.start_sec + DEFAULT_STILL_DURATION_SEC
        if cur_end > nxt.start_sec + 0.01:
            warnings.append(
                f"Overlap detected: '{cur.title}' ends at {cur_end:.2f}s after '{nxt.title}' starts at {nxt.start_sec:.2f}s (clamped automatically)."
            )

    return AutoImageManifestParseResponse(
        detected_format=detected_format,
        project_format=project_format,
        chroma_key_hex=chroma_key_hex,
        total_clips=len(clips),
        clips=clips,
        warnings=warnings,
    )


def scan_auto_images_folder(folder_path: str) -> AutoImageFolderScanResponse:
    """Scan a local directory for image files (non-hidden) sorted naturally by filename."""
    cleaned = folder_path.strip().strip('"').strip("'")
    if not cleaned:
        raise ValueError("Folder path is required.")

    target = Path(cleaned).expanduser().resolve()
    if not target.exists():
        raise FileNotFoundError(f"Folder does not exist: {target}")
    if not target.is_dir():
        raise NotADirectoryError(f"Path is not a directory: {target}")

    image_files = [
        p
        for p in target.iterdir()
        if p.is_file()
        and not p.name.startswith(".")
        and p.suffix.lower() in IMAGE_EXTENSIONS
    ]
    image_files.sort(key=lambda p: p.name.lower())

    images = [probe_image_asset(p) for p in image_files]
    warnings: list[str] = []
    if not images:
        warnings.append(
            f"No image files ({', '.join(sorted(IMAGE_EXTENSIONS))}) found directly inside {target.name}."
        )

    return AutoImageFolderScanResponse(
        folder_path=str(target),
        source_type="local_folder",
        total_images=len(images),
        images=images,
        warnings=warnings,
    )


def match_auto_images(
    clips: list[AutoImageClipEntry],
    images: list[AutoImageAsset],
    *,
    allow_order_fallback: bool = False,
    max_duration_sec: float = MAX_STILL_DURATION_SEC,
    prevent_overlap: bool = True,
    manual_overrides: dict[str, str] | None = None,
) -> AutoImageMatchResponse:
    """Pair manifest image entries to local image files, enforcing <=5s cap and overlap clamping."""
    overrides = manual_overrides or {}
    hard_cap = max(0.2, min(MAX_STILL_DURATION_SEC, float(max_duration_sec)))
    sorted_clips = sorted(clips, key=lambda c: (c.start_sec, c.id))

    by_path: dict[str, AutoImageAsset] = {img.file_path: img for img in images}
    used_paths: set[str] = set()

    by_filename: dict[str, list[AutoImageAsset]] = {}
    by_slug: dict[str, list[AutoImageAsset]] = {}
    by_index: dict[tuple[int, str], list[AutoImageAsset]] = {}

    for img in images:
        by_filename.setdefault(img.filename.lower(), []).append(img)
        by_slug.setdefault(_normalize_slug(img.stem), []).append(img)
        idx_key = _extract_index_key(img.stem)
        if idx_key is not None:
            by_index.setdefault(idx_key, []).append(img)

    def _pick_unused(candidates: list[AutoImageAsset] | None) -> AutoImageAsset | None:
        if not candidates:
            return None
        for cand in candidates:
            if cand.file_path not in used_paths:
                used_paths.add(cand.file_path)
                return cand
        return None

    matched_pairs: list[tuple[AutoImageClipEntry, AutoImageAsset | None, ImageMatchMethod]] = []
    for clip in sorted_clips:
        override_path = overrides.get(str(clip.id))
        if override_path and override_path in by_path:
            chosen = by_path[override_path]
            used_paths.add(chosen.file_path)
            matched_pairs.append((clip, chosen, "manual"))
            continue

        chosen = _pick_unused(by_filename.get(clip.filename.lower())) if clip.filename else None
        if chosen:
            matched_pairs.append((clip, chosen, "exact_filename"))
            continue

        slug = _normalize_slug(clip.title)
        chosen = _pick_unused(by_slug.get(slug)) if slug else None
        if chosen:
            matched_pairs.append((clip, chosen, "slug"))
            continue

        clip_idx_key = _extract_index_key(clip.title) or _extract_index_key(clip.filename) or (clip.id, "")
        chosen = _pick_unused(by_index.get(clip_idx_key))
        if not chosen and clip_idx_key[1] == "":
            chosen = _pick_unused(by_index.get((clip.id, "")))
        if chosen:
            matched_pairs.append((clip, chosen, "index_prefix"))
            continue

        matched_pairs.append((clip, None, "unmatched"))

    if allow_order_fallback:
        remaining = [img for img in images if img.file_path not in used_paths]
        rem_iter = iter(remaining)
        for i, (clip, img, method) in enumerate(matched_pairs):
            if img is None:
                nxt = next(rem_iter, None)
                if nxt is not None:
                    used_paths.add(nxt.file_path)
                    matched_pairs[i] = (clip, nxt, "order_fallback")

    items: list[AutoImageMatchedItem] = []
    warnings: list[str] = []

    for i, (clip, img, method) in enumerate(matched_pairs):
        next_start = matched_pairs[i + 1][0].start_sec if i + 1 < len(matched_pairs) else None
        raw_dur = (
            clip.duration_sec
            if (clip.duration_sec is not None and clip.duration_sec > 0)
            else DEFAULT_STILL_DURATION_SEC
        )

        capped = False
        effective_dur = raw_dur
        item_warn: str | None = None

        if effective_dur > hard_cap + 0.001:
            effective_dur = hard_cap
            capped = True
            item_warn = f"Capped at {hard_cap:.1f}s max (manifest requested {raw_dur:.2f}s)."

        clamped = False
        if prevent_overlap and next_start is not None:
            max_gap = max(0.05, round(next_start - clip.start_sec, 3))
            if effective_dur > max_gap:
                effective_dur = max_gap
                clamped = True
                clamp_note = (
                    f"Clamped to {max_gap:.2f}s so it does not overlap image #{matched_pairs[i + 1][0].id}."
                )
                item_warn = f"{item_warn} {clamp_note}".strip() if item_warn else clamp_note

        if img is None:
            miss_note = f"No matching image file found for '{clip.filename or clip.title}'."
            item_warn = f"{miss_note} {item_warn}".strip() if item_warn else miss_note
        elif method == "order_fallback":
            fb_note = "Matched by folder order; verify image."
            item_warn = f"{fb_note} {item_warn}".strip() if item_warn else fb_note

        effective_dur = round(max(0.05, min(hard_cap, effective_dur)), 3)

        items.append(
            AutoImageMatchedItem(
                clip=clip,
                image=img,
                match_method=method,
                effective_duration_sec=effective_dur,
                capped_at_max=capped,
                clamped_for_overlap=clamped,
                warning=item_warn,
            )
        )

    matched_count = sum(1 for it in items if it.image is not None)
    unmatched_count = len(items) - matched_count
    if unmatched_count > 0:
        warnings.append(
            f"{unmatched_count} of {len(items)} image slots are unmatched. Check filenames or assign manually."
        )

    return AutoImageMatchResponse(
        total_clips=len(items),
        matched_count=matched_count,
        unmatched_count=unmatched_count,
        items=items,
        warnings=warnings,
    )


def prekey_image_to_transparent_png(
    source_path: Path,
    out_dir: Path,
    *,
    chroma_key_hex: str = DEFAULT_CHROMA_KEY_HEX,
    similarity: float = 0.22,
    blend: float = 0.08,
) -> Path:
    """Remove a solid green/blue screen background into a persistent transparent RGBA PNG via FFmpeg.

    Uses a content+settings hash cache so repeated previews or applies are instant and non-destructive.
    Always passes -nostdin and stdin=subprocess.DEVNULL to avoid SIGTTIN hangs on background uvicorn.
    """
    src = Path(source_path).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"Image file not found: {src}")

    norm_hex = normalize_chroma_hex(chroma_key_hex)
    sim = max(0.01, min(0.6, float(similarity)))
    bld = max(0.0, min(0.4, float(blend)))

    stat = src.stat()
    cache_key = f"{src}|{stat.st_mtime_ns}|{stat.st_size}|{norm_hex}|{sim:.3f}|{bld:.3f}"
    digest = hashlib.sha1(cache_key.encode("utf-8")).hexdigest()[:12]
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", src.stem).strip("._-") or "image"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{safe_stem}_keyed_{digest}.png"

    if out_path.is_file() and out_path.stat().st_size > 0:
        return out_path

    ffmpeg_bin = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    if not Path(ffmpeg_bin).exists():
        raise RuntimeError("FFmpeg binary not found. Install FFmpeg via Homebrew to pre-key green screen images.")

    r, g, b = parse_hex_rgb(norm_hex)
    vf_parts = [f"format=rgba", f"colorkey=0x{norm_hex[1:]}:{sim:.3f}:{bld:.3f}"]
    if g >= r and g >= b and g > 0.2:
        vf_parts.append("despill=type=green:mix=0.5:expand=0")
    elif b > g and b > r and b > 0.2:
        vf_parts.append("despill=type=blue:mix=0.5:expand=0")
    vf = ",".join(vf_parts)

    tmp_out = out_dir / f".tmp_{safe_stem}_{digest}.png"
    proc = subprocess.run(
        [
            ffmpeg_bin,
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(src),
            "-vf",
            vf,
            "-frames:v",
            "1",
            "-c:v",
            "png",
            str(tmp_out),
        ],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0 or not tmp_out.is_file() or tmp_out.stat().st_size == 0:
        tmp_out.unlink(missing_ok=True)
        err = (proc.stderr or "FFmpeg colorkey failed").strip()
        raise RuntimeError(f"Failed to key '{src.name}': {err}")

    tmp_out.replace(out_path)
    return out_path
