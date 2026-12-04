import { useMemo, useState } from "react";
import { Flame, HeartPulse, Scissors, Sparkles, Wind, Zap } from "lucide-react";
import type { PauseDecision, SilenceAnalyzeResponse } from "../types";

interface SilenceEmotionCardProps {
  analysis: SilenceAnalyzeResponse | null;
  isAnalyzing: boolean;
  focusedPauseIndex: number | null;
  onSelectPause: (index: number | null) => void;
}

type FilterMode = "all" | "emotional_beat" | "cut" | "noise";

function fmtSec(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(2).padStart(5, "0");
  return `${m}:${s}`;
}

export function SilenceEmotionCard({
  analysis,
  isAnalyzing,
  focusedPauseIndex,
  onSelectPause,
}: SilenceEmotionCardProps) {
  const [filter, setFilter] = useState<FilterMode>("all");

  const decisions = analysis?.pause_decisions ?? [];
  const filteredDecisions = useMemo(() => {
    if (filter === "all") return decisions;
    if (filter === "emotional_beat") {
      return decisions.filter((d) => d.action === "emotional_beat");
    }
    if (filter === "cut") {
      return decisions.filter((d) => d.action === "cut");
    }
    return decisions.filter((d) => d.action === "breath_cut" || d.action === "filler_cut");
  }, [decisions, filter]);

  const savedPercent = useMemo(() => {
    if (!analysis || analysis.duration_sec <= 0) return 0;
    return Math.min(100, Math.round((analysis.removed_silence_sec / analysis.duration_sec) * 100));
  }, [analysis]);

  const keptPercent = Math.max(0, 100 - savedPercent);

  if (isAnalyzing) {
    return (
      <div className="relative overflow-hidden rounded-xl border border-amber-500/30 bg-zinc-900/60 p-4">
        <div className="pointer-events-none absolute inset-y-0 left-0 w-1/4 bg-gradient-to-r from-transparent via-amber-400/15 to-transparent animate-scan-beam" />
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-amber-500/15 text-amber-400">
              <Zap className="h-4 w-4 animate-pulse" />
            </div>
            <div>
              <h3 className="text-sm font-semibold text-white">Silence &amp; Emotion Engine Active</h3>
              <p className="text-xs text-zinc-400">
                Detecting 0.5s–1s dead air, inhales, fillers &amp; emotional punchline beats...
              </p>
            </div>
          </div>
          <div className="flex h-5 items-end gap-1">
            {[0, 0.12, 0.24, 0.36, 0.48].map((delay, idx) => (
              <span
                key={idx}
                className="animate-eq-bar h-5 w-1 rounded-full bg-gradient-to-t from-amber-500 to-purple-400"
                style={{ animationDelay: `${delay}s` }}
              />
            ))}
          </div>
        </div>
      </div>
    );
  }

  if (!analysis) {
    return null;
  }

  const cutCount = decisions.filter((d) => d.action === "cut").length;
  const emotionalBeatsCount = analysis.emotional_beats_count ?? 0;
  const breathsRemovedCount = analysis.breaths_removed_count ?? 0;
  const fillersRemovedCount = analysis.fillers_removed_count ?? 0;
  const noiseCount = breathsRemovedCount + fillersRemovedCount;
  const hasNoiseFloor = typeof analysis.effective_noise_floor_db === "number";
  const noiseFloorLabel = hasNoiseFloor
    ? `${analysis.effective_noise_floor_db.toFixed(1)} dBFS`
    : "restart backend";
  const durationSec = typeof analysis.duration_sec === "number" ? analysis.duration_sec : 0;
  const keptDurationSec =
    typeof analysis.kept_duration_sec === "number" ? analysis.kept_duration_sec : 0;
  const isBackendOutdated = analysis.mode_used === undefined || !hasNoiseFloor;

  const badgeForDecision = (dec: PauseDecision) => {
    if (dec.action === "emotional_beat") {
      return {
        label: `BEAT ${dec.kept_beat_ms ?? 0}ms`,
        icon: <HeartPulse className="h-3.5 w-3.5 text-purple-300" />,
        ring: "border-purple-500/40 bg-purple-500/10 text-purple-200 animate-beat-glow",
        pill: "bg-purple-500/25 text-purple-200",
      };
    }
    if (dec.action === "breath_cut") {
      return {
        label: "BREATH CUT",
        icon: <Wind className="h-3.5 w-3.5 text-sky-300" />,
        ring: "border-sky-500/30 bg-sky-500/10 text-sky-200",
        pill: "bg-sky-500/20 text-sky-200",
      };
    }
    if (dec.action === "filler_cut") {
      return {
        label: "FILLER CUT",
        icon: <Sparkles className="h-3.5 w-3.5 text-amber-300" />,
        ring: "border-amber-500/30 bg-amber-500/10 text-amber-200",
        pill: "bg-amber-500/20 text-amber-200",
      };
    }
    return {
      label: "DEAD AIR CUT",
      icon: <Scissors className="h-3.5 w-3.5 text-red-300" />,
      ring: "border-red-500/25 bg-red-500/5 text-red-200",
      pill: "bg-red-500/20 text-red-200",
    };
  };

  return (
    <div className="animate-card-reveal space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/50 p-4">
      {isBackendOutdated && (
        <div className="rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 py-2 text-xs text-amber-200">
          Your running SilenceCut backend is still on the older process (v2.0.0). Restart the
          backend server so <strong>Shorts AI</strong>, <strong>Breath Killer</strong>, and{" "}
          <strong>Emotional Beats</strong> take effect.
        </div>
      )}

      {/* Header + Mode Pill */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <div className="flex h-7 w-7 items-center justify-center rounded-lg bg-purple-500/15 text-purple-300 ring-1 ring-purple-400/30">
            <Flame className="h-4 w-4" />
          </div>
          <div>
            <h3 className="text-sm font-semibold text-white">Silence &amp; Emotion Pacing Card</h3>
            <p className="text-[11px] text-zinc-400">
              Engine:{" "}
              <span className="font-medium text-amber-300">
                {analysis.mode_used === "shorts_ai"
                  ? "Shorts AI (Word-Aligned + Emotion)"
                  : "Fast VAD+ (Breath Killer + Prosody)"}
              </span>{" "}
              · Noise Floor:{" "}
              <span className="font-mono text-zinc-200">{noiseFloorLabel}</span>
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 text-xs">
          <span className="rounded-full border border-purple-500/35 bg-purple-500/15 px-2.5 py-0.5 font-medium text-purple-200">
            {emotionalBeatsCount} Emotional Beats
          </span>
          <span className="rounded-full border border-red-500/30 bg-red-500/10 px-2.5 py-0.5 font-medium text-red-200">
            {cutCount} Cuts
          </span>
          {noiseCount > 0 && (
            <span className="rounded-full border border-sky-500/30 bg-sky-500/10 px-2.5 py-0.5 font-medium text-sky-200">
              {noiseCount} Breaths/Fillers
            </span>
          )}
        </div>
      </div>

      {/* Animated Dopamine Compression Bar */}
      <div className="space-y-1.5 rounded-lg border border-zinc-800/90 bg-zinc-950/80 p-3">
        <div className="flex items-center justify-between text-xs">
          <span className="font-medium text-zinc-300">Dopamine Pacing Compression</span>
          <span className="font-mono text-emerald-400">
            {durationSec.toFixed(1)}s → {keptDurationSec.toFixed(1)}s (-{savedPercent}% dead air)
          </span>
        </div>
        <div className="flex h-3 w-full overflow-hidden rounded-full bg-zinc-900">
          <div
            className="h-full bg-gradient-to-r from-emerald-500 via-teal-400 to-purple-400 transition-all duration-700 ease-out"
            style={{ width: `${keptPercent}%` }}
          />
          <div
            className="h-full bg-red-500/45 transition-all duration-700 ease-out"
            style={{ width: `${savedPercent}%` }}
          />
        </div>
      </div>

      {analysis.fallback_reason && (
        <div className="rounded-lg border border-amber-500/30 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
          {analysis.fallback_reason}
        </div>
      )}

      {/* Filter Pills */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap gap-1.5 text-[11px]">
          {(
            [
              ["all", `All Decisions (${decisions.length})`],
              ["emotional_beat", `Emotional Beats (${emotionalBeatsCount})`],
              ["cut", `Dead Air (${cutCount})`],
              ["noise", `Breaths & Fillers (${noiseCount})`],
            ] as Array<[FilterMode, string]>
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              onClick={() => setFilter(key)}
              className={`rounded-full border px-2.5 py-1 font-medium transition ${
                filter === key
                  ? "border-amber-400/60 bg-amber-500/15 text-amber-200"
                  : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200"
              }`}
            >
              {label}
            </button>
          ))}
        </div>
        {focusedPauseIndex !== null && (
          <button
            type="button"
            onClick={() => onSelectPause(null)}
            className="text-[11px] text-zinc-400 hover:text-zinc-200"
          >
            Clear highlight
          </button>
        )}
      </div>

      {/* Stagger-Animated Pause & Emotion Cards */}
      {filteredDecisions.length === 0 ? (
        <p className="py-3 text-center text-xs text-zinc-500">
          No pause events in this filter.
        </p>
      ) : (
        <div className="grid max-h-56 grid-cols-1 gap-2 overflow-y-auto pr-1 sm:grid-cols-2">
          {filteredDecisions.map((dec, idx) => {
            const style = badgeForDecision(dec);
            const isSelected = focusedPauseIndex === dec.index;
            return (
              <button
                key={dec.index}
                type="button"
                onClick={() => onSelectPause(isSelected ? null : dec.index)}
                style={{ animationDelay: `${Math.min(idx * 35, 350)}ms` }}
                className={`animate-card-reveal flex flex-col gap-1.5 rounded-lg border p-2.5 text-left transition ${
                  style.ring
                } ${isSelected ? "ring-2 ring-amber-400" : "hover:brightness-110"}`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1.5 text-[11px] font-semibold">
                    {style.icon}
                    <span className={`rounded px-1.5 py-0.5 text-[10px] ${style.pill}`}>
                      {style.label}
                    </span>
                  </span>
                  <span className="font-mono text-[11px] text-zinc-300">
                    {fmtSec(dec.start_sec ?? 0)} · {(dec.duration_sec ?? 0).toFixed(2)}s
                  </span>
                </div>
                <p className="text-xs text-zinc-200">{dec.reason}</p>
                {(dec.before_text || dec.after_text) && (
                  <div className="truncate font-mono text-[11px] text-zinc-400">
                    &ldquo;{dec.before_text}&rdquo;
                    {dec.after_text ? ` → "${dec.after_text}"` : ""}
                  </div>
                )}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
