"""Lightweight FFmpeg + NumPy visual scene analyzer for Auto-SFX planning (zero OpenCV dependency).

Streams downscaled 160x90 grayscale frames from FFmpeg and classifies visual events:
- ``impact_flash`` -> ``hit`` (sudden full-frame brightness/contrast spike)
- ``scene_cut``    -> ``whoosh`` (full-frame scene switch / B-roll transition)
- ``ui_popup``     -> ``ui`` / ``pop`` (localized overlay, text card, or UI element change on a steady background)
- ``zoom_motion``  -> ``riser`` (sustained multi-frame camera/screen motion)
"""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterable
from pathlib import Path

import numpy as np

from app.core.ffmpeg_io import resolve_ffmpeg_bin
from app.core.sfx_schemas import TimeInterval, VisualCue

_PTS_TIME_RE = re.compile(r"pts_time:([0-9]+(?:\.[0-9]+)?)")

PROXY_WIDTH = 160
PROXY_HEIGHT = 90
GRID_ROWS = 6
GRID_COLS = 8


def parse_showinfo_scene_timestamps(
    stderr_text: str,
    min_gap_sec: float = 1.0,
    default_score: float = 0.5,
) -> list[VisualCue]:
    """Parse FFmpeg showinfo pts_time values into deduplicated VisualCue entries."""
    cues: list[VisualCue] = []
    last_ts = -1e9
    for line in stderr_text.splitlines():
        if "showinfo" not in line or "pts_time:" not in line:
            continue
        match = _PTS_TIME_RE.search(line)
        if not match:
            continue
        ts = round(float(match.group(1)), 3)
        if ts < 0.05:
            continue
        if ts - last_ts < min_gap_sec:
            continue
        cues.append(
            VisualCue(
                timestamp_sec=ts,
                score=default_score,
                kind="scene_cut",
                suggested_category="whoosh",
                reason="Visual scene transition",
            )
        )
        last_ts = ts
    return cues


def _edge_strength(frame: np.ndarray) -> float:
    """Compute mean horizontal + vertical gradient magnitude on a normalized [0, 1] frame."""
    gx = np.abs(np.diff(frame, axis=1)).mean()
    gy = np.abs(np.diff(frame, axis=0)).mean()
    return float(0.5 * (gx + gy))


