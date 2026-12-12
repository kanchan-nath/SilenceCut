"""Local studio voiceover mastering engine for SilenceCut (Tab 5: Voice Enhancer / Audacity Studio Suite).

Transforms MacBook built-in mic / phone recordings into broadcast-ready 48 kHz / 24-bit WAVs
using native FFmpeg DSP filters:
- Repair & Cleanup: Clip Fix (adeclip), Mouth Click & Pop Removal (adeclick), 50/60 Hz Hum Notch (bandreject)
- Noise Reduction: Adaptive FFT spectral denoise (afftdn, with manual-noise bypass) + Noise Gate (agate)
- Equalizer: High-Pass rumble cut, Low-Pass hiss cut, 5-band vocal shaper, 10-band Graphic EQ (31 Hz–16 kHz),
  and unlimited custom Parametric EQ points
- Dynamics: Speech Auto-Leveler (speechnorm), De-Esser, Full Broadcast Compressor (attack/release/knee/makeup),
  3-Band Multiband Compressor (mcompand), and Brickwall Lookahead Limiter (alimiter)
- Polish & Mastering: Subtle Studio Ambience (aecho), Fade-In/Out (afade), and Two-Pass EBU R128 Loudness Normalization.
"""

from __future__ import annotations

import array
import json
import math
import re
import shutil
import struct
import subprocess
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


GRAPHIC_EQ_10_FREQS: tuple[int, ...] = (31, 62, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)


def _resolve_ffmpeg_bin() -> str:
    for candidate in (shutil.which("ffmpeg"), "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"):
        if candidate and Path(candidate).is_file():
            return candidate
    raise FileNotFoundError("ffmpeg binary not found; install via `brew install ffmpeg`.")


@dataclass(frozen=True)
class EqBand:
    """Custom parametric EQ point boost or cut."""

    freq_hz: float
    gain_db: float
    q: float = 1.4


@dataclass(frozen=True)
class TimelineAudioClip:
    """A single trimmed clip on a DaVinci Resolve audio track."""

    file_path: str
    tl_start_sec: float
    tl_end_sec: float
    src_start_sec: float
    src_duration_sec: float
    name: str = ""


@dataclass
class VoiceEnhanceSettings:
    """Full Audacity-class studio voice mastering chain settings."""

    preset: str = "studio_5k_mic"

    # Repair & Cleanup (Audacity Clip Fix, Click Removal, Hum Notch)
    declip_enabled: bool = False
    declick_enabled: bool = False
    declick_threshold: float = 2.0  # 1.0..10.0 (lower = more sensitive)
    hum_notch_hz: int = 0  # 0 = off, 50 = India/EU mains (+100/150Hz), 60 = US mains (+120/180Hz)

    # Noise reduction (set denoise_enabled=False for manual noise workflow)
    denoise_enabled: bool = True
    denoise_strength_db: float = 12.0  # 0..25 dB
    denoise_floor_db: float = -35.0  # -80..-20 dB
    noise_gate_enabled: bool = True
    noise_gate_threshold_db: float = -42.0  # -65..-20 dB
    noise_gate_attack_ms: float = 10.0  # 1..100 ms
    noise_gate_release_ms: float = 180.0  # 20..800 ms
    noise_gate_range_db: float = -18.4  # -60..-3 dB (~0.12 linear)

    # Multi-band Equalizer & 10-Band Graphic EQ (dB gains, -12..+12)
    highpass_hz: float = 85.0  # 0 = off, typical 60..140 Hz
    lowpass_hz: float = 0.0  # 0 = off, typical 14000..18000 Hz
    bass_gain_db: float = 3.5  # 130 Hz warm low shelf
    mud_cut_db: float = -3.5  # 320 Hz boxy bedroom/laptop mic cut
    mid_gain_db: float = 0.5  # 1200 Hz body/clarity
    presence_gain_db: float = 3.5  # 3500 Hz vocal sharpening/clarity
    treble_gain_db: float = 2.5  # 9000 Hz studio air (boost >0, cut <0)
    graphic_eq_10: dict[str, float] = field(default_factory=dict)  # "31".."16000" -> dB
    custom_bands: list[EqBand] = field(default_factory=list)

    # Sibilance & Dynamics (Speech Auto-Leveler, De-Esser, Compressor, Multiband, Limiter)
    speech_leveler_enabled: bool = False
    speech_leveler_expansion: float = 4.0  # 1.5..12.0
    deesser_enabled: bool = True
    deesser_amount: float = 0.35  # 0.0..1.0
    compressor_enabled: bool = True
    compressor_threshold_db: float = -20.0  # -45..-2 dB
    compressor_ratio: float = 3.0  # 1.1..12.0
    compressor_attack_ms: float = 12.0  # 1..100 ms
    compressor_release_ms: float = 140.0  # 20..600 ms
    compressor_knee_db: float = 4.0  # 1..8 dB
    compressor_makeup_db: float = 2.0  # 0..12 dB
    multiband_enabled: bool = False  # 3-band broadcast mcompand

    # Polish & Ambience
    studio_reverb_amount: float = 0.0  # 0.0..0.40 (subtle room warmth)
    fade_in_sec: float = 0.0  # 0..5.0 s
    fade_out_sec: float = 0.0  # 0..5.0 s

    # Loudness Normalization (EBU R128) & Brickwall Limiter
    normalize_enabled: bool = True
    limiter_enabled: bool = True
    target_lufs: float = -14.0  # YouTube standard -14 LUFS, Podcast -16 LUFS
    true_peak_db: float = -1.0  # True-peak ceiling


