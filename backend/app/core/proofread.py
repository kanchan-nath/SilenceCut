"""Stage 3: Timestamp-preserving Hybrid Proofreader (Phonetic Glossary + Script Snap + Local mlx-lm AI)."""

from __future__ import annotations

import difflib
import json
import re
from typing import Any, Callable, Iterable

import psutil

from app.config import (
    DEFAULT_GLOSSARY_TERMS,
    DEFAULT_PROOFREAD_MODEL_REPO,
    LOW_CONFIDENCE_THRESHOLD,
    PROOFREAD_MIN_RAM_MB,
)
from app.core.transcribe import release_metal_memory
from app.models.schemas import (
    AccuracyPipelineParams,
    AccuracyPipelineReport,
    WordCorrection,
    WordTiming,
)

_LEAD_PUNCT_RE = re.compile(r"^([^A-Za-z0-9\u0900-\u097F]*)")
_TRAIL_PUNCT_RE = re.compile(r"([^A-Za-z0-9\u0900-\u097F]*)$")
_NON_ALNUM_RE = re.compile(r"[^a-z0-9\u0900-\u097F]+")
_JSON_ARRAY_RE = re.compile(r"\[[\s\S]*\]")


def split_punctuation(token: str) -> tuple[str, str, str]:
    """Split a token into (leading_punct, core, trailing_punct)."""
    raw = token.strip()
    if not raw:
        return "", "", ""
    lead_m = _LEAD_PUNCT_RE.match(raw)
    lead = lead_m.group(1) if lead_m else ""
    rest = raw[len(lead) :]
    trail_m = _TRAIL_PUNCT_RE.search(rest)
    trail = trail_m.group(1) if trail_m else ""
    core = rest[: len(rest) - len(trail)] if trail else rest
    return lead, core, trail


def normalize_token(text: str) -> str:
    """Lowercase alphanumeric normalization for matching."""
    return _NON_ALNUM_RE.sub("", text.lower())


def phonetic_key(text: str) -> str:
    """Lightweight English/Hinglish phonetic key tuned for common Whisper mishearings.

    Maps visually distinct but similar-sounding spans closer together:
    e.g. 'super base' ~ 'Supabase', 'silence card' ~ 'SilenceCut', 'get hub' ~ 'GitHub'.
    """
    s = normalize_token(text)
    if not s:
        return ""

    # Common phonetic digrams / Indian-English & tech normalizations
    replacements = (
        ("ph", "f"),
        ("gh", "g"),
        ("ck", "k"),
        ("qu", "kw"),
        ("sch", "sk"),
        ("sh", "s"),
        ("ch", "c"),
        ("th", "t"),
        ("wh", "v"),
        ("wr", "r"),
        ("kn", "n"),
        ("tion", "sn"),
        ("sion", "sn"),
        ("x", "ks"),
        ("z", "s"),
        ("w", "v"),
        ("y", "i"),
        ("ce", "se"),
        ("ci", "si"),
        ("cy", "si"),
        ("c", "k"),
        ("q", "k"),
        ("d", "t"),
        ("b", "p"),
        ("g", "k"),
    )
    for src, dst in replacements:
        s = s.replace(src, dst)

    # Collapse consecutive duplicate characters
    collapsed: list[str] = []
    for ch in s:
        if not collapsed or collapsed[-1] != ch:
            collapsed.append(ch)
    if len(collapsed) <= 2:
        return "".join(collapsed)

    # Keep first character + consonants (drop internal vowels to tolerate vowel drift like cut/card, git/get)
    head = collapsed[0]
    body = [ch for ch in collapsed[1:] if ch not in "aeiou"]
    return head + "".join(body)


