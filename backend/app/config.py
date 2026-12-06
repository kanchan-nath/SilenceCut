"""Runtime configuration and MacBook M2 resource limits for SilenceCut."""

import os
from pathlib import Path
import tempfile

HOST = "127.0.0.1"
PORT = 8420

SAMPLE_RATE_HZ = 16000
VAD_WINDOW_SAMPLES = 512  # 32 ms @ 16 kHz (Silero VAD v5/v6 requirement)

TEMP_ROOT = Path(tempfile.gettempdir()) / "silencecut"
TEMP_MAX_AGE_SEC = 7200  # 2 hours

# Persistent media storage for all Resolve-imported generated assets (never auto-purged)
PERSISTENT_MEDIA_ROOT = Path(
    os.environ.get(
        "SILENCECUT_MEDIA_ROOT",
        str(Path.home() / "Movies" / "SilenceCut Media"),
    )
).expanduser()

# MacBook M2 16 GB RAM swap-protection thresholds before loading ASR / LLM weights
MIN_AVAILABLE_RAM_MB = 2500
CRITICAL_MIN_RAM_MB = 1400
PROOFREAD_MIN_RAM_MB = 2800

# Local Apple Silicon mlx-whisper models (tiny/base for Cool Cloud-SRT mode, small, large-v3-turbo-q4)
DEFAULT_WHISPER_MODEL_KEY = "large-v3-turbo-q4"
LIGHT_WHISPER_MODEL_KEYS: tuple[str, ...] = ("tiny", "base", "small")
SUPPORTED_WHISPER_MODELS: dict[str, str] = {
    "tiny": "mlx-community/whisper-tiny-mlx",
    "base": "mlx-community/whisper-base-mlx",
    "small": "mlx-community/whisper-small-mlx",
    "large-v3-turbo-q4": "mlx-community/whisper-large-v3-turbo-q4",
}

# Stage 1: ASR-only FFmpeg speech clarity chain (leaves timeline audio untouched)
ASR_SPEECH_CLARITY_FILTER = (
    "highpass=f=85,"
    "afftdn=nf=-25,"
    "dynaudnorm=f=150:g=15:p=0.90,"
    "equalizer=f=3000:t=q:w=1.2:g=3"
)

# Stage 2 & 3: Context priming, confidence flagging, and optional local AI proofreader
LOW_CONFIDENCE_THRESHOLD = 0.72
DEFAULT_PROOFREAD_MODEL_REPO = "mlx-community/Qwen2.5-3B-Instruct-4bit"
DEFAULT_GLOSSARY_TERMS: list[str] = [
    "DaVinci Resolve",
    "SilenceCut",
    "Next.js",
    "Supabase",
    "API",
    "GitHub",
    "hackathon",
    "TypeScript",
    "Python",
    "FastAPI",
    "Whisper",
    "AI",
    "YouTube",
    "Shorts",
]

REPO_ROOT = Path(__file__).resolve().parents[2]
OGRAF_SOURCE_DIR = REPO_ROOT / "resolve" / "ograf" / "SilenceCutPopUp"
OGRAF_MANIFEST_FILE = OGRAF_SOURCE_DIR / "SilenceCutPopUp.ograf.json"

RESOLVE_UTILITY_SCRIPTS_DIR = (
    Path.home()
    / "Library"
    / "Application Support"
    / "Blackmagic Design"
    / "DaVinci Resolve"
    / "Fusion"
    / "Scripts"
    / "Utility"
)

RESOLVE_OGRAF_DIR = (
    Path.home()
    / "Library"
    / "Application Support"
    / "Blackmagic Design"
    / "DaVinci Resolve"
    / "Fusion"
    / "Templates"
    / "Edit"
    / "Titles"
    / "OGraf"
)
