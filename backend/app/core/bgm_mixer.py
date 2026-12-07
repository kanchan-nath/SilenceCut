"""Local BGM splicer, multi-cue scene stitcher, per-chunk loudness leveler, lookahead sidechain ducker, silence drops, vocal-pocket EQ, and WAV renderer."""

from __future__ import annotations

import math
import subprocess
from pathlib import Path

import numpy as np

from app.core.bgm_analyzer import (
    BGM_SAMPLE_RATE,
    read_stereo_wav_float32,
    write_stereo_wav,
)
from app.core.bgm_schemas import (
    BgmArrangementSegment,
    BgmMixSettings,
    BgmSceneCue,
    BgmSilenceDrop,
    BgmTimelineMarker,
)
from app.core.ffmpeg_io import resolve_ffmpeg_bin
from app.core.sfx_library import DEFAULT_DIALOGUE_LUFS, measure_integrated_lufs
from app.core.sfx_schemas import TimeInterval


def splice_arranged_bgm(
    stereo_pcm: np.ndarray,
    sr: int,
    segments: list[BgmArrangementSegment],
    timeline_duration_sec: float,
    intro_fade_sec: float = 0.25,
    outro_fade_sec: float = 1.8,
) -> np.ndarray:
    """Concatenate bar-aligned BGM segments with equal-power crossfades to exact timeline length."""
    raw = _splice_raw_segments(stereo_pcm, sr, segments, timeline_duration_sec)
    return _apply_intro_outro_fades(raw, sr, intro_fade_sec, outro_fade_sec)


def _splice_raw_segments(
    stereo_pcm: np.ndarray,
    sr: int,
    segments: list[BgmArrangementSegment],
    timeline_duration_sec: float,
) -> np.ndarray:
    """Concatenate segments with equal-power crossfades to exact timeline_duration_sec."""
    total_samples = max(1, int(round(timeline_duration_sec * sr)))
    if not segments or stereo_pcm.shape[0] == 0:
        return np.zeros((total_samples, 2), dtype=np.float32)

    out = np.zeros((total_samples, 2), dtype=np.float32)
    src_len = stereo_pcm.shape[0]

    for idx, seg in enumerate(segments):
        s0 = max(0, min(src_len - 1, int(round(seg.source_start_sec * sr))))
        s1 = max(s0 + 1, min(src_len, int(round(seg.source_end_sec * sr))))
        slice_audio = stereo_pcm[s0:s1].copy()

        t0 = max(0, int(round(seg.timeline_start_sec * sr)))
        if t0 >= total_samples:
            break
        take = min(slice_audio.shape[0], total_samples - t0)
        if take <= 0:
            continue
        slice_audio = slice_audio[:take]

        xfade_samples = min(
            int(round((seg.crossfade_ms / 1000.0) * sr)),
            take // 2,
            t0,
        )
        if idx > 0 and xfade_samples > 4:
            phase = np.linspace(0.0, 0.5 * math.pi, xfade_samples, dtype=np.float32)[:, None]
            fade_in = np.sin(phase)
            fade_out = np.cos(phase)
            out[t0 : t0 + xfade_samples] = (
                out[t0 : t0 + xfade_samples] * fade_out + slice_audio[:xfade_samples] * fade_in
            )
            if take > xfade_samples:
                out[t0 + xfade_samples : t0 + take] = slice_audio[xfade_samples:]
        else:
            out[t0 : t0 + take] = slice_audio

    return out