@dataclass(frozen=True)
class VoicePresetSpec:
    id: str
    label: str
    description: str
    settings: VoiceEnhanceSettings


VOICE_PRESETS: dict[str, VoicePresetSpec] = {
    "studio_5k_mic": VoicePresetSpec(
        id="studio_5k_mic",
        label="₹5,000 Studio Mic",
        description="Turns thin MacBook/phone mics warm, crisp, and broadcast-balanced (-14 LUFS).",
        settings=VoiceEnhanceSettings(
            preset="studio_5k_mic",
            denoise_enabled=True,
            denoise_strength_db=12.0,
            denoise_floor_db=-35.0,
            noise_gate_enabled=True,
            noise_gate_threshold_db=-44.0,
            highpass_hz=85.0,
            bass_gain_db=3.5,
            mud_cut_db=-3.5,
            mid_gain_db=0.5,
            presence_gain_db=3.5,
            treble_gain_db=2.5,
            deesser_enabled=True,
            deesser_amount=0.35,
            compressor_enabled=True,
            compressor_threshold_db=-20.0,
            compressor_ratio=3.0,
            normalize_enabled=True,
            target_lufs=-14.0,
            true_peak_db=-1.0,
        ),
    ),
    "crisp_youtube": VoicePresetSpec(
        id="crisp_youtube",
        label="Crisp YouTube",
        description="Punchy high-clarity commentary with strong presence sharpening for tech/tutorial videos.",
        settings=VoiceEnhanceSettings(
            preset="crisp_youtube",
            declick_enabled=True,
            declick_threshold=2.5,
            denoise_enabled=True,
            denoise_strength_db=10.0,
            denoise_floor_db=-36.0,
            noise_gate_enabled=True,
            noise_gate_threshold_db=-45.0,
            highpass_hz=90.0,
            bass_gain_db=2.5,
            mud_cut_db=-4.0,
            mid_gain_db=1.0,
            presence_gain_db=4.5,
            treble_gain_db=3.0,
            speech_leveler_enabled=True,
            speech_leveler_expansion=3.5,
            deesser_enabled=True,
            deesser_amount=0.45,
            compressor_enabled=True,
            compressor_threshold_db=-18.0,
            compressor_ratio=3.5,
            normalize_enabled=True,
            target_lufs=-14.0,
            true_peak_db=-1.0,
        ),
    ),
    "warm_podcast": VoicePresetSpec(
        id="warm_podcast",
        label="Warm Podcast",
        description="Deep radio chest warmth with multiband broadcast polish for long-form listening (-16 LUFS).",
        settings=VoiceEnhanceSettings(
            preset="warm_podcast",
            denoise_enabled=True,
            denoise_strength_db=10.0,
            denoise_floor_db=-38.0,
            noise_gate_enabled=False,
            noise_gate_threshold_db=-48.0,
            highpass_hz=75.0,
            bass_gain_db=4.5,
            mud_cut_db=-2.5,
            mid_gain_db=0.0,
            presence_gain_db=2.0,
            treble_gain_db=-1.5,
            deesser_enabled=True,
            deesser_amount=0.30,
            compressor_enabled=True,
            compressor_threshold_db=-22.0,
            compressor_ratio=2.5,
            multiband_enabled=True,
            normalize_enabled=True,
            target_lufs=-16.0,
            true_peak_db=-1.0,
        ),
    ),
    "phone_rescue": VoicePresetSpec(
        id="phone_rescue",
        label="Phone / Laptop Rescue",
        description="Full Audacity repair (Clip Fix + Click Removal + Denoise + Auto-Leveler) for rough recordings.",
        settings=VoiceEnhanceSettings(
            preset="phone_rescue",
            declip_enabled=True,
            declick_enabled=True,
            declick_threshold=2.0,
            denoise_enabled=True,
            denoise_strength_db=18.0,
            denoise_floor_db=-30.0,
            noise_gate_enabled=True,
            noise_gate_threshold_db=-40.0,
            highpass_hz=100.0,
            lowpass_hz=15500.0,
            bass_gain_db=3.0,
            mud_cut_db=-5.0,
            mid_gain_db=1.5,
            presence_gain_db=5.0,
            treble_gain_db=2.0,
            speech_leveler_enabled=True,
            speech_leveler_expansion=5.0,
            deesser_enabled=True,
            deesser_amount=0.50,
            compressor_enabled=True,
            compressor_threshold_db=-22.0,
            compressor_ratio=4.0,
            normalize_enabled=True,
            target_lufs=-14.0,
            true_peak_db=-1.0,
        ),
    ),
    "eq_only_manual_noise": VoicePresetSpec(
        id="eq_only_manual_noise",
        label="Manual Noise (EQ + Norm Only)",
        description="Skips automatic denoiser & gate so you can clean noise manually; runs full EQ, sharpen & -14 LUFS norm.",
        settings=VoiceEnhanceSettings(
            preset="eq_only_manual_noise",
            denoise_enabled=False,
            denoise_strength_db=0.0,
            denoise_floor_db=-35.0,
            noise_gate_enabled=False,
            noise_gate_threshold_db=-45.0,
            highpass_hz=85.0,
            bass_gain_db=3.5,
            mud_cut_db=-3.5,
            mid_gain_db=0.5,
            presence_gain_db=3.5,
            treble_gain_db=2.5,
            deesser_enabled=True,
            deesser_amount=0.35,
            compressor_enabled=True,
            compressor_threshold_db=-20.0,
            compressor_ratio=3.0,
            normalize_enabled=True,
            target_lufs=-14.0,
            true_peak_db=-1.0,
        ),
    ),
}


