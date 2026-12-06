"""Lightweight local FFmpeg DSP Audio Effects engine for SilenceCut (Tab 8).

Implements creative clip/region audio effects inspired by DaVinci Resolve Fairlight FX
(Telephone, Vintage Radio, Muffled/Underwater, Echo/Slapback, Cinematic Reverb,
Pitch Shift, Megaphone, Digital Glitch/Bitcrush, Lo-Fi Tape) using pure CPU FFmpeg
libavfilter chains (< 30 MB RAM, zero live Resolve DSP load).
"""

from __future__ import annotations

import math
import struct
import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path

from app.core.audio_fx_schemas import (
    AudioFxChainSettingsModel,
    AudioFxId,
    AudioFxPresetInfo,
    AudioFxStepModel,
)
from app.core.ffmpeg_io import resolve_ffmpeg_bin

AUDIO_FX_PRESETS: list[AudioFxPresetInfo] = [
    AudioFxPresetInfo(
        id="telephone",
        label="Telephone / Call",
        category="Filter",
        description="Classic 300–3400 Hz narrowband telephone voice with crisp midrange punch.",
        use_case="Phone calls, quoted clips, breaking-news callouts",
        default_step=AudioFxStepModel(effect_id="telephone", intensity=0.75, mix=1.0),
    ),
    AudioFxPresetInfo(
        id="vintage_radio",
        label="Vintage Radio",
        category="Filter",
        description="Retro AM broadcast bandpass with warm analog saturation and gentle grit.",
        use_case="Documentary archival footage, flashbacks, history beats",
        default_step=AudioFxStepModel(effect_id="vintage_radio", intensity=0.7, mix=1.0),
    ),
    AudioFxPresetInfo(
        id="muffled_underwater",
        label="Muffled / Underwater",
        category="Filter",
        description="Steep low-pass roll-off that pushes audio behind a wall or underwater.",
        use_case="B-roll montages, dream transitions, 'meanwhile...' moments",
        default_step=AudioFxStepModel(
            effect_id="muffled_underwater",
            intensity=0.8,
            cutoff_hz=520.0,
            mix=1.0,
        ),
    ),
    AudioFxPresetInfo(
        id="echo_slapback",
        label="Echo / Slapback",
        category="Delay",
        description="Clean rhythmic echo repeats with adjustable delay time and decay tail.",
        use_case="Punchline emphasis, dramatic reveals, comedic beats",
        default_step=AudioFxStepModel(
            effect_id="echo_slapback",
            intensity=0.65,
            delay_ms=240.0,
            decay=0.45,
            mix=0.75,
        ),
    ),
    AudioFxPresetInfo(
        id="cinematic_reverb",
        label="Cinematic Reverb",
        category="Space",
        description="Multi-tap room/hall reflections for wide, atmospheric documentary voiceover.",
        use_case="Storytelling hooks, dramatic quotes, chapter intros",
        default_step=AudioFxStepModel(
            effect_id="cinematic_reverb",
            intensity=0.65,
            delay_ms=90.0,
            decay=0.55,
            mix=0.7,
        ),
    ),
    AudioFxPresetInfo(
        id="pitch_shift",
        label="Pitch Shift",
        category="Pitch",
        description="Shifts vocal pitch up or down in semitones while preserving clip duration.",
        use_case="Deep dramatic narration (-3 st) or quick comedic voices (+4 st)",
        default_step=AudioFxStepModel(
            effect_id="pitch_shift",
            intensity=0.8,
            semitones=-3.0,
            mix=1.0,
        ),
    ),
    AudioFxPresetInfo(
        id="megaphone",
        label="Megaphone / PA",
        category="Distortion",
        description="Nasal horn-speaker EQ peak (1.2–2.6 kHz) with overdrive and short slapback.",
        use_case="Announcements, hype callouts, stadium/intercom skits",
        default_step=AudioFxStepModel(effect_id="megaphone", intensity=0.75, mix=1.0),
    ),
    AudioFxPresetInfo(
        id="digital_glitch",
        label="Digital Glitch / Bitcrush",
        category="Creative",
        description="Lo-bit sample-rate crush and robotic crunch for cyberpunk/AI accents.",
        use_case="AI/code glitches, error moments, Fireship-style tech punchlines",
        default_step=AudioFxStepModel(effect_id="digital_glitch", intensity=0.65, mix=0.9),
    ),
    AudioFxPresetInfo(
        id="lofi_tape",
        label="Lo-Fi Warm Tape",
        category="Creative",
        description="Soft high-frequency roll-off, warm low-mid bump, and subtle tape pitch drift.",
        use_case="Chill commentary, storytime segments, nostalgic recaps",
        default_step=AudioFxStepModel(effect_id="lofi_tape", intensity=0.6, mix=1.0),
    ),
]

