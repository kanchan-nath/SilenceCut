"""Beat-quantized BGM peak-to-voiceover arranger and timeline curve predictor."""

from __future__ import annotations

import math

import numpy as np

from app.core.bgm_analyzer import ANALYSIS_HOP_SEC, BgmAnalysisResult
from app.core.bgm_schemas import (
    BgmAnchorInput,
    BgmArrangementSegment,
    BgmMixSettings,
    BgmPreset,
    BgmSection,
    BgmSyncAnchor,
    BgmTimelineMarker,
)
from app.core.sfx_schemas import TimeInterval

PRESET_DEFAULTS: dict[BgmPreset, dict[str, object]] = {
    "clean_commentary": {
        "base_level_db": -17.0,
        "duck_depth_db": 5.5,
        "duck_attack_ms": 65,
        "duck_release_ms": 550,
        "duck_lookahead_ms": 80,
        "chunk_leveling_enabled": True,
        "chunk_sec": 2.0,
        "vocal_pocket_eq": True,
        "vocal_pocket_db": -4.5,
        "sfx_duck_enabled": True,
        "sfx_duck_db": 3.0,
        "peak_sync_enabled": True,
        "outro_fade_sec": 2.0,
    },
    "dynamic_youtube": {
        "base_level_db": -16.0,
        "duck_depth_db": 6.0,
        "duck_attack_ms": 60,
        "duck_release_ms": 500,
        "duck_lookahead_ms": 80,
        "chunk_leveling_enabled": True,
        "chunk_sec": 2.0,
        "vocal_pocket_eq": True,
        "vocal_pocket_db": -4.5,
        "sfx_duck_enabled": True,
        "sfx_duck_db": 3.0,
        "peak_sync_enabled": True,
        "outro_fade_sec": 1.8,
    },
    "high_energy_shorts": {
        "base_level_db": -14.0,
        "duck_depth_db": 5.5,
        "duck_attack_ms": 45,
        "duck_release_ms": 360,
        "duck_lookahead_ms": 70,
        "chunk_leveling_enabled": True,
        "chunk_sec": 1.5,
        "vocal_pocket_eq": True,
        "vocal_pocket_db": -4.0,
        "sfx_duck_enabled": True,
        "sfx_duck_db": 2.5,
        "peak_sync_enabled": True,
        "outro_fade_sec": 1.2,
    },
    "flat_lofi": {
        "base_level_db": -17.5,
        "duck_depth_db": 4.5,
        "duck_attack_ms": 90,
        "duck_release_ms": 650,
        "duck_lookahead_ms": 90,
        "chunk_leveling_enabled": True,
        "chunk_sec": 2.5,
        "vocal_pocket_eq": True,
        "vocal_pocket_db": -3.5,
        "sfx_duck_enabled": True,
        "sfx_duck_db": 2.0,
        "peak_sync_enabled": False,
        "outro_fade_sec": 2.0,
    },
}


def detect_video_anchors(
    timeline_duration_sec: float,
    speech_intervals: list[TimeInterval],
    sfx_timestamps_sec: list[float],
    manual_anchors: list[BgmAnchorInput],
) -> list[BgmAnchorInput]:
    """Identify key video moments (hook payoff, B-roll gaps, SFX hits, manual pins) for music peaks."""
    anchors: list[BgmAnchorInput] = []

    # 1. User-pinned manual anchors always get highest priority
    for m in manual_anchors:
        if 0.5 <= m.timestamp_sec < timeline_duration_sec - 0.5:
            anchors.append(
                BgmAnchorInput(
                    timestamp_sec=round(m.timestamp_sec, 3),
                    kind="manual_peak",
                    label=m.label or "Pinned Peak",
                    priority=5,
                )
            )

    # 2. Speech gaps >= 1.5s indicate B-roll / demo reveals / breath moments
    sorted_speech = sorted(speech_intervals, key=lambda s: s.start_sec)
    for idx in range(len(sorted_speech) - 1):
        gap_start = sorted_speech[idx].end_sec
        gap_end = sorted_speech[idx + 1].start_sec
        if gap_end - gap_start >= 1.5 and 1.5 <= gap_start < timeline_duration_sec - 1.5:
            is_hook = gap_start <= 12.0
            anchors.append(
                BgmAnchorInput(
                    timestamp_sec=round(gap_start, 3),
                    kind="hook" if is_hook else "broll_gap",
                    label="Hook Payoff" if is_hook else "B-Roll / Visual Reveal",
                    priority=4 if is_hook else 3,
                )
            )

    # 3. Tab 3 SFX hits (great drop/transition targets)
    for ts in sorted(sfx_timestamps_sec):
        if 1.5 <= ts < timeline_duration_sec - 1.5:
            is_hook = ts <= 10.0
            anchors.append(
                BgmAnchorInput(
                    timestamp_sec=round(ts, 3),
                    kind="hook" if is_hook else "sfx_hit",
                    label="Hook SFX Drop" if is_hook else "SFX Transition Hit",
                    priority=4 if is_hook else 2,
                )
            )

    # Deduplicate anchors within 4.0 seconds (keep highest priority)
    anchors.sort(key=lambda a: (-a.priority, a.timestamp_sec))
    selected: list[BgmAnchorInput] = []
    for cand in anchors:
        if all(abs(cand.timestamp_sec - existing.timestamp_sec) >= 4.0 for existing in selected):
            selected.append(cand)

    selected.sort(key=lambda a: a.timestamp_sec)
    return selected