def splice_multicue_scenes(
    scene_audio_items: list[tuple[BgmSceneCue, np.ndarray, int]],
    timeline_duration_sec: float,
    sr: int = BGM_SAMPLE_RATE,
) -> np.ndarray:
    """Stitch multiple scene stereo PCM tracks onto the timeline with equal-power crossfades."""
    total_samples = max(1, int(round(timeline_duration_sec * sr)))
    out = np.zeros((total_samples, 2), dtype=np.float32)
    if not scene_audio_items:
        return out

    ordered = sorted(scene_audio_items, key=lambda item: (item[0].start_sec, item[0].index))

    for idx, (scene, pcm, item_sr) in enumerate(ordered):
        if pcm.size == 0:
            continue
        if pcm.ndim == 1:
            stereo = np.stack([pcm, pcm], axis=1).astype(np.float32)
        else:
            stereo = pcm[:, :2].astype(np.float32)

        if item_sr != sr and stereo.shape[0] > 1:
            new_len = max(1, int(round(stereo.shape[0] * (sr / float(item_sr)))))
            old_x = np.linspace(0.0, 1.0, stereo.shape[0], dtype=np.float32)
            new_x = np.linspace(0.0, 1.0, new_len, dtype=np.float32)
            stereo = np.stack(
                [np.interp(new_x, old_x, stereo[:, 0]), np.interp(new_x, old_x, stereo[:, 1])],
                axis=1,
            ).astype(np.float32)

        t0 = max(0, int(round(scene.start_sec * sr)))
        t1 = min(total_samples, int(round(scene.end_sec * sr)))
        if t1 <= t0:
            continue

        span = t1 - t0
        if stereo.shape[0] >= span:
            seg_audio = stereo[:span].copy()
        else:
            reps = int(math.ceil(span / float(stereo.shape[0])))
            seg_audio = np.tile(stereo, (reps, 1))[:span].copy()

        xfade_ms = 0 if (idx == 0 or scene.transition_in == "hard_cut") else scene.crossfade_ms
        xfade_samples = min(
            int(round((xfade_ms / 1000.0) * sr)),
            span // 2,
            t0,
        )

        if idx > 0 and xfade_samples > 4:
            phase = np.linspace(0.0, 0.5 * math.pi, xfade_samples, dtype=np.float32)[:, None]
            fade_in = np.sin(phase)
            fade_out = np.cos(phase)
            out[t0 : t0 + xfade_samples] = (
                out[t0 : t0 + xfade_samples] * fade_out + seg_audio[:xfade_samples] * fade_in
            )
            if span > xfade_samples:
                out[t0 + xfade_samples : t1] = seg_audio[xfade_samples:]
        else:
            out[t0:t1] = seg_audio

        if scene.transition_out == "silence_cut":
            cut_n = min(span // 3, int(round(0.18 * sr)))
            if cut_n > 4:
                ramp = np.linspace(0.0, 0.5 * math.pi, cut_n, dtype=np.float32)[:, None]
                out[t1 - cut_n : t1] *= np.cos(ramp)

    return out


def _apply_intro_outro_fades(
    stereo: np.ndarray,
    sr: int,
    intro_fade_sec: float,
    outro_fade_sec: float,
) -> np.ndarray:
    """Apply smooth raised-sine intro and cosine outro fades finishing on the final sample."""
    out = stereo.copy()
    total_samples = out.shape[0]
    intro_n = min(total_samples // 4, int(round(max(0.0, intro_fade_sec) * sr)))
    if intro_n > 4:
        ramp = np.linspace(0.0, 1.0, intro_n, dtype=np.float32)[:, None]
        out[:intro_n] *= np.sin(ramp * (0.5 * math.pi))

    outro_n = min(total_samples // 2, int(round(max(0.05, outro_fade_sec) * sr)))
    if outro_n > 4:
        ramp = np.linspace(0.0, 1.0, outro_n, dtype=np.float32)[:, None]
        out[total_samples - outro_n :] *= np.cos(ramp * (0.5 * math.pi))
    return out


def level_bgm_chunks(
    stereo: np.ndarray,
    sr: int,
    chunk_sec: float = 2.0,
    target_rms_dbfs: float = -18.0,
    max_boost_db: float = 14.0,
    max_cut_db: float = 14.0,
    ramp_ms: int = 250,
) -> np.ndarray:
    """Split BGM into uniform chunks and level every chunk to the exact same perceived volume."""
    n = stereo.shape[0]
    if n == 0:
        return stereo.copy()

    chunk_samples = max(int(0.5 * sr), int(round(chunk_sec * sr)))
    n_chunks = max(1, int(math.ceil(n / float(chunk_samples))))

    chunk_gains_db = np.zeros(n_chunks, dtype=np.float32)
    silence_floor_rms = 10.0 ** (-52.0 / 20.0)

    for ci in range(n_chunks):
        s0 = ci * chunk_samples
        s1 = min(n, s0 + chunk_samples)
        block = stereo[s0:s1]
        rms = float(np.sqrt(np.mean(block * block) + 1e-12))
        if rms < silence_floor_rms:
            chunk_gains_db[ci] = 0.0
        else:
            rms_db = 20.0 * math.log10(rms)
            delta = float(np.clip(target_rms_dbfs - rms_db, -max_cut_db, max_boost_db))
            chunk_gains_db[ci] = delta

    gain_db_curve = np.zeros(n, dtype=np.float32)
    half_ramp = min(chunk_samples // 3, int(round((ramp_ms / 1000.0) * sr * 0.5)))

    for ci in range(n_chunks):
        s0 = ci * chunk_samples
        s1 = min(n, s0 + chunk_samples)
        gain_db_curve[s0:s1] = chunk_gains_db[ci]

    if half_ramp > 4 and n_chunks > 1:
        for ci in range(1, n_chunks):
            boundary = ci * chunk_samples
            r0 = max(0, boundary - half_ramp)
            r1 = min(n, boundary + half_ramp)
            if r1 > r0 + 2:
                prev_g = float(chunk_gains_db[ci - 1])
                next_g = float(chunk_gains_db[ci])
                t = np.linspace(0.0, math.pi, r1 - r0, dtype=np.float32)
                w = 0.5 * (1.0 - np.cos(t))
                gain_db_curve[r0:r1] = prev_g * (1.0 - w) + next_g * w

    leveled = stereo * np.power(10.0, gain_db_curve / 20.0)[:, None]

    sub_block = max(1, int(round(0.20 * sr)))
    n_sub = max(1, int(math.ceil(n / float(sub_block))))
    sub_gain_db = np.zeros(n_sub, dtype=np.float32)
    threshold_db = target_rms_dbfs + 1.5
    ratio = 3.5

    for si in range(n_sub):
        b0 = si * sub_block
        b1 = min(n, b0 + sub_block)
        rms = float(np.sqrt(np.mean(leveled[b0:b1] ** 2) + 1e-12))
        if rms > silence_floor_rms:
            rms_db = 20.0 * math.log10(rms)
            if rms_db > threshold_db:
                excess = rms_db - threshold_db
                sub_gain_db[si] = -(excess - excess / ratio)
            elif rms_db < target_rms_dbfs - 2.0:
                deficit = (target_rms_dbfs - 2.0) - rms_db
                sub_gain_db[si] = min(4.0, deficit * 0.5)

    smooth_sub = np.zeros(n_sub, dtype=np.float32)
    cur = 0.0
    for si in range(n_sub):
        tgt = float(sub_gain_db[si])
        alpha = 0.65 if tgt < cur else 0.25
        cur += alpha * (tgt - cur)
        smooth_sub[si] = cur

    pos = np.linspace(0.0, float(n_sub - 1), n, dtype=np.float32)
    grid = np.arange(n_sub, dtype=np.float32)
    fine_gain = np.power(10.0, np.interp(pos, grid, smooth_sub) / 20.0).astype(np.float32)

    return (leveled * fine_gain[:, None]).astype(np.float32)


def _merge_short_speech_gaps(
    speech_intervals: list[TimeInterval],
    min_swell_gap_sec: float,
) -> list[tuple[float, float]]:
    """Bridge brief breath gaps shorter than min_swell_gap_sec to prevent distracting BGM pumping."""
    if not speech_intervals:
        return []
    ordered = sorted(speech_intervals, key=lambda iv: iv.start_sec)
    merged: list[list[float]] = [[ordered[0].start_sec, ordered[0].end_sec]]
    for iv in ordered[1:]:
        prev_end = merged[-1][1]
        if iv.start_sec - prev_end < min_swell_gap_sec:
            merged[-1][1] = max(prev_end, iv.end_sec)
        else:
            merged.append([iv.start_sec, iv.end_sec])
    return [(s, e) for s, e in merged]


def compute_ducking_envelope(
    num_samples: int,
    sr: int,
    speech_intervals: list[TimeInterval],
    sfx_timestamps_sec: list[float],
    settings: BgmMixSettings,
    silence_drops: list[BgmSilenceDrop] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute sample-accurate linear gain envelope and [0..1] speech blend mask."""
    block_sec = 0.01
    n_blocks = max(1, int(math.ceil((num_samples / float(sr)) / block_sec)))
    speech_mask = np.zeros(n_blocks, dtype=np.float32)

    min_gap_sec = max(0.0, settings.min_swell_gap_ms / 1000.0)
    merged_speech = _merge_short_speech_gaps(speech_intervals, min_gap_sec)

    lookahead_sec = settings.duck_lookahead_ms / 1000.0
    for s_sec, e_sec in merged_speech:
        b0 = max(0, int((s_sec - lookahead_sec) / block_sec))
        b1 = min(n_blocks, int(math.ceil(e_sec / block_sec)))
        if b1 > b0:
            speech_mask[b0:b1] = 1.0

    attack_sec = max(0.01, settings.duck_attack_ms / 1000.0)
    release_sec = max(0.05, settings.duck_release_ms / 1000.0)
    alpha_att = 1.0 - math.exp(-block_sec / attack_sec)
    alpha_rel = 1.0 - math.exp(-block_sec / release_sec)

    smooth_speech = np.zeros(n_blocks, dtype=np.float32)
    cur = 0.0
    for i in range(n_blocks):
        target = float(speech_mask[i])
        alpha = alpha_att if target > cur else alpha_rel
        cur += alpha * (target - cur)
        smooth_speech[i] = cur

    duck_db = -settings.duck_depth_db * smooth_speech

    if settings.sfx_duck_enabled and settings.sfx_duck_db > 0.0 and sfx_timestamps_sec:
        half_width_blocks = max(2, int(round(0.25 / block_sec)))
        for ts in sfx_timestamps_sec:
            center = int(round(ts / block_sec))
            b0 = max(0, center - half_width_blocks)
            b1 = min(n_blocks, center + half_width_blocks + 1)
            if b1 > b0:
                x = np.linspace(-math.pi, math.pi, b1 - b0, dtype=np.float32)
                dip = 0.5 * (1.0 + np.cos(x)) * settings.sfx_duck_db
                duck_db[b0:b1] -= dip

    linear_block_gain = np.power(10.0, duck_db / 20.0).astype(np.float32)

    block_positions = np.linspace(0.0, float(n_blocks - 1), num_samples, dtype=np.float32)
    grid = np.arange(n_blocks, dtype=np.float32)
    sample_gain = np.interp(block_positions, grid, linear_block_gain).astype(np.float32)
    sample_speech_blend = np.interp(block_positions, grid, smooth_speech).astype(np.float32)

    if silence_drops:
        drop_mask = np.ones(num_samples, dtype=np.float32)
        for drop in silence_drops:
            if drop.end_sec <= drop.start_sec:
                continue
            d0 = max(0, min(num_samples, int(round(drop.start_sec * sr))))
            d1 = max(d0, min(num_samples, int(round(drop.end_sec * sr))))
            if d1 <= d0:
                continue

            fade_out_n = max(4, int(round((drop.fade_out_ms / 1000.0) * sr)))
            fade_in_n = max(4, int(round((drop.fade_in_ms / 1000.0) * sr)))

            fo_start = max(0, d0 - fade_out_n)
            if d0 > fo_start:
                ramp_out = np.cos(np.linspace(0.0, 0.5 * math.pi, d0 - fo_start, dtype=np.float32))
                drop_mask[fo_start:d0] = np.minimum(drop_mask[fo_start:d0], ramp_out)

            drop_mask[d0:d1] = 0.0

            fi_end = min(num_samples, d1 + fade_in_n)
            if fi_end > d1:
                ramp_in = np.sin(np.linspace(0.0, 0.5 * math.pi, fi_end - d1, dtype=np.float32))
                drop_mask[d1:fi_end] = np.minimum(drop_mask[d1:fi_end], ramp_in)

        sample_gain *= drop_mask

    return sample_gain, sample_speech_blend


def _apply_vocal_pocket_eq_ffmpeg(
    in_wav: Path,
    out_wav: Path,
    vocal_pocket_db: float,
) -> Path | None:
    """Create a mid-scooped stereo stem via FFmpeg (40 Hz HPF + 1.8 kHz vocal pocket dip)."""
    try:
        ffmpeg_bin = resolve_ffmpeg_bin()
    except FileNotFoundError:
        return None

    filter_chain = f"highpass=f=40,equalizer=f=1800:t=q:w=1.0:g={vocal_pocket_db:.2f}"
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(in_wav),
        "-af",
        filter_chain,
        "-ac",
        "2",
        "-ar",
        str(BGM_SAMPLE_RATE),
        "-c:a",
        "pcm_s16le",
        "-f",
        "wav",
        str(out_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not out_wav.is_file():
        return None
    return out_wav


def _soft_peak_limit(stereo: np.ndarray, ceiling_dbtp: float = -1.5) -> np.ndarray:
    """Apply transparent soft ceiling limiting so rendered BGM never clips."""
    ceiling = 10.0 ** (ceiling_dbtp / 20.0)
    peak = float(np.max(np.abs(stereo))) if stereo.size else 0.0
    if peak <= ceiling or peak < 1e-9:
        return stereo
    return (ceiling * np.tanh(stereo / ceiling)).astype(np.float32)


def _render_preview_mix(
    dialogue_wav_path: Path,
    bgm_wav_path: Path,
    out_preview_path: Path,
) -> Path | None:
    """Mix dialogue + synced BGM via FFmpeg amix for instant browser auditioning."""
    try:
        ffmpeg_bin = resolve_ffmpeg_bin()
    except FileNotFoundError:
        return None

    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(dialogue_wav_path),
        "-i",
        str(bgm_wav_path),
        "-filter_complex",
        "[0:a]aformat=sample_rates=48000:channel_layouts=stereo[v];[1:a]aformat=sample_rates=48000:channel_layouts=stereo[b];[v][b]amix=inputs=2:duration=longest:dropout_transition=0:normalize=0,alimiter=limit=0.92[out]",
        "-map",
        "[out]",
        "-c:a",
        "pcm_s16le",
        "-f",
        "wav",
        str(out_preview_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not out_preview_path.is_file():
        return None
    return out_preview_path


def _finalize_bgm_mix(
    arranged_raw: np.ndarray,
    sr: int,
    out_root: Path,
    speech_intervals: list[TimeInterval],
    sfx_timestamps_sec: list[float],
    settings: BgmMixSettings,
    silence_drops: list[BgmSilenceDrop] | None = None,
    dialogue_wav_path: str | Path | None = None,
    dialogue_lufs: float | None = None,
    build_preview_mix: bool = True,
) -> dict[str, object]:
    """Shared mastering chain: chunk leveling, fades, LUFS match, ducking + silence drops, vocal-pocket EQ, limiter."""
    if dialogue_lufs is None:
        if dialogue_wav_path and Path(dialogue_wav_path).is_file():
            dialogue_lufs = measure_integrated_lufs(
                dialogue_wav_path,
                fallback_lufs=DEFAULT_DIALOGUE_LUFS,
            )
        else:
            dialogue_lufs = DEFAULT_DIALOGUE_LUFS

    leveled = arranged_raw
    if settings.chunk_leveling_enabled:
        leveled = level_bgm_chunks(
            stereo=leveled,
            sr=sr,
            chunk_sec=settings.chunk_sec,
            target_rms_dbfs=-18.0,
        )

    arranged = _apply_intro_outro_fades(
        leveled,
        sr=sr,
        intro_fade_sec=settings.intro_fade_sec,
        outro_fade_sec=settings.outro_fade_sec,
    )

    temp_arranged_wav = out_root / "_arranged_raw.wav"
    write_stereo_wav(temp_arranged_wav, arranged, sample_rate=sr, bit_depth=16)
    raw_bgm_lufs = measure_integrated_lufs(temp_arranged_wav, fallback_lufs=-18.0)

    target_pause_lufs = dialogue_lufs + settings.base_level_db
    static_gain_db = float(np.clip(target_pause_lufs - raw_bgm_lufs, -36.0, 12.0))
    static_gain_lin = 10.0 ** (static_gain_db / 20.0)

    gain_env, speech_blend = compute_ducking_envelope(
        num_samples=arranged.shape[0],
        sr=sr,
        speech_intervals=speech_intervals,
        sfx_timestamps_sec=sfx_timestamps_sec,
        settings=settings,
        silence_drops=silence_drops,
    )

    processed = arranged
    if settings.vocal_pocket_eq and settings.vocal_pocket_db < -0.1:
        scooped_wav = out_root / "_arranged_scooped.wav"
        eq_res = _apply_vocal_pocket_eq_ffmpeg(
            in_wav=temp_arranged_wav,
            out_wav=scooped_wav,
            vocal_pocket_db=settings.vocal_pocket_db,
        )
        if eq_res is not None:
            scooped_pcm, _ = read_stereo_wav_float32(eq_res)
            n = min(arranged.shape[0], scooped_pcm.shape[0])
            blend = speech_blend[:n, None]
            processed = arranged.copy()
            processed[:n] = arranged[:n] * (1.0 - blend) + scooped_pcm[:n] * blend
            scooped_wav.unlink(missing_ok=True)

    temp_arranged_wav.unlink(missing_ok=True)

    mixed = processed * (static_gain_lin * gain_env[:, None])
    mixed = _soft_peak_limit(mixed, ceiling_dbtp=-1.5)

    final_bgm_path = out_root / "SilenceCut_BGM_TrackA4.wav"
    write_stereo_wav(final_bgm_path, mixed, sample_rate=sr, bit_depth=24)
    final_bgm_lufs = measure_integrated_lufs(final_bgm_path, fallback_lufs=target_pause_lufs)

    preview_path_str: str | None = None
    if build_preview_mix and dialogue_wav_path and Path(dialogue_wav_path).is_file():
        preview_out = out_root / "preview_mix.wav"
        res_preview = _render_preview_mix(Path(dialogue_wav_path), final_bgm_path, preview_out)
        if res_preview is not None:
            preview_path_str = str(res_preview.resolve())

    return {
        "dialogue_lufs": round(float(dialogue_lufs), 2),
        "bgm_lufs": round(float(final_bgm_lufs), 2),
        "rendered_bgm_path": str(final_bgm_path.resolve()),
        "preview_mix_path": preview_path_str,
        "duration_sec": round(mixed.shape[0] / float(sr), 4),
    }


def render_synced_bgm(
    raw_wav_path: str | Path,
    out_dir: str | Path,
    segments: list[BgmArrangementSegment],
    timeline_duration_sec: float,
    speech_intervals: list[TimeInterval],
    sfx_timestamps_sec: list[float],
    settings: BgmMixSettings,
    dialogue_wav_path: str | Path | None = None,
    dialogue_lufs: float | None = None,
    build_preview_mix: bool = True,
) -> dict[str, object]:
    """Single-track Auto-BGM render path (100% backwards-compatible)."""
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    stereo, sr = read_stereo_wav_float32(raw_wav_path)
    arranged_raw = _splice_raw_segments(
        stereo_pcm=stereo,
        sr=sr,
        segments=segments,
        timeline_duration_sec=timeline_duration_sec,
    )
    return _finalize_bgm_mix(
        arranged_raw=arranged_raw,
        sr=sr,
        out_root=out_root,
        speech_intervals=speech_intervals,
        sfx_timestamps_sec=sfx_timestamps_sec,
        settings=settings,
        silence_drops=None,
        dialogue_wav_path=dialogue_wav_path,
        dialogue_lufs=dialogue_lufs,
        build_preview_mix=build_preview_mix,
    )


def render_multicue_bgm(
    scenes: list[BgmSceneCue],
    silence_drops: list[BgmSilenceDrop],
    out_dir: str | Path,
    timeline_duration_sec: float,
    speech_intervals: list[TimeInterval],
    sfx_timestamps_sec: list[float],
    settings: BgmMixSettings,
    timeline_fps: float = 24.0,
    dialogue_wav_path: str | Path | None = None,
    dialogue_lufs: float | None = None,
    build_preview_mix: bool = True,
) -> dict[str, object]:
    """Stitch multiple generated scene WAVs, apply silence drops & voice ducking, and export Track A4 WAV + markers."""
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)

    scene_items: list[tuple[BgmSceneCue, np.ndarray, int]] = []
    markers: list[BgmTimelineMarker] = []

    for scene in sorted(scenes, key=lambda s: (s.start_sec, s.index)):
        if not scene.audio_path or not Path(scene.audio_path).is_file():
            raise FileNotFoundError(f"Audio missing for scene '{scene.id}': {scene.audio_path}")
        pcm, sr = read_stereo_wav_float32(scene.audio_path)
        scene_items.append((scene, pcm, sr))
        markers.append(
            BgmTimelineMarker(
                timestamp_sec=round(scene.start_sec, 4),
                frame_offset=max(0, int(round(scene.start_sec * timeline_fps))),
                color="Purple",
                name=f"BGM: {scene.label}",
                note=f"{scene.mood} | {scene.bpm} BPM | {scene.musical_key}",
            )
        )

    for drop in silence_drops:
        markers.append(
            BgmTimelineMarker(
                timestamp_sec=round(drop.start_sec, 4),
                frame_offset=max(0, int(round(drop.start_sec * timeline_fps))),
                color="Red",
                name="BGM Silence Drop",
                note=drop.reason or "Pre-reveal silence drop",
            )
        )

    markers.sort(key=lambda m: m.timestamp_sec)

    stitched = splice_multicue_scenes(
        scene_audio_items=scene_items,
        timeline_duration_sec=timeline_duration_sec,
        sr=BGM_SAMPLE_RATE,
    )

    result = _finalize_bgm_mix(
        arranged_raw=stitched,
        sr=BGM_SAMPLE_RATE,
        out_root=out_root,
        speech_intervals=speech_intervals,
        sfx_timestamps_sec=sfx_timestamps_sec,
        settings=settings,
        silence_drops=silence_drops,
        dialogue_wav_path=dialogue_wav_path,
        dialogue_lufs=dialogue_lufs,
        build_preview_mix=build_preview_mix,
    )
    result["markers"] = markers
    result["scenes_rendered"] = len(scene_items)
    result["silence_drops_applied"] = len(silence_drops)
    return result
