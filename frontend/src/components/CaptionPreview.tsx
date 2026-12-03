import { useEffect, useState } from "react";
import { Pause, Play } from "lucide-react";
import type { CaptionCue, CaptionStyle } from "../types";

interface CaptionPreviewProps {
  cue: CaptionCue | null;
  style: CaptionStyle;
}

function clamp(v: number, min: number, max: number): number {
  return Math.max(min, Math.min(v, max));
}

function popScale(progress: number, peak: number): number {
  const t = clamp(progress, 0, 1);
  if (t < 0.58) {
    const p = t / 0.58;
    return 0.78 + (peak - 0.78) * (1 - Math.pow(1 - p, 2));
  }
  const p = (t - 0.58) / 0.42;
  return peak - (peak - 1.0) * p;
}

function hexToRgba(hex: string, alpha: number): string {
  const clean = hex.replace("#", "");
  if (clean.length !== 6) return `rgba(17,24,39,${alpha})`;
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  return `rgba(${r},${g},${b},${alpha})`;
}

export function CaptionPreview({ cue, style }: CaptionPreviewProps) {
  const [ms, setMs] = useState(0);
  const [playing, setPlaying] = useState(false);

  const sampleCue: CaptionCue = cue || {
    index: 0,
    start_ms: 0,
    end_ms: 1400,
    text: "Build this faster",
    words: [
      { text: "Build", start_ms: 0, end_ms: 420, confidence: 1 },
      { text: "this", start_ms: 420, end_ms: 820, confidence: 1 },
      { text: "faster", start_ms: 820, end_ms: 1400, confidence: 1 },
    ],
  };

  const durationMs = Math.max(300, sampleCue.end_ms - sampleCue.start_ms);

  useEffect(() => {
    setMs(0);
    setPlaying(false);
  }, [sampleCue.index, sampleCue.text]);

  useEffect(() => {
    if (!playing) return;
    let raf = 0;
    const startTs = performance.now() - ms;
    const tick = (now: number) => {
      const elapsed = (now - startTs) % durationMs;
      setMs(elapsed);
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing, durationMs]);

  const useBox = style.box_enabled || style.preset === "clean_box";
  const isGlow = style.preset === "minimal_glow";
  const previewFontPx = Math.round(style.font_size * 0.42);
  const previewStrokePx = Math.max(0, Math.round(style.stroke_width * 0.45));

  return (
    <div className="rounded-xl border border-zinc-800 bg-zinc-950 p-3">
      <div className="mb-2 flex items-center justify-between text-xs text-zinc-400">
        <span className="font-medium text-zinc-300">
          Live OGraf Pop-Up Preview {cue ? `(Cue #${cue.index + 1})` : "(Sample)"}
        </span>
        <span className="font-mono text-zinc-500">
          {Math.round(ms)} ms / {durationMs} ms
        </span>
      </div>

      {/* 16:9 Stage */}
      <div className="relative aspect-video w-full overflow-hidden rounded-lg border border-zinc-800 bg-gradient-to-br from-zinc-900 via-slate-900 to-zinc-950">
        <div
          className="pointer-events-none absolute inset-x-4 flex justify-center"
          style={{ top: `${style.y_percent}%`, transform: "translateY(-50%)" }}
        >
          <div
            className="inline-flex flex-wrap items-baseline justify-center gap-2 rounded-xl text-center"
            style={{
              background: useBox ? hexToRgba(style.box_color, 0.84) : "transparent",
              padding: useBox ? "6px 14px" : "0",
              transform: `scale(${ms < 90 ? popScale(ms / 90, style.pop_intensity).toFixed(3) : 1})`,
            }}
          >
            {sampleCue.words.map((w, idx) => {
              const relStart = Math.max(0, w.start_ms - sampleCue.start_ms);
              const relEnd = Math.max(relStart + 40, w.end_ms - sampleCue.start_ms);
              const active = ms >= relStart && ms <= relEnd;
              const scale = active
                ? popScale((ms - relStart) / 90, style.pop_intensity) * 1.04
                : 1.0;

              return (
                <span
                  key={`${w.text}-${idx}`}
                  className="inline-block font-black leading-tight tracking-tight"
                  style={{
                    fontSize: `${previewFontPx}px`,
                    color: active ? style.highlight_color : style.base_color,
                    WebkitTextStroke:
                      previewStrokePx > 0
                        ? `${previewStrokePx}px ${style.stroke_color}`
                        : undefined,
                    paintOrder: "stroke fill",
                    textShadow: isGlow
                      ? `0 0 18px ${hexToRgba(style.highlight_color, 0.6)}, 0 3px 8px rgba(0,0,0,0.85)`
                      : "0 4px 10px rgba(0,0,0,0.8)",
                    transform: `scale(${scale.toFixed(3)})`,
                  }}
                >
                  {style.uppercase ? w.text.toUpperCase() : w.text}
                </span>
              );
            })}
          </div>
        </div>
      </div>

      {/* Scrub controls */}
      <div className="mt-2.5 flex items-center gap-3">
        <button
          type="button"
          onClick={() => setPlaying((p) => !p)}
          className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-900 px-2.5 py-1 text-xs font-medium text-zinc-200 hover:bg-zinc-800"
        >
          {playing ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
          {playing ? "Pause" : "Play"}
        </button>
        <input
          type="range"
          min={0}
          max={durationMs}
          value={Math.round(ms)}
          onChange={(e) => {
            setPlaying(false);
            setMs(Number(e.target.value));
          }}
          className="w-full"
        />
      </div>
    </div>
  );
}
