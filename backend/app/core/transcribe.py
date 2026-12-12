"""Local Apple Silicon mlx-whisper transcription engine with AutoSubs-grade Silero VAD chunking & anti-hallucination."""

from __future__ import annotations

import gc
import re
import sys
import wave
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
_CLEAN_PHRASE_RE = re.compile(r"[^a-z0-9\s']+")

# Known Whisper silence/noise hallucination phrases (lowercased, punctuation stripped).
# Only dropped when Whisper confidence/no_speech_prob signals a phantom cue or a repeat loop.
_HALLUCINATION_PHRASES: set[str] = {
    "thank you",
    "thanks",
    "thank you very much",
    "thank you so much",
    "thanks for watching",
    "thank you for watching",
    "thanks for listening",
    "please subscribe",
    "subscribe",
    "like and subscribe",
    "bye",
    "bye bye",
    "you",
    "you you",
    "i",
    "the",
    "a",
    "so",
    "um",
    "uh",
    "mbc",
    "amara org",
    "subtitles by",
    "captioned by",
}

VAD_MAX_CHUNK_SEC = 150.0       # Target max speech chunk (2.5 min) to keep M2 16GB RAM flat
VAD_SILENCE_SPLIT_SEC = 0.35    # Split chunks strictly on pauses >= 0.35s (never mid-word)
VAD_LONG_GAP_BREAK_SEC = 6.0    # Never pass >6s of dead silence inside a single Whisper chunk
VAD_SPEECH_PAD_SEC = 0.22       # 220ms padding around speech islands so word edges stay intact
VAD_SPEECH_THRESHOLD = 0.28     # Lenient Silero VAD threshold so quiet/unclear voices are kept

LONG_AUDIO_CHUNK_THRESHOLD_SEC = 240.0  # Fixed-chunk fallback threshold (4 minutes)
LONG_AUDIO_CHUNK_SEC = 180.0            # Fixed-chunk fallback size (3 minutes)


class InsufficientMemoryError(RuntimeError):
    """Raised when available RAM is below the critical safety floor for local ASR."""


class WhisperUnavailableError(RuntimeError):
    """Raised when mlx-whisper is not installed in the active Python environment."""


def _release_metal_memory() -> None:
    """Explicitly release Python objects and Apple Silicon Metal cache after ML inference."""
    gc.collect()
    mx = sys.modules.get("mlx.core")
    if mx is None:
        return
    try:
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


def _normalize_phrase(text: str) -> str:
    return " ".join(_CLEAN_PHRASE_RE.sub(" ", text.lower()).split())


def _is_hallucinated_segment(seg: dict[str, Any]) -> bool:
    """Return True when a Whisper segment exhibits silence-hallucination telemetry."""
    raw_text = str(seg.get("text") or "").strip()
    if not raw_text and seg.get("words"):
        raw_text = " ".join(
            str(w.get("word") or w.get("text") or "").strip() for w in (seg.get("words") or [])
        ).strip()
    if not raw_text:
        return True

    no_speech_prob = float(seg.get("no_speech_prob") or 0.0)
    avg_logprob = float(seg.get("avg_logprob") or 0.0)
    compression_ratio = float(seg.get("compression_ratio") or 0.0)

    if no_speech_prob >= 0.90:
        return True
    if no_speech_prob >= 0.78 and avg_logprob < -0.75:
        return True
    if compression_ratio >= 2.8 and avg_logprob < -0.90:
        return True

    norm = _normalize_phrase(raw_text)
    if norm in _HALLUCINATION_PHRASES:
        seg_words = seg.get("words") or []
        mean_word_prob = 1.0
        if seg_words:
            probs = [float(w.get("probability", w.get("confidence", 1.0)) or 1.0) for w in seg_words]
            mean_word_prob = sum(probs) / len(probs)
        # Preserve genuine clearly spoken "Thank you" while dropping low-confidence phantom cues
        if no_speech_prob >= 0.45 or avg_logprob < -0.70 or mean_word_prob < 0.55:
            return True

    return False


