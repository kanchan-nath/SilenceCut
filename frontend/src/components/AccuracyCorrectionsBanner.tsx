import { AlertTriangle, ArrowRight, Brain, CheckCircle2, Sparkles, Wand2 } from "lucide-react";
import type { AccuracyPipelineReport, CaptionCue } from "../types";

interface AccuracyCorrectionsBannerProps {
  report: AccuracyPipelineReport | null;
  cues: CaptionCue[];
  lowConfidenceThreshold: number;
  onJumpToCue: (cueIndex: number) => void;
}

export function AccuracyCorrectionsBanner({
  report,
  cues,
  lowConfidenceThreshold,
  onJumpToCue,
}: AccuracyCorrectionsBannerProps) {
  if (!report) return null;

  const totalFixes =
    report.glossary_fixes + report.script_snap_fixes + report.ai_proofread_fixes;

  // Live count of remaining low-confidence words across current editable cues
  const liveLowConfCount = cues.reduce(
    (sum, cue) =>
      sum +
      cue.words.filter(
        (w) => w.confidence < lowConfidenceThreshold && w.corrected_by !== "user"
      ).length,
    0
  );

  const findCueForTimestamp = (startMs: number): number => {
    const idx = cues.findIndex((c) => startMs >= c.start_ms - 60 && startMs <= c.end_ms + 60);
    return idx >= 0 ? idx : 0;
  };

  return (
    <div className="animate-card-reveal space-y-2.5 rounded-xl border border-purple-500/25 bg-gradient-to-br from-zinc-900/90 via-zinc-900/70 to-purple-950/25 p-3.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="inline-flex items-center gap-1.5 font-semibold text-white">
            <Sparkles className="h-3.5 w-3.5 text-amber-400" />
            3-Stage Accuracy Pipeline
          </span>

          {report.clarity_filter_applied && (
            <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[11px] font-medium text-emerald-300">
              Stage 1 Clarity ON
            </span>
          )}

          {report.initial_prompt_used && (
            <span className="rounded-full border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 text-[11px] font-medium text-sky-300">
              Stage 2 Primed
            </span>
          )}

          {report.ai_proofread_used && (
            <span className="inline-flex items-center gap-1 rounded-full border border-purple-400/40 bg-purple-500/15 px-2 py-0.5 text-[11px] font-medium text-purple-200">
              <Brain className="h-3 w-3" />
              Qwen2.5-3B Proofread
            </span>
          )}
        </div>

        <div className="flex items-center gap-2 text-[11px]">
          {totalFixes > 0 ? (
            <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 px-2.5 py-0.5 font-medium text-emerald-300">
              <CheckCircle2 className="h-3 w-3" />
              {totalFixes} auto-fixed
            </span>
          ) : (
            <span className="text-zinc-400">0 auto-fixes needed</span>
          )}

          {liveLowConfCount > 0 ? (
            <span className="inline-flex items-center gap-1 rounded-full border border-amber-400/40 bg-amber-500/15 px-2.5 py-0.5 font-medium text-amber-200">
              <AlertTriangle className="h-3 w-3" />
              {liveLowConfCount} low-confidence to check
            </span>
          ) : (
            <span className="rounded-full bg-zinc-800 px-2 py-0.5 text-zinc-400">
              All words high confidence
            </span>
          )}
        </div>
      </div>

      {report.ai_proofread_note && (
        <div className="flex items-center gap-2 rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1.5 text-[11px] text-amber-200">
          <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-amber-400" />
          <span>{report.ai_proofread_note}</span>
        </div>
      )}

      {report.corrections.length > 0 && (
        <div className="space-y-1.5 pt-0.5">
          <div className="text-[11px] font-medium text-zinc-400">
            Live Timestamp-Locked Fixes (click to inspect cue):
          </div>
          <div className="flex flex-wrap gap-1.5">
            {report.corrections.map((fix, i) => {
              const isAi = fix.source === "ai_proofread";
              const isScript = fix.source === "script_snap";
              return (
                <button
                  key={`${fix.word_index}-${fix.start_ms}-${i}`}
                  type="button"
                  onClick={() => onJumpToCue(findCueForTimestamp(fix.start_ms))}
                  style={{ animationDelay: `${Math.min(i * 55, 450)}ms` }}
                  title={fix.reason || fix.source}
                  className={`animate-card-reveal inline-flex items-center gap-1.5 rounded-lg border px-2 py-1 text-[11px] transition hover:brightness-115 ${
                    isAi
                      ? "border-purple-400/45 bg-purple-500/15 text-purple-100"
                      : isScript
                        ? "border-sky-400/45 bg-sky-500/15 text-sky-100"
                        : "border-emerald-400/45 bg-emerald-500/15 text-emerald-100"
                  }`}
                >
                  {isAi ? (
                    <Brain className="h-3 w-3 text-purple-300" />
                  ) : (
                    <Wand2 className="h-3 w-3 text-emerald-300" />
                  )}
                  <span className="line-through opacity-65">{fix.original_text}</span>
                  <ArrowRight className="h-3 w-3 opacity-70" />
                  <span className="font-semibold">{fix.corrected_text}</span>
                </button>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
