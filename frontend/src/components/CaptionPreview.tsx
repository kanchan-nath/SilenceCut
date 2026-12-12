import { useEffect, useMemo, useState } from "react";
import { ListVideo, Pause, Play, Radio } from "lucide-react";
import type { CaptionCue, CaptionStyle } from "../types";

interface CaptionPreviewProps {
  cue: CaptionCue | null;
  allCues?: CaptionCue[];
  selectedCueIdx?: number;
  onSelectCue?: (idx: number) => void;
  style: CaptionStyle;
  isTranscribing?: boolean;
  transcribingStage?: string;
}

function clamp(v: number, min: number, max: number): number {
  return Math.max(min, Math.min(v, max));
}

function popScale(progress: number, peak: number): number {
  const t = clamp(progress, 0, 1);
  if (t < 0.52) {
    const p = t / 0.52;
    return 0.84 + (peak - 0.84) * (1 - Math.pow(1 - p, 3));
  }
  const p = (t - 0.52) / 0.48;
  return peak - (peak - 1.0) * (1 - Math.pow(1 - p, 2));
}

function hexToRgba(hex: string, alpha: number): string {
  const clean = (hex || "#111827").replace("#", "");
  if (clean.length !== 6) return `rgba(17,24,39,${alpha})`;
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  return `rgba(${r},${g},${b},${alpha})`;
}

