import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  Film,
  Gauge,
  Loader2,
  RefreshCw,
  Scissors,
  Sparkles,
  Volume2,
  Zap,
} from "lucide-react";
import {
  applySpeedChange,
  fetchSpeedContext,
  type SpeedApplyResponse,
  type SpeedContextResponse,
  type SpeedFactor,
  type SpeedScope,
} from "../speedApi";
import { useWorkflowStepBinding } from "../workflowContext";

interface SpeedPacingPanelProps {
  resolveConnected: boolean;
  onApplied?: () => void;
}

const SPEED_OPTIONS: ReadonlyArray<{
  value: SpeedFactor;
  label: string;
  badge: string;
  tagline: string;
  description: string;
  recommended?: boolean;
}> = [
  {
    value: 1.0,
    label: "1.0×",
    badge: "Normal",
    tagline: "Original pacing / reset speed",
    description:
      "Restores normal 100% speed on previously retimed clips or keeps natural speaking rhythm.",
  },
  {
    value: 1.25,
    label: "1.25×",
    badge: "YouTube Fast",
    tagline: "Crisp tutorial pacing (-20% runtime)",
    description:
      "Sweet spot for long-form YouTube walkthroughs — removes sluggish delivery while keeping speech crystal clear.",
    recommended: true,
  },
  {
    value: 1.5,
    label: "1.5×",
    badge: "YouTube Turbo",
    tagline: "High-energy pacing (-33% runtime)",
    description:
      "Best for very slow raw takes, coding builds, or dense step-by-step demos where every second counts.",
  },
];

function fmtDuration(sec: number): string {
  const s = Math.max(0, Math.round(sec));
  const hrs = Math.floor(s / 3600);
  const mins = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  if (hrs > 0) return `${hrs}h ${mins}m ${rem}s`;
  if (mins > 0) return `${mins}m ${rem}s`;
  return `${rem}s`;
}

function fmtSec(sec: number): string {
  const mins = Math.floor(sec / 60);
  const rem = (sec % 60).toFixed(1).padStart(4, "0");
  return `${mins}:${rem}`;
}