def _extract_words_from_whisper_result(
    raw_result: dict[str, Any],
    offset_ms: int = 0,
    filter_hallucinations: bool = True,
) -> list[WordTiming]:
    """Parse mlx-whisper segments/words into normalized WordTiming objects with hallucination filtering."""
    words: list[WordTiming] = []
    segments = raw_result.get("segments") or []

    kept_segments: list[tuple[str, int, int, list[WordTiming]]] = []
    for seg in segments:
        if filter_hallucinations and _is_hallucinated_segment(seg):
            continue

        seg_words_out: list[WordTiming] = []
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
                seg_words_out.append(
                    WordTiming(
                        text=token,
                        start_ms=start_ms,
                        end_ms=end_ms,
                        confidence=max(0.0, min(1.0, prob)),
                    )
                )
        else:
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
                seg_words_out.append(WordTiming(text=tok, start_ms=w_start, end_ms=w_end, confidence=0.85))

        if seg_words_out:
            norm = _normalize_phrase(" ".join(w.text for w in seg_words_out))
            kept_segments.append((norm, seg_words_out[0].start_ms, seg_words_out[-1].end_ms, seg_words_out))

    # Drop repetitive phantom hallucination loops (e.g. "thank you" repeating 3+ times across wide gaps)
    if filter_hallucinations and len(kept_segments) >= 3:
        drop_indices: set[int] = set()
        run_start = 0
        while run_start < len(kept_segments):
            phrase, s_ms, _e_ms, seg_w = kept_segments[run_start]
            if phrase in _HALLUCINATION_PHRASES:
                # Preserve a genuinely spoken closing phrase right after real speech (< 5s gap, high conf)
                mean_conf = sum(w.confidence for w in seg_w) / max(1, len(seg_w))
                follows_real_speech = (
                    run_start > 0
                    and kept_segments[run_start - 1][0] not in _HALLUCINATION_PHRASES
                    and (s_ms - kept_segments[run_start - 1][2]) < 5000
                    and mean_conf >= 0.85
                )
                if follows_real_speech:
                    run_start += 1
                    continue

                run_end = run_start + 1
                while run_end < len(kept_segments) and kept_segments[run_end][0] == phrase:
                    gap_ms = kept_segments[run_end][1] - kept_segments[run_end - 1][2]
                    if gap_ms >= 4000:
                        run_end += 1
                    else:
                        break
                if (run_end - run_start) >= 3:
                    for idx in range(run_start, run_end):
                        drop_indices.add(idx)
                run_start = run_end
            else:
                run_start += 1
        for idx, (_norm, _s, _e, seg_w) in enumerate(kept_segments):
            if idx not in drop_indices:
                words.extend(seg_w)
    else:
        for _norm, _s, _e, seg_w in kept_segments:
            words.extend(seg_w)

    return words


def plan_vad_speech_chunks(
    wav_path: Path,
    max_chunk_sec: float = VAD_MAX_CHUNK_SEC,
    min_silence_split_sec: float = VAD_SILENCE_SPLIT_SEC,
    long_gap_break_sec: float = VAD_LONG_GAP_BREAK_SEC,
    pad_sec: float = VAD_SPEECH_PAD_SEC,
    vad_threshold: float = VAD_SPEECH_THRESHOLD,
    vad_scorer: Callable[..., Any] | None = None,
) -> list[tuple[float, float]]:
    """AutoSubs-style Silero VAD speech-bounded chunk planner.

    Detects real speech islands via Silero ONNX VAD, skips dead silence completely,
    and packs speech into chunks up to max_chunk_sec splitting ONLY on natural pauses
    (never mid-word). Returns sorted (start_sec, end_sec) tuples.
    """
    import numpy as np

    from app.config import VAD_WINDOW_SAMPLES
    from app.core.ffmpeg_io import read_wav_float32
    from app.core.silence import compute_window_metrics

    samples, sr = read_wav_float32(wav_path)
    if samples.size == 0 or sr <= 0:
        return []

    duration_sec = samples.size / float(sr)
    window_samples = VAD_WINDOW_SAMPLES if sr == 16000 else max(256, int(round(sr * 0.032)))
    window_sec = window_samples / float(sr)

    rms_dbs, vad_probs = compute_window_metrics(
        samples,
        sample_rate=sr,
        window_samples=window_samples,
        vad_scorer=vad_scorer,
    )
    if rms_dbs.size == 0:
        return []

    # Permissive adaptive noise floor so quiet/unclear voices are never dropped
    ambient_db = float(np.percentile(rms_dbs, 10))
    floor_db = max(-64.0, min(-38.0, ambient_db + 3.0))
    speech_mask = (vad_probs >= vad_threshold) & (rms_dbs >= floor_db)
    if not bool(np.any(speech_mask)):
        return []

    # Collect contiguous speech islands
    raw_runs: list[tuple[float, float]] = []
    in_run = False
    run_start = 0
    for idx, flag in enumerate(speech_mask):
        if flag and not in_run:
            run_start = idx
            in_run = True
        elif not flag and in_run:
            raw_runs.append((run_start * window_sec, min(duration_sec, idx * window_sec)))
            in_run = False
    if in_run:
        raw_runs.append((run_start * window_sec, duration_sec))

    # Bridge micro-pauses shorter than min_silence_split_sec
    bridged: list[list[float]] = []
    for s, e in raw_runs:
        if bridged and (s - bridged[-1][1]) < min_silence_split_sec:
            bridged[-1][1] = e
        else:
            bridged.append([s, e])

    # Pad each island so word onsets/offsets are never clipped, then merge overlaps
    padded: list[list[float]] = []
    for s, e in bridged:
        ps = max(0.0, s - pad_sec)
        pe = min(duration_sec, e + pad_sec)
        if padded and ps <= padded[-1][1]:
            padded[-1][1] = max(padded[-1][1], pe)
        else:
            padded.append([ps, pe])

    # Split any single continuous speech island exceeding max_chunk_sec at its quietest dip
    bounded_islands: list[tuple[float, float]] = []
    for s, e in padded:
        cur_s = s
        while (e - cur_s) > max_chunk_sec:
            search_lo = cur_s + max(10.0, max_chunk_sec - 15.0)
            search_hi = min(e - 1.0, cur_s + max_chunk_sec)
            if search_hi <= search_lo:
                split_t = cur_s + max_chunk_sec
            else:
                w0 = max(0, int(search_lo / window_sec))
                w1 = min(rms_dbs.size, max(w0 + 1, int(search_hi / window_sec)))
                scores = vad_probs[w0:w1] + ((rms_dbs[w0:w1] + 60.0) / 120.0)
                best_offset = int(np.argmin(scores))
                split_t = min(e, max(cur_s + 5.0, (w0 + best_offset) * window_sec))
            bounded_islands.append((round(cur_s, 4), round(split_t, 4)))
            cur_s = split_t
        if e - cur_s >= 0.08:
            bounded_islands.append((round(cur_s, 4), round(e, 4)))

    # Pack islands into Whisper chunks up to max_chunk_sec, breaking on long silent gaps
    chunks: list[tuple[float, float]] = []
    for s, e in bounded_islands:
        if not chunks:
            chunks.append((s, e))
            continue
        prev_s, prev_e = chunks[-1]
        gap = s - prev_e
        if gap < long_gap_break_sec and (e - prev_s) <= max_chunk_sec:
            chunks[-1] = (prev_s, e)
        else:
            chunks.append((s, e))

    return chunks