AUDIO_FX_PRESET_MAP: dict[AudioFxId, AudioFxPresetInfo] = {p.id: p for p in AUDIO_FX_PRESETS}


def _build_atempo_chain(factor: float) -> list[str]:
    """Decompose an arbitrary tempo multiplier into valid FFmpeg atempo stages in [0.5, 2.0]."""
    stages: list[str] = []
    remaining = max(0.25, min(4.0, float(factor)))
    while remaining > 2.0:
        stages.append("atempo=2.0")
        remaining /= 2.0
    while remaining < 0.5:
        stages.append("atempo=0.5")
        remaining /= 0.5
    if abs(remaining - 1.0) > 1e-4:
        stages.append(f"atempo={remaining:.5f}")
    return stages


def build_single_fx_filter(step: AudioFxStepModel, sample_rate: int = 48000) -> str:
    """Translate one AudioFxStepModel into a valid FFmpeg libavfilter audio filter string."""
    if not step.enabled:
        return ""

    intensity = max(0.0, min(1.0, float(step.intensity)))
    mix = max(0.0, min(1.0, float(step.mix)))
    fx = step.effect_id

    if fx == "telephone":
        hp = 300.0 + 120.0 * intensity
        lp = 3600.0 - 600.0 * intensity
        mid_boost = 3.0 + 4.0 * intensity
        return (
            f"highpass=f={hp:.1f}:p=2,"
            f"lowpass=f={lp:.1f}:p=2,"
            f"equalizer=f=1500:t=q:w=1.2:g={mid_boost:.1f},"
            f"acompressor=threshold=-20dB:ratio=4.0:attack=5:release=60:makeup=2"
        )

    if fx == "vintage_radio":
        hp = 400.0 + 150.0 * intensity
        lp = 3100.0 - 500.0 * intensity
        bits = max(6, int(round(12 - 5 * intensity)))
        return (
            f"highpass=f={hp:.1f}:p=2,"
            f"lowpass=f={lp:.1f}:p=2,"
            f"equalizer=f=1800:t=q:w=1.4:g={2.5 + 3.5 * intensity:.1f},"
            f"acrusher=level_in=1.2:level_out=0.95:bits={bits}:mode=log:aa=1:mix={0.25 + 0.35 * intensity:.2f}"
        )

    if fx == "muffled_underwater":
        # User cutoff_hz overrides base cutoff; higher intensity steepens roll-off
        cutoff = max(180.0, min(4000.0, float(step.cutoff_hz)))
        bass_bump = 2.0 + 3.0 * intensity
        return (
            f"lowpass=f={cutoff:.1f}:p=2,"
            f"lowpass=f={cutoff * 1.15:.1f}:p=2,"
            f"bass=g={bass_bump:.1f}:f=140:t=q:w=0.9"
        )

    if fx == "echo_slapback":
        delay_1 = max(30.0, min(1200.0, float(step.delay_ms)))
        delay_2 = min(1800.0, delay_1 * 2.0)
        decay_1 = max(0.05, min(0.85, float(step.decay) * max(0.2, mix)))
        decay_2 = max(0.03, decay_1 * 0.45)
        in_gain = 0.85
        out_gain = 0.90
        return (
            f"aecho={in_gain:.2f}:{out_gain:.2f}:"
            f"{delay_1:.0f}|{delay_2:.0f}:{decay_1:.2f}|{decay_2:.2f}"
        )

    if fx == "cinematic_reverb":
        base_ms = max(30.0, min(300.0, float(step.delay_ms)))
        d1 = base_ms * 0.6
        d2 = base_ms * 1.15
        d3 = base_ms * 1.85
        d4 = base_ms * 2.75
        wet = max(0.08, min(0.75, float(step.decay) * max(0.25, mix)))
        c1 = wet
        c2 = wet * 0.72
        c3 = wet * 0.50
        c4 = wet * 0.32
        return (
            f"aecho=0.80:0.88:"
            f"{d1:.0f}|{d2:.0f}|{d3:.0f}|{d4:.0f}:"
            f"{c1:.2f}|{c2:.2f}|{c3:.2f}|{c4:.2f},"
            f"lowpass=f={9500.0 - 3000.0 * intensity:.0f}"
        )

    if fx == "pitch_shift":
        semitones = max(-12.0, min(12.0, float(step.semitones)))
        if abs(semitones) < 0.05:
            return ""
        ratio = math.pow(2.0, semitones / 12.0)
        new_rate = max(8000, int(round(sample_rate * ratio)))
        atempo_stages = _build_atempo_chain(1.0 / ratio)
        parts = [f"asetrate={new_rate}", f"aresample={sample_rate}"] + atempo_stages
        return ",".join(parts)

    if fx == "megaphone":
        bits = max(5, int(round(10 - 4 * intensity)))
        return (
            f"highpass=f=550:p=2,"
            f"lowpass=f=2900:p=2,"
            f"equalizer=f=1600:t=q:w=1.8:g={5.0 + 4.0 * intensity:.1f},"
            f"acrusher=level_in=1.5:level_out=0.9:bits={bits}:mode=log:aa=1:mix={0.4 + 0.4 * intensity:.2f},"
            f"aecho=0.85:0.88:55:0.28"
        )

    if fx == "digital_glitch":
        bits = max(3, int(round(9 - 5 * intensity)))
        samples_red = max(2, int(round(2 + 12 * intensity)))
        return (
            f"acrusher=level_in=1.1:level_out=0.95:bits={bits}:samples={samples_red}:"
            f"mode=lin:aa=0:mix={mix:.2f}"
        )

    if fx == "lofi_tape":
        lp = 5800.0 - 2400.0 * intensity
        vib_depth = 0.08 + 0.22 * intensity
        return (
            f"highpass=f=90:p=2,"
            f"lowpass=f={lp:.0f}:p=2,"
            f"bass=g={2.0 + 2.0 * intensity:.1f}:f=180:t=q:w=0.9,"
            f"vibrato=f=1.6:d={vib_depth:.2f}"
        )

    raise ValueError(f"Unsupported audio effect: {fx}")


