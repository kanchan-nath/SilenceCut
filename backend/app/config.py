"""Runtime configuration and MacBook M2 resource limits for SilenceCut."""

from pathlib import Path
import tempfile

HOST = "127.0.0.1"
PORT = 8420

SAMPLE_RATE_HZ = 16000
VAD_WINDOW_SAMPLES = 512  # 32 ms @ 16 kHz (Silero VAD v5/v6 requirement)

TEMP_ROOT = Path(tempfile.gettempdir()) / "silencecut"
TEMP_MAX_AGE_SEC = 7200  # 2 hours

# MacBook M2 16 GB RAM swap-protection thresholds before loading ASR weights
MIN_AVAILABLE_RAM_MB = 2500
CRITICAL_MIN_RAM_MB = 1400

# Local Apple Silicon mlx-whisper models (default: small ~500 MB RAM)
DEFAULT_WHISPER_MODEL_KEY = "small"
SUPPORTED_WHISPER_MODELS: dict[str, str] = {
    "small": "mlx-community/whisper-small-mlx",
    "large-v3-turbo-q4": "mlx-community/whisper-large-v3-turbo-q4",
}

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