def get_preset_settings(preset_id: str) -> VoiceEnhanceSettings:
    """Return a fresh copy of settings for a named preset."""
    spec = VOICE_PRESETS.get(preset_id)
    if spec is None:
        raise ValueError(f"Unknown voice preset: '{preset_id}'. Valid: {', '.join(VOICE_PRESETS)}")
    s = spec.settings
    return VoiceEnhanceSettings(
        preset=s.preset,
        declip_enabled=s.declip_enabled,
        declick_enabled=s.declick_enabled,
        declick_threshold=s.declick_threshold,
        hum_notch_hz=s.hum_notch_hz,
        denoise_enabled=s.denoise_enabled,
        denoise_strength_db=s.denoise_strength_db,
        denoise_floor_db=s.denoise_floor_db,
        noise_gate_enabled=s.noise_gate_enabled,
        noise_gate_threshold_db=s.noise_gate_threshold_db,
        noise_gate_attack_ms=s.noise_gate_attack_ms,
        noise_gate_release_ms=s.noise_gate_release_ms,
        noise_gate_range_db=s.noise_gate_range_db,
        highpass_hz=s.highpass_hz,
        lowpass_hz=s.lowpass_hz,
        bass_gain_db=s.bass_gain_db,
        mud_cut_db=s.mud_cut_db,
        mid_gain_db=s.mid_gain_db,
        presence_gain_db=s.presence_gain_db,
        treble_gain_db=s.treble_gain_db,
        graphic_eq_10=dict(s.graphic_eq_10),
        custom_bands=list(s.custom_bands),
        speech_leveler_enabled=s.speech_leveler_enabled,
        speech_leveler_expansion=s.speech_leveler_expansion,
        deesser_enabled=s.deesser_enabled,
        deesser_amount=s.deesser_amount,
        compressor_enabled=s.compressor_enabled,
        compressor_threshold_db=s.compressor_threshold_db,
        compressor_ratio=s.compressor_ratio,
        compressor_attack_ms=s.compressor_attack_ms,
        compressor_release_ms=s.compressor_release_ms,
        compressor_knee_db=s.compressor_knee_db,
        compressor_makeup_db=s.compressor_makeup_db,
        multiband_enabled=s.multiband_enabled,
        studio_reverb_amount=s.studio_reverb_amount,
        fade_in_sec=s.fade_in_sec,
        fade_out_sec=s.fade_out_sec,
        normalize_enabled=s.normalize_enabled,
        limiter_enabled=s.limiter_enabled,
        target_lufs=s.target_lufs,
        true_peak_db=s.true_peak_db,
    )


