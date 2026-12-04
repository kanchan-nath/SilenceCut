/** SRT export & corrected-SRT import utilities with word-level timestamp preservation. */

import type { CaptionCue, WordTiming } from "./types.ts";

export interface SrtEntry {
  index: number;
  start_ms: number;
  end_ms: number;
  text: string;
}

export interface SrtImportResult {
  cues: CaptionCue[];
  words: WordTiming[];
  matchedCount: number;
  updatedWordCount: number;
}

function estimateWordWeight(word: string): number {
  const cleaned = word.toLowerCase().replace(/[^a-z0-9\u0900-\u097f]/g, "");
  if (!cleaned) return 1.0;
  const vowelGroups = cleaned.match(/[aeiouy\u0905-\u0914\u093e-\u094c]+/g);
  const syllables = Math.max(1, vowelGroups ? vowelGroups.length : 1);
  return Math.max(0.7, syllables * 0.65 + cleaned.length * 0.14);
}

/** Format milliseconds as standard SRT timestamp `HH:MM:SS,mmm`. */
export function formatSrtTimestamp(ms: number): string {
  const clamped = Math.max(0, Math.round(ms));
  const hours = Math.floor(clamped / 3600000);
  const minutes = Math.floor((clamped % 3600000) / 60000);
  const seconds = Math.floor((clamped % 60000) / 1000);
  const millis = clamped % 1000;
  return (
    `${String(hours).padStart(2, "0")}:` +
    `${String(minutes).padStart(2, "0")}:` +
    `${String(seconds).padStart(2, "0")},` +
    `${String(millis).padStart(3, "0")}`
  );
}

/** Parse `HH:MM:SS,mmm` or `HH:MM:SS.mmm` into milliseconds. */
export function parseSrtTimestamp(raw: string): number {
  const m = raw.trim().match(/^(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})$/);
  if (!m) {
    throw new Error(`Invalid SRT timestamp: "${raw}"`);
  }
  const hours = Number(m[1]);
  const minutes = Number(m[2]);
  const seconds = Number(m[3]);
  const millis = Number(m[4].padEnd(3, "0"));
  return hours * 3600000 + minutes * 60000 + seconds * 1000 + millis;
}

/** Export current caption cues to a standard UTF-8 `.srt` subtitle string. */
export function exportCuesToSrt(cues: CaptionCue[]): string {
  return cues
    .map((cue, idx) => {
      const start = formatSrtTimestamp(cue.start_ms);
      const end = formatSrtTimestamp(Math.max(cue.end_ms, cue.start_ms + 80));
      const cleanText = cue.text.replace(/\s+/g, " ").trim();
      return `${idx + 1}\n${start} --> ${end}\n${cleanText}`;
    })
    .join("\n\n")
    .concat(cues.length > 0 ? "\n" : "");
}

/** Parse an `.srt` file (tolerating BOM, CRLF, markdown fences, and multi-line cues). */
export function parseSrtToEntries(srtText: string): SrtEntry[] {
  let cleaned = srtText.replace(/^\uFEFF/, "").replace(/\r\n/g, "\n").replace(/\r/g, "\n").trim();

  // Strip optional markdown code fences if saved directly from ChatGPT/Claude/Gemini
  const fenceMatch = cleaned.match(/^```[a-zA-Z0-9_-]*\n([\s\S]*?)\n```$/);
  if (fenceMatch) {
    cleaned = fenceMatch[1].trim();
  }

  if (!cleaned) return [];

  const blocks = cleaned.split(/\n{2,}/);
  const entries: SrtEntry[] = [];

  for (const block of blocks) {
    const lines = block
      .split("\n")
      .map((l) => l.trim())
      .filter((l) => l.length > 0);
    if (lines.length < 2) continue;

    // Locate the timestamp line (`start --> end`)
    const tsIdx = lines.findIndex((l) => l.includes("-->"));
    if (tsIdx === -1) continue;

    const parts = lines[tsIdx].split("-->");
    if (parts.length < 2) continue;

    let startMs: number;
    let endMs: number;
    try {
      startMs = parseSrtTimestamp(parts[0]);
      // Strip optional trailing VTT/SRT positioning tokens after end timestamp
      endMs = parseSrtTimestamp(parts[1].trim().split(/\s+/)[0]);
    } catch {
      continue;
    }

    const text = lines
      .slice(tsIdx + 1)
      .join(" ")
      .replace(/\s+/g, " ")
      .trim();
    if (!text) continue;

    entries.push({
      index: entries.length,
      start_ms: startMs,
      end_ms: Math.max(endMs, startMs + 80),
      text,
    });
  }

  return entries;
}