def _probe_wav_meta(wav_path: Path) -> tuple[int, int, int, int] | None:
    """Return (channels, sampwidth, sample_rate, n_frames) if wav_path is a valid PCM WAV."""
    try:
        with wave.open(str(wav_path), "rb") as wf:
            return (wf.getnchannels(), wf.getsampwidth(), wf.getframerate(), wf.getnframes())
    except (wave.Error, OSError):
        return None


def _run_single_whisper_pass(
    target_wav: Path,
    transcribe_fn: Callable[..., dict[str, Any]],
    base_kwargs: dict[str, Any],
    decode_kwargs: dict[str, Any],
) -> dict[str, Any]:
    try:
        return transcribe_fn(str(target_wav), **decode_kwargs)
    except TypeError:
        return transcribe_fn(str(target_wav), **base_kwargs)


def _transcribe_wav_spans(
    wav_path: Path,
    meta: tuple[int, int, int, int],
    spans_sec: list[tuple[float, float]],
    offset_ms: int,
    transcribe_fn: Callable[..., dict[str, Any]],
    base_kwargs: dict[str, Any],
    decode_kwargs: dict[str, Any],
    language: str | None,
) -> tuple[list[WordTiming], str]:
    """Slice exact (start_sec, end_sec) spans from wav_path and transcribe each with Metal cleanup."""
    channels, sampwidth, sample_rate, total_frames = meta
    all_words: list[WordTiming] = []
    detected_lang: str | None = language

    with wave.open(str(wav_path), "rb") as src_wf:
        for chunk_idx, (start_s, end_s) in enumerate(spans_sec):
            start_frame = max(0, min(total_frames, int(round(start_s * sample_rate))))
            end_frame = max(start_frame, min(total_frames, int(round(end_s * sample_rate))))
            n_frames = end_frame - start_frame
            if n_frames <= 0:
                continue

            src_wf.setpos(start_frame)
            raw_bytes = src_wf.readframes(n_frames)
            if not raw_bytes:
                continue

            chunk_offset_ms = offset_ms + int(round((start_frame / float(sample_rate)) * 1000))
            chunk_path = wav_path.parent / f"{wav_path.stem}_chunk_{chunk_idx:03d}.wav"
            try:
                with wave.open(str(chunk_path), "wb") as dst_wf:
                    dst_wf.setnchannels(channels)
                    dst_wf.setsampwidth(sampwidth)
                    dst_wf.setframerate(sample_rate)
                    dst_wf.writeframes(raw_bytes)
                raw_result = _run_single_whisper_pass(
                    chunk_path, transcribe_fn, base_kwargs, decode_kwargs
                )
                if not detected_lang and raw_result.get("language"):
                    detected_lang = str(raw_result["language"])
                all_words.extend(
                    _extract_words_from_whisper_result(raw_result, offset_ms=chunk_offset_ms)
                )
            finally:
                chunk_path.unlink(missing_ok=True)
                _release_metal_memory()

    return all_words, (detected_lang or "en")