def _db_to_linear(db: float) -> float:
    return math.pow(10.0, db / 20.0)


def build_voice_filter_chain(settings: VoiceEnhanceSettings, duration_sec: float | None = None) -> str:
    """Build the ordered Audacity-class FFmpeg audio filter graph (excluding two-pass loudnorm)."""
    filters: list[str] = []

    # 1. Audacity Repair Stage — Clip Fix & Click/Pop Removal (must run first on raw peaks)
    if settings.declip_enabled:
        filters.append("adeclip")

    if settings.declick_enabled:
        thresh = max(1.0, min(10.0, float(settings.declick_threshold)))
        filters.append(f"adeclick=t={thresh:.1f}:w=55")

    # 2. Sub-bass rumble cut & optional high-frequency hiss low-pass
    if settings.highpass_hz > 20.0:
        filters.append(f"highpass=f={settings.highpass_hz:.1f}:p=2")

    if settings.lowpass_hz >= 6000.0:
        lp = max(6000.0, min(20000.0, float(settings.lowpass_hz)))
        filters.append(f"lowpass=f={lp:.1f}:p=2")

    # 3. Surgical 50 Hz / 60 Hz Power-Line Hum Notch (+ 2nd & 3rd harmonics)
    if settings.hum_notch_hz in (50, 60):
        base_hz = int(settings.hum_notch_hz)
        for mult in (1, 2, 3):
            filters.append(f"bandreject=f={base_hz * mult}:t=q:w=18")

    # 4. Adaptive FFT spectral denoiser (skipped completely when user chooses manual noise)
    if settings.denoise_enabled and settings.denoise_strength_db > 0.0:
        nr = max(0.01, min(97.0, float(settings.denoise_strength_db)))
        nf = max(-80.0, min(-20.0, float(settings.denoise_floor_db)))
        filters.append(f"afftdn=nr={nr:.1f}:nf={nf:.1f}:tn=1")

    # 5. Vocal noise gate between phrases
    if settings.noise_gate_enabled:
        thresh_lin = max(0.0005, min(0.5, _db_to_linear(settings.noise_gate_threshold_db)))
        atk = max(1.0, min(100.0, float(settings.noise_gate_attack_ms)))
        rel = max(20.0, min(800.0, float(settings.noise_gate_release_ms)))
        rng_lin = max(0.001, min(0.8, _db_to_linear(settings.noise_gate_range_db)))
        filters.append(
            f"agate=threshold={thresh_lin:.6f}:ratio=2.5:attack={atk:.0f}:release={rel:.0f}:range={rng_lin:.3f}"
        )

    # 6. Subtractive EQ — mud cut (boxy MacBook/room resonance at 320 Hz)
    if abs(settings.mud_cut_db) >= 0.05:
        filters.append(f"equalizer=f=320.0:t=q:w=1.4:g={settings.mud_cut_db:.1f}")

    # 7. Additive EQ — bass warmth shelf (130 Hz)
    if abs(settings.bass_gain_db) >= 0.05:
        filters.append(f"bass=g={settings.bass_gain_db:.1f}:f=130.0:t=q:w=0.8")

    # 8. Mid clarity point (1200 Hz)
    if abs(settings.mid_gain_db) >= 0.05:
        filters.append(f"equalizer=f=1200.0:t=q:w=1.2:g={settings.mid_gain_db:.1f}")

    # 9. Presence / vocal sharpening boost (3500 Hz)
    if abs(settings.presence_gain_db) >= 0.05:
        filters.append(f"equalizer=f=3500.0:t=q:w=1.2:g={settings.presence_gain_db:.1f}")

    # 10. Treble shelf — treble boost (air) or treble cut (tame shrill mic) at 9000 Hz
    if abs(settings.treble_gain_db) >= 0.05:
        filters.append(f"treble=g={settings.treble_gain_db:.1f}:f=9000.0:t=q:w=0.8")

    # 11. Audacity-style 10-Band Graphic EQ (31 Hz .. 16 kHz)
    if settings.graphic_eq_10:
        for freq in GRAPHIC_EQ_10_FREQS:
            raw_gain = settings.graphic_eq_10.get(str(freq), 0.0)
            try:
                gain = max(-12.0, min(12.0, float(raw_gain)))
            except (TypeError, ValueError):
                continue
            if abs(gain) >= 0.05:
                filters.append(f"equalizer=f={float(freq):.1f}:t=q:w=1.4:g={gain:.1f}")

    # 12. Custom parametric EQ point boosts/cuts
    for band in settings.custom_bands:
        if abs(band.gain_db) < 0.05:
            continue
        freq = max(30.0, min(18000.0, float(band.freq_hz)))
        q = max(0.3, min(10.0, float(band.q)))
        gain = max(-18.0, min(18.0, float(band.gain_db)))
        filters.append(f"equalizer=f={freq:.1f}:t=q:w={q:.1f}:g={gain:.1f}")

    # 13. Speech Auto-Leveler (rides quiet vs. loud sentences smoothly before compression)
    if settings.speech_leveler_enabled:
        exp = max(1.5, min(12.0, float(settings.speech_leveler_expansion)))
        filters.append(f"speechnorm=e={exp:.1f}:r=0.0001:l=1")

    # 14. De-esser (tames harsh S/SH sibilance after vocal sharpening)
    if settings.deesser_enabled and settings.deesser_amount > 0.0:
        intensity = max(0.05, min(1.0, float(settings.deesser_amount)))
        filters.append(f"deesser=i={intensity:.2f}:m=0.5:f=0.5:s=o")

    # 15. Broadcast vocal compressor (with full Attack/Release/Knee/Makeup control)
    if settings.compressor_enabled:
        thresh_db = max(-45.0, min(-2.0, float(settings.compressor_threshold_db)))
        ratio = max(1.1, min(12.0, float(settings.compressor_ratio)))
        atk = max(1.0, min(100.0, float(settings.compressor_attack_ms)))
        rel = max(20.0, min(600.0, float(settings.compressor_release_ms)))
        knee = max(1.0, min(8.0, float(settings.compressor_knee_db)))
        makeup = max(0.0, min(12.0, float(settings.compressor_makeup_db)))
        filters.append(
            f"acompressor=threshold={thresh_db:.1f}dB:ratio={ratio:.1f}:"
            f"attack={atk:.0f}:release={rel:.0f}:makeup={makeup:.1f}:knee={knee:.1f}"
        )

    # 16. 3-Band Broadcast Multiband Compressor (tight lows <250Hz, controlled mids <3kHz, smooth highs)
    if settings.multiband_enabled:
        filters.append(
            "mcompand='0.005,0.1 6 -47/-40,-34/-34,-17/-33 250 | "
            "0.003,0.06 6 -47/-40,-34/-34,-17/-33 3000 | "
            "0.0005,0.03 6 -42/-36,-28/-28,-12/-24 22000'"
        )

    # 17. Subtle Studio Room Ambience (optional short vocal early-reflection warmth)
    if settings.studio_reverb_amount > 0.01:
        amt = max(0.02, min(0.40, float(settings.studio_reverb_amount)))
        d1 = round(amt * 0.45, 3)
        d2 = round(amt * 0.22, 3)
        filters.append(f"aecho=0.85:0.88:26|44:{d1}|{d2}")

    # 18. Optional Fade-In / Fade-Out
    if settings.fade_in_sec > 0.01:
        fi = max(0.02, min(5.0, float(settings.fade_in_sec)))
        filters.append(f"afade=t=in:st=0:d={fi:.3f}")

    if settings.fade_out_sec > 0.01 and duration_sec is not None and duration_sec > settings.fade_out_sec + 0.05:
        fo = max(0.02, min(5.0, float(settings.fade_out_sec)))
        st = max(0.0, duration_sec - fo)
        filters.append(f"afade=t=out:st={st:.3f}:d={fo:.3f}")

    return ",".join(filters) if filters else "anull"


