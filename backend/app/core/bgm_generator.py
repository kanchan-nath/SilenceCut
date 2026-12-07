"""Free local multi-backend BGM generator: built-in Procedural Musical Bed, Local Stem Library, Stable Audio 3.0 Small, and ACE-Step 1.5 MLX."""

from __future__ import annotations

import gc
import hashlib
import importlib.util
import math
import shutil
import subprocess
from pathlib import Path
from typing import Any

import numpy as np

from app.core.bgm_analyzer import BGM_SAMPLE_RATE, write_stereo_wav
from app.core.ffmpeg_io import resolve_ffmpeg_bin

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_STEM_LIBRARY_DIR = REPO_ROOT / "bgm_library"
AUDIO_EXTS = {".wav", ".mp3", ".m4a", ".flac", ".ogg", ".aac"}

KEY_PROGRESSIONS: dict[str, list[list[int]]] = {
    "A minor": [[57, 60, 64, 67], [53, 57, 60, 64], [60, 64, 67, 71], [55, 59, 62, 67]],
    "C major": [[60, 64, 67, 71], [57, 60, 64, 67], [53, 57, 60, 64], [55, 59, 62, 67]],
    "D minor": [[50, 53, 57, 60], [58, 62, 65, 69], [53, 57, 60, 64], [55, 58, 62, 65]],
    "E minor": [[52, 55, 59, 62], [60, 64, 67, 71], [55, 59, 62, 66], [50, 54, 57, 62]],
    "G major": [[55, 59, 62, 66], [52, 55, 59, 62], [60, 64, 67, 71], [50, 54, 57, 62]],
    "F major": [[53, 57, 60, 64], [50, 53, 57, 60], [58, 62, 65, 69], [60, 64, 67, 70]],
}


def _midi_to_hz(midi: float) -> float:
    return 440.0 * (2.0 ** ((midi - 69.0) / 12.0))


def _count_stem_tracks(lib_dir: Path) -> int:
    if not lib_dir.is_dir():
        return 0
    return sum(1 for p in lib_dir.rglob("*") if p.is_file() and p.suffix.lower() in AUDIO_EXTS)


def get_available_engines() -> list[dict[str, Any]]:
    """Inspect local Mac environment and report availability for all 4 free local BGM backends."""
    stem_count = _count_stem_tracks(DEFAULT_STEM_LIBRARY_DIR)
    has_torch = importlib.util.find_spec("torch") is not None
    has_sao = importlib.util.find_spec("stable_audio_tools") is not None
    has_acestep_bin = shutil.which("acestep") is not None

    return [
        {
            "id": "procedural_bed",
            "name": "Procedural Musical Bed (Built-in DSP)",
            "available": True,
            "cost": "Free (Built-in DSP)",
            "license": "Built-in (100% Royalty-Free)",
            "ram_gb": 0.1,
            "speed_hint": "< 1s / scene",
            "setup_hint": "Ready out of the box — pure NumPy + FFmpeg warm Rhodes/pad/pulse synthesis.",
        },
        {
            "id": "stem_library",
            "name": "Local Stem Library",
            "available": stem_count > 0,
            "cost": "Free (Local Stems)",
            "license": "Your Royalty-Free / CC0 Stems",
            "ram_gb": 0.2,
            "speed_hint": "< 1s / scene",
            "track_count": stem_count,
            "library_dir": str(DEFAULT_STEM_LIBRARY_DIR),
            "setup_hint": f"Drop royalty-free .wav/.mp3 loops into {DEFAULT_STEM_LIBRARY_DIR}/<mood>/ to enable.",
        },
        {
            "id": "stable_audio_3_small",
            "name": "Stable Audio 3.0 Small (Local AI)",
            "available": bool(has_torch and has_sao),
            "cost": "Free (< $1M revenue)",
            "license": "Stability AI Community License",
            "ram_gb": 2.0,
            "speed_hint": "5–10s / scene (M2)",
            "setup_hint": "Install `pip install stable-audio-tools torch torchaudio` + free Hugging Face token.",
        },
        {
            "id": "acestep_mlx",
            "name": "ACE-Step 1.5 MLX (Local Studio HQ)",
            "available": bool(has_acestep_bin),
            "cost": "Free (Apache 2.0)",
            "license": "Apache 2.0 — 100% Commercial",
            "ram_gb": 6.5,
            "speed_hint": "10–22s / scene (M2)",
            "setup_hint": "Install `acestep` CLI (Apache 2.0 MLX) on PATH to enable Studio HQ generation.",
        },
    ]


