"""Step 13: Final Audio Master — Non-destructive duplicated-timeline mastering with continuous VO-following ducking.

Architecture:
- Pure CPU FFmpeg + NumPy (float32), zero ML/GPU/Metal usage, low RAM on MacBook M2.
- Track A1 is locked as the Voiceover Anchor (kept 100% untouched by default so linked V1 video clips
  are never at risk). Its real measured loudness (vo_anchor_lufs) and 50 Hz continuous loudness envelope
  drive all relative leveling and dynamic ducking across Tracks A2+.
- Granular 4-layer secondary track classification:
  1) `script_sfx`: Voiceover / script-timed SFX (whoosh, riser, impact, foley, Auto-SFX)
  2) `broll_sfx`:  B-Roll linked audio/SFX (Google Flow, Veo, video-backed audio on A2+)
  3) `icon_sfx`:   Pop-up icon / Image Anim / Hand-drawn marking SFX (pop, click, ding, scratch)
  4) `bgm`:        Background Music (smoothly rises when VO is low/silent, ducks when VO/SFX hit)
  5) `ambience`:   Room tone / ambient bed
- Renders individual 48 kHz / 24-bit stereo WAVs for every A2+ clip (exact clip duration, exact
  frame-aligned placement) for frame-exact in-place replacement on a newly duplicated Resolve timeline,
  PLUS auditionable per-role stems and a `-1.0 dBTP` limited final mix preview.
"""

from __future__ import annotations

import math
import re
import subprocess
import tempfile
import uuid
from pathlib import Path

import numpy as np

from app.core.audio_master_schemas import (
    AudioMasterClipArtifact,
    AudioMasterClipInfo,
    AudioMasterClipOverride,
    AudioMasterMixSettings,
    AudioMasterPresetId,
    AudioMasterPresetInfo,
    AudioMasterRenderResponse,
    AudioMasterStemArtifact,
    AudioMasterTrackInfo,
    AudioRole,
)
from app.core.bgm_analyzer import (
    BGM_SAMPLE_RATE,
    read_stereo_wav_float32,
    write_stereo_wav,
)
from app.core.ffmpeg_io import resolve_ffmpeg_bin
from app.core.media_storage import get_project_media_dir

MASTER_SAMPLE_RATE = BGM_SAMPLE_RATE  # 48000 Hz
SILENCE_FLOOR_LUFS = -70.0
ENVELOPE_HOP_MS = 20.0  # 50 Hz loudness envelope (~0.7 MB per hour of video)

VIDEO_FILE_EXTENSIONS = {".mp4", ".mov", ".mkv", ".mxf", ".m4v", ".avi", ".webm"}

ROLE_LABELS: dict[AudioRole, str] = {
    "voiceover": "Voiceover (A1 Anchor)",
    "script_sfx": "Script / VO SFX",
    "broll_sfx": "B-Roll SFX",
    "icon_sfx": "Icon / Pop-up SFX",
    "bgm": "Background Music (BGM)",
    "ambience": "Ambience / Room",
    "ignore": "Ignored",
}

ROLE_FILENAMES: dict[AudioRole, str] = {
    "voiceover": "SilenceCut_Master_VO.wav",
    "script_sfx": "SilenceCut_Master_ScriptSFX.wav",
    "broll_sfx": "SilenceCut_Master_BRollSFX.wav",
    "icon_sfx": "SilenceCut_Master_IconSFX.wav",
    "bgm": "SilenceCut_Master_BGM.wav",
    "ambience": "SilenceCut_Master_Ambience.wav",
}

FINAL_MIX_FILENAME = "SilenceCut_Master_FinalMix.wav"

AUDIO_MASTER_PRESETS: dict[AudioMasterPresetId, AudioMasterPresetInfo] = {
    "youtube_punchy": AudioMasterPresetInfo(
        id="youtube_punchy",
        name="YouTube Punchy",
        description="Voiceover-first mix with clearly hearable BGM (-11.5 dB under VO, -8.5 dB in pauses) & balanced B-Roll SFX (-10.5 dB under VO).",
        voiceover_target_lufs=-14.0,
        script_sfx_rel_db=-6.0,
        icon_sfx_rel_db=-8.0,
        broll_sfx_rel_db=-7.5,
        ambience_rel_db=-15.0,
        bgm_rel_db=-8.5,
        broll_sfx_duck_under_vo_db=3.0,
        ambience_duck_under_vo_db=3.5,
        bgm_duck_under_vo_db=3.0,
        bgm_duck_under_sfx_db=1.5,
        bgm_vocal_pocket_db=2.5,
        ceiling_dbfs=-1.0,
    ),
    "shorts_energetic": AudioMasterPresetInfo(
        id="shorts_energetic",
        name="Shorts / Reels Energetic",
        description="Upfront Script & B-Roll SFX with energetic, present BGM (-10.5 dB under VO, -7.5 dB in pauses).",
        voiceover_target_lufs=-13.0,
        script_sfx_rel_db=-4.5,
        icon_sfx_rel_db=-6.5,
        broll_sfx_rel_db=-6.5,
        ambience_rel_db=-14.0,
        bgm_rel_db=-7.5,
        broll_sfx_duck_under_vo_db=3.0,
        ambience_duck_under_vo_db=4.0,
        bgm_duck_under_vo_db=3.0,
        bgm_duck_under_sfx_db=1.5,
        bgm_vocal_pocket_db=2.5,
        ceiling_dbfs=-1.0,
    ),
    "cinematic_story": AudioMasterPresetInfo(
        id="cinematic_story",
        name="Cinematic Story",
        description="Rich B-Roll atmosphere (-9.5 dB under VO) and warm, cinematic BGM (-11.5 dB under VO, -8.0 dB swell).",
        voiceover_target_lufs=-15.0,
        script_sfx_rel_db=-7.0,
        icon_sfx_rel_db=-9.5,
        broll_sfx_rel_db=-6.5,
        ambience_rel_db=-13.5,
        bgm_rel_db=-8.0,
        broll_sfx_duck_under_vo_db=3.0,
        ambience_duck_under_vo_db=3.0,
        bgm_duck_under_vo_db=3.5,
        bgm_duck_under_sfx_db=1.5,
        bgm_vocal_pocket_db=2.0,
        ceiling_dbfs=-1.0,
    ),
    "podcast_clean": AudioMasterPresetInfo(
        id="podcast_clean",
        name="Podcast / Tutorial Clean",
        description="Speech-first clarity with gentle, always-audible BGM (-14.5 dB under VO, -11.0 dB in pauses).",
        voiceover_target_lufs=-16.0,
        script_sfx_rel_db=-8.5,
        icon_sfx_rel_db=-10.5,
        broll_sfx_rel_db=-10.0,
        ambience_rel_db=-18.0,
        bgm_rel_db=-11.0,
        broll_sfx_duck_under_vo_db=4.0,
        ambience_duck_under_vo_db=4.0,
        bgm_duck_under_vo_db=3.5,
        bgm_duck_under_sfx_db=1.5,
        bgm_vocal_pocket_db=3.0,
        ceiling_dbfs=-1.0,
    ),
}