@dataclass(frozen=True)
class AudioMetrics:
    duration_sec: float
    integrated_lufs: float
    rms_dbfs: float
    peak_dbfs: float
    noise_floor_dbfs: float
    sample_rate: int
    bit_depth: int


@dataclass(frozen=True)
class VoiceEnhanceResult:
    output_wav_path: str
    duration_sec: float
    sample_rate: int
    bit_depth: int
    filter_chain: str
    before_metrics: AudioMetrics
    after_metrics: AudioMetrics
    before_peaks: list[float]
    after_peaks: list[float]


def _measure_lufs_ffmpeg(audio_path: Path, extra_filter: str | None = None) -> dict[str, Any]:
    """Run FFmpeg loudnorm analysis pass and return parsed JSON measurements."""
    ffmpeg_bin = _resolve_ffmpeg_bin()
    af = "loudnorm=I=-14.0:TP=-1.0:LRA=11:print_format=json"
    if extra_filter and extra_filter != "anull":
        af = f"{extra_filter},{af}"

    cmd = [
        ffmpeg_bin,
        "-nostdin",
        "-hide_banner",
        "-i",
        str(audio_path),
        "-af",
        af,
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg loudnorm measure failed: {proc.stderr.strip()}")

    matches = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", proc.stderr, flags=re.DOTALL)
    if not matches:
        return {}
    try:
        return json.loads(matches[-1])
    except json.JSONDecodeError:
        return {}


def _read_wav_samples_mono(wav_path: Path) -> tuple[list[float], int, int]:
    """Read 16-bit or 24-bit PCM WAV into mono float samples in [-1.0, 1.0]."""
    with wave.open(str(wav_path), "rb") as wf:
        ch = wf.getnchannels()
        sr = wf.getframerate()
        sw = wf.getsampwidth()
        n_frames = wf.getnframes()
        raw = wf.readframes(n_frames)

    if sw == 2:
        total = len(raw) // 2
        vals = struct.unpack(f"<{total}h", raw)
        if ch == 1:
            samples = [v / 32768.0 for v in vals]
        else:
            samples = [
                sum(vals[i : i + ch]) / (ch * 32768.0)
                for i in range(0, total, ch)
            ]
        return samples, sr, 16

    if sw == 3:
        step = 3 * ch
        samples = []
        for i in range(0, len(raw) - step + 1, step):
            acc = 0.0
            for c in range(ch):
                off = i + c * 3
                val = int.from_bytes(raw[off : off + 3], byteorder="little", signed=True)
                acc += val / 8388608.0
            samples.append(acc / ch)
        return samples, sr, 24

    raise ValueError(f"Unsupported WAV sample width: {sw * 8}-bit")


def _safe_dbfs(linear_val: float, floor_db: float = -90.0) -> float:
    if linear_val <= 1e-9:
        return floor_db
    return max(floor_db, 20.0 * math.log10(linear_val))


def analyze_wav_metrics(
    wav_path: str | Path,
    num_bins: int = 240,
    measured_lufs: float | None = None,
) -> tuple[AudioMetrics, list[float]]:
    """Compute RMS, Peak, estimated noise floor, integrated LUFS, and UI waveform peaks."""
    path = Path(wav_path)
    if not path.is_file():
        raise FileNotFoundError(f"WAV file not found: {path}")

    samples, sr, bit_depth = _read_wav_samples_mono(path)
    n = len(samples)
    duration_sec = n / float(sr) if sr > 0 else 0.0

    if n == 0:
        empty = AudioMetrics(
            duration_sec=0.0,
            integrated_lufs=-70.0,
            rms_dbfs=-90.0,
            peak_dbfs=-90.0,
            noise_floor_dbfs=-90.0,
            sample_rate=sr,
            bit_depth=bit_depth,
        )
        return empty, []

    sum_sq = 0.0
    peak = 0.0
    for s in samples:
        a = abs(s)
        if a > peak:
            peak = a
        sum_sq += s * s
    rms = math.sqrt(sum_sq / n)

    # Estimate noise floor from the 15th percentile of 50ms frame RMS values
    frame_len = max(1, int(sr * 0.05))
    frame_rms_dbs: list[float] = []
    for start in range(0, n, frame_len):
        chunk = samples[start : start + frame_len]
        if not chunk:
            continue
        c_rms = math.sqrt(sum(v * v for v in chunk) / len(chunk))
        frame_rms_dbs.append(_safe_dbfs(c_rms))
    frame_rms_dbs.sort()
    p15_idx = min(len(frame_rms_dbs) - 1, int(len(frame_rms_dbs) * 0.15))
    noise_floor_db = frame_rms_dbs[p15_idx] if frame_rms_dbs else -90.0

    # Downsample waveform peaks for UI
    bins: list[float] = []
    if num_bins > 0:
        step = max(1, math.ceil(n / num_bins))
        for start in range(0, n, step):
            chunk = samples[start : start + step]
            bins.append(round(max((abs(v) for v in chunk), default=0.0), 4))
        bins = bins[:num_bins]

    if measured_lufs is None:
        info = _measure_lufs_ffmpeg(path)
        raw_i = info.get("input_i")
        try:
            lufs_val = float(raw_i)
            if not math.isfinite(lufs_val):
                lufs_val = _safe_dbfs(rms)
        except (TypeError, ValueError):
            lufs_val = _safe_dbfs(rms)
    else:
        lufs_val = measured_lufs

    metrics = AudioMetrics(
        duration_sec=round(duration_sec, 3),
        integrated_lufs=round(lufs_val, 2),
        rms_dbfs=round(_safe_dbfs(rms), 2),
        peak_dbfs=round(_safe_dbfs(peak), 2),
        noise_floor_dbfs=round(noise_floor_db, 2),
        sample_rate=sr,
        bit_depth=bit_depth,
    )
    return metrics, bins


def extract_voice_source_wav(
    media_path: str | Path,
    out_wav_path: str | Path,
    start_sec: float | None = None,
    duration_sec: float | None = None,
) -> Path:
    """Extract dialogue audio from any video or audio file as 48 kHz mono 16-bit PCM WAV."""
    src = Path(media_path)
    if not src.is_file():
        raise FileNotFoundError(f"Source media file not found: {src}")

    out_path = Path(out_wav_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cmd = [_resolve_ffmpeg_bin(), "-nostdin", "-y", "-hide_banner", "-loglevel", "error"]
    if start_sec is not None and start_sec > 0:
        cmd.extend(["-ss", f"{start_sec:.6f}"])
    cmd.extend(["-i", str(src), "-vn"])
    if duration_sec is not None and duration_sec > 0:
        cmd.extend(["-t", f"{duration_sec:.6f}"])
    cmd.extend(
        [
            "-ac",
            "1",
            "-ar",
            "48000",
            "-c:a",
            "pcm_s16le",
            "-f",
            "wav",
            str(out_path),
        ]
    )
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not out_path.is_file():
        raise RuntimeError(f"ffmpeg voice extraction failed: {proc.stderr.strip()}")
    return out_path


def assemble_timeline_voice_wav(
    clips: list[TimelineAudioClip],
    out_wav_path: str | Path,
    sample_rate: int = 48000,
) -> tuple[Path, int]:
    """Stitch all trimmed clips from a Resolve audio track into one timeline-synced 48 kHz mono WAV.

    Preserves exact timeline positions (inserting silence in gaps between clips) so the enhanced
    output drops back onto the Resolve timeline at 0.0s in perfect lip-sync.
    """
    valid_clips = [
        c
        for c in clips
        if c.file_path
        and Path(c.file_path).is_file()
        and c.tl_end_sec > c.tl_start_sec
        and c.src_duration_sec > 0.0
    ]
    if not valid_clips:
        raise ValueError("No valid audio clips found on the selected timeline track.")

    valid_clips.sort(key=lambda c: c.tl_start_sec)
    total_dur_sec = max(c.tl_end_sec for c in valid_clips)
    total_samples = max(1, int(math.ceil(total_dur_sec * sample_rate)))

    out_buf = array.array("h", [0]) * total_samples
    out_path = Path(out_wav_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_dir = out_path.parent / "_clip_parts"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    extracted = 0
    try:
        for idx, clip in enumerate(valid_clips):
            part_wav = tmp_dir / f"part_{idx:04d}.wav"
            clip_dur = min(clip.src_duration_sec, clip.tl_end_sec - clip.tl_start_sec)
            if clip_dur <= 0.005:
                continue
            extract_voice_source_wav(
                clip.file_path,
                part_wav,
                start_sec=max(0.0, clip.src_start_sec),
                duration_sec=clip_dur,
            )
            with wave.open(str(part_wav), "rb") as wf:
                raw = wf.readframes(wf.getnframes())
            part_pcm = array.array("h")
            part_pcm.frombytes(raw)

            start_idx = max(0, int(round(clip.tl_start_sec * sample_rate)))
            max_slot = max(0, int(round((clip.tl_end_sec - clip.tl_start_sec) * sample_rate)))
            n_copy = min(len(part_pcm), max_slot, total_samples - start_idx)
            if n_copy > 0:
                for j in range(n_copy):
                    pos = start_idx + j
                    mixed = out_buf[pos] + part_pcm[j]
                    if mixed > 32767:
                        mixed = 32767
                    elif mixed < -32768:
                        mixed = -32768
                    out_buf[pos] = mixed
                extracted += 1
            part_wav.unlink(missing_ok=True)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

    if extracted == 0:
        raise ValueError("No valid audio clips could be decoded from the selected timeline track.")

    with wave.open(str(out_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(out_buf.tobytes())

    return out_path, extracted


def enhance_voice_audio(
    input_wav_path: str | Path,
    output_wav_path: str | Path,
    settings: VoiceEnhanceSettings,
) -> VoiceEnhanceResult:
    """Run the full Audacity-class studio voice mastering chain and write a 48 kHz / 24-bit WAV."""
    src = Path(input_wav_path)
    if not src.is_file():
        raise FileNotFoundError(f"Input audio file not found: {src}")

    out = Path(output_wav_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    before_metrics, before_peaks = analyze_wav_metrics(src)
    dsp_chain = build_voice_filter_chain(settings, duration_sec=before_metrics.duration_sec)

    full_chain_parts: list[str] = []
    if dsp_chain and dsp_chain != "anull":
        full_chain_parts.append(dsp_chain)

    target_tp = max(-3.0, min(-0.1, float(settings.true_peak_db)))

    if settings.normalize_enabled:
        target_i = max(-24.0, min(-8.0, float(settings.target_lufs)))
        measured = _measure_lufs_ffmpeg(src, extra_filter=dsp_chain)
        try:
            m_i = float(measured.get("input_i", "nan"))
            m_tp = float(measured.get("input_tp", "nan"))
            m_lra = float(measured.get("input_lra", "nan"))
            m_thresh = float(measured.get("input_thresh", "nan"))
            m_offset = float(measured.get("target_offset", "nan"))
            have_linear = all(math.isfinite(x) for x in (m_i, m_tp, m_lra, m_thresh, m_offset)) and m_i > -60.0
        except (TypeError, ValueError):
            have_linear = False

        if have_linear:
            full_chain_parts.append(
                f"loudnorm=I={target_i:.1f}:TP={target_tp:.1f}:LRA=11:"
                f"measured_I={m_i:.2f}:measured_TP={m_tp:.2f}:"
                f"measured_LRA={m_lra:.2f}:measured_thresh={m_thresh:.2f}:"
                f"offset={m_offset:.2f}:linear=true"
            )
        else:
            full_chain_parts.append(f"loudnorm=I={target_i:.1f}:TP={target_tp:.1f}:LRA=11")

    if settings.normalize_enabled or settings.limiter_enabled:
        peak_lin = max(0.5, min(0.98, _db_to_linear(target_tp)))
        full_chain_parts.append(f"alimiter=limit={peak_lin:.4f}:attack=5:release=50")

    final_chain = ",".join(full_chain_parts) if full_chain_parts else "anull"

    cmd = [
        _resolve_ffmpeg_bin(),
        "-nostdin",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(src),
        "-af",
        final_chain,
        "-ac",
        "1",
        "-ar",
        "48000",
        "-c:a",
        "pcm_s24le",
        "-f",
        "wav",
        str(out),
    ]
    proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not out.is_file():
        raise RuntimeError(f"ffmpeg voice enhancement failed: {proc.stderr.strip()}")

    after_metrics, after_peaks = analyze_wav_metrics(out)

    return VoiceEnhanceResult(
        output_wav_path=str(out.resolve()),
        duration_sec=after_metrics.duration_sec,
        sample_rate=after_metrics.sample_rate,
        bit_depth=after_metrics.bit_depth,
        filter_chain=final_chain,
        before_metrics=before_metrics,
        after_metrics=after_metrics,
        before_peaks=before_peaks,
        after_peaks=after_peaks,
    )
