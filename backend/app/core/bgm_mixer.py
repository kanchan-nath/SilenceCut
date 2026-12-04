"""Local BGM splicer, lookahead sidechain ducker, speech-gated vocal-pocket EQ, and WAV renderer."""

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
from app.core.bgm_schemas import BgmArrangementSegment, BgmMixSettings
from app.core.ffmpeg_io import resolve_ffmpeg_bin
from app.core.sfx_library import DEFAULT_DIALOGUE_LUFS, measure_integrated_lufs
from app.core.sfx_schemas import TimeInterval


def splice_arranged_bgm(
    stereo_pcm: np.ndarray,
    sr: int,
    segments: list[BgmArrangementSegment],
    timeline_duration_sec: float,
    intro_fade_sec: float = 0.25,
    outro_fade_sec: float = 2.0,
) -> np.ndarray:
    """Concatenate bar-aligned BGM segments with equal-power crossfades and smooth intro/outro fades."""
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

        # Equal-power crossfade at segment boundary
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

    # Smooth intro fade
    intro_n = min(total_samples // 4, int(round(max(0.0, intro_fade_sec) * sr)))
    if intro_n > 4:
        ramp = np.linspace(0.0, 1.0, intro_n, dtype=np.float32)[:, None]
        out[:intro_n] *= np.sin(ramp * (0.5 * math.pi))

    # Smooth outro fade
    outro_n = min(total_samples // 2, int(round(max(0.05, outro_fade_sec) * sr)))
    if outro_n > 4:
        ramp = np.linspace(0.0, 1.0, outro_n, dtype=np.float32)[:, None]
        out[total_samples - outro_n :] *= np.cos(ramp * (0.5 * math.pi))

    return out


def compute_ducking_envelope(
    num_samples: int,
    sr: int,
    speech_intervals: list[TimeInterval],
    sfx_timestamps_sec: list[float],
    settings: BgmMixSettings,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute sample-accurate linear gain envelope and [0..1] speech blend mask.

    Uses 10 ms control blocks smoothed with asymmetric attack/release coefficients
    and linearly interpolated back to sample rate for fast, click-free automation.
    """
    block_sec = 0.01
    n_blocks = max(1, int(math.ceil((num_samples / float(sr)) / block_sec)))
    speech_mask = np.zeros(n_blocks, dtype=np.float32)

    lookahead_sec = settings.duck_lookahead_ms / 1000.0
    for iv in speech_intervals:
        b0 = max(0, int((iv.start_sec - lookahead_sec) / block_sec))
        b1 = min(n_blocks, int(math.ceil(iv.end_sec / block_sec)))
        if b1 > b0:
            speech_mask[b0:b1] = 1.0

    # Smooth speech mask with asymmetric attack/release one-pole follower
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

    # Convert smoothed speech mask to dB attenuation
    duck_db = -settings.duck_depth_db * smooth_speech

    # Add smooth raised-cosine pocket dips around Tab 3 SFX hits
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

    # Interpolate 10 ms control blocks to full sample rate
    block_positions = np.linspace(0.0, float(n_blocks - 1), num_samples, dtype=np.float32)
    grid = np.arange(n_blocks, dtype=np.float32)
    sample_gain = np.interp(block_positions, grid, linear_block_gain).astype(np.float32)
    sample_speech_blend = np.interp(block_positions, grid, smooth_speech).astype(np.float32)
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
    # Gentle tanh soft-clipping above ceiling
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
    """Splice, level-match, dynamically duck, vocal-pocket EQ, and render Track A4 WAV."""
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)

    if dialogue_lufs is None:
        if dialogue_wav_path and Path(dialogue_wav_path).is_file():
            dialogue_lufs = measure_integrated_lufs(
                dialogue_wav_path,
                fallback_lufs=DEFAULT_DIALOGUE_LUFS,
            )
        else:
            dialogue_lufs = DEFAULT_DIALOGUE_LUFS

    stereo, sr = read_stereo_wav_float32(raw_wav_path)
    arranged = splice_arranged_bgm(
        stereo_pcm=stereo,
        sr=sr,
        segments=segments,
        timeline_duration_sec=timeline_duration_sec,
        intro_fade_sec=settings.intro_fade_sec,
        outro_fade_sec=settings.outro_fade_sec,
    )

    # Measure arranged BGM loudness to normalize relative to dialogue
    temp_arranged_wav = out_root / "_arranged_raw.wav"
    write_stereo_wav(temp_arranged_wav, arranged, sample_rate=sr, bit_depth=16)
    raw_bgm_lufs = measure_integrated_lufs(temp_arranged_wav, fallback_lufs=-14.0)

    target_pause_lufs = dialogue_lufs + settings.base_level_db
    static_gain_db = float(np.clip(target_pause_lufs - raw_bgm_lufs, -36.0, 12.0))
    static_gain_lin = 10.0 ** (static_gain_db / 20.0)

    gain_env, speech_blend = compute_ducking_envelope(
        num_samples=arranged.shape[0],
        sr=sr,
        speech_intervals=speech_intervals,
        sfx_timestamps_sec=sfx_timestamps_sec,
        settings=settings,
    )

    # Speech-gated Vocal-Pocket EQ blend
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
