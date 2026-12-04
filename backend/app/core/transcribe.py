"""Local Apple Silicon mlx-whisper transcription engine with Stage 2 context priming and strict M2 RAM cleanup."""

from __future__ import annotations

import gc
import re
from pathlib import Path
from typing import Any, Callable, Iterable

import psutil

from app.config import (
    CRITICAL_MIN_RAM_MB,
    DEFAULT_WHISPER_MODEL_KEY,
    LIGHT_WHISPER_MODEL_KEYS,
    MIN_AVAILABLE_RAM_MB,
    SUPPORTED_WHISPER_MODELS,
)
from app.models.schemas import WordTiming

_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.+#_-]*")


class InsufficientMemoryError(RuntimeError):
    """Raised when available RAM is below the critical safety floor for local ASR."""


class WhisperUnavailableError(RuntimeError):
    """Raised when mlx-whisper is not installed in the active Python environment."""


def _release_metal_memory() -> None:
    """Explicitly release Python objects and Apple Silicon Metal cache after ML inference."""
    gc.collect()
    try:
        import mlx.core as mx  # type: ignore

        if hasattr(mx, "clear_cache"):
            mx.clear_cache()
        elif hasattr(mx, "metal") and hasattr(mx.metal, "clear_cache"):
            mx.metal.clear_cache()
    except Exception:
        pass


release_metal_memory = _release_metal_memory


def build_whisper_initial_prompt(
    topic: str | None = None,
    glossary: Iterable[str] | None = None,
    reference_script: str | None = None,
    max_chars: int = 580,
) -> str | None:
    """Build a compact Stage 2 initial_prompt to prime Whisper's decoder for tech/Hinglish terms."""
    parts: list[str] = []

    cleaned_topic = " ".join((topic or "").strip().split())
    if cleaned_topic:
        parts.append(f"Topic: {cleaned_topic}.")

    seen_lower: set[str] = set()
    terms: list[str] = []
    for raw in glossary or []:
        term = " ".join(str(raw).strip().split())
        if term and term.lower() not in seen_lower:
            seen_lower.add(term.lower())
            terms.append(term)

    if terms:
        parts.append("Terms: " + ", ".join(terms[:35]) + ".")

    if reference_script and reference_script.strip():
        # Extract distinctive/longer words from rough script notes without overflowing Whisper's prompt window.
        script_terms: list[str] = []
        for tok in _TOKEN_RE.findall(reference_script):
            low = tok.lower()
            if len(tok) >= 4 and low not in seen_lower:
                seen_lower.add(low)
                script_terms.append(tok)
            if len(script_terms) >= 28:
                break
        if script_terms:
            parts.append("Context: " + ", ".join(script_terms) + ".")

    if not parts:
        return None

    prompt = " ".join(parts)
    if len(prompt) > max_chars:
        prompt = prompt[: max_chars - 1].rsplit(" ", 1)[0].rstrip(",;") + "."
    return prompt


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

    if available_ram_mb < MIN_AVAILABLE_RAM_MB and key not in LIGHT_WHISPER_MODEL_KEYS:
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
    initial_prompt: str | None = None,
    low_power: bool = False,
) -> tuple[list[WordTiming], str, str, str, str | None]:
    """Run local mlx-whisper on a 16 kHz mono WAV.

    When low_power=True (Cool / Cloud-SRT Mode), uses single-pass greedy decoding
    (temperature=0.0, condition_on_previous_text=False) to prevent 5x GPU retry heat.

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

    base_kwargs: dict[str, Any] = {
        "path_or_hf_repo": model_repo,
        "word_timestamps": True,
    }
    if language:
        base_kwargs["language"] = language

    if low_power:
        # Cool / Cloud-SRT Mode: single-pass greedy decoding (zero 5x temperature retries)
        decode_kwargs: dict[str, Any] = {
            **base_kwargs,
            "condition_on_previous_text": False,
            "temperature": 0.0,
            "no_speech_threshold": 0.6,
        }
    else:
        # Stage 2: Context continuity, multi-temperature fallback, and vocabulary priming
        decode_kwargs = {
            **base_kwargs,
            "condition_on_previous_text": True,
            "temperature": (0.0, 0.2, 0.4, 0.6, 0.8),
            "compression_ratio_threshold": 2.4,
            "logprob_threshold": -1.0,
            "no_speech_threshold": 0.6,
        }
        if initial_prompt and initial_prompt.strip():
            decode_kwargs["initial_prompt"] = initial_prompt.strip()

    try:
        try:
            raw_result = transcribe_fn(str(wav_path), **decode_kwargs)
        except TypeError:
            # Graceful fallback for older mlx-whisper versions or minimal test stubs
            raw_result = transcribe_fn(str(wav_path), **base_kwargs)
        detected_lang = str(raw_result.get("language") or language or "en")
        words = _extract_words_from_whisper_result(raw_result, offset_ms=offset_ms)
        return words, resolved_key, model_repo, detected_lang, warning
    finally:
        _release_metal_memory()