export function CaptionPreview({
  cue,
  allCues = [],
  selectedCueIdx = 0,
  onSelectCue,
  style,
  isTranscribing = false,
  transcribingStage = "Syncing voice timestamps...",
}: CaptionPreviewProps) {
  const [ms, setMs] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [sequenceMode, setSequenceMode] = useState(false);

  const sampleCue: CaptionCue = cue || {
    index: 0,
    start_ms: 0,
    end_ms: 1260,
    text: "Voice synced pop-up",
    words: [
      { text: "Voice", start_ms: 0, end_ms: 380, confidence: 1 },
      { text: "synced", start_ms: 380, end_ms: 780, confidence: 1 },
      { text: "pop-up", start_ms: 780, end_ms: 1260, confidence: 1 },
    ],
  };

  const durationMs = Math.max(250, (sampleCue.end_ms ?? 1000) - (sampleCue.start_ms ?? 0));

  // Normalize word relative windows + zero-flicker handoff across <=160ms gaps
  const timedWords = useMemo(() => {
    const raw = sampleCue.words || [];
    const base = sampleCue.start_ms ?? 0;
    return raw.map((w, idx) => {
      const relStart = Math.max(0, (w.start_ms ?? base) - base);
      const next = raw[idx + 1];
      const rawEnd = Math.max(relStart + 50, (w.end_ms ?? base + relStart + 200) - base);
      const nextStart = next ? Math.max(0, (next.start_ms ?? base) - base) : durationMs;
      const gapToNext = next ? nextStart - rawEnd : 0;
      const handoffEnd =
        next && gapToNext > 0 && gapToNext <= 160 ? nextStart : rawEnd;
      return {
        ...w,
        relStart,
        relEnd: rawEnd,
        handoffEnd,
        wordDur: Math.max(50, rawEnd - relStart),
      };
    });
  }, [sampleCue, durationMs]);

  useEffect(() => {
    setMs(0);
    if (!sequenceMode) {
      setPlaying(false);
    }
  }, [sampleCue.index, sampleCue.text, sequenceMode]);

  useEffect(() => {
    if (!playing || isTranscribing) return;
    let raf = 0;
    const startTs = performance.now() - ms;
    const tick = (now: number) => {
      const elapsed = now - startTs;
      if (elapsed >= durationMs) {
        if (sequenceMode && allCues.length > 1 && onSelectCue) {
          const nextIdx = (selectedCueIdx + 1) % allCues.length;
          setMs(0);
          onSelectCue(nextIdx);
          return;
        }
        setMs(elapsed % durationMs);
      } else {
        setMs(elapsed);
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing, isTranscribing, durationMs, sequenceMode, allCues.length, selectedCueIdx, onSelectCue]);

  const useBox = style.box_enabled || style.preset === "clean_box";
  const isGlow = style.preset === "minimal_glow";
  const isWordReveal = style.preset === "word_reveal";
  const isCenterPunch = style.preset === "center_punch";
  const previewFontPx = Math.round((style.font_size ?? 76) * 0.42);
  const previewStrokePx = Math.max(0, Math.round((style.stroke_width ?? 5) * 0.45));

  const introDur = isCenterPunch ? 125 : 90;
  const introProgress = clamp(ms / introDur, 0, 1);
  const introPeak = isCenterPunch
    ? clamp((style.pop_intensity ?? 1.12) * 1.1, 1.12, 1.42)
    : (style.pop_intensity ?? 1.12);
  const introScale = isWordReveal
    ? 1
    : ms < introDur
      ? popScale(introProgress, introPeak)
      : 1;
  const introSlideY = isWordReveal
    ? 0
    : ms < introDur
      ? (1 - Math.pow(introProgress, 0.6)) * (isCenterPunch ? 16 : 10)
      : 0;
  const playheadPct = clamp((ms / durationMs) * 100, 0, 100);

  return (
    <div className="rounded-xl border border-zinc-800 bg-zinc-950 p-3">
      <div className="mb-2 flex items-center justify-between text-xs text-zinc-400">
        <div className="flex items-center gap-2">
          <span className="font-medium text-zinc-200">
            Live OGraf Pop-Up Preview {cue ? `(Cue #${cue.index + 1})` : "(Sample)"}
          </span>
          {playing && !isTranscribing && (
            <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
              <Radio className="h-2.5 w-2.5 animate-pulse" />
              {sequenceMode ? "Sequence Sync" : "Voice Sync"}
            </span>
          )}
        </div>
        <span className="font-mono text-zinc-500">
          {Math.round(ms)} ms / {durationMs} ms
        </span>
      </div>

      {/* 16:9 Stage */}
      <div className="relative aspect-video w-full overflow-hidden rounded-lg border border-zinc-800 bg-gradient-to-br from-zinc-900 via-slate-900 to-zinc-950">
        {/* Live Transcribing Animated Overlay */}
        {isTranscribing && (
          <div className="absolute inset-0 z-10 flex flex-col items-center justify-center gap-3 bg-zinc-950/85 backdrop-blur-xs">
            <div className="pointer-events-none absolute inset-y-0 left-0 w-1/3 bg-gradient-to-r from-transparent via-amber-400/20 to-transparent animate-scan-beam" />
            <div className="flex h-10 items-end gap-1.5">
              {[0, 1, 2, 3, 4, 5, 6].map((i) => (
                <span
                  key={i}
                  className="animate-eq-bar w-1.5 rounded-full bg-gradient-to-t from-amber-500 to-emerald-400"
                  style={{
                    height: `${20 + ((i * 11) % 20)}px`,
                    animationDelay: `${i * 0.09}s`,
                  }}
                />
              ))}
            </div>
            <div className="text-center">
              <p className="text-xs font-semibold text-amber-300">{transcribingStage}</p>
              <p className="mt-0.5 text-[11px] text-zinc-400">
                Aligning word highlights to your exact speaking cadence...
              </p>
            </div>
          </div>
        )}

        <div
          className="pointer-events-none absolute inset-x-4 flex justify-center"
          style={{ top: `${style.y_percent}%`, transform: "translateY(-50%)" }}
        >
          <div
            className="inline-flex flex-wrap items-baseline justify-center gap-2 rounded-xl text-center"
            style={{
              background: useBox ? hexToRgba(style.box_color, 0.86) : "transparent",
              padding: useBox ? "6px 14px" : "0",
              transform: `translateY(${introSlideY.toFixed(2)}px) scale(${introScale.toFixed(3)})`,
            }}
          >
            {timedWords.map((w, idx) => {
              const active = ms >= w.relStart && ms <= w.handoffEnd;
              const spoken = ms > w.handoffEnd;
              const adaptivePopMs = clamp(w.wordDur * 0.36, 65, 130);
              const popProgress = clamp((ms - w.relStart) / adaptivePopMs, 0, 1);

              let scale = 1.0;
              let liftY = 0;
              let opacity = active ? 1 : spoken ? 0.96 : isCenterPunch ? 0.92 : 0.84;

              if (isWordReveal) {
                if (ms < w.relStart) {
                  opacity = 0;
                  scale = 0.55;
                  liftY = 14;
                } else {
                  const revealDur = clamp(w.wordDur * 0.45, 80, 145);
                  const rProg = clamp((ms - w.relStart) / revealDur, 0, 1);
                  opacity = clamp(rProg * 2.2, 0, 1);
                  scale = active
                    ? popScale(rProg, clamp((style.pop_intensity ?? 1.12) * 1.05, 1.05, 1.38)) * 1.03
                    : 1.0;
                  liftY = (1 - rProg) * 14 - (active ? 2.5 : 0);
                }
              } else if (active) {
                scale =
                  popScale(popProgress, style.pop_intensity ?? 1.12) *
                  (isCenterPunch ? 1.06 : 1.04);
                liftY =
                  (isCenterPunch ? -4.5 : -3.5) * Math.sin(popProgress * Math.PI) - 1.0;
              }

              return (
                <span
                  key={`${w.text}-${idx}`}
                  className="inline-block font-black leading-tight tracking-tight"
                  style={{
                    fontSize: `${previewFontPx}px`,
                    color: active ? style.highlight_color : style.base_color,
                    opacity,
                    WebkitTextStroke:
                      previewStrokePx > 0
                        ? `${previewStrokePx}px ${style.stroke_color}`
                        : undefined,
                    paintOrder: "stroke fill",
                    textShadow:
                      isGlow || isCenterPunch || active
                        ? `0 0 ${active ? 18 : 12}px ${hexToRgba(style.highlight_color, active ? 0.55 : 0.30)}, 0 4px 12px rgba(0,0,0,0.88)`
                        : "0 4px 10px rgba(0,0,0,0.8)",
                    transform: `translateY(${liftY.toFixed(2)}px) scale(${scale.toFixed(3)})`,
                  }}
                >
                  {style.uppercase ? w.text.toUpperCase() : w.text}
                </span>
              );
            })}
          </div>
        </div>
      </div>

      {/* Live Voice-Sync Word Timing Strip */}
      <div className="mt-3 rounded-lg border border-zinc-800/80 bg-zinc-900/60 p-2">
        <div className="mb-1.5 flex items-center justify-between text-[10px] text-zinc-400">
          <span className="font-medium text-zinc-300">Voice-Sync Word Timing Strip</span>
          <span>Click any word to inspect highlight timing</span>
        </div>
        <div className="relative h-10 w-full overflow-hidden rounded-md bg-zinc-950">
          {timedWords.map((w, idx) => {
            const leftPct = clamp((w.relStart / durationMs) * 100, 0, 98);
            const widthPct = clamp(((w.relEnd - w.relStart) / durationMs) * 100, 4, 100 - leftPct);
            const active = ms >= w.relStart && ms <= w.handoffEnd;
            return (
              <button
                key={`strip-${w.text}-${idx}`}
                type="button"
                onClick={() => {
                  setPlaying(false);
                  setMs(w.relStart + Math.min(40, w.wordDur * 0.25));
                }}
                style={{
                  left: `${leftPct}%`,
                  width: `${widthPct}%`,
                }}
                className={`absolute inset-y-1 flex flex-col items-center justify-center overflow-hidden rounded border px-1 text-center transition-all ${
                  active
                    ? "z-10 border-amber-400 bg-amber-500/25 text-amber-200 shadow-[0_0_12px_rgba(245,158,11,0.35)]"
                    : "border-zinc-800 bg-zinc-900/90 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                }`}
                title={`${w.text}: ${Math.round(w.wordDur)} ms`}
              >
                <span className="max-w-full truncate text-[10px] font-semibold leading-none">
                  {w.text}
                </span>
                <span className="mt-0.5 font-mono text-[9px] opacity-75">
                  {Math.round(w.wordDur)}ms
                </span>
              </button>
            );
          })}
          {/* Sweeping Playhead */}
          <div
            className="pointer-events-none absolute inset-y-0 z-20 w-0.5 bg-emerald-400 shadow-[0_0_8px_rgba(52,211,153,0.9)]"
            style={{ left: `${playheadPct}%` }}
          />
        </div>
      </div>

      {/* Scrub & Sequence Controls */}
      <div className="mt-2.5 flex flex-wrap items-center gap-2.5">
        <button
          type="button"
          disabled={isTranscribing}
          onClick={() => {
            setSequenceMode(false);
            setPlaying((p) => !p);
          }}
          className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-900 px-2.5 py-1 text-xs font-medium text-zinc-200 hover:bg-zinc-800 disabled:opacity-40"
        >
          {playing && !sequenceMode ? (
            <Pause className="h-3.5 w-3.5" />
          ) : (
            <Play className="h-3.5 w-3.5" />
          )}
          {playing && !sequenceMode ? "Pause" : "Play Cue"}
        </button>

        {allCues.length > 1 && onSelectCue && (
          <button
            type="button"
            disabled={isTranscribing}
            onClick={() => {
              if (playing && sequenceMode) {
                setPlaying(false);
                setSequenceMode(false);
              } else {
                setSequenceMode(true);
                setPlaying(true);
              }
            }}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs font-medium transition disabled:opacity-40 ${
              playing && sequenceMode
                ? "border-emerald-400/60 bg-emerald-500/15 text-emerald-300"
                : "border-zinc-700 bg-zinc-900 text-zinc-300 hover:bg-zinc-800"
            }`}
          >
            <ListVideo className="h-3.5 w-3.5" />
            {playing && sequenceMode ? "Stop Sequence" : "Play Full Sequence"}
          </button>
        )}

        <input
          type="range"
          min={0}
          max={durationMs}
          value={Math.round(ms)}
          onChange={(e) => {
            setPlaying(false);
            setSequenceMode(false);
            setMs(Number(e.target.value));
          }}
          className="min-w-32 flex-1"
        />
      </div>
    </div>
  );
}