def _pick_best_section(
    sections: list[BgmSection],
    preferred_kinds: tuple[str, ...],
) -> BgmSection:
    """Return the longest/strongest section matching preferred_kinds, falling back to sections[0]."""
    for kind in preferred_kinds:
        matches = [s for s in sections if s.kind == kind and (s.end_sec - s.start_sec) >= 1.0]
        if matches:
            if kind == "peak":
                return max(matches, key=lambda s: (s.avg_energy, s.end_sec - s.start_sec))
            return max(matches, key=lambda s: s.end_sec - s.start_sec)
    return sections[0]


def _snap_duration_to_bars(desired_sec: float, bar_dur_sec: float) -> float:
    """Quantize a slice duration to whole bars (minimum 1 bar) for seamless looping."""
    bars = max(1, int(round(desired_sec / max(bar_dur_sec, 0.5))))
    return round(bars * bar_dur_sec, 4)


def _sample_timeline_energy_curve(
    analysis: BgmAnalysisResult,
    segments: list[BgmArrangementSegment],
    timeline_duration_sec: float,
    hop_sec: float = ANALYSIS_HOP_SEC,
) -> list[float]:
    """Map the source BGM energy curve onto the arranged timeline clock."""
    n_bins = max(1, int(math.ceil(timeline_duration_sec / hop_sec)))
    src_curve = np.array(analysis.energy_curve, dtype=np.float32)
    src_hop = max(analysis.energy_hop_sec, 1e-3)
    out = np.zeros(n_bins, dtype=np.float32)

    for seg in segments:
        t_idx_start = max(0, int(seg.timeline_start_sec / hop_sec))
        t_idx_end = min(n_bins, int(math.ceil(seg.timeline_end_sec / hop_sec)))
        for bi in range(t_idx_start, t_idx_end):
            t_sec = bi * hop_sec
            offset_in_seg = max(0.0, t_sec - seg.timeline_start_sec)
            src_sec = min(seg.source_end_sec, seg.source_start_sec + offset_in_seg)
            src_idx = min(src_curve.size - 1, max(0, int(src_sec / src_hop)))
            out[bi] = src_curve[src_idx]

    return [round(float(v), 4) for v in out]


def _predict_duck_gain_curve(
    timeline_duration_sec: float,
    speech_intervals: list[TimeInterval],
    sfx_timestamps_sec: list[float],
    settings: BgmMixSettings,
    hop_sec: float = ANALYSIS_HOP_SEC,
) -> list[float]:
    """Compute a coarse gain curve (in dB relative to dialogue) for the frontend canvas."""
    n_bins = max(1, int(math.ceil(timeline_duration_sec / hop_sec)))
    gains = np.full(n_bins, settings.base_level_db, dtype=np.float32)
    lookahead_sec = settings.duck_lookahead_ms / 1000.0

    for iv in speech_intervals:
        s_idx = max(0, int((iv.start_sec - lookahead_sec) / hop_sec))
        e_idx = min(n_bins, int(math.ceil(iv.end_sec / hop_sec)))
        gains[s_idx:e_idx] = settings.base_level_db - settings.duck_depth_db

    if settings.sfx_duck_enabled and settings.sfx_duck_db > 0:
        for ts in sfx_timestamps_sec:
            s_idx = max(0, int((ts - 0.25) / hop_sec))
            e_idx = min(n_bins, int(math.ceil((ts + 0.25) / hop_sec)))
            gains[s_idx:e_idx] -= settings.sfx_duck_db

    # Mild visual smoothing
    if gains.size >= 3:
        kernel = np.array([0.2, 0.6, 0.2], dtype=np.float32)
        gains = np.convolve(gains, kernel, mode="same")

    return [round(float(v), 2) for v in gains]