def list_audio_master_presets() -> list[AudioMasterPresetInfo]:
    """Return all built-in mix hierarchy presets."""
    return list(AUDIO_MASTER_PRESETS.values())


def get_effective_vo_anchor_lufs(
    settings: AudioMasterMixSettings,
    vo_anchor_lufs: float | None = None,
) -> float:
    """Return the active Voiceover anchor LUFS (measured A1 LUFS when enabled & valid, else target)."""
    if (
        settings.use_measured_vo_anchor
        and vo_anchor_lufs is not None
        and vo_anchor_lufs > -55.0
    ):
        return round(float(vo_anchor_lufs), 2)
    return round(float(settings.voiceover_target_lufs), 2)


def get_role_target_lufs(
    role: AudioRole,
    settings: AudioMasterMixSettings,
    vo_anchor_lufs: float | None = None,
) -> float:
    """Compute the target loudness (LUFS) for a given audio role relative to the A1 Voiceover anchor."""
    vo = get_effective_vo_anchor_lufs(settings, vo_anchor_lufs)
    if role == "voiceover":
        return round(vo, 2)
    if role == "script_sfx":
        return round(vo + float(settings.script_sfx_rel_db), 2)
    if role == "icon_sfx":
        return round(vo + float(settings.icon_sfx_rel_db), 2)
    if role == "broll_sfx":
        return round(vo + float(settings.broll_sfx_rel_db), 2)
    if role == "ambience":
        return round(vo + float(settings.ambience_rel_db), 2)
    if role == "bgm":
        return round(vo + float(settings.bgm_rel_db), 2)
    return SILENCE_FLOOR_LUFS


def _has_token(text: str, keywords: tuple[str, ...]) -> bool:
    """Match keywords on alphanumeric token boundaries so 'pop' doesn't match 'popular' or 'hit' match 'white'."""
    if not text:
        return False
    for kw in keywords:
        if re.search(rf"(?:^|[^a-z0-9]){re.escape(kw)}(?:$|[^a-z0-9])", text):
            return True
    return False


def _match_explicit_silencecut_prefix(text: str) -> tuple[AudioRole, str] | None:
    """Match explicit SilenceCut-generated prefixes before file-extension heuristics."""
    if not text:
        return None
    if "silencecut_bgm" in text:
        return "bgm", "Matched SilenceCut BGM naming"
    if "silencecut_imganim" in text or "silencecut_markings" in text:
        return "icon_sfx", "Matched SilenceCut Icon / Marking SFX naming"
    if "silencecut_broll" in text:
        return "broll_sfx", "Matched SilenceCut B-Roll SFX naming"
    if "silencecut_sfx" in text:
        return "script_sfx", "Matched SilenceCut Script SFX naming"
    if "silencecut_voice" in text or "silencecut_audiofx" in text:
        return "voiceover", "Matched SilenceCut Voice naming"
    return None


def _match_secondary_role_keywords(text: str) -> tuple[AudioRole, str] | None:
    """Match explicit audio role keywords for secondary tracks (A2+) using token boundaries."""
    if not text:
        return None
    sc_match = _match_explicit_silencecut_prefix(text)
    if sc_match is not None:
        return sc_match
    if _has_token(
        text,
        (
            "bgm",
            "music",
            "soundtrack",
            "lofi",
            "lo-fi",
            "song",
            "instrumental",
            "backing_track",
        ),
    ):
        return "bgm", "Matched BGM / music naming"
    if _has_token(
        text,
        (
            "imganim",
            "marking",
            "markings",
            "icon",
            "icons",
            "popup",
            "pop-up",
            "pop_up",
            "ui",
            "ding",
            "bloop",
            "bubble",
            "notify",
            "notification",
            "pen_scratch",
            "chalk",
            "felt_marker",
            "click",
            "tick",
            "pop",
        ),
    ):
        return "icon_sfx", "Matched Icon / Pop-up SFX naming"
    if _has_token(
        text,
        (
            "broll",
            "b-roll",
            "b_roll",
            "flow",
            "google_flow",
            "veo",
            "stock",
            "scene",
        ),
    ):
        return "broll_sfx", "Matched B-Roll SFX naming"
    if _has_token(
        text,
        (
            "sfx",
            "whoosh",
            "swoosh",
            "riser",
            "impact",
            "swipe",
            "transition",
            "foley",
            "boom",
            "slam",
            "glitch",
            "stinger",
            "hit",
        ),
    ):
        return "script_sfx", "Matched Script / VO SFX naming"
    if _has_token(
        text,
        ("ambience", "ambient", "roomtone", "room_tone", "atmos", "crowd", "rain", "wind"),
    ):
        return "ambience", "Matched Ambience naming"
    if _has_token(
        text,
        (
            "voice",
            "vocal",
            "dialogue",
            "dialog",
            "narration",
            "mic",
            "a-roll",
            "aroll",
            "facecam",
            "audiofx",
        ),
    ):
        return "voiceover", "Matched Voiceover / dialogue naming"
    return None