function findMatchingCue(entry: SrtEntry, entryIdx: number, existingCues: CaptionCue[]): CaptionCue | null {
  if (existingCues.length === 0) return null;

  // 1. Fast path: same cue index with matching/close timestamps (within 1.5s)
  const sameIdx = existingCues[entryIdx];
  if (sameIdx && Math.abs(sameIdx.start_ms - entry.start_ms) <= 1500) {
    return sameIdx;
  }

  // 2. Otherwise pick the cue with the largest temporal overlap
  let best: CaptionCue | null = null;
  let bestOverlap = 0;
  for (const cue of existingCues) {
    const overlap = Math.min(cue.end_ms, entry.end_ms) - Math.max(cue.start_ms, entry.start_ms);
    if (overlap > bestOverlap) {
      bestOverlap = overlap;
      best = cue;
    }
  }
  return best;
}

/**
 * Merge a cloud-corrected `.srt` back into SilenceCut cues while preserving word-level pop-up timings.
 * - Exact word count match -> keeps every original Whisper word's exact start_ms / end_ms.
 * - Merged/split words or standalone import -> distributes syllable-weighted timings smoothly across the cue span.
 */
export function applyCorrectedSrtToCues(
  srtText: string,
  existingCues: CaptionCue[]
): SrtImportResult {
  const entries = parseSrtToEntries(srtText);
  if (entries.length === 0) {
    throw new Error("No valid subtitle entries found in the uploaded .srt file.");
  }

  const nextCues: CaptionCue[] = [];
  const allWords: WordTiming[] = [];
  let matchedCount = 0;
  let updatedWordCount = 0;

  for (let i = 0; i < entries.length; i++) {
    const entry = entries[i];
    const tokens = entry.text.split(/\s+/).filter(Boolean);
    if (tokens.length === 0) continue;

    const orig = findMatchingCue(entry, i, existingCues);
    let cueWords: WordTiming[];

    if (orig && orig.words.length === tokens.length) {
      matchedCount += 1;
      cueWords = tokens.map((tok, wi) => {
        const prev = orig.words[wi];
        const changed = tok !== prev.text;
        if (changed) updatedWordCount += 1;
        return {
          ...prev,
          text: tok,
          confidence: changed ? 1.0 : prev.confidence,
          original_text: changed ? (prev.original_text ?? prev.text) : prev.original_text,
          corrected_by: changed ? "user" : prev.corrected_by,
          suggestions: changed ? [] : prev.suggestions,
        };
      });
    } else {
      if (orig) matchedCount += 1;
      const startMs = orig ? orig.start_ms : entry.start_ms;
      const endMs = Math.max(startMs + 80, orig ? orig.end_ms : entry.end_ms);
      const span = endMs - startMs;
      const weights = tokens.map(estimateWordWeight);
      const totalWeight = weights.reduce((acc, w) => acc + w, 0) || 1;
      let cursor = startMs;

      cueWords = tokens.map((tok, wi) => {
        const wStart = Math.round(cursor);
        const dur = (span * weights[wi]) / totalWeight;
        cursor += dur;
        const wEnd =
          wi === tokens.length - 1 ? endMs : Math.max(wStart + 40, Math.round(cursor));
        const prevWord = orig?.words[wi];
        const changed = !prevWord || prevWord.text !== tok;
        if (changed) updatedWordCount += 1;
        return {
          text: tok,
          start_ms: wStart,
          end_ms: wEnd,
          confidence: 1.0,
          original_text: orig && prevWord && prevWord.text !== tok ? prevWord.text : null,
          corrected_by: orig ? "user" : "none",
          suggestions: [],
        };
      });
    }

    const cueStart = cueWords[0]?.start_ms ?? entry.start_ms;
    const cueEnd = cueWords[cueWords.length - 1]?.end_ms ?? entry.end_ms;
    nextCues.push({
      index: nextCues.length,
      start_ms: cueStart,
      end_ms: cueEnd,
      text: tokens.join(" "),
      words: cueWords,
    });
    allWords.push(...cueWords);
  }

  return {
    cues: nextCues,
    words: allWords,
    matchedCount,
    updatedWordCount,
  };
}