def phonetic_similarity(a: str, b: str) -> float:
    """Return a [0.0, 1.0] phonetic + lexical similarity score between two words/phrases."""
    na = normalize_token(a)
    nb = normalize_token(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0

    # Length guard so tiny words don't falsely match long glossary terms
    len_ratio = min(len(na), len(nb)) / max(len(na), len(nb))
    if len_ratio < 0.45:
        return 0.0

    char_sim = difflib.SequenceMatcher(None, na, nb).ratio()
    pa = phonetic_key(na)
    pb = phonetic_key(nb)
    if pa and pb:
        phon_sim = 1.0 if pa == pb else difflib.SequenceMatcher(None, pa, pb).ratio()
    else:
        phon_sim = char_sim

    return round(0.45 * char_sim + 0.55 * phon_sim, 4)


def _merge_glossary_terms(custom_terms: Iterable[str] | None) -> list[str]:
    """Combine user glossary terms with built-in defaults (user terms take precedence)."""
    seen: set[str] = set()
    merged: list[str] = []
    for raw in [*(custom_terms or []), *DEFAULT_GLOSSARY_TERMS]:
        term = " ".join(str(raw).strip().split())
        if not term:
            continue
        low = term.lower()
        if low not in seen:
            seen.add(low)
            merged.append(term)
    return merged


def apply_glossary_snap(
    words: list[WordTiming],
    glossary: Iterable[str] | None = None,
    low_confidence_threshold: float = LOW_CONFIDENCE_THRESHOLD,
) -> tuple[list[WordTiming], list[WordCorrection]]:
    """Stage 3B-1: Zero-LLM phonetic glossary snap preserving exact voice-sync timestamps."""
    if not words:
        return [], []

    terms = _merge_glossary_terms(glossary)
    single_terms = [t for t in terms if " " not in t]
    multi_terms = [t for t in terms if " " in t]

    result: list[WordTiming] = []
    corrections: list[WordCorrection] = []
    i = 0
    n = len(words)

    while i < n:
        w = words[i]
        matched = False

        # 1. Check 2-word Whisper spans against single-word glossary terms (e.g., "silence card" -> "SilenceCut", "super base" -> "Supabase")
        if i + 1 < n:
            w2 = words[i + 1]
            gap_ms = w2.start_ms - w.end_ms
            if gap_ms <= 260:
                lead1, core1, _ = split_punctuation(w.text)
                _, core2, trail2 = split_punctuation(w2.text)
                combined_raw = f"{core1} {core2}".strip()
                best_term = ""
                best_sim = 0.0
                for term in single_terms:
                    if len(normalize_token(term)) < 5:
                        continue
                    sim = phonetic_similarity(combined_raw, term)
                    if sim > best_sim:
                        best_sim = sim
                        best_term = term

                # Look ahead: if (w2, w3) is a strictly stronger glossary match, don't greedily swallow w2
                next_pair_sim = 0.0
                if i + 2 < n:
                    w3 = words[i + 2]
                    if (w3.start_ms - w2.end_ms) <= 260:
                        _, c2, _ = split_punctuation(w2.text)
                        _, c3, _ = split_punctuation(w3.text)
                        next_combined = f"{c2} {c3}".strip()
                        for term in single_terms:
                            if len(normalize_token(term)) < 5:
                                continue
                            ns = phonetic_similarity(next_combined, term)
                            if ns > next_pair_sim:
                                next_pair_sim = ns

                min_conf = min(w.confidence, w2.confidence)
                should_snap = (best_sim >= 0.84) or (
                    min_conf < max(0.82, low_confidence_threshold) and best_sim >= 0.78
                )
                if (
                    should_snap
                    and best_term
                    and best_sim >= next_pair_sim
                    and normalize_token(combined_raw) != normalize_token(best_term)
                ):
                    # Preserve full spoken duration across both mis-split words
                    fixed_text = f"{lead1}{best_term}{trail2}"
                    orig_phrase = f"{w.text} {w2.text}"
                    new_idx = len(result)
                    result.append(
                        WordTiming(
                            text=fixed_text,
                            start_ms=w.start_ms,
                            end_ms=max(w.end_ms, w2.end_ms),
                            confidence=max(w.confidence, w2.confidence, 0.92),
                            original_text=orig_phrase,
                            corrected_by="glossary",
                            suggestions=[],
                        )
                    )
                    corrections.append(
                        WordCorrection(
                            word_index=new_idx,
                            start_ms=w.start_ms,
                            end_ms=max(w.end_ms, w2.end_ms),
                            original_text=orig_phrase,
                            corrected_text=fixed_text,
                            source="glossary",
                            confidence_before=min_conf,
                            reason=f"Phonetic glossary match ({int(best_sim * 100)}%)",
                        )
                    )
                    i += 2
                    matched = True

        if matched:
            continue

        # 2. Check multi-word glossary terms (e.g., "DaVinci Resolve") keeping 1-to-1 timestamps
        for mterm in multi_terms:
            parts = mterm.split()
            span_len = len(parts)
            if i + span_len > n:
                continue
            span_words = words[i : i + span_len]
            if any(
                span_words[k + 1].start_ms - span_words[k].end_ms > 320
                for k in range(span_len - 1)
            ):
                continue
            span_text = " ".join(split_punctuation(sw.text)[1] for sw in span_words)
            sim = phonetic_similarity(span_text, mterm)
            min_conf = min(sw.confidence for sw in span_words)
            if sim >= 0.82 or (min_conf < low_confidence_threshold and sim >= 0.74):
                changed_any = False
                for sw, target_part in zip(span_words, parts):
                    lead, core, trail = split_punctuation(sw.text)
                    target_text = f"{lead}{target_part}{trail}"
                    if target_text != sw.text:
                        changed_any = True
                        new_idx = len(result)
                        result.append(
                            WordTiming(
                                text=target_text,
                                start_ms=sw.start_ms,
                                end_ms=sw.end_ms,
                                confidence=max(sw.confidence, 0.92),
                                original_text=sw.original_text or sw.text,
                                corrected_by="glossary",
                                suggestions=[],
                            )
                        )
                        corrections.append(
                            WordCorrection(
                                word_index=new_idx,
                                start_ms=sw.start_ms,
                                end_ms=sw.end_ms,
                                original_text=sw.text,
                                corrected_text=target_text,
                                source="glossary",
                                confidence_before=sw.confidence,
                                reason=f"Phrase glossary '{mterm}'",
                            )
                        )
                    else:
                        result.append(sw.model_copy())
                if changed_any or sim >= 0.82:
                    i += span_len
                    matched = True
                    break

        if matched:
            continue

        # 3. Single-word glossary check (auto-correct high match, or attach 1-click suggestions)
        lead, core, trail = split_punctuation(w.text)
        best_term = ""
        best_sim = 0.0
        candidates: list[tuple[float, str]] = []

        if len(normalize_token(core)) >= 3:
            for term in single_terms:
                sim = phonetic_similarity(core, term)
                if sim >= 0.62 and term != core:
                    candidates.append((sim, term))
                if sim > best_sim:
                    best_sim = sim
                    best_term = term

        exact_norm = best_term and normalize_token(core) == normalize_token(best_term)
        should_auto = bool(best_term) and (
            (exact_norm and core != best_term)
            or (best_sim >= 0.88 and len(normalize_token(best_term)) >= 5)
            or (w.confidence < low_confidence_threshold and best_sim >= 0.76)
        )

        if should_auto:
            fixed_text = f"{lead}{best_term}{trail}"
            if fixed_text != w.text:
                new_idx = len(result)
                result.append(
                    WordTiming(
                        text=fixed_text,
                        start_ms=w.start_ms,
                        end_ms=w.end_ms,
                        confidence=max(w.confidence, 0.92),
                        original_text=w.original_text or w.text,
                        corrected_by="glossary",
                        suggestions=[],
                    )
                )
                corrections.append(
                    WordCorrection(
                        word_index=new_idx,
                        start_ms=w.start_ms,
                        end_ms=w.end_ms,
                        original_text=w.text,
                        corrected_text=fixed_text,
                        source="glossary",
                        confidence_before=w.confidence,
                        reason="Exact glossary casing" if exact_norm else f"Phonetic glossary ({int(best_sim * 100)}%)",
                    )
                )
                i += 1
                continue

        # Keep original word, attaching top phonetic suggestions if low confidence
        sugg: list[str] = list(w.suggestions)
        if w.confidence < low_confidence_threshold and candidates:
            candidates.sort(key=lambda item: item[0], reverse=True)
            for _sim, term in candidates[:3]:
                cand_text = f"{lead}{term}{trail}"
                if cand_text not in sugg and cand_text != w.text:
                    sugg.append(cand_text)

        result.append(w.model_copy(update={"suggestions": sugg[:3]}))
        i += 1

    return result, corrections


def apply_script_snap(
    words: list[WordTiming],
    reference_script: str | None,
    low_confidence_threshold: float = LOW_CONFIDENCE_THRESHOLD,
) -> tuple[list[WordTiming], list[WordCorrection]]:
    """Stage 3B-2: Align Whisper words against pasted rough script/notes & snap misheard tokens 1-to-1."""
    if not words or not reference_script or not reference_script.strip():
        return [w.model_copy() for w in words], []

    script_tokens = [tok for tok in reference_script.strip().split() if normalize_token(tok)]
    if not script_tokens:
        return [w.model_copy() for w in words], []

    w_norm = [normalize_token(w.text) for w in words]
    s_norm = [normalize_token(tok) for tok in script_tokens]

    matcher = difflib.SequenceMatcher(None, w_norm, s_norm, autojunk=False)
    updated = [w.model_copy() for w in words]
    corrections: list[WordCorrection] = []

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "replace":
            continue

        w_span = i2 - i1
        s_span = j2 - j1

        # 1-to-1 alignment inside equal-length replace blocks
        if w_span == s_span:
            for offset in range(w_span):
                wi = i1 + offset
                si = j1 + offset
                w = updated[wi]
                target_tok = script_tokens[si]
                if w.corrected_by != "none":
                    continue

                lead, core, trail = split_punctuation(w.text)
                _, target_core, target_trail = split_punctuation(target_tok)
                if not target_core:
                    continue

                sim = phonetic_similarity(core, target_core)
                should_snap = (
                    (w.confidence < low_confidence_threshold and sim >= 0.48)
                    or (w.confidence < max(0.82, low_confidence_threshold) and sim >= 0.60)
                    or sim >= 0.78
                )
                fixed_text = f"{lead}{target_core}{trail or target_trail}"

                if should_snap and fixed_text != w.text:
                    updated[wi] = w.model_copy(
                        update={
                            "text": fixed_text,
                            "confidence": max(w.confidence, 0.90),
                            "original_text": w.original_text or w.text,
                            "corrected_by": "script_snap",
                            "suggestions": [],
                        }
                    )
                    corrections.append(
                        WordCorrection(
                            word_index=wi,
                            start_ms=w.start_ms,
                            end_ms=w.end_ms,
                            original_text=w.text,
                            corrected_text=fixed_text,
                            source="script_snap",
                            confidence_before=w.confidence,
                            reason=f"Aligned to script ({int(sim * 100)}% phonetic match)",
                        )
                    )
                elif w.confidence < low_confidence_threshold and sim >= 0.45:
                    sugg = list(w.suggestions)
                    if fixed_text not in sugg and fixed_text != w.text:
                        sugg.insert(0, fixed_text)
                        updated[wi] = w.model_copy(update={"suggestions": sugg[:3]})
        else:
            # Unequal replace window: match best phonetically similar script word for each low-confidence word
            script_window = script_tokens[j1:j2]
            for wi in range(i1, i2):
                w = updated[wi]
                if w.corrected_by != "none":
                    continue
                lead, core, trail = split_punctuation(w.text)
                best_sim = 0.0
                best_tok = ""
                for cand in script_window:
                    _, c_core, _ = split_punctuation(cand)
                    sim = phonetic_similarity(core, c_core)
                    if sim > best_sim:
                        best_sim = sim
                        best_tok = c_core

                if not best_tok:
                    continue
                fixed_text = f"{lead}{best_tok}{trail}"
                if w.confidence < low_confidence_threshold and best_sim >= 0.72 and fixed_text != w.text:
                    updated[wi] = w.model_copy(
                        update={
                            "text": fixed_text,
                            "confidence": max(w.confidence, 0.89),
                            "original_text": w.original_text or w.text,
                            "corrected_by": "script_snap",
                            "suggestions": [],
                        }
                    )
                    corrections.append(
                        WordCorrection(
                            word_index=wi,
                            start_ms=w.start_ms,
                            end_ms=w.end_ms,
                            original_text=w.text,
                            corrected_text=fixed_text,
                            source="script_snap",
                            confidence_before=w.confidence,
                            reason=f"Script window match ({int(best_sim * 100)}%)",
                        )
                    )
                elif w.confidence < low_confidence_threshold and best_sim >= 0.52:
                    sugg = list(w.suggestions)
                    if fixed_text not in sugg and fixed_text != w.text:
                        sugg.insert(0, fixed_text)
                        updated[wi] = w.model_copy(update={"suggestions": sugg[:3]})

    return updated, corrections


def _build_ai_proofread_prompt(
    words_chunk: list[tuple[int, WordTiming]],
    topic: str | None,
    glossary: list[str],
    reference_script: str | None,
    low_confidence_threshold: float,
) -> str:
    """Build a compact timestamp-locked patch prompt for local Qwen2.5-3B-Instruct-4bit."""
    indexed_tokens = []
    low_indices = []
    for idx, w in words_chunk:
        flag = "*" if w.confidence < low_confidence_threshold else ""
        indexed_tokens.append(f"[{idx}{flag}]{w.text}")
        if flag:
            low_indices.append(str(idx))

    lines = [
        "You are a precision ASR transcript proofreader for YouTube videos (English / Indian English / Hinglish).",
        "Fix ONLY clearly misheard words (especially indices marked with * which had low ASR confidence).",
        "Do NOT rephrase, summarize, or alter correct words.",
        "Return ONLY a valid JSON array of patches: [{\"i\": 12, \"to\": \"Supabase\", \"reason\": \"misheard tech term\"}]",
        "If two consecutive misheard words are actually ONE word (e.g. [12]super [13]base -> Supabase), return [{\"i\": 12, \"to\": \"Supabase\"}, {\"i\": 13, \"to\": \"\"}].",
        "If no fixes are needed, return [].",
    ]
    if topic and topic.strip():
        lines.append(f"Video topic: {topic.strip()}")
    if glossary:
        lines.append("Glossary terms: " + ", ".join(glossary[:35]))
    if reference_script and reference_script.strip():
        lines.append("Reference notes: " + " ".join(reference_script.strip().split())[:420])
    if low_indices:
        lines.append("Low-confidence indices (*): " + ", ".join(low_indices[:40]))

    lines.append("Indexed transcript:")
    lines.append(" ".join(indexed_tokens))
    lines.append("JSON patches:")
    return "\n".join(lines)


def _parse_ai_patches(raw_output: str) -> list[dict[str, Any]]:
    """Safely extract JSON patch objects from local LLM output."""
    if not raw_output:
        return []
    m = _JSON_ARRAY_RE.search(raw_output)
    if not m:
        return []
    try:
        parsed = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []
    return [item for item in parsed if isinstance(item, dict) and "i" in item and "to" in item]


def apply_local_ai_proofread(
    words: list[WordTiming],
    params: AccuracyPipelineParams,
    model_repo: str = DEFAULT_PROOFREAD_MODEL_REPO,
    generate_fn: Callable[[str], str] | None = None,
    available_ram_mb: float | None = None,
) -> tuple[list[WordTiming], list[WordCorrection], bool, str | None]:
    """Stage 3A: Timestamp-locked local AI proofread via mlx-lm (Qwen2.5-3B-Instruct-4bit).

    Returns:
        (updated_words, ai_corrections, ai_used, note)
    """
    if not words:
        return [], [], False, None

    if generate_fn is None:
        if available_ram_mb is None:
            available_ram_mb = psutil.virtual_memory().available / (1024 * 1024)
        if available_ram_mb < PROOFREAD_MIN_RAM_MB:
            return (
                [w.model_copy() for w in words],
                [],
                False,
                (
                    f"Skipped Local AI Proofread: free RAM is {available_ram_mb:.0f} MB "
                    f"(< {PROOFREAD_MIN_RAM_MB} MB guard). Kept Glossary + Script Snap results."
                ),
            )

        try:
            from mlx_lm import generate as mlx_generate  # type: ignore
            from mlx_lm import load as mlx_load  # type: ignore
        except ImportError:
            return (
                [w.model_copy() for w in words],
                [],
                False,
                (
                    "Local AI Proofread requires mlx-lm. Install with: "
                    "backend/.venv/bin/pip install mlx-lm (kept Glossary + Script Snap results)."
                ),
            )

        model = None
        tokenizer = None
        try:
            model, tokenizer = mlx_load(model_repo)

            def _run_mlx(prompt_text: str) -> str:
                if hasattr(tokenizer, "apply_chat_template"):
                    formatted = tokenizer.apply_chat_template(
                        [{"role": "user", "content": prompt_text}],
                        tokenize=False,
                        add_generation_prompt=True,
                    )
                else:
                    formatted = prompt_text
                return str(mlx_generate(model, tokenizer, prompt=formatted, max_tokens=320, verbose=False))

            return _apply_ai_patches_with_fn(words, params, _run_mlx)
        except Exception as exc:
            return (
                [w.model_copy() for w in words],
                [],
                False,
                f"Local AI Proofread fallback ({exc}); kept Glossary + Script Snap results.",
            )
        finally:
            del model
            del tokenizer
            release_metal_memory()

    return _apply_ai_patches_with_fn(words, params, generate_fn)


def _apply_ai_patches_with_fn(
    words: list[WordTiming],
    params: AccuracyPipelineParams,
    generate_fn: Callable[[str], str],
) -> tuple[list[WordTiming], list[WordCorrection], bool, str | None]:
    """Run chunked LLM patch generation and apply timestamp-locked updates."""
    glossary = _merge_glossary_terms(params.glossary)
    chunk_size = 140
    patch_map: dict[int, tuple[str, str]] = {}

    for start in range(0, len(words), chunk_size):
        chunk = [(idx, words[idx]) for idx in range(start, min(len(words), start + chunk_size))]
        prompt = _build_ai_proofread_prompt(
            chunk,
            topic=params.topic,
            glossary=glossary,
            reference_script=params.reference_script,
            low_confidence_threshold=params.low_confidence_threshold,
        )
        raw = generate_fn(prompt)
        for item in _parse_ai_patches(raw):
            try:
                idx = int(item["i"])
            except (TypeError, ValueError):
                continue
            if 0 <= idx < len(words):
                to_text = " ".join(str(item.get("to") or "").strip().split())
                reason = str(item.get("reason") or "AI context fix").strip()[:80]
                patch_map[idx] = (to_text, reason)

    if not patch_map:
        return [w.model_copy() for w in words], [], True, None

    result: list[WordTiming] = []
    corrections: list[WordCorrection] = []
    idx = 0
    n = len(words)

    while idx < n:
        w = words[idx]
        if idx not in patch_map:
            result.append(w.model_copy())
            idx += 1
            continue

        to_text, reason = patch_map[idx]
        # Handle 2-word merge pattern: idx -> "SilenceCut", idx+1 -> ""
        # Guard: if idx was already corrected to `to_text` by Glossary/Script Snap, don't swallow idx+1.
        already_resolved = to_text == w.text and w.corrected_by != "none"
        if (
            to_text
            and not already_resolved
            and idx + 1 < n
            and idx + 1 in patch_map
            and patch_map[idx + 1][0] == ""
        ):
            w2 = words[idx + 1]
            orig_phrase = f"{w.text} {w2.text}"
            new_idx = len(result)
            merged_end = max(w.end_ms, w2.end_ms)
            result.append(
                WordTiming(
                    text=to_text,
                    start_ms=w.start_ms,
                    end_ms=merged_end,
                    confidence=max(w.confidence, w2.confidence, 0.93),
                    original_text=orig_phrase,
                    corrected_by="ai_proofread",
                    suggestions=[],
                )
            )
            corrections.append(
                WordCorrection(
                    word_index=new_idx,
                    start_ms=w.start_ms,
                    end_ms=merged_end,
                    original_text=orig_phrase,
                    corrected_text=to_text,
                    source="ai_proofread",
                    confidence_before=min(w.confidence, w2.confidence),
                    reason=reason,
                )
            )
            idx += 2
            continue

        if not to_text:
            # Never drop standalone words without a preceding merge; keep original for timestamp safety
            result.append(w.model_copy())
            idx += 1
            continue

        if to_text != w.text:
            new_idx = len(result)
            result.append(
                w.model_copy(
                    update={
                        "text": to_text,
                        "confidence": max(w.confidence, 0.93),
                        "original_text": w.original_text or w.text,
                        "corrected_by": "ai_proofread",
                        "suggestions": [],
                    }
                )
            )
            corrections.append(
                WordCorrection(
                    word_index=new_idx,
                    start_ms=w.start_ms,
                    end_ms=w.end_ms,
                    original_text=w.text,
                    corrected_text=to_text,
                    source="ai_proofread",
                    confidence_before=w.confidence,
                    reason=reason,
                )
            )
        else:
            result.append(w.model_copy())
        idx += 1

    return result, corrections, True, None


def run_accuracy_stage3(
    words: list[WordTiming],
    params: AccuracyPipelineParams | None = None,
    clarity_filter_applied: bool = False,
    initial_prompt_used: str | None = None,
    ai_generate_fn: Callable[[str], str] | None = None,
    available_ram_mb: float | None = None,
) -> tuple[list[WordTiming], AccuracyPipelineReport]:
    """Execute Stage 3 Hybrid Accuracy pass: Glossary Snap -> Script Snap -> optional Local AI Proofread."""
    cfg = params or AccuracyPipelineParams()
    if not words:
        return [], AccuracyPipelineReport(
            clarity_filter_applied=clarity_filter_applied,
            initial_prompt_used=initial_prompt_used,
        )

    # 3B-1: Phonetic Glossary Snap (instant, 0 MB extra RAM)
    cur_words, glossary_fixes = apply_glossary_snap(
        words,
        glossary=cfg.glossary,
        low_confidence_threshold=cfg.low_confidence_threshold,
    )

    # 3B-2: Reference Script Snap (instant, 0 MB extra RAM)
    cur_words, script_fixes = apply_script_snap(
        cur_words,
        reference_script=cfg.reference_script,
        low_confidence_threshold=cfg.low_confidence_threshold,
    )

    # 3A: Optional Local AI Proofread (mlx-lm Qwen2.5-3B-Instruct-4bit, runs after Whisper unloads)
    ai_fixes: list[WordCorrection] = []
    ai_used = False
    ai_note: str | None = None
    if cfg.enable_ai_proofread:
        cur_words, ai_fixes, ai_used, ai_note = apply_local_ai_proofread(
            cur_words,
            params=cfg,
            generate_fn=ai_generate_fn,
            available_ram_mb=available_ram_mb,
        )

    all_corrections = [*glossary_fixes, *script_fixes, *ai_fixes]
    low_conf_count = sum(1 for w in cur_words if w.confidence < cfg.low_confidence_threshold)

    report = AccuracyPipelineReport(
        clarity_filter_applied=clarity_filter_applied,
        initial_prompt_used=initial_prompt_used,
        glossary_fixes=len(glossary_fixes),
        script_snap_fixes=len(script_fixes),
        ai_proofread_fixes=len(ai_fixes),
        ai_proofread_used=ai_used,
        ai_proofread_model=DEFAULT_PROOFREAD_MODEL_REPO if ai_used else None,
        ai_proofread_note=ai_note,
        low_confidence_count=low_conf_count,
        corrections=all_corrections,
    )
    return cur_words, report