def classify_track_role(
    track_index: int,
    track_name: str,
    clips: list[AudioMasterClipInfo],
    enabled: bool = True,
) -> tuple[AudioRole, str]:
    """Classify a Resolve audio track into Voiceover (A1 locked), Script SFX, B-Roll SFX, Icon SFX, BGM, or Ambience."""
    name_low = (track_name or "").lower()
    clip_names_low = " ".join((c.name or "").lower() for c in clips[:25])
    # Only inspect clip basenames (never ancestor directory paths, which may contain unrelated keywords)
    clip_basenames_low = " ".join(
        Path(c.file_path).name.lower() for c in clips[:25] if c.file_path
    )
    clip_text = f"{clip_names_low} {clip_basenames_low}"
    combined_local = f"{name_low} {clip_text}"

    # Already-rendered Audio Master tracks should default to ignore to prevent feedback loops
    if "silencecut_master_" in combined_local or "audio_master" in name_low:
        return "ignore", "Previously rendered Audio Master track"

    if not enabled or len(clips) == 0:
        return "ignore", "Track is disabled or empty"

    # Rule 1: Track A1 is ALWAYS the Voiceover anchor (never misclassified by clip filenames!)
    if track_index == 1:
        return "voiceover", "Track A1 locked as Voiceover Anchor"

    # Rule 2: Explicit Resolve track name takes highest priority for A2+
    track_match = _match_secondary_role_keywords(name_low)
    if track_match is not None:
        return track_match

    # Rule 3: Explicit SilenceCut-generated clip prefixes (e.g. SilenceCut_Markings.mov -> icon_sfx)
    sc_clip_match = _match_explicit_silencecut_prefix(clip_text)
    if sc_clip_match is not None:
        return sc_clip_match

    # Rule 4: Video-backed audio clips on A2+ (.mp4/.mov/.mkv) are B-Roll SFX
    # Checked BEFORE generic clip-name keywords so B-Roll titles containing words like "pop"/"icon" stay broll_sfx.
    video_backed = sum(
        1
        for c in clips
        if c.file_path and Path(c.file_path).suffix.lower() in VIDEO_FILE_EXTENSIONS
    )
    if video_backed > 0 and video_backed >= max(1, (len(clips) + 1) // 2):
        return "broll_sfx", f"Video-linked audio clips ({video_backed}/{len(clips)} video files)"

    # Rule 5: Generic clip display names & file basenames
    clip_match = _match_secondary_role_keywords(clip_text)
    if clip_match is not None:
        return clip_match

    # Rule 6: Duration & track-position fallback heuristics
    durations = [max(0.0, c.duration_sec) for c in clips]
    avg_dur = float(np.mean(durations)) if durations else 0.0
    max_dur = float(np.max(durations)) if durations else 0.0

    if len(clips) <= 3 and max_dur >= 20.0:
        return "bgm", f"Long continuous clip ({max_dur:.0f}s) typical of BGM"
    if len(clips) >= 2 and avg_dur <= 0.85:
        return "icon_sfx", f"Very short UI/pop clips (avg {avg_dur:.2f}s) typical of Icon SFX"
    if len(clips) >= 2 and avg_dur <= 3.5:
        return "script_sfx", f"Short clips (avg {avg_dur:.1f}s) typical of Script SFX"
    if track_index == 2:
        return "script_sfx", "Default Track A2 (Script SFX)"
    return "broll_sfx", f"Track A{track_index} general clips (avg {avg_dur:.1f}s)"


def decode_clip_span_to_stereo_float32(
    file_path: str | Path,
    src_start_sec: float = 0.0,
    duration_sec: float | None = None,
    sample_rate: int = MASTER_SAMPLE_RATE,
    audio_filter: str | None = None,
) -> np.ndarray:
    """Decode only the trimmed source span of a clip to 48 kHz stereo float32 via FFmpeg.

    Safely falls back to start=0 if Resolve's `src_start_frame` includes a non-zero timecode offset
    that seeks past EOF. Cleans up its temporary WAV immediately so SSD usage stays near zero.
    """
    src = Path(file_path)
    if not src.is_file():
        raise FileNotFoundError(f"Clip media file not found: {src}")

    def _run_ffmpeg(start_sec: float) -> np.ndarray:
        with tempfile.NamedTemporaryFile(prefix="sc_am_clip_", suffix=".wav", delete=False) as tf:
            tmp_wav = Path(tf.name)
        try:
            cmd = [resolve_ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error"]
            if start_sec > 0.0005:
                cmd.extend(["-ss", f"{start_sec:.6f}"])
            cmd.extend(["-i", str(src), "-vn"])
            if duration_sec is not None and duration_sec > 0.005:
                cmd.extend(["-t", f"{duration_sec:.6f}"])
            if audio_filter:
                cmd.extend(["-af", audio_filter])
            cmd.extend(
                [
                    "-ac",
                    "2",
                    "-ar",
                    str(sample_rate),
                    "-c:a",
                    "pcm_s16le",
                    "-f",
                    "wav",
                    str(tmp_wav),
                ]
            )
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0 or not tmp_wav.is_file():
                raise RuntimeError(
                    f"FFmpeg clip decode failed ({proc.returncode}): {proc.stderr.strip()}"
                )
            stereo, _ = read_stereo_wav_float32(tmp_wav)
            return stereo
        finally:
            tmp_wav.unlink(missing_ok=True)

    stereo = _run_ffmpeg(src_start_sec)
    if stereo.shape[0] == 0 and src_start_sec > 0.01:
        # Fallback if Resolve's GetSourceStartFrame() carried an embedded timecode offset
        stereo = _run_ffmpeg(0.0)
    return stereo


def _apply_itu_bs1770_k_weighting(stereo: np.ndarray, sample_rate: int = MASTER_SAMPLE_RATE) -> np.ndarray:
    """Apply exact ITU-R BS.1770-4 K-weighting (pre-filter high-shelf + RLB high-pass) in chunked FFT."""
    n = stereo.shape[0]
    if n < 16:
        return stereo

    # Exact ITU-R BS.1770-4 48 kHz biquad coefficients
    b1_0, b1_1, b1_2 = 1.53512485958697, -2.69169618940638, 1.19839281085285
    a1_0, a1_1, a1_2 = 1.0, -1.69065929318241, 0.73248077421585
    b2_0, b2_1, b2_2 = 1.0, -2.0, 1.0
    a2_0, a2_1, a2_2 = 1.0, -1.99004745483398, 0.99007225036621

    def _k_response(m: int) -> np.ndarray:
        freqs = np.fft.rfftfreq(m, d=1.0 / float(max(1, sample_rate)))
        omega = 2.0 * math.pi * np.minimum(freqs, 24000.0) / 48000.0
        z1 = np.exp(-1j * omega)
        z2 = z1 * z1
        h1 = (b1_0 + b1_1 * z1 + b1_2 * z2) / (a1_0 + a1_1 * z1 + a1_2 * z2)
        h2 = (b2_0 + b2_1 * z1 + b2_2 * z2) / (a2_0 + a2_1 * z1 + a2_2 * z2)
        return (h1 * h2).astype(np.complex64)

    chunk_len = min(n, max(4096, int(sample_rate * 4)))  # <= 4s chunks for low RAM
    out = np.empty_like(stereo, dtype=np.float32)
    cached_len = -1
    cached_h: np.ndarray | None = None

    pos = 0
    while pos < n:
        end = min(n, pos + chunk_len)
        m = end - pos
        if m != cached_len:
            cached_h = _k_response(m)
            cached_len = m
        spec = np.fft.rfft(stereo[pos:end], axis=0)
        out[pos:end] = np.fft.irfft(spec * cached_h[:, None], n=m, axis=0).astype(np.float32)
        pos = end
    return out


def measure_stereo_loudness(
    stereo: np.ndarray,
    sample_rate: int = MASTER_SAMPLE_RATE,
) -> tuple[float, float, bool]:
    """Measure ITU-R BS.1770 K-weighted gated integrated loudness (LUFS) and sample peak (dBFS)."""
    if stereo.size == 0 or stereo.shape[0] == 0:
        return SILENCE_FLOOR_LUFS, SILENCE_FLOOR_LUFS, False

    peak_lin = float(np.max(np.abs(stereo)))
    if peak_lin < 1e-6:
        return SILENCE_FLOOR_LUFS, SILENCE_FLOOR_LUFS, False
    peak_dbfs = round(max(SILENCE_FLOOR_LUFS, 20.0 * math.log10(peak_lin)), 2)

    dur_sec = stereo.shape[0] / float(sample_rate)
    weighted = _apply_itu_bs1770_k_weighting(stereo, sample_rate)
    power = weighted[:, 0].astype(np.float64) ** 2 + weighted[:, 1].astype(np.float64) ** 2

    if dur_sec < 0.55:
        win = max(16, int(round(sample_rate * 0.02)))
        n_blocks = max(1, power.size // win)
        trimmed = power[: n_blocks * win].reshape(n_blocks, win)
        block_pow = trimmed.mean(axis=1)
        max_pow = float(block_pow.max())
        if max_pow <= 1e-12:
            return SILENCE_FLOOR_LUFS, peak_dbfs, True
        active = block_pow[block_pow >= max_pow * 0.04]
        mean_pow = float(active.mean()) if active.size > 0 else float(block_pow.mean())
        lufs = -0.691 + 10.0 * math.log10(max(mean_pow, 1e-12))
        return round(max(SILENCE_FLOOR_LUFS, lufs), 2), peak_dbfs, True

    win = max(64, int(round(sample_rate * 0.40)))
    hop = max(32, int(round(sample_rate * 0.10)))
    if power.size < win:
        mean_pow = float(power.mean())
        lufs = -0.691 + 10.0 * math.log10(max(mean_pow, 1e-12))
        return round(max(SILENCE_FLOOR_LUFS, lufs), 2), peak_dbfs, False

    n_blocks = 1 + (power.size - win) // hop
    csum = np.concatenate(([0.0], np.cumsum(power, dtype=np.float64)))
    starts = np.arange(n_blocks, dtype=np.int64) * hop
    block_pow = (csum[starts + win] - csum[starts]) / float(win)

    abs_thresh = 10.0 ** ((-70.0 + 0.691) / 10.0)
    above_abs = block_pow[block_pow >= abs_thresh]
    if above_abs.size == 0:
        return SILENCE_FLOOR_LUFS, peak_dbfs, False

    ungated_pow = float(above_abs.mean())
    rel_thresh = ungated_pow * (10.0 ** (-10.0 / 10.0))
    above_rel = above_abs[above_abs >= rel_thresh]
    final_pow = float(above_rel.mean()) if above_rel.size > 0 else ungated_pow
    lufs = -0.691 + 10.0 * math.log10(max(final_pow, 1e-12))
    return round(max(SILENCE_FLOOR_LUFS, lufs), 2), peak_dbfs, False


def compute_vo_anchor_lufs(tracks: list[AudioMasterTrackInfo]) -> float | None:
    """Compute the duration-weighted average LUFS of Track A1 / Voiceover clips."""
    weighted_sum = 0.0
    total_weight = 0.0
    for track in tracks:
        if track.role != "voiceover" or not track.enabled:
            continue
        for clip in track.clips:
            if clip.enabled and not clip.skip and clip.measured and clip.raw_lufs > -55.0:
                w = max(0.1, float(clip.duration_sec))
                weighted_sum += float(clip.raw_lufs) * w
                total_weight += w
    if total_weight <= 0.0:
        return None
    return round(weighted_sum / total_weight, 2)


def compute_clip_leveling(
    clip: AudioMasterClipInfo,
    role: AudioRole,
    settings: AudioMasterMixSettings,
    vo_anchor_lufs: float | None = None,
) -> AudioMasterClipInfo:
    """Compute individual per-clip gain_db relative to the A1 Voiceover anchor."""
    clip.role = role
    target = get_role_target_lufs(role, settings, vo_anchor_lufs)

    # Keep Voiceover (A1) untouched as the live reference anchor when configured
    if role == "voiceover" and settings.keep_vo_untouched:
        clip.target_lufs = round(clip.raw_lufs if clip.measured else target, 2)
        clip.auto_gain_db = 0.0
        clip.final_gain_db = 0.0
        clip.predicted_lufs = clip.raw_lufs
        clip.predicted_peak_dbfs = clip.raw_peak_dbfs
        clip.peak_limited = False
        clip.keep_untouched = True
        clip.note = "A1 Anchor (untouched)" if clip.enabled else "Disabled in Resolve"
        return clip

    clip.keep_untouched = False
    if role == "ignore" or clip.skip or not clip.enabled or not clip.measured or clip.raw_lufs <= -65.0:
        clip.target_lufs = target
        clip.auto_gain_db = 0.0
        clip.final_gain_db = 0.0
        clip.predicted_lufs = clip.raw_lufs
        clip.predicted_peak_dbfs = clip.raw_peak_dbfs
        clip.peak_limited = False
        if not clip.enabled:
            clip.note = "Disabled in Resolve"
        elif clip.raw_lufs <= -65.0 and clip.measured:
            clip.note = "Silent clip"
        return clip

    raw_delta = target - clip.raw_lufs
    auto_gain = float(np.clip(raw_delta, -settings.max_clip_cut_db, settings.max_clip_boost_db))
    desired_gain = auto_gain + float(clip.user_trim_db)

    peak_ceiling = float(settings.ceiling_dbfs)
    max_safe_gain = peak_ceiling - clip.raw_peak_dbfs
    peak_limited = False
    if desired_gain > max_safe_gain:
        if role in ("voiceover", "script_sfx", "icon_sfx"):
            headroom_allowance = 2.5
        elif role == "broll_sfx":
            headroom_allowance = 2.0
        else:
            headroom_allowance = 1.0
        if desired_gain > max_safe_gain + headroom_allowance:
            desired_gain = max_safe_gain + headroom_allowance
            peak_limited = True

    clip.target_lufs = round(target, 2)
    clip.auto_gain_db = round(auto_gain, 2)
    clip.final_gain_db = round(desired_gain, 2)
    clip.predicted_lufs = round(clip.raw_lufs + desired_gain, 2)
    clip.predicted_peak_dbfs = round(min(peak_ceiling, clip.raw_peak_dbfs + desired_gain), 2)
    clip.peak_limited = peak_limited
    clip.note = "Peak-guarded" if peak_limited else ("Transient" if clip.is_transient else "")
    return clip


def analyze_tracks_from_snapshot(
    snapshot: dict,
    settings: AudioMasterMixSettings,
    include_disabled_tracks: bool = True,
) -> tuple[list[AudioMasterTrackInfo], float, int, int, float | None]:
    """Measure every individual clip across all Resolve audio tracks and compute A1-anchored gains."""
    tl_fps = float(snapshot.get("timeline_fps") or 24.0)
    if tl_fps <= 0:
        tl_fps = 24.0
    raw_tracks = snapshot.get("tracks") or []

    tracks_out: list[AudioMasterTrackInfo] = []
    timeline_duration = 0.0
    total_clips = 0
    measured_clips = 0

    # Pass 1: Build clip metadata, classify tracks, and measure every clip individually
    for raw_t in raw_tracks:
        t_idx = int(raw_t.get("track_index", 1))
        t_name = str(raw_t.get("track_name") or f"Audio {t_idx}")
        t_enabled = bool(raw_t.get("enabled", True))
        if not include_disabled_tracks and not t_enabled:
            continue

        raw_items = raw_t.get("items") or []
        clips_info: list[AudioMasterClipInfo] = []

        for item in raw_items:
            c_idx = int(item.get("clip_index", len(clips_info)))
            tl_start = max(0.0, float(item.get("tl_start", 0.0)))
            tl_end = max(tl_start, float(item.get("tl_end", tl_start)))
            dur_sec = max(0.0, tl_end - tl_start)
            timeline_duration = max(timeline_duration, tl_end)

            tl_sf = item.get("tl_start_frame")
            tl_ef = item.get("tl_end_frame")
            tl_start_frame = int(tl_sf) if tl_sf is not None else int(round(tl_start * tl_fps))
            tl_end_frame = int(tl_ef) if tl_ef is not None else int(round(tl_end * tl_fps))

            src_sf = int(item.get("src_start_frame", 0) or 0)
            src_ef = int(item.get("src_end_frame", 0) or 0)
            clip_fps = float(item.get("clip_fps") or tl_fps)
            if clip_fps <= 0:
                clip_fps = tl_fps
            c_enabled = bool(item.get("enabled", True))
            fp = str(item.get("file_path") or "")

            clip = AudioMasterClipInfo(
                clip_id=f"A{t_idx}_{c_idx}",
                track_index=t_idx,
                clip_index=c_idx,
                name=str(item.get("name") or f"Clip {c_idx + 1}"),
                file_path=fp,
                tl_start=round(tl_start, 4),
                tl_end=round(tl_end, 4),
                tl_start_frame=tl_start_frame,
                tl_end_frame=tl_end_frame,
                duration_sec=round(dur_sec, 4),
                src_start_frame=src_sf,
                src_end_frame=src_ef,
                clip_fps=round(clip_fps, 4),
                enabled=c_enabled,
            )
            clips_info.append(clip)

        detected_role, reason = classify_track_role(t_idx, t_name, clips_info, enabled=t_enabled)

        lufs_values: list[float] = []
        for clip in clips_info:
            total_clips += 1
            if clip.enabled and clip.duration_sec > 0.01 and clip.file_path and Path(clip.file_path).is_file():
                src_start_sec = max(0.0, clip.src_start_frame / clip.clip_fps)
                try:
                    stereo = decode_clip_span_to_stereo_float32(
                        clip.file_path,
                        src_start_sec=src_start_sec,
                        duration_sec=clip.duration_sec,
                        sample_rate=MASTER_SAMPLE_RATE,
                    )
                    lufs, peak, is_trans = measure_stereo_loudness(stereo, MASTER_SAMPLE_RATE)
                    clip.raw_lufs = lufs
                    clip.raw_peak_dbfs = peak
                    clip.is_transient = is_trans
                    clip.measured = True
                    measured_clips += 1
                    if lufs > -65.0:
                        lufs_values.append(lufs)
                except Exception as exc:
                    clip.note = f"Read error: {str(exc)[:60]}"
            elif not clip.file_path:
                clip.note = "No file path (compound/generator)"
            elif not Path(clip.file_path).is_file():
                clip.note = "File offline"

        avg_lufs = round(float(np.mean(lufs_values)), 2) if lufs_values else SILENCE_FLOOR_LUFS
        min_lufs = round(float(np.min(lufs_values)), 2) if lufs_values else SILENCE_FLOOR_LUFS
        max_lufs = round(float(np.max(lufs_values)), 2) if lufs_values else SILENCE_FLOOR_LUFS

        tracks_out.append(
            AudioMasterTrackInfo(
                track_index=t_idx,
                track_name=t_name,
                enabled=t_enabled,
                role=detected_role,
                detected_role=detected_role,
                detection_reason=reason,
                clip_count=len(clips_info),
                avg_raw_lufs=avg_lufs,
                min_raw_lufs=min_lufs,
                max_raw_lufs=max_lufs,
                clips=clips_info,
            )
        )

    # Pass 2: Compute A1 Voiceover's real measured loudness anchor and level every clip relative to it
    vo_anchor_lufs = compute_vo_anchor_lufs(tracks_out)
    for track in tracks_out:
        for clip in track.clips:
            compute_clip_leveling(clip, track.role, settings, vo_anchor_lufs=vo_anchor_lufs)

    return tracks_out, round(timeline_duration, 4), total_clips, measured_clips, vo_anchor_lufs


def _apply_edge_fades(
    stereo: np.ndarray,
    sample_rate: int = MASTER_SAMPLE_RATE,
    fade_ms: float = 5.0,
) -> np.ndarray:
    """Apply click-free cosine fade-in/fade-out at clip boundaries."""
    n = stereo.shape[0]
    if n < 8:
        return stereo
    fade_samples = min(int(round(sample_rate * (fade_ms / 1000.0))), n // 4)
    if fade_samples < 2:
        return stereo
    ramp = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, fade_samples, dtype=np.float32)))
    stereo[:fade_samples] *= ramp[:, None]
    stereo[-fade_samples:] *= ramp[::-1, None]
    return stereo


def _soft_limit_stereo(stereo: np.ndarray, ceiling_dbfs: float = -1.0) -> np.ndarray:
    """Transparent lookahead-style envelope limiter keeping true peaks <= ceiling_dbfs."""
    if stereo.size == 0:
        return stereo
    ceiling_lin = float(10.0 ** (ceiling_dbfs / 20.0))
    peak_env = np.max(np.abs(stereo), axis=1).astype(np.float32)
    max_p = float(peak_env.max())
    if max_p <= ceiling_lin:
        return stereo

    win = max(1, int(round(MASTER_SAMPLE_RATE * 0.003)))
    if peak_env.size > win:
        pad = win // 2
        padded = np.pad(peak_env, (pad, pad), mode="edge")
        stride = padded.strides[0]
        view = np.lib.stride_tricks.as_strided(
            padded, shape=(peak_env.size, win), strides=(stride, stride)
        )
        dilated = view.max(axis=1)
        rel_win = max(1, int(round(MASTER_SAMPLE_RATE * 0.006)))
        kernel = np.ones(rel_win, dtype=np.float32) / float(rel_win)
        smooth_env = np.maximum(dilated, np.convolve(dilated, kernel, mode="same"))
    else:
        smooth_env = peak_env

    gain = np.where(
        smooth_env > ceiling_lin, ceiling_lin / np.maximum(smooth_env, 1e-6), 1.0
    ).astype(np.float32)
    out = stereo * gain[:, None]
    return np.clip(out, -ceiling_lin, ceiling_lin).astype(np.float32)


def _accumulate_clip_power_envelope(
    env_power: np.ndarray,
    stereo: np.ndarray,
    tl_start_sec: float,
    hop_samples: int,
    sample_rate: int = MASTER_SAMPLE_RATE,
) -> None:
    """Accumulate a clip's mono RMS power into a compact 50 Hz timeline envelope array."""
    if stereo.size == 0 or env_power.size == 0:
        return
    mono = stereo.mean(axis=1).astype(np.float32)
    n_samples = mono.size
    start_sample = max(0, int(round(tl_start_sec * sample_rate)))
    start_frame = start_sample // hop_samples
    if start_frame >= env_power.size:
        return

    n_blocks = int(math.ceil(n_samples / float(hop_samples)))
    padded_len = n_blocks * hop_samples
    if mono.size < padded_len:
        mono = np.pad(mono, (0, padded_len - mono.size))
    blocks = mono.reshape(n_blocks, hop_samples)
    block_power = np.mean(blocks * blocks, axis=1, dtype=np.float64)

    end_frame = min(env_power.size, start_frame + n_blocks)
    copy_len = end_frame - start_frame
    if copy_len > 0:
        env_power[start_frame:end_frame] += block_power[:copy_len]


def _build_continuous_ducking_frame_db(
    vo_env_power: np.ndarray | None,
    sfx_env_power: np.ndarray | None,
    vo_anchor_lufs: float,
    hop_samples: int,
    sample_rate: int,
    duck_vo_db: float,
    duck_sfx_db: float,
    attack_ms: float,
    release_ms: float,
) -> tuple[np.ndarray, float]:
    """Build a smooth 50 Hz ducking curve in dB (<= 0.0) that follows VO and SFX energy continuously.

    When Voiceover is silent or very low (<= vo_anchor - 24 dB), ducking smoothly releases to 0 dB
    so BGM swells naturally. When Voiceover is quiet/moderate, ducking is proportional. When VO is
    loud (>= vo_anchor - 4 dB), full `duck_vo_db` reduction applies with 40 ms lookahead.
    """
    n_frames = 0
    if vo_env_power is not None:
        n_frames = max(n_frames, vo_env_power.size)
    if sfx_env_power is not None:
        n_frames = max(n_frames, sfx_env_power.size)
    if n_frames == 0:
        return np.zeros(1, dtype=np.float32), 0.0

    target_db = np.zeros(n_frames, dtype=np.float32)

    if vo_env_power is not None and duck_vo_db > 0.05:
        vo_db = 10.0 * np.log10(np.maximum(vo_env_power, 1e-12))
        vo_low = vo_anchor_lufs - 24.0
        vo_high = vo_anchor_lufs - 4.0
        span = max(4.0, vo_high - vo_low)
        # Smooth continuous activity ratio in [0.0, 1.0]
        vo_alpha = np.clip((vo_db - vo_low) / span, 0.0, 1.0).astype(np.float32)
        target_db[: vo_alpha.size] = np.minimum(
            target_db[: vo_alpha.size], -vo_alpha * float(duck_vo_db)
        )

    if sfx_env_power is not None and duck_sfx_db > 0.05:
        sfx_db = 10.0 * np.log10(np.maximum(sfx_env_power, 1e-12))
        sfx_low = vo_anchor_lufs - 28.0
        sfx_high = vo_anchor_lufs - 10.0
        span = max(4.0, sfx_high - sfx_low)
        sfx_alpha = np.clip((sfx_db - sfx_low) / span, 0.0, 1.0).astype(np.float32)
        target_db[: sfx_alpha.size] = np.minimum(
            target_db[: sfx_alpha.size], -sfx_alpha * float(duck_sfx_db)
        )

    max_duck = float(-target_db.min()) if target_db.size > 0 else 0.0
    if max_duck < 0.05:
        return np.zeros(n_frames, dtype=np.float32), 0.0

    # 40 ms lookahead (2 frames at 20 ms hop) so ducking glides in right before VO/SFX enters
    if n_frames > 2:
        target_db = np.minimum(
            target_db, np.concatenate((target_db[2:], np.zeros(2, dtype=np.float32)))
        )

    hop_sec = hop_samples / float(sample_rate)
    atk_coeff = math.exp(-hop_sec / max(0.005, attack_ms / 1000.0))
    rel_coeff = math.exp(-hop_sec / max(0.015, release_ms / 1000.0))

    smoothed_db = np.zeros(n_frames, dtype=np.float32)
    cur = 0.0
    for i in range(n_frames):
        tgt = float(target_db[i])
        if tgt < cur:
            cur = atk_coeff * cur + (1.0 - atk_coeff) * tgt
        else:
            cur = rel_coeff * cur + (1.0 - rel_coeff) * tgt
        smoothed_db[i] = cur

    return smoothed_db, round(float(-smoothed_db.min()), 2)


def _slice_ducking_gain_for_clip(
    frame_db: np.ndarray,
    tl_start_sec: float,
    n_clip_samples: int,
    hop_samples: int,
    sample_rate: int = MASTER_SAMPLE_RATE,
) -> tuple[np.ndarray, float]:
    """Interpolate the 50 Hz ducking curve strictly over a single clip's timeline sample span."""
    if n_clip_samples <= 0 or frame_db.size == 0:
        return np.ones(max(0, n_clip_samples), dtype=np.float32), 0.0

    start_sample = max(0, int(round(tl_start_sec * sample_rate)))
    sample_positions = start_sample + np.arange(n_clip_samples, dtype=np.float32)
    frame_centers = (np.arange(frame_db.size, dtype=np.float32) + 0.5) * float(hop_samples)
    clip_db = np.interp(sample_positions, frame_centers, frame_db).astype(np.float32)
    max_duck = round(float(-clip_db.min()), 2) if clip_db.size > 0 else 0.0
    gain_lin = np.power(10.0, clip_db / 20.0).astype(np.float32)
    return gain_lin, max(0.0, max_duck)


def _safe_clip_slug(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", Path(name or "clip").stem).strip("_")
    return (slug[:32] or "clip")


def render_audio_master(
    tracks: list[AudioMasterTrackInfo],
    settings: AudioMasterMixSettings,
    *,
    project_name: str = "",
    timeline_name: str = "",
    timeline_duration_sec: float = 0.0,
    vo_anchor_lufs: float | None = None,
    clip_overrides: list[AudioMasterClipOverride] | None = None,
    job_id: str | None = None,
    media_root: Path | None = None,
) -> AudioMasterRenderResponse:
    """Render per-clip leveled & continuously VO-ducked WAVs (for in-place replacement on a duplicated
    timeline) PLUS auditionable per-role stems and a `-1.0 dBTP` limited final mix WAV.
    """
    jid = job_id or f"am_{uuid.uuid4().hex[:10]}"
    out_dir = get_project_media_dir(
        "audio_master",
        jid,
        project_name=project_name or None,
        media_root=media_root,
        create=True,
    )
    clips_dir = out_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)

    override_map: dict[str, AudioMasterClipOverride] = {
        ov.clip_id: ov for ov in (clip_overrides or [])
    }

    # Pass 1: Deep-copy tracks, apply overrides, ensure measurements exist, compute A1 VO anchor
    updated_tracks: list[AudioMasterTrackInfo] = []
    max_end = max(0.0, float(timeline_duration_sec))
    active_roles: set[AudioRole] = set()

    for track in tracks:
        t_copy = track.model_copy(deep=True)
        for clip in t_copy.clips:
            if clip.clip_id in override_map:
                ov = override_map[clip.clip_id]
                clip.user_trim_db = ov.user_trim_db
                clip.skip = ov.skip
            if (
                t_copy.role != "ignore"
                and not clip.skip
                and clip.enabled
                and not clip.measured
                and clip.duration_sec > 0.01
                and clip.file_path
                and Path(clip.file_path).is_file()
            ):
                src_start_sec = max(0.0, clip.src_start_frame / max(1.0, clip.clip_fps))
                stereo_m = decode_clip_span_to_stereo_float32(
                    clip.file_path,
                    src_start_sec=src_start_sec,
                    duration_sec=clip.duration_sec,
                    sample_rate=MASTER_SAMPLE_RATE,
                )
                lufs, peak, is_trans = measure_stereo_loudness(stereo_m, MASTER_SAMPLE_RATE)
                clip.raw_lufs = lufs
                clip.raw_peak_dbfs = peak
                clip.is_transient = is_trans
                clip.measured = True

            if t_copy.role != "ignore" and not clip.skip and clip.enabled and clip.file_path:
                max_end = max(max_end, float(clip.tl_end))
                active_roles.add(t_copy.role)
        updated_tracks.append(t_copy)

    if max_end <= 0.01 or not active_roles:
        raise ValueError(
            "No active audio clips to master. Assign at least one non-ignored track with valid clips."
        )

    measured_vo = compute_vo_anchor_lufs(updated_tracks)
    effective_vo_anchor = get_effective_vo_anchor_lufs(
        settings, vo_anchor_lufs if vo_anchor_lufs is not None else measured_vo
    )

    for track in updated_tracks:
        for clip in track.clips:
            compute_clip_leveling(
                clip, track.role, settings, vo_anchor_lufs=effective_vo_anchor
            )

    total_samples = max(1, int(math.ceil(max_end * MASTER_SAMPLE_RATE)))
    hop_samples = max(16, int(round(MASTER_SAMPLE_RATE * (ENVELOPE_HOP_MS / 1000.0))))
    n_env_frames = max(1, int(math.ceil(total_samples / float(hop_samples))))

    # Pass 2: Build compact 50 Hz loudness envelopes for VO and SFX (low RAM even on 1-hour videos)
    vo_env_power = np.zeros(n_env_frames, dtype=np.float64)
    sfx_env_power = np.zeros(n_env_frames, dtype=np.float64)
    has_vo_env = False
    has_sfx_env = False

    for track in updated_tracks:
        if track.role not in ("voiceover", "script_sfx", "icon_sfx", "broll_sfx"):
            continue
        for clip in track.clips:
            if clip.skip or not clip.enabled or clip.duration_sec <= 0.01:
                continue
            if not clip.file_path or not Path(clip.file_path).is_file():
                continue
            src_start_sec = max(0.0, clip.src_start_frame / max(1.0, clip.clip_fps))
            stereo = decode_clip_span_to_stereo_float32(
                clip.file_path,
                src_start_sec=src_start_sec,
                duration_sec=clip.duration_sec,
                sample_rate=MASTER_SAMPLE_RATE,
            )
            if stereo.shape[0] == 0:
                continue
            max_clip_samples = max(1, int(round(clip.duration_sec * MASTER_SAMPLE_RATE)))
            seg = stereo[:max_clip_samples]
            if not clip.keep_untouched and abs(clip.final_gain_db) > 0.01:
                seg = seg * float(10.0 ** (clip.final_gain_db / 20.0))

            if track.role == "voiceover":
                _accumulate_clip_power_envelope(
                    vo_env_power, seg, clip.tl_start, hop_samples, MASTER_SAMPLE_RATE
                )
                has_vo_env = True
            else:
                _accumulate_clip_power_envelope(
                    sfx_env_power, seg, clip.tl_start, hop_samples, MASTER_SAMPLE_RATE
                )
                has_sfx_env = True

    # Build smooth 50 Hz ducking curves for secondary roles
    broll_duck_db, broll_max_duck = (
        _build_continuous_ducking_frame_db(
            vo_env_power if has_vo_env else None,
            None,
            effective_vo_anchor,
            hop_samples,
            MASTER_SAMPLE_RATE,
            duck_vo_db=settings.broll_sfx_duck_under_vo_db,
            duck_sfx_db=0.0,
            attack_ms=settings.duck_attack_ms,
            release_ms=settings.duck_release_ms,
        )
        if has_vo_env and settings.broll_sfx_duck_under_vo_db > 0.05
        else (np.zeros(n_env_frames, dtype=np.float32), 0.0)
    )
    ambience_duck_db, ambience_max_duck = (
        _build_continuous_ducking_frame_db(
            vo_env_power if has_vo_env else None,
            None,
            effective_vo_anchor,
            hop_samples,
            MASTER_SAMPLE_RATE,
            duck_vo_db=settings.ambience_duck_under_vo_db,
            duck_sfx_db=0.0,
            attack_ms=settings.duck_attack_ms,
            release_ms=settings.duck_release_ms,
        )
        if has_vo_env and settings.ambience_duck_under_vo_db > 0.05
        else (np.zeros(n_env_frames, dtype=np.float32), 0.0)
    )
    bgm_duck_db, bgm_max_duck = (
        _build_continuous_ducking_frame_db(
            vo_env_power if has_vo_env else None,
            sfx_env_power if has_sfx_env else None,
            effective_vo_anchor,
            hop_samples,
            MASTER_SAMPLE_RATE,
            duck_vo_db=settings.bgm_duck_under_vo_db,
            duck_sfx_db=settings.bgm_duck_under_sfx_db,
            attack_ms=settings.duck_attack_ms,
            release_ms=settings.duck_release_ms,
        )
        if (has_vo_env and settings.bgm_duck_under_vo_db > 0.05)
        or (has_sfx_env and settings.bgm_duck_under_sfx_db > 0.05)
        else (np.zeros(n_env_frames, dtype=np.float32), 0.0)
    )

    duck_curves_by_role: dict[AudioRole, tuple[np.ndarray, float]] = {
        "broll_sfx": (broll_duck_db, broll_max_duck),
        "ambience": (ambience_duck_db, ambience_max_duck),
        "bgm": (bgm_duck_db, bgm_max_duck),
    }

    # Pass 3: Render one role at a time (only 1 role buffer + final_mix in RAM at once!)
    role_order: list[AudioRole] = [
        "voiceover",
        "script_sfx",
        "icon_sfx",
        "broll_sfx",
        "ambience",
        "bgm",
    ]
    final_mix_buf = np.zeros((total_samples, 2), dtype=np.float32)
    stem_artifacts: list[AudioMasterStemArtifact] = []
    rendered_clips: list[AudioMasterClipArtifact] = []
    total_clips_leveled = 0

    for role in role_order:
        if role not in active_roles:
            continue

        stem_buf = np.zeros((total_samples, 2), dtype=np.float32)
        role_clip_count = 0
        role_duck_applied = False
        role_max_duck = 0.0

        for track in updated_tracks:
            if track.role != role:
                continue
            for clip in track.clips:
                if clip.skip or not clip.enabled or clip.duration_sec <= 0.01:
                    continue
                if not clip.file_path or not Path(clip.file_path).is_file():
                    continue

                src_start_sec = max(0.0, clip.src_start_frame / max(1.0, clip.clip_fps))
                bgm_eq_filter = (
                    f"equalizer=f=1800:t=q:w=1.2:g=-{settings.bgm_vocal_pocket_db:.2f}"
                    if role == "bgm" and settings.bgm_vocal_pocket_db > 0.1
                    else None
                )
                stereo = decode_clip_span_to_stereo_float32(
                    clip.file_path,
                    src_start_sec=src_start_sec,
                    duration_sec=clip.duration_sec,
                    sample_rate=MASTER_SAMPLE_RATE,
                    audio_filter=bgm_eq_filter,
                )
                if stereo.shape[0] == 0:
                    continue

                max_clip_samples = max(1, int(round(clip.duration_sec * MASTER_SAMPLE_RATE)))
                seg = stereo[:max_clip_samples].copy()

                # Apply individual clip gain (A1 anchor clips stay at 0.0 dB when keep_vo_untouched=True)
                if not clip.keep_untouched and abs(clip.final_gain_db) > 0.005:
                    gain_lin = float(10.0 ** (clip.final_gain_db / 20.0))
                    seg *= gain_lin

                # Apply continuous VO/SFX-following ducking directly to this clip's timeline span
                clip_duck_applied = False
                clip_max_duck = 0.0
                if role in duck_curves_by_role and not clip.keep_untouched:
                    curve_db, _ = duck_curves_by_role[role]
                    if float(-curve_db.min()) > 0.05:
                        gain_curve, clip_max_duck = _slice_ducking_gain_for_clip(
                            curve_db,
                            clip.tl_start,
                            seg.shape[0],
                            hop_samples,
                            MASTER_SAMPLE_RATE,
                        )
                        if clip_max_duck > 0.05:
                            seg *= gain_curve[:, None]
                            clip_duck_applied = True
                            role_duck_applied = True
                            role_max_duck = max(role_max_duck, clip_max_duck)

                if not clip.keep_untouched:
                    seg = _apply_edge_fades(seg, MASTER_SAMPLE_RATE, fade_ms=5.0)
                    seg = _soft_limit_stereo(seg, ceiling_dbfs=settings.ceiling_dbfs)

                # Write individual leveled/ducked WAV for A2+ in-place replacement on duplicated timeline
                if not clip.keep_untouched:
                    slug = _safe_clip_slug(clip.name)
                    clip_fname = f"SC_AM_A{clip.track_index}_C{clip.clip_index}_{slug}.wav"
                    clip_path = clips_dir / clip_fname
                    write_stereo_wav(clip_path, seg, sample_rate=MASTER_SAMPLE_RATE, bit_depth=24)
                    rendered_clips.append(
                        AudioMasterClipArtifact(
                            clip_id=clip.clip_id,
                            track_index=clip.track_index,
                            clip_index=clip.clip_index,
                            role=role,
                            name=clip.name,
                            filename=clip_fname,
                            file_path=str(clip_path),
                            tl_start=clip.tl_start,
                            tl_end=clip.tl_end,
                            tl_start_frame=clip.tl_start_frame,
                            tl_end_frame=clip.tl_end_frame,
                            duration_sec=clip.duration_sec,
                            final_gain_db=clip.final_gain_db,
                            ducking_applied=clip_duck_applied,
                            max_duck_db=clip_max_duck,
                        )
                    )
                    total_clips_leveled += 1

                # Accumulate into role audition stem
                start_idx = max(0, int(round(clip.tl_start * MASTER_SAMPLE_RATE)))
                end_idx = min(total_samples, start_idx + seg.shape[0])
                copy_len = end_idx - start_idx
                if copy_len > 0:
                    stem_buf[start_idx:end_idx] += seg[:copy_len]
                    role_clip_count += 1

        if role != "voiceover" or not settings.keep_vo_untouched:
            stem_buf = _soft_limit_stereo(stem_buf, ceiling_dbfs=settings.ceiling_dbfs)
        final_mix_buf += stem_buf

        fname = ROLE_FILENAMES[role]
        stem_path = out_dir / fname
        write_stereo_wav(stem_path, stem_buf, sample_rate=MASTER_SAMPLE_RATE, bit_depth=24)
        m_lufs, m_peak, _ = measure_stereo_loudness(stem_buf, MASTER_SAMPLE_RATE)

        stem_artifacts.append(
            AudioMasterStemArtifact(
                role=role,
                label=ROLE_LABELS[role],
                filename=fname,
                file_path=str(stem_path),
                audio_url=f"/api/audio-master/audio/{jid}/{fname}",
                clip_count=role_clip_count,
                target_lufs=get_role_target_lufs(role, settings, vo_anchor_lufs=effective_vo_anchor),
                measured_lufs=m_lufs,
                peak_dbfs=m_peak,
                ducking_applied=role_duck_applied,
                max_duck_db=round(role_max_duck, 2),
            )
        )
        del stem_buf

    # Master-bus limiter & write single final mix audition WAV
    final_mix_buf = _soft_limit_stereo(final_mix_buf, ceiling_dbfs=settings.ceiling_dbfs)
    final_path = out_dir / FINAL_MIX_FILENAME
    write_stereo_wav(final_path, final_mix_buf, sample_rate=MASTER_SAMPLE_RATE, bit_depth=24)
    mix_lufs, mix_peak, _ = measure_stereo_loudness(final_mix_buf, MASTER_SAMPLE_RATE)

    final_mix_artifact = AudioMasterStemArtifact(
        role="voiceover",
        label="Final Master Mix",
        filename=FINAL_MIX_FILENAME,
        file_path=str(final_path),
        audio_url=f"/api/audio-master/audio/{jid}/{FINAL_MIX_FILENAME}",
        clip_count=total_clips_leveled,
        target_lufs=effective_vo_anchor,
        measured_lufs=mix_lufs,
        peak_dbfs=mix_peak,
        ducking_applied=any(s.ducking_applied for s in stem_artifacts),
        max_duck_db=max((s.max_duck_db for s in stem_artifacts), default=0.0),
    )

    return AudioMasterRenderResponse(
        job_id=jid,
        project_name=project_name,
        timeline_name=timeline_name,
        timeline_duration_sec=round(max_end, 4),
        vo_anchor_lufs=effective_vo_anchor,
        total_clips_leveled=total_clips_leveled,
        rendered_clips=rendered_clips,
        stems=stem_artifacts,
        final_mix=final_mix_artifact,
        tracks=updated_tracks,
        settings=settings,
    )