export function SpeedPacingPanel({
  resolveConnected,
  onApplied,
}: SpeedPacingPanelProps) {
  const [context, setContext] = useState<SpeedContextResponse | null>(null);
  const [loadingCtx, setLoadingCtx] = useState(false);
  const [speedFactor, setSpeedFactor] = useState<SpeedFactor>(1.25);
  const [scope, setScope] = useState<SpeedScope>("entire_timeline");
  const [videoTrack, setVideoTrack] = useState(1);
  const [audioTrack, setAudioTrack] = useState(1);
  const [manualMarkIn, setManualMarkIn] = useState("");
  const [manualMarkOut, setManualMarkOut] = useState("");
  const [customTimelineName, setCustomTimelineName] = useState("");

  useWorkflowStepBinding("speed", {
    getConfig: () => ({
      speed_factor: speedFactor,
      scope,
      video_track_index: videoTrack,
      audio_track_index: audioTrack,
      new_timeline_name: customTimelineName.trim() || null,
    }),
    loadConfig: (cfg) => {
      if (typeof cfg.speed_factor === "number") setSpeedFactor(cfg.speed_factor as SpeedFactor);
      if (cfg.scope === "entire_timeline" || cfg.scope === "marked_range") setScope(cfg.scope);
      if (typeof cfg.video_track_index === "number") setVideoTrack(cfg.video_track_index);
      if (typeof cfg.audio_track_index === "number") setAudioTrack(cfg.audio_track_index);
      if (typeof cfg.new_timeline_name === "string") setCustomTimelineName(cfg.new_timeline_name);
    },
    getSummary: () =>
      `${speedFactor}× Speed (V${videoTrack} + A${audioTrack} · ${scope === "marked_range" ? "Mark I/O" : "Entire Timeline"})`,
    getTrackIndex: () => videoTrack,
  });

  const [applying, setApplying] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<SpeedApplyResponse | null>(null);

  const loadContext = useCallback(async () => {
    setLoadingCtx(true);
    setError(null);
    try {
      const ctx = await fetchSpeedContext(videoTrack, audioTrack);
      setContext(ctx);
      if (ctx.has_mark_in_out && ctx.mark_in_sec != null && ctx.mark_out_sec != null) {
        setManualMarkIn(ctx.mark_in_sec.toFixed(2));
        setManualMarkOut(ctx.mark_out_sec.toFixed(2));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoadingCtx(false);
    }
  }, [videoTrack, audioTrack]);

  useEffect(() => {
    if (resolveConnected) {
      void loadContext();
    }
  }, [resolveConnected, loadContext]);

  const effectiveMarkIn = useMemo(() => {
    const parsed = parseFloat(manualMarkIn);
    if (!Number.isNaN(parsed) && parsed >= 0) return parsed;
    return context?.mark_in_sec ?? null;
  }, [manualMarkIn, context]);

  const effectiveMarkOut = useMemo(() => {
    const parsed = parseFloat(manualMarkOut);
    if (!Number.isNaN(parsed) && parsed >= 0) return parsed;
    return context?.mark_out_sec ?? null;
  }, [manualMarkOut, context]);

  const hasValidRange =
    effectiveMarkIn != null &&
    effectiveMarkOut != null &&
    effectiveMarkOut > effectiveMarkIn + 0.04;

  // Instant client-side impact estimate (mirrors backend speed_engine math)
  const previewStats = useMemo(() => {
    const clips = context?.video_clips ?? [];
    let orig = 0;
    let next = 0;
    let affected = 0;
    let splits = 0;
    const useRange = scope === "marked_range" && hasValidRange;

    for (const c of clips) {
      const dur = Math.max(0, c.tl_end - c.tl_start);
      orig += dur;
      if (!useRange) {
        next += dur / speedFactor;
        affected += 1;
      } else if (effectiveMarkIn != null && effectiveMarkOut != null) {
        const ovS = Math.max(c.tl_start, effectiveMarkIn);
        const ovE = Math.min(c.tl_end, effectiveMarkOut);
        if (ovE - ovS <= 0.02) {
          next += dur;
        } else {
          const inside = ovE - ovS;
          const outside = Math.max(0, dur - inside);
          next += outside + inside / speedFactor;
          affected += 1;
          if (outside > 0.02) splits += 1;
        }
      }
    }
    const saved = orig - next;
    const pct = orig > 0 ? (saved / orig) * 100 : 0;
    return { orig, next, saved, pct, affected, splits };
  }, [context, scope, hasValidRange, speedFactor, effectiveMarkIn, effectiveMarkOut]);

  const handleApply = async () => {
    setError(null);
    setResult(null);

    if (scope === "marked_range" && !hasValidRange) {
      setError(
        "Set Mark In (I) and Mark Out (O) in DaVinci Resolve and click Refresh, or enter valid Start / End seconds."
      );
      return;
    }

    setApplying(true);
    try {
      const res = await applySpeedChange({
        speed_factor: speedFactor,
        scope,
        video_track_index: videoTrack,
        audio_track_index: audioTrack,
        use_mark_in_out: scope === "marked_range",
        mark_in_sec: scope === "marked_range" ? effectiveMarkIn : null,
        mark_out_sec: scope === "marked_range" ? effectiveMarkOut : null,
        new_timeline_name: customTimelineName.trim() || null,
      });
      setResult(res);
      onApplied?.();
      await loadContext();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setApplying(false);
    }
  };

  return (
    <div className="space-y-5">
      {/* Header & Zero-Load Guarantee Banner */}
      <div className="rounded-xl border border-zinc-800 bg-zinc-900/60 p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="space-y-1">
            <div className="flex items-center gap-2">
              <Gauge className="h-5 w-5 text-amber-400" />
              <h2 className="text-base font-semibold text-white">
                YouTube Speed &amp; Pacing (V1 + A1 Synced)
              </h2>
              <span className="rounded-full border border-emerald-500/40 bg-emerald-500/10 px-2 py-0.5 text-[11px] font-medium text-emerald-300">
                Native OTIO · 0% Re-Encode
              </span>
            </div>
            <p className="text-xs text-zinc-400">
              Speeds up both video and audio together natively inside DaVinci Resolve in under a
              second — zero FFmpeg transcoding, zero SSD bloat, and smooth M2 hardware playback.
            </p>
          </div>

          <button
            type="button"
            onClick={() => void loadContext()}
            disabled={loadingCtx || !resolveConnected}
            className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-1.5 text-xs font-medium text-zinc-200 transition hover:border-zinc-500 hover:text-white disabled:opacity-40"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loadingCtx ? "animate-spin" : ""}`} />
            Refresh Timeline
          </button>
        </div>

        {/* Active Timeline Status Strip */}
        <div className="mt-3.5 flex flex-wrap items-center gap-2 border-t border-zinc-800/80 pt-3 text-xs">
          {context?.connected ? (
            <>
              <span className="inline-flex items-center gap-1.5 rounded-md bg-zinc-950 px-2.5 py-1 text-zinc-200">
                <Film className="h-3.5 w-3.5 text-amber-400" />
                <span className="font-medium">{context.timeline_name || "Active Timeline"}</span>
                <span className="text-zinc-500">· {context.timeline_fps.toFixed(2)} fps</span>
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-md bg-zinc-950 px-2.5 py-1 text-zinc-300">
                V{videoTrack}: <strong className="text-white">{context.video_clips.length}</strong>{" "}
                clip(s)
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-md bg-zinc-950 px-2.5 py-1 text-zinc-300">
                <Volume2 className="h-3.5 w-3.5 text-sky-400" />
                A{audioTrack}: <strong className="text-white">{context.audio_clip_count}</strong>{" "}
                clip(s)
              </span>
              <span className="inline-flex items-center gap-1.5 rounded-md bg-zinc-950 px-2.5 py-1 text-zinc-300">
                <Clock className="h-3.5 w-3.5 text-zinc-400" />
                {fmtDuration(context.total_duration_sec)}
              </span>
              {context.has_mark_in_out &&
                context.mark_in_sec != null &&
                context.mark_out_sec != null && (
                  <span className="inline-flex items-center gap-1.5 rounded-md border border-amber-500/35 bg-amber-500/10 px-2.5 py-1 text-amber-300">
                    <Scissors className="h-3.5 w-3.5" />
                    Mark In/Out: {fmtSec(context.mark_in_sec)} → {fmtSec(context.mark_out_sec)}
                  </span>
                )}
            </>
          ) : (
            <span className="text-zinc-500">
              {resolveConnected
                ? "Click Refresh Timeline to inspect active V1 + A1 clips."
                : "Connect DaVinci Resolve (Workspace → Scripts → SilenceCut) to load your timeline."}
            </span>
          )}
        </div>
      </div>

      {/* Step 1: Speed Preset Picker */}
      <div className="rounded-xl border border-zinc-800 bg-zinc-900/60 p-4">
        <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-zinc-300">
          1. Select Playback Speed
        </h3>
        <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
          {SPEED_OPTIONS.map((opt) => {
            const active = speedFactor === opt.value;
            return (
              <button
                key={opt.value}
                type="button"
                onClick={() => setSpeedFactor(opt.value)}
                className={`relative flex flex-col items-start rounded-xl border p-4 text-left transition ${
                  active
                    ? "border-amber-400 bg-amber-500/10 ring-2 ring-amber-500/25"
                    : "border-zinc-800 bg-zinc-950/70 hover:border-zinc-600"
                }`}
              >
                <div className="flex w-full items-center justify-between gap-2">
                  <span
                    className={`font-mono text-2xl font-bold ${
                      active ? "text-amber-300" : "text-white"
                    }`}
                  >
                    {opt.label}
                  </span>
                  <div className="flex items-center gap-1.5">
                    {opt.recommended && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-amber-500/20 px-2 py-0.5 text-[10px] font-semibold text-amber-300">
                        <Sparkles className="h-2.5 w-2.5" />
                        Best for YT
                      </span>
                    )}
                    <span className="rounded-md bg-zinc-800 px-2 py-0.5 text-[11px] font-medium text-zinc-300">
                      {opt.badge}
                    </span>
                  </div>
                </div>
                <p className="mt-2 text-xs font-medium text-zinc-200">{opt.tagline}</p>
                <p className="mt-1 text-[11px] leading-relaxed text-zinc-400">
                  {opt.description}
                </p>
              </button>
            );
          })}
        </div>
      </div>

      {/* Step 2: Scope Selector (Entire Timeline vs Mark In / Mark Out) */}
      <div className="rounded-xl border border-zinc-800 bg-zinc-900/60 p-4">
        <h3 className="mb-3 text-xs font-semibold uppercase tracking-wider text-zinc-300">
          2. Choose Scope
        </h3>

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2">
          <button
            type="button"
            onClick={() => setScope("entire_timeline")}
            className={`rounded-xl border p-3.5 text-left transition ${
              scope === "entire_timeline"
                ? "border-amber-400 bg-amber-500/10 ring-2 ring-amber-500/20"
                : "border-zinc-800 bg-zinc-950/70 hover:border-zinc-600"
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="text-sm font-semibold text-white">Entire Timeline</span>
              <span className="rounded bg-zinc-800 px-2 py-0.5 text-[10px] font-medium text-zinc-300">
                All V{videoTrack} + A{audioTrack} Clips
              </span>
            </div>
            <p className="mt-1 text-xs text-zinc-400">
              Speeds up every clip across your full timeline in locked V{videoTrack} + A
              {audioTrack} sync.
            </p>
          </button>

          <button
            type="button"
            onClick={() => setScope("marked_range")}
            className={`rounded-xl border p-3.5 text-left transition ${
              scope === "marked_range"
                ? "border-amber-400 bg-amber-500/10 ring-2 ring-amber-500/20"
                : "border-zinc-800 bg-zinc-950/70 hover:border-zinc-600"
            }`}
          >
            <div className="flex items-center justify-between">
              <span className="text-sm font-semibold text-white">Mark In / Mark Out Range</span>
              <span className="rounded bg-zinc-800 px-2 py-0.5 text-[10px] font-medium text-zinc-300">
                I → O Window
              </span>
            </div>
            <p className="mt-1 text-xs text-zinc-400">
              Applies speed only inside your Mark In / Mark Out range (auto-splits boundary clips
              so your intro/outro stay at 1.0×).
            </p>
          </button>
        </div>

        {/* Mark In / Mark Out Controls */}
        {scope === "marked_range" && (
          <div className="mt-3 rounded-lg border border-zinc-800 bg-zinc-950/80 p-3">
            <div className="flex flex-wrap items-end justify-between gap-3">
              <div className="flex flex-wrap items-center gap-3">
                <label className="space-y-1 text-xs">
                  <span className="block text-zinc-400">Mark In (sec)</span>
                  <input
                    type="number"
                    min={0}
                    step={0.1}
                    value={manualMarkIn}
                    onChange={(e) => setManualMarkIn(e.target.value)}
                    placeholder="e.g. 15.0"
                    className="w-28 rounded-lg border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 font-mono text-xs text-white"
                  />
                </label>
                <label className="space-y-1 text-xs">
                  <span className="block text-zinc-400">Mark Out (sec)</span>
                  <input
                    type="number"
                    min={0}
                    step={0.1}
                    value={manualMarkOut}
                    onChange={(e) => setManualMarkOut(e.target.value)}
                    placeholder="e.g. 420.0"
                    className="w-28 rounded-lg border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 font-mono text-xs text-white"
                  />
                </label>
              </div>
              <button
                type="button"
                onClick={() => void loadContext()}
                disabled={loadingCtx || !resolveConnected}
                className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-1.5 text-xs font-medium text-amber-300 transition hover:bg-amber-500/20 disabled:opacity-40"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${loadingCtx ? "animate-spin" : ""}`} />
                Read Mark In/Out from Resolve
              </button>
            </div>
            {!hasValidRange && (
              <p className="mt-2 text-[11px] text-amber-300/90">
                Tip: In DaVinci Resolve, press <kbd className="rounded bg-zinc-800 px-1">I</kbd>{" "}
                for Mark In and <kbd className="rounded bg-zinc-800 px-1">O</kbd> for Mark Out,
                then click <strong>Read Mark In/Out from Resolve</strong>.
              </p>
            )}
          </div>
        )}

        {/* Track Selection & Optional Timeline Name */}
        <div className="mt-3.5 grid grid-cols-1 gap-3 border-t border-zinc-800/80 pt-3 sm:grid-cols-3">
          <label className="space-y-1 text-xs">
            <span className="block text-zinc-400">Video Track</span>
            <select
              value={videoTrack}
              onChange={(e) => setVideoTrack(Number(e.target.value))}
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200"
            >
              {Array.from(
                { length: Math.max(1, context?.video_track_count ?? 1) },
                (_, i) => i + 1
              ).map((idx) => (
                <option key={idx} value={idx}>
                  Track V{idx} {idx === 1 ? "(Default)" : ""}
                </option>
              ))}
            </select>
          </label>

          <label className="space-y-1 text-xs">
            <span className="block text-zinc-400">Synced Audio Track</span>
            <select
              value={audioTrack}
              onChange={(e) => setAudioTrack(Number(e.target.value))}
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200"
            >
              {Array.from(
                { length: Math.max(1, context?.audio_track_count ?? 1) },
                (_, i) => i + 1
              ).map((idx) => (
                <option key={idx} value={idx}>
                  Track A{idx} {idx === 1 ? "(Default)" : ""}
                </option>
              ))}
            </select>
          </label>

          <label className="space-y-1 text-xs">
            <span className="block text-zinc-400">New Timeline Name (optional)</span>
            <input
              type="text"
              value={customTimelineName}
              onChange={(e) => setCustomTimelineName(e.target.value)}
              placeholder={`${context?.timeline_name || "Timeline"}_${speedFactor}x`}
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200 placeholder:text-zinc-600"
            />
          </label>
        </div>
      </div>

      {/* Live Preview & Apply Bar */}
      <div className="rounded-xl border border-zinc-800 bg-zinc-900/60 p-4">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="space-y-1">
            <div className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
              Projected Timeline Impact
            </div>
            {context?.connected && context.video_clips.length > 0 ? (
              <div className="flex flex-wrap items-baseline gap-2.5">
                <span className="font-mono text-sm text-zinc-400">
                  {fmtDuration(previewStats.orig)}
                </span>
                <span className="text-zinc-600">→</span>
                <span className="font-mono text-lg font-bold text-white">
                  {fmtDuration(previewStats.next)}
                </span>
                {previewStats.saved > 0.5 && (
                  <span className="rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-xs font-semibold text-emerald-300">
                    Save {fmtDuration(previewStats.saved)} (-{previewStats.pct.toFixed(1)}%)
                  </span>
                )}
                <span className="text-xs text-zinc-400">
                  · {previewStats.affected} clip(s)
                  {previewStats.splits > 0 ? ` (${previewStats.splits} auto-split at Mark I/O)` : ""}
                </span>
              </div>
            ) : (
              <p className="text-xs text-zinc-500">
                Load an active Resolve timeline to preview runtime reduction.
              </p>
            )}
          </div>

          <button
            type="button"
            onClick={() => void handleApply()}
            disabled={applying || !resolveConnected}
            className="inline-flex items-center gap-2 rounded-xl bg-amber-500 px-5 py-2.5 text-sm font-semibold text-zinc-950 shadow-lg shadow-amber-500/15 transition hover:bg-amber-400 disabled:cursor-not-allowed disabled:opacity-45"
          >
            {applying ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                Applying {speedFactor}× Speed…
              </>
            ) : (
              <>
                <Zap className="h-4 w-4" />
                Apply {speedFactor}× Speed (New Timeline)
              </>
            )}
          </button>
        </div>

        {/* Error / Success Banners */}
        {error && (
          <div className="mt-3.5 flex items-start gap-2 rounded-lg border border-red-500/40 bg-red-500/10 p-3 text-xs text-red-200">
            <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-red-400" />
            <span>{error}</span>
          </div>
        )}

        {result && (
          <div className="mt-3.5 flex items-start gap-2 rounded-lg border border-emerald-500/40 bg-emerald-500/10 p-3 text-xs text-emerald-200">
            <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
            <div className="space-y-1">
              <p className="font-medium text-emerald-100">{result.message}</p>
              <p className="text-[11px] text-emerald-300/80">
                Original: {fmtDuration(result.original_duration_sec)} → New:{" "}
                {fmtDuration(result.new_duration_sec)} · Your original timeline{" "}
                <strong>{result.source_timeline}</strong> is untouched.
              </p>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