def _ffmpeg_warmth_cleanup(in_wav: Path, out_wav: Path) -> Path:
    """Apply subtle 40 Hz HPF + 9.5 kHz air roll-off + gentle 2.2 kHz vocal-pocket warmth."""
    try:
        ffmpeg_bin = resolve_ffmpeg_bin()
    except FileNotFoundError:
        shutil.copyfile(in_wav, out_wav)
        return out_wav

    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(in_wav),
        "-af",
        "highpass=f=40,lowpass=f=9500,equalizer=f=2200:t=q:w=1.2:g=-2.5",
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
        shutil.copyfile(in_wav, out_wav)
    return out_wav


def _synthesize_procedural_bed(
    duration_sec: float,
    bpm: int,
    musical_key: str,
    mood: str,
    energy: float,
    seed: int,
    out_wav: Path,
) -> Path:
    """Synthesize a warm, stereo, voiceover-safe YouTube musical bed in pure NumPy + FFmpeg."""
    sr = BGM_SAMPLE_RATE
    n_samples = max(sr, int(round(duration_sec * sr)))
    rng = np.random.default_rng(seed)

    chords = KEY_PROGRESSIONS.get(musical_key, KEY_PROGRESSIONS["A minor"])
    beat_sec = 60.0 / float(max(60, min(180, bpm)))
    bar_sec = beat_sec * 4.0
    bar_samples = max(1, int(round(bar_sec * sr)))
    n_bars = max(1, int(math.ceil(n_samples / float(bar_samples))))

    left = np.zeros(n_samples, dtype=np.float32)
    right = np.zeros(n_samples, dtype=np.float32)

    for b in range(n_bars):
        s0 = b * bar_samples
        s1 = min(n_samples, s0 + bar_samples)
        seg_n = s1 - s0
        if seg_n < 16:
            break
        t = np.arange(seg_n, dtype=np.float32) / float(sr)
        chord = chords[b % len(chords)]

        att = min(seg_n // 3, int(round(0.35 * sr)))
        rel = min(seg_n // 3, int(round(0.45 * sr)))
        env = np.ones(seg_n, dtype=np.float32)
        if att > 4:
            env[:att] = np.sin(np.linspace(0.0, 0.5 * math.pi, att, dtype=np.float32))
        if rel > 4:
            env[-rel:] = np.cos(np.linspace(0.0, 0.5 * math.pi, rel, dtype=np.float32))

        pad_l = np.zeros(seg_n, dtype=np.float32)
        pad_r = np.zeros(seg_n, dtype=np.float32)
        for ni, midi in enumerate(chord):
            hz = _midi_to_hz(midi)
            detune = 1.0 + (0.0025 if ni % 2 == 0 else -0.0025)
            wave_l = 0.72 * np.sin(2.0 * math.pi * hz * t) + 0.22 * np.sin(4.0 * math.pi * hz * t) + 0.06 * np.sin(6.0 * math.pi * hz * t)
            wave_r = 0.72 * np.sin(2.0 * math.pi * (hz * detune) * t) + 0.22 * np.sin(4.0 * math.pi * (hz * detune) * t)
            pad_l += wave_l.astype(np.float32)
            pad_r += wave_r.astype(np.float32)

        pad_gain = 0.14 if mood != "dramatic_pause" else 0.18
        left[s0:s1] += (pad_l / len(chord)) * env * pad_gain
        right[s0:s1] += (pad_r / len(chord)) * env * pad_gain

        root_hz = _midi_to_hz(chord[0] - 12)
        if mood in ("hook_tension", "build_momentum"):
            pulse_rate = 2.0 / beat_sec
            sub_mod = 0.55 + 0.45 * np.maximum(0.0, np.sin(2.0 * math.pi * pulse_rate * t))
        else:
            sub_mod = np.exp(-t * 0.45)
        sub = (np.sin(2.0 * math.pi * root_hz * t) * sub_mod * env * (0.16 + 0.08 * energy)).astype(np.float32)
        left[s0:s1] += sub
        right[s0:s1] += sub

    if mood != "dramatic_pause":
        step_sec = beat_sec * (0.5 if mood in ("build_momentum", "curious_pluck") else 1.0)
        step_samples = max(1, int(round(step_sec * sr)))
        pluck_len = min(step_samples, int(round(0.32 * sr)))
        pt = np.arange(pluck_len, dtype=np.float32) / float(sr)
        pluck_env = (1.0 - np.exp(-pt / 0.008)) * np.exp(-pt / 0.11)
        pluck_gain = 0.08 + 0.06 * energy

        n_steps = int(n_samples // step_samples)
        for st in range(n_steps):
            if mood == "tech_explain_minimal" and st % 2 == 1:
                continue
            pos = st * step_samples
            end = min(n_samples, pos + pluck_len)
            ln = end - pos
            bar_idx = pos // bar_samples
            chord = chords[bar_idx % len(chords)]
            note = chord[(st + int(rng.integers(0, 2))) % len(chord)] + 12
            hz = _midi_to_hz(note)
            tone = (0.8 * np.sin(2.0 * math.pi * hz * pt[:ln]) + 0.2 * np.sin(4.0 * math.pi * hz * pt[:ln])) * pluck_env[:ln] * pluck_gain
            pan_l = 0.62 if st % 2 == 0 else 0.38
            left[pos:end] += tone.astype(np.float32) * pan_l
            right[pos:end] += tone.astype(np.float32) * (1.0 - pan_l)

    if mood in ("hook_tension", "build_momentum", "curious_pluck", "warm_outro"):
        beat_samples = max(1, int(round(beat_sec * sr)))
        kick_len = int(round(0.14 * sr))
        kt = np.arange(kick_len, dtype=np.float32) / float(sr)
        kick_freq = 44.0 + 75.0 * np.exp(-kt / 0.025)
        kick_phase = 2.0 * math.pi * np.cumsum(kick_freq) / float(sr)
        kick = (np.sin(kick_phase) * np.exp(-kt / 0.05) * (0.14 * energy)).astype(np.float32)

        tick_len = int(round(0.03 * sr))
        tt = np.arange(tick_len, dtype=np.float32) / float(sr)
        raw_noise = rng.standard_normal(tick_len).astype(np.float32)
        tick = (np.convolve(raw_noise, np.array([0.25, 0.5, 0.25], dtype=np.float32), mode="same") * np.exp(-tt / 0.008) * (0.035 * energy)).astype(np.float32)

        n_beats = int(n_samples // beat_samples)
        for bi in range(n_beats):
            pos = bi * beat_samples
            if bi % 2 == 0 and pos + kick_len <= n_samples:
                left[pos : pos + kick_len] += kick
                right[pos : pos + kick_len] += kick
            if pos + tick_len <= n_samples:
                left[pos : pos + tick_len] += tick * 0.6
                right[pos : pos + tick_len] += tick * 0.4

    stereo = np.stack([left, right], axis=1)
    peak = float(np.max(np.abs(stereo))) if stereo.size else 1.0
    if peak > 0.85:
        stereo *= 0.85 / peak

    raw_tmp = out_wav.with_suffix(".raw.wav")
    write_stereo_wav(raw_tmp, stereo, sample_rate=sr, bit_depth=16)
    _ffmpeg_warmth_cleanup(raw_tmp, out_wav)
    raw_tmp.unlink(missing_ok=True)
    return out_wav


def _render_from_stem_library(mood: str, duration_sec: float, seed: int, out_wav: Path) -> Path:
    mood_dir = DEFAULT_STEM_LIBRARY_DIR / mood
    candidates = [p for p in mood_dir.glob("*") if p.is_file() and p.suffix.lower() in AUDIO_EXTS] if mood_dir.is_dir() else []
    if not candidates and DEFAULT_STEM_LIBRARY_DIR.is_dir():
        candidates = [p for p in DEFAULT_STEM_LIBRARY_DIR.rglob("*") if p.is_file() and p.suffix.lower() in AUDIO_EXTS]
    if not candidates:
        raise FileNotFoundError(f"No stems found in {DEFAULT_STEM_LIBRARY_DIR}. Add royalty-free .wav/.mp3 files.")

    chosen = sorted(candidates)[seed % len(candidates)]
    ffmpeg_bin = resolve_ffmpeg_bin()
    cmd = [
        ffmpeg_bin,
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-stream_loop",
        "-1",
        "-i",
        str(chosen),
        "-t",
        f"{duration_sec:.3f}",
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
        raise RuntimeError(f"Stem library render failed: {proc.stderr.strip()}")
    return out_wav


def _render_from_acestep_cli(scene: dict[str, Any], duration_sec: float, out_wav: Path) -> Path:
    acestep_bin = shutil.which("acestep")
    if not acestep_bin:
        raise RuntimeError("acestep CLI not found on PATH. Install ACE-Step 1.5 MLX or use procedural_bed / stem_library.")
    raw_tmp = out_wav.with_suffix(".acestep.wav")
    cmd = [
        acestep_bin,
        "--style",
        str(scene.get("prompt", "")),
        "--duration",
        str(int(round(duration_sec))),
        "--audio-format",
        "wav",
        "--output",
        str(raw_tmp),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not raw_tmp.is_file():
        raise RuntimeError(f"ACE-Step CLI failed: {proc.stderr.strip()}")
    _ffmpeg_warmth_cleanup(raw_tmp, out_wav)
    raw_tmp.unlink(missing_ok=True)
    return out_wav


def _render_from_stable_audio(scene: dict[str, Any], duration_sec: float, out_wav: Path) -> Path:
    if importlib.util.find_spec("stable_audio_tools") is None or importlib.util.find_spec("torch") is None:
        raise RuntimeError("stable_audio_tools / torch not installed. Install them or use procedural_bed / stem_library.")
    import torch  # type: ignore
    from stable_audio_tools import get_pretrained_model  # type: ignore
    from stable_audio_tools.inference.generation import generate_diffusion_cond  # type: ignore

    model = None
    try:
        device = "mps" if torch.backends.mps.is_available() else "cpu"
        model, model_config = get_pretrained_model("stabilityai/stable-audio-open-small")
        model = model.to(device)
        sr = int(model_config["sample_rate"])
        conditioning = [{"prompt": scene.get("prompt", ""), "seconds_start": 0, "seconds_total": duration_sec}]
        output = generate_diffusion_cond(
            model,
            steps=8,
            cfg_scale=1.0,
            conditioning=conditioning,
            sample_size=int(round(duration_sec * sr)),
            sigma_min=0.3,
            sigma_max=500,
            sampler_type="pingpong",
            device=device,
        )
        audio = output[0].detach().cpu().numpy().T.astype(np.float32)
        raw_tmp = out_wav.with_suffix(".sao.wav")
        write_stereo_wav(raw_tmp, audio, sample_rate=sr, bit_depth=16)
        _ffmpeg_warmth_cleanup(raw_tmp, out_wav)
        raw_tmp.unlink(missing_ok=True)
        return out_wav
    finally:
        del model
        gc.collect()
        if torch.backends.mps.is_available():
            torch.mps.empty_cache()


def generate_scene_audio(
    scene: dict[str, Any],
    out_dir: str | Path,
    backend: str = "procedural_bed",
    pad_tail_sec: float = 1.5,
    allow_fallback: bool = False,
) -> dict[str, Any]:
    """Generate or fetch a cached 48 kHz stereo WAV for one BgmSceneCue."""
    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)

    scene_id = str(scene.get("id") or "scene_01")
    mood = str(scene.get("mood") or "tech_explain_minimal")
    prompt = str(scene.get("prompt") or "")
    bpm = int(scene.get("bpm") or 108)
    musical_key = str(scene.get("musical_key") or "A minor")
    energy = float(scene.get("energy") or 0.5)
    seed = int(scene.get("seed") or 42)
    start_sec = float(scene.get("start_sec") or 0.0)
    end_sec = float(scene.get("end_sec") or (start_sec + 10.0))
    duration_sec = round(max(1.0, (end_sec - start_sec) + max(0.0, pad_tail_sec)), 2)

    cache_payload = f"{backend}|{mood}|{prompt}|{bpm}|{musical_key}|{energy:.2f}|{duration_sec:.2f}|{seed}"
    cache_key = hashlib.sha256(cache_payload.encode("utf-8")).hexdigest()[:16]
    target_wav = out_root / f"{scene_id}_{cache_key[:12]}.wav"

    if target_wav.is_file() and target_wav.stat().st_size > 1024:
        return {
            "scene_id": scene_id,
            "audio_path": str(target_wav.resolve()),
            "backend": backend,
            "requested_backend": backend,
            "fallback_used": False,
            "duration_sec": duration_sec,
            "sample_rate": BGM_SAMPLE_RATE,
            "channels": 2,
            "cached": True,
            "cache_key": cache_key,
        }

    actual_backend = backend
    fallback_used = False
    try:
        if backend == "procedural_bed":
            _synthesize_procedural_bed(duration_sec, bpm, musical_key, mood, energy, seed, target_wav)
        elif backend == "stem_library":
            _render_from_stem_library(mood, duration_sec, seed, target_wav)
        elif backend == "acestep_mlx":
            _render_from_acestep_cli(scene, duration_sec, target_wav)
        elif backend == "stable_audio_3_small":
            _render_from_stable_audio(scene, duration_sec, target_wav)
        else:
            raise ValueError(f"Unknown BGM backend: {backend}")
    except Exception:
        if not allow_fallback or backend == "procedural_bed":
            raise
        actual_backend = "procedural_bed"
        fallback_used = True
        _synthesize_procedural_bed(duration_sec, bpm, musical_key, mood, energy, seed, target_wav)

    return {
        "scene_id": scene_id,
        "audio_path": str(target_wav.resolve()),
        "backend": actual_backend,
        "requested_backend": backend,
        "fallback_used": fallback_used,
        "duration_sec": duration_sec,
        "sample_rate": BGM_SAMPLE_RATE,
        "channels": 2,
        "cached": False,
        "cache_key": cache_key,
    }