def _block_diff_stats(diff: np.ndarray) -> tuple[float, float, float]:
    """Divide a 2D diff frame into a 6x8 grid and return (active_frac, quiet_frac, max_block_mean)."""
    h, w = diff.shape
    crop_h = (h // GRID_ROWS) * GRID_ROWS
    crop_w = (w // GRID_COLS) * GRID_COLS
    trimmed = diff[:crop_h, :crop_w]
    blocks = trimmed.reshape(GRID_ROWS, crop_h // GRID_ROWS, GRID_COLS, crop_w // GRID_COLS)
    block_means = blocks.mean(axis=(1, 3))
    total_blocks = float(GRID_ROWS * GRID_COLS)
    active_frac = float(np.sum(block_means > 0.08)) / total_blocks
    quiet_frac = float(np.sum(block_means < 0.025)) / total_blocks
    max_block_mean = float(block_means.max())
    return active_frac, quiet_frac, max_block_mean


def classify_frame_sequence(
    frames: Iterable[np.ndarray],
    sample_fps: float = 4.0,
    scene_threshold: float = 0.30,
    min_gap_sec: float = 1.0,
) -> list[VisualCue]:
    """Classify a stream of normalized [0, 1] float32 grayscale frames into VisualCues.

    Each frame is compared only against the previous frame so memory stays O(1).
    """
    fps = max(0.5, float(sample_fps))
    cues: list[VisualCue] = []
    prev: np.ndarray | None = None
    prev_edge: float = 0.0
    last_ts = -1e9
    sustained_motion_streak = 0

    flash_luma_thresh = max(0.18, scene_threshold * 0.65)
    cut_mad_thresh = max(0.08, scene_threshold * 0.50)
    popup_block_thresh = max(0.14, scene_threshold * 0.48)

    for idx, raw_frame in enumerate(frames):
        curr = raw_frame.astype(np.float32, copy=False)
        if curr.max(initial=0.0) > 1.0:
            curr = curr / 255.0

        curr_edge = _edge_strength(curr)
        if prev is None:
            prev = curr
            prev_edge = curr_edge
            continue

        ts = round(idx / fps, 3)
        diff = np.abs(curr - prev)
        mean_abs_diff = float(diff.mean())
        changed_ratio = float(np.mean(diff > 0.12))
        luma_delta = abs(float(curr.mean()) - float(prev.mean()))
        edge_delta = curr_edge - prev_edge
        active_block_frac, quiet_block_frac, max_block_diff = _block_diff_stats(diff)

        candidate: VisualCue | None = None

        # 1. Sudden brightness / contrast flash -> hit
        if luma_delta >= flash_luma_thresh and changed_ratio >= 0.45:
            sustained_motion_streak = 0
            score = min(1.0, max(0.45, luma_delta * 2.0))
            candidate = VisualCue(
                timestamp_sec=ts,
                score=round(score, 3),
                kind="impact_flash",
                suggested_category="hit",
                reason=f"Visual flash / impact shift (Δluma {luma_delta:.2f})",
            )

        # 2. Full-frame scene cut / B-roll transition -> whoosh
        elif (
            mean_abs_diff >= cut_mad_thresh
            and changed_ratio >= 0.38
            and active_block_frac >= 0.45
        ):
            sustained_motion_streak = 0
            score = min(1.0, max(0.40, mean_abs_diff * 2.2))
            candidate = VisualCue(
                timestamp_sec=ts,
                score=round(score, 3),
                kind="scene_cut",
                suggested_category="whoosh",
                reason=f"Visual scene transition (diff {mean_abs_diff:.2f})",
            )

        # 3. Localized overlay / UI popup / text reveal on a mostly static screen -> ui or pop
        elif (
            0.015 <= changed_ratio <= 0.34
            and 0.02 <= active_block_frac <= 0.34
            and quiet_block_frac >= 0.55
            and max_block_diff >= popup_block_thresh
        ):
            sustained_motion_streak = 0
            is_crisp_ui = edge_delta >= 0.008
            category = "ui" if is_crisp_ui else "pop"
            score = min(1.0, max(0.35, max_block_diff * 1.8))
            label = "UI / text overlay appeared" if is_crisp_ui else "Localized visual pop-in"
            candidate = VisualCue(
                timestamp_sec=ts,
                score=round(score, 3),
                kind="ui_popup",
                suggested_category=category,
                reason=f"{label} ({int(round(changed_ratio * 100))}% area)",
            )

        # 4. Sustained camera zoom / screen scroll motion -> riser
        elif mean_abs_diff >= 0.055 and (active_block_frac >= 0.35 or quiet_block_frac <= 0.35):
            sustained_motion_streak += 1
            if sustained_motion_streak >= 3:
                score = min(1.0, max(0.35, mean_abs_diff * 3.0))
                candidate = VisualCue(
                    timestamp_sec=ts,
                    score=round(score, 3),
                    kind="zoom_motion",
                    suggested_category="riser",
                    reason="Sustained visual motion / zoom",
                )
        else:
            sustained_motion_streak = 0

        if candidate is not None and ts >= 0.05 and (ts - last_ts) >= min_gap_sec:
            cues.append(candidate)
            last_ts = ts
            if candidate.kind == "zoom_motion":
                sustained_motion_streak = 0

        prev = curr
        prev_edge = curr_edge

    return cues


def _iter_ffmpeg_gray_frames(
    video_path: Path,
    sample_fps: float,
    width: int = PROXY_WIDTH,
    height: int = PROXY_HEIGHT,
) -> Iterable[np.ndarray]:
    """Stream downscaled grayscale frames from FFmpeg stdout as float32 arrays."""
    vf = f"fps={sample_fps:.2f},scale={width}:{height}:flags=fast_bilinear,format=gray"
    cmd = [
        resolve_ffmpeg_bin(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(video_path),
        "-an",
        "-vf",
        vf,
        "-f",
        "rawvideo",
        "-pix_fmt",
        "gray",
        "pipe:1",
    ]
    frame_bytes = width * height
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert proc.stdout is not None
    assert proc.stderr is not None
    try:
        while True:
            chunk = proc.stdout.read(frame_bytes)
            if len(chunk) < frame_bytes:
                break
            yield np.frombuffer(chunk, dtype=np.uint8).reshape((height, width))
    finally:
        stderr_data = proc.stderr.read().decode("utf-8", errors="replace").strip()
        proc.stdout.close()
        proc.stderr.close()
        ret = proc.wait()
        if ret != 0:
            raise RuntimeError(f"ffmpeg visual cue analysis failed ({ret}): {stderr_data}")


def detect_visual_scene_cuts(
    video_path: str | Path,
    scene_threshold: float = 0.30,
    min_gap_sec: float = 1.0,
    sample_fps: float = 4.0,
) -> list[VisualCue]:
    """Detect and classify visual cues (cuts, UI popups, flashes, motion) via FFmpeg + NumPy.

    Streams 160x90 grayscale frames at 4 fps so detection stays fast and constant-RAM (<5 MB)
    on Apple Silicon M2 without requiring OpenCV or any vision LLM.
    """
    src = Path(video_path)
    if not src.is_file():
        raise FileNotFoundError(f"Video file not found: {src}")

    return classify_frame_sequence(
        frames=_iter_ffmpeg_gray_frames(src, sample_fps=sample_fps),
        sample_fps=sample_fps,
        scene_threshold=scene_threshold,
        min_gap_sec=min_gap_sec,
    )


def remap_visual_cues_to_timeline(
    cues: list[VisualCue],
    kept_segments: list[TimeInterval],
    min_gap_sec: float = 1.0,
) -> list[VisualCue]:
    """Remap raw source-video visual cues onto the post-SilenceCut timeline clock.

    Cues that fall inside removed silence gaps are dropped. Surviving cues retain
    their original source timestamp in ``source_timestamp_sec`` and are deduplicated
    by ``min_gap_sec`` on the new timeline clock.
    """
    if not cues or not kept_segments:
        return cues

    ordered_segs = sorted(kept_segments, key=lambda s: s.start_sec)
    remapped: list[VisualCue] = []
    last_tl_ts = -1e9

    for cue in sorted(cues, key=lambda c: c.timestamp_sec):
        src_ts = cue.timestamp_sec
        cursor = 0.0
        mapped_ts: float | None = None

        for seg in ordered_segs:
            seg_dur = max(0.0, seg.end_sec - seg.start_sec)
            if seg.start_sec <= src_ts <= seg.end_sec:
                mapped_ts = round(cursor + (src_ts - seg.start_sec), 3)
                break
            cursor += seg_dur

        if mapped_ts is None:
            continue
        if mapped_ts - last_tl_ts < min_gap_sec:
            continue

        remapped.append(
            cue.model_copy(
                update={
                    "timestamp_sec": mapped_ts,
                    "source_timestamp_sec": src_ts,
                }
            )
        )
        last_tl_ts = mapped_ts

    return remapped


def summarize_visual_cues_by_kind(cues: Iterable[VisualCue]) -> dict[str, int]:
    """Count detected visual cues grouped by kind."""
    counts: dict[str, int] = {}
    for cue in cues:
        counts[cue.kind] = counts.get(cue.kind, 0) + 1
    return counts


def extract_keyframe_jpeg(
    video_path: str | Path,
    timestamp_sec: float,
    out_jpeg_path: str | Path,
    width: int = 480,
) -> Path:
    """Extract a single lightweight JPEG frame at timestamp_sec for optional multimodal LLM use."""
    src = Path(video_path)
    if not src.is_file():
        raise FileNotFoundError(f"Video file not found: {src}")

    out = Path(out_jpeg_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        resolve_ffmpeg_bin(),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{max(0.0, timestamp_sec):.3f}",
        "-i",
        str(src),
        "-frames:v",
        "1",
        "-vf",
        f"scale={width}:-2",
        "-q:v",
        "4",
        str(out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg keyframe extraction failed: {proc.stderr.strip()}")
    return out