def build_audio_fx_chain(
    settings: AudioFxChainSettingsModel,
    *,
    duration_sec: float | None = None,
    sample_rate: int = 48000,
) -> str:
    """Build the ordered FFmpeg filter chain for up to 3 stacked FX + edge fades + limiter."""
    parts: list[str] = []

    for step in settings.steps[:3]:
        if not step.enabled:
            continue
        frag = build_single_fx_filter(step, sample_rate=sample_rate)
        if frag:
            parts.append(frag)

    if abs(settings.output_gain_db) >= 0.05:
        parts.append(f"volume={settings.output_gain_db:.1f}dB")

    # Keep exact clip length so echo/reverb tails never collide with adjacent clips on Track A6
    if duration_sec is not None and duration_sec > 0.0:
        parts.append(f"atrim=0:{duration_sec:.4f}")

    # Smooth edge fades prevent clicks/pops when dropping clips on Resolve tracks
    if settings.fade_in_ms > 0.0:
        fade_in_s = settings.fade_in_ms / 1000.0
        if duration_sec is not None and duration_sec > 0.0:
            fade_in_s = min(fade_in_s, duration_sec * 0.45)
        if fade_in_s > 0.001:
            parts.append(f"afade=t=in:st=0:d={fade_in_s:.4f}")

    if settings.fade_out_ms > 0.0 and duration_sec is not None and duration_sec > 0.02:
        fade_out_s = min(settings.fade_out_ms / 1000.0, duration_sec * 0.45)
        fade_start = max(0.0, duration_sec - fade_out_s)
        if fade_out_s > 0.001:
            parts.append(f"afade=t=out:st={fade_start:.4f}:d={fade_out_s:.4f}")

    # Gentle safety limiter so distortion/boosts never clip past -0.5 dBFS
    parts.append("alimiter=limit=0.944:attack=5:release=50")

    return ",".join(parts) if parts else "anull"