def transcribe_wav_local(
    wav_path: Path,
    model_key: str = DEFAULT_WHISPER_MODEL_KEY,
    language: str | None = None,
    offset_ms: int = 0,
    transcribe_fn: Callable[..., dict[str, Any]] | None = None,
    available_ram_mb: float | None = None,
    initial_prompt: str | None = None,
    low_power: bool = False,
    chunk_sec: float = LONG_AUDIO_CHUNK_SEC,
    chunk_threshold_sec: float = LONG_AUDIO_CHUNK_THRESHOLD_SEC,
    use_vad: bool = True,
    vad_scorer: Callable[..., Any] | None = None,
) -> tuple[list[WordTiming], str, str, str, str | None]:
    """Run local mlx-whisper on a 16 kHz mono WAV with AutoSubs-grade Silero VAD chunking.

    1. When use_vad=True, runs Silero ONNX VAD to skip dead silence and pack speech into
       <= 150s chunks split strictly on natural pauses (never mid-word).
    2. Disables condition_on_previous_text across chunks to eliminate Whisper repetition loops
       ("Thank you. Thank you. Thank you.") while preserving initial_prompt vocabulary priming.
    3. Flushes Apple Silicon Metal cache after each chunk so 20-60 min videos stay cool on 16 GB.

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
        # Stage 2: Multi-temperature fallback + vocabulary priming, without repetition-loop conditioning
        decode_kwargs = {
            **base_kwargs,
            "condition_on_previous_text": False,
            "temperature": (0.0, 0.2, 0.4, 0.6, 0.8),
            "compression_ratio_threshold": 2.4,
            "logprob_threshold": -1.0,
            "no_speech_threshold": 0.6,
        }
        if initial_prompt and initial_prompt.strip():
            decode_kwargs["initial_prompt"] = initial_prompt.strip()

    meta = _probe_wav_meta(wav_path)
    wav_duration_sec = (meta[3] / float(meta[2])) if (meta and meta[2] > 0) else 0.0

    # Primary AutoSubs-grade path: Silero VAD speech-bounded chunking
    if use_vad and meta and wav_duration_sec > 0.0:
        try:
            vad_spans = plan_vad_speech_chunks(
                wav_path,
                max_chunk_sec=min(VAD_MAX_CHUNK_SEC, chunk_sec) if chunk_sec > 0 else VAD_MAX_CHUNK_SEC,
                vad_scorer=vad_scorer,
            )
            if not vad_spans:
                # Pure silence / no detectable speech — return cleanly with zero Whisper hallucinations
                return [], resolved_key, model_repo, (language or "en"), warning
            all_words, detected_lang = _transcribe_wav_spans(
                wav_path,
                meta,
                vad_spans,
                offset_ms,
                transcribe_fn,
                base_kwargs,
                decode_kwargs,
                language,
            )
            return all_words, resolved_key, model_repo, detected_lang, warning
        except Exception:
            # Graceful fallback to fixed-window chunking if Silero VAD is unavailable
            pass

    # Fixed-window chunking fallback for long audio when VAD is disabled/unavailable
    if meta and wav_duration_sec > chunk_threshold_sec and chunk_sec > 0:
        fixed_spans: list[tuple[float, float]] = []
        t = 0.0
        while t < wav_duration_sec:
            end_t = min(wav_duration_sec, t + chunk_sec)
            fixed_spans.append((t, end_t))
            t = end_t
        all_words, detected_lang = _transcribe_wav_spans(
            wav_path,
            meta,
            fixed_spans,
            offset_ms,
            transcribe_fn,
            base_kwargs,
            decode_kwargs,
            language,
        )
        return all_words, resolved_key, model_repo, detected_lang, warning

    try:
        raw_result = _run_single_whisper_pass(wav_path, transcribe_fn, base_kwargs, decode_kwargs)
        detected_lang = str(raw_result.get("language") or language or "en")
        words = _extract_words_from_whisper_result(raw_result, offset_ms=offset_ms)
        return words, resolved_key, model_repo, detected_lang, warning
    finally:
        _release_metal_memory()
