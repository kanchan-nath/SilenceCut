"""Local Apple Silicon mlx-whisper transcription engine with strict M2 16 GB RAM cleanup."""

from __future__ import annotations

import gc
from pathlib import Path
from typing import Any, Callable

import psutil

from app.config import (
    CRITICAL_MIN_RAM_MB,
    DEFAULT_WHISPER_MODEL_KEY,
    MIN_AVAILABLE_RAM_MB,
    SUPPORTED_WHISPER_MODELS,
)
from app.models.schemas import WordTiming


class InsufficientMemoryError(RuntimeError):
    """Raised when available RAM is below the critical safety floor for local ASR."""


class WhisperUnavailableError(RuntimeError):
    """Raised when mlx-whisper is not installed in the active Python environment."""


def _release_metal_memory() -> None:
    """Explicitly release Python objects and Apple Silicon Metal cache after transcription."""
    gc.collect()
    try:
        import mlx.core as mx  # type: ignore

        if hasattr(mx, "clear_cache"):
            mx.clear_cache()
        elif hasattr(mx, "metal") and hasattr(mx.metal, "clear_cache"):
            mx.metal.clear_cache()
    except Exception:
        pass


def select_safe_whisper_model(
    requested_key: str = DEFAULT_WHISPER_MODEL_KEY,
    available_ram_mb: float | None = None,
) -> tuple[str, str, str | None]:
    """Validate available RAM and step down to small if M2 headroom is tight."""
    if available_ram_mb is None:
        available_ram_mb = psutil.virtual_memory().available / (1024 * 1024)

    if available_ram_mb < CRITICAL_MIN_RAM_MB:
        raise InsufficientMemoryError(
            f"Available RAM ({available_ram_mb:.0f} MB) is below critical ASR floor "
            f"({CRITICAL_MIN_RAM_MB} MB). Close heavy apps before transcribing."
        )

    key = requested_key if requested_key in SUPPORTED_WHISPER_MODELS else DEFAULT_WHISPER_MODEL_KEY
    warning: str | None = None

    if available_ram_mb < MIN_AVAILABLE_RAM_MB and key != "small":
        warning = (
            f"Free RAM is {available_ram_mb:.0f} MB (< {MIN_AVAILABLE_RAM_MB} MB guard); "
            f"automatically stepped down from '{key}' to 'small' to prevent macOS swap."
        )
        key = "small"

    return key, SUPPORTED_WHISPER_MODELS[key], warning


def _extract_words_from_whisper_result(
    raw_result: dict[str, Any],
    offset_ms: int = 0,
) -> list[WordTiming]:
    """Parse mlx-whisper segments/words into normalized WordTiming objects."""
    words: list[WordTiming] = []
    segments = raw_result.get("segments") or []

    for seg in segments:
        seg_words = seg.get("words") or []
        if seg_words:
            for item in seg_words:
                token = str(item.get("word") or item.get("text") or "").strip()
                if not token:
                    continue
                start_ms = offset_ms + max(0, int(round(float(item.get("start", 0.0)) * 1000)))
                end_ms = offset_ms + max(0, int(round(float(item.get("end", 0.0)) * 1000)))
                if end_ms <= start_ms:
                    end_ms = start_ms + 80
                prob = float(item.get("probability", item.get("confidence", 1.0)) or 1.0)
                words.append(
                    WordTiming(
                        text=token,
                        start_ms=start_ms,
                        end_ms=end_ms,
                        confidence=max(0.0, min(1.0, prob)),
                    )
                )
        else:
            # Fallback if a segment has no word-level array: distribute evenly across tokens.
            seg_text = str(seg.get("text") or "").strip()
            tokens = seg_text.split()
            if not tokens:
                continue
            seg_start = offset_ms + max(0, int(round(float(seg.get("start", 0.0)) * 1000)))
            seg_end = offset_ms + max(seg_start + 100, int(round(float(seg.get("end", 0.0)) * 1000)))
            span = max(80, (seg_end - seg_start) // len(tokens))
            for idx, tok in enumerate(tokens):
                w_start = seg_start + idx * span
                w_end = seg_end if idx == len(tokens) - 1 else w_start + span
                words.append(WordTiming(text=tok, start_ms=w_start, end_ms=w_end, confidence=0.85))

    return words


def transcribe_wav_local(
    wav_path: Path,
    model_key: str = DEFAULT_WHISPER_MODEL_KEY,
    language: str | None = None,
    offset_ms: int = 0,
    transcribe_fn: Callable[..., dict[str, Any]] | None = None,
    available_ram_mb: float | None = None,
) -> tuple[list[WordTiming], str, str, str, str | None]:
    """Run local mlx-whisper on a 16 kHz mono WAV file and release Metal/RAM immediately.

    Returns:
        (words, resolved_model_key, model_repo, detected_language, warning)
    """
    if not wav_path.is_file():
        raise FileNotFoundError(f"Audio WAV file not found: {wav_path}")

    resolved_key, model_repo, warning = select_safe_whisper_model(
        requested_key=model_key,
        available_ram_mb=available_ram_mb,
    )

    if transcribe_fn is None:
        try:
            import mlx_whisper  # type: ignore

            transcribe_fn = mlx_whisper.transcribe
        except ImportError as exc:
            raise WhisperUnavailableError(
                "mlx-whisper is not installed in backend/.venv. "
                "Install it with: backend/.venv/bin/pip install -e 'backend[asr]'"
            ) from exc

    kwargs: dict[str, Any] = {
        "path_or_hf_repo": model_repo,
        "word_timestamps": True,
    }
    if language:
        kwargs["language"] = language

    try:
        raw_result = transcribe_fn(str(wav_path), **kwargs)
        detected_lang = str(raw_result.get("language") or language or "en")
        words = _extract_words_from_whisper_result(raw_result, offset_ms=offset_ms)
        return words, resolved_key, model_repo, detected_lang, warning
    finally:
        _release_metal_memory()