def measure_wav_rms_dbfs(wav_path: str | Path) -> tuple[float, float]:
    """Return (rms_dbfs, duration_sec) for a 16-bit or 24-bit PCM WAV file."""
    path = Path(wav_path)
    if not path.is_file():
        raise FileNotFoundError(f"WAV file not found: {path}")

    with wave.open(str(path), "rb") as wf:
        ch = wf.getnchannels()
        sr = wf.getframerate()
        sw = wf.getsampwidth()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)

    dur = n_frames / float(sr) if sr > 0 else 0.0
    if n_frames == 0:
        return -90.0, 0.0

    sum_sq = 0.0
    count = 0
    if sw == 2:
        total = len(raw) // 2
        vals = struct.unpack(f"<{total}h", raw)
        for v in vals:
            s = v / 32768.0
            sum_sq += s * s
            count += 1
    elif sw == 3:
        for i in range(0, len(raw) - 2, 3):
            val = int.from_bytes(raw[i : i + 3], byteorder="little", signed=True)
            s = val / 8388608.0
            sum_sq += s * s
            count += 1
    else:
        raise ValueError(f"Unsupported WAV bit depth: {sw * 8}-bit")

    rms = math.sqrt(sum_sq / max(1, count))
    db = -90.0 if rms <= 1e-9 else max(-90.0, 20.0 * math.log10(rms))
    return round(db, 2), round(dur, 3)


def extract_audio_segment_wav(
    media_path: str | Path,
    out_wav_path: str | Path,
    *,
    start_sec: float | None = None,
    duration_sec: float | None = None,
    sample_rate: int = 48000,
) -> Path:
    """Extract a clip or time range from any audio/video file to 48 kHz stereo 16-bit WAV."""
    src = Path(media_path)
    if not src.is_file():
        raise FileNotFoundError(f"Source media file not found: {src}")

    out_path = Path(out_wav_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cmd = [resolve_ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error"]
    if start_sec is not None and start_sec > 0.0:
        cmd.extend(["-ss", f"{start_sec:.6f}"])
    cmd.extend(["-i", str(src), "-vn"])
    if duration_sec is not None and duration_sec > 0.0:
        cmd.extend(["-t", f"{duration_sec:.6f}"])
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
            str(out_path),
        ]
    )
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not out_path.is_file():
        raise RuntimeError(f"FFmpeg audio extraction failed: {proc.stderr.strip()}")
    return out_path


@dataclass(frozen=True)
class AudioFxRenderResult:
    output_wav_path: str
    duration_sec: float
    filter_chain: str
    rms_before_db: float
    rms_after_db: float


def apply_audio_fx_to_wav(
    input_wav_path: str | Path,
    output_wav_path: str | Path,
    settings: AudioFxChainSettingsModel,
    *,
    sample_rate: int = 48000,
) -> AudioFxRenderResult:
    """Apply the stackable Audio FX chain to a WAV file and write 48 kHz 24-bit stereo WAV."""
    src = Path(input_wav_path)
    if not src.is_file():
        raise FileNotFoundError(f"Input WAV not found: {src}")

    out = Path(output_wav_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    rms_before, dur_sec = measure_wav_rms_dbfs(src)
    filter_chain = build_audio_fx_chain(
        settings,
        duration_sec=dur_sec,
        sample_rate=sample_rate,
    )

    cmd = [
        resolve_ffmpeg_bin(),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src),
        "-af",
        filter_chain,
        "-ac",
        "2",
        "-ar",
        str(sample_rate),
        "-c:a",
        "pcm_s24le",
        "-f",
        "wav",
        str(out),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not out.is_file():
        raise RuntimeError(f"FFmpeg Audio FX processing failed: {proc.stderr.strip()}")

    rms_after, out_dur = measure_wav_rms_dbfs(out)
    return AudioFxRenderResult(
        output_wav_path=str(out.resolve()),
        duration_sec=out_dur,
        filter_chain=filter_chain,
        rms_before_db=rms_before,
        rms_after_db=rms_after,
    )