def plan_bgm_arrangement(
    analysis: BgmAnalysisResult,
    timeline_duration_sec: float,
    speech_intervals: list[TimeInterval],
    sfx_timestamps_sec: list[float],
    manual_anchors: list[BgmAnchorInput],
    settings: BgmMixSettings,
    timeline_fps: float = 24.0,
) -> tuple[
    list[BgmArrangementSegment],
    list[BgmSyncAnchor],
    list[float],
    list[float],
    list[BgmTimelineMarker],
]:
    """Build a beat-quantized BGM arrangement that aligns peaks with video moments and calm bars with speech."""
    bar_dur = (60.0 / max(analysis.bpm, 60.0)) * 4.0
    sections = analysis.sections
    segments: list[BgmArrangementSegment] = []
    sync_anchors: list[BgmSyncAnchor] = []
    markers: list[BgmTimelineMarker] = []

    peak_sections = [s for s in sections if s.kind == "peak" and (s.end_sec - s.start_sec) >= 1.0]
    calm_section = _pick_best_section(sections, ("non_peak", "build", "outro"))
    peak_section = _pick_best_section(sections, ("peak", "build", "non_peak"))

    # Flat / non-peak-sync mode OR track has no distinct peaks: straight play + beat-matched loop if needed
    if not settings.peak_sync_enabled or settings.preset == "flat_lofi" or not peak_sections:
        cursor = 0.0
        loop_end = analysis.bars_sec[-1] if len(analysis.bars_sec) >= 2 else analysis.duration_sec
        loop_end = max(1.0, min(analysis.duration_sec, loop_end))
        while cursor < timeline_duration_sec - 0.02:
            remaining = timeline_duration_sec - cursor
            chunk = min(loop_end, remaining)
            if chunk < 0.05:
                break
            segments.append(
                BgmArrangementSegment(
                    index=len(segments),
                    source_start_sec=0.0,
                    source_end_sec=round(chunk, 4),
                    timeline_start_sec=round(cursor, 4),
                    timeline_end_sec=round(cursor + chunk, 4),
                    section_kind="non_peak",
                    crossfade_ms=40 if segments else 0,
                    reason="Continuous groove (looped on bar boundary)" if segments else "Continuous groove",
                )
            )
            cursor += chunk
    else:
        anchors = detect_video_anchors(
            timeline_duration_sec=timeline_duration_sec,
            speech_intervals=speech_intervals,
            sfx_timestamps_sec=sfx_timestamps_sec,
            manual_anchors=manual_anchors,
        )
        cursor = 0.0

        def _append_section_fill(
            sec: BgmSection,
            target_dur: float,
            reason: str,
        ) -> None:
            nonlocal cursor
            sec_dur = max(0.5, sec.end_sec - sec.start_sec)
            filled = 0.0
            while filled < target_dur - 0.02 and cursor < timeline_duration_sec - 0.02:
                need = min(target_dur - filled, timeline_duration_sec - cursor)
                take = min(sec_dur, need)
                if take < 0.05:
                    break
                segments.append(
                    BgmArrangementSegment(
                        index=len(segments),
                        source_start_sec=round(sec.start_sec, 4),
                        source_end_sec=round(sec.start_sec + take, 4),
                        timeline_start_sec=round(cursor, 4),
                        timeline_end_sec=round(cursor + take, 4),
                        section_kind=sec.kind,
                        crossfade_ms=40 if segments else 0,
                        reason=reason,
                    )
                )
                cursor += take
                filled += take

        # Place calm intro/speech bed up to each anchor, then trigger a peak section on the anchor
        for anchor in anchors:
            if anchor.timestamp_sec <= cursor + 0.5 or anchor.timestamp_sec >= timeline_duration_sec - 0.5:
                continue

            gap_to_anchor = anchor.timestamp_sec - cursor
            if gap_to_anchor >= 0.4:
                _append_section_fill(
                    calm_section,
                    gap_to_anchor,
                    reason="Non-peak bed under voiceover",
                )

            actual_peak_start = cursor
            peak_span = min(
                _snap_duration_to_bars(min(8.0, peak_section.end_sec - peak_section.start_sec), bar_dur),
                timeline_duration_sec - cursor,
            )
            if peak_span >= 0.5:
                _append_section_fill(
                    peak_section,
                    peak_span,
                    reason=f"Peak aligned to {anchor.label or anchor.kind}",
                )
                sync_anchors.append(
                    BgmSyncAnchor(
                        timeline_sec=round(actual_peak_start, 4),
                        bgm_source_sec=round(peak_section.start_sec, 4),
                        anchor_kind=anchor.kind,
                        label=anchor.label or anchor.kind,
                        error_ms=round((actual_peak_start - anchor.timestamp_sec) * 1000.0, 1),
                    )
                )

        # Fill any remaining timeline tail with calm non-peak bed
        if cursor < timeline_duration_sec - 0.02:
            _append_section_fill(
                calm_section,
                timeline_duration_sec - cursor,
                reason="Non-peak bed to outro",
            )

    # Build Resolve section transition markers
    prev_kind: str | None = None
    for seg in segments:
        if seg.section_kind != prev_kind:
            label = "BGM Peak / Drop" if seg.section_kind == "peak" else f"BGM {seg.section_kind.replace('_', ' ').title()}"
            markers.append(
                BgmTimelineMarker(
                    timestamp_sec=seg.timeline_start_sec,
                    frame_offset=max(0, int(round(seg.timeline_start_sec * timeline_fps))),
                    color="Purple" if seg.section_kind == "peak" else "Blue",
                    name=label,
                    note=seg.reason,
                )
            )
            prev_kind = seg.section_kind

    energy_tl = _sample_timeline_energy_curve(analysis, segments, timeline_duration_sec)
    duck_curve = _predict_duck_gain_curve(
        timeline_duration_sec=timeline_duration_sec,
        speech_intervals=speech_intervals,
        sfx_timestamps_sec=sfx_timestamps_sec,
        settings=settings,
    )

    return segments, sync_anchors, energy_tl, duck_curve, markers
