import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowRight,
  Boxes,
  CheckCircle2,
  Copy,
  Film,
  FolderOpen,
  Layers,
  Lock,
  RefreshCw,
  Save,
  Search,
  ShieldCheck,
  Sparkles,
  Trash2,
} from "lucide-react";
import {
  applyCompoundSplit,
  fetchCompoundSplitContext,
  removeCompoundSplit,
  updateCompoundSplitSettings,
  type ClipWrapperType,
  type CompoundSplitContextResponse,
  type DualStreamSplitMode,
} from "../compoundSplitApi";
import { useWorkflowStepBinding } from "../workflowContext";

interface CompoundSplitPanelProps {
  bridgeConnected: boolean;
  busyLabel: string | null;
  onBusyChange: (label: string | null) => void;
  onError: (msg: string | null) => void;
  onSuccess: (msg: string | null) => void;
  onRefreshHealth: () => void;
  onApplied?: () => void;
}

function fmtDur(sec: number): string {
  if (!Number.isFinite(sec) || sec <= 0) return "0.0s";
  if (sec < 60) return `${sec.toFixed(1)}s`;
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(1).padStart(4, "0");
  return `${m}:${s}`;
}

export function CompoundSplitPanel({
  bridgeConnected,
  busyLabel,
  onBusyChange,
  onError,
  onSuccess,
  onRefreshHealth,
  onApplied,
}: CompoundSplitPanelProps) {
  const [context, setContext] = useState<CompoundSplitContextResponse | null>(null);
  const [loadingCtx, setLoadingCtx] = useState(false);
  const initializedRef = useRef(false);

  // Persisted defaults & active config
  const [sourceTrack, setSourceTrack] = useState(2);
  const [targetTrack, setTargetTrack] = useState(3);
  const [sourceName, setSourceName] = useState("macOS_screen");
  const [targetName, setTargetName] = useState("facecam");
  const [clipType, setClipType] = useState<ClipWrapperType>("compound");
  const [duplicateToTarget, setDuplicateToTarget] = useState(true);
  const [wrapSource, setWrapSource] = useState(true);
  const [wrapTarget, setWrapTarget] = useState(true);
  const [appendTimelinePrefix, setAppendTimelinePrefix] = useState(false);
  const [dualStreamSplitMode, setDualStreamSplitMode] = useState<DualStreamSplitMode>("auto");

  // Compound & Fusion Clips Inventory filter
  const [clipSearch, setClipSearch] = useState("");
  const [locationFilter, setLocationFilter] = useState<"all" | "timeline" | "media_pool">("all");

  const loadContext = useCallback(async () => {
    setLoadingCtx(true);
    try {
      const res = await fetchCompoundSplitContext();
      setContext(res);
      if (!initializedRef.current) {
        setSourceTrack(res.settings.source_track);
        setTargetTrack(res.settings.target_track);
        setSourceName(res.settings.source_name);
        setTargetName(res.settings.target_name);
        setClipType(res.settings.clip_type);
        setDuplicateToTarget(res.settings.duplicate_to_target);
        setWrapSource(res.settings.wrap_source);
        setWrapTarget(res.settings.wrap_target);
        setAppendTimelinePrefix(res.settings.append_timeline_prefix);
        setDualStreamSplitMode(res.settings.dual_stream_split_mode || "auto");
        initializedRef.current = true;
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoadingCtx(false);
    }
  }, [onError]);

  useEffect(() => {
    void loadContext();
  }, [bridgeConnected]); // eslint-disable-line react-hooks/exhaustive-deps

  // Workflow Studio binding so Step 22 chains seamlessly after Step 21 (Wallpaper V1)
  useWorkflowStepBinding("compound_split", {
    getConfig: () => ({
      source_track: sourceTrack,
      target_track: targetTrack,
      source_name: sourceName.trim() || "macOS_screen",
      target_name: targetName.trim() || "facecam",
      clip_type: clipType,
      duplicate_to_target: duplicateToTarget,
      wrap_source: wrapSource,
      wrap_target: wrapTarget,
      append_timeline_prefix: appendTimelinePrefix,
      dual_stream_split_mode: dualStreamSplitMode,
    }),
    loadConfig: (cfg) => {
      initializedRef.current = true;
      if (typeof cfg.source_track === "number") setSourceTrack(cfg.source_track);
      if (typeof cfg.target_track === "number") setTargetTrack(cfg.target_track);
      if (typeof cfg.source_name === "string") setSourceName(cfg.source_name);
      if (typeof cfg.target_name === "string") setTargetName(cfg.target_name);
      if (cfg.clip_type === "compound" || cfg.clip_type === "fusion") setClipType(cfg.clip_type);
      if (typeof cfg.duplicate_to_target === "boolean")
        setDuplicateToTarget(cfg.duplicate_to_target);
      if (typeof cfg.wrap_source === "boolean") setWrapSource(cfg.wrap_source);
      if (typeof cfg.wrap_target === "boolean") setWrapTarget(cfg.wrap_target);
      if (typeof cfg.append_timeline_prefix === "boolean")
        setAppendTimelinePrefix(cfg.append_timeline_prefix);
      if (
        cfg.dual_stream_split_mode === "auto" ||
        cfg.dual_stream_split_mode === "right_on_source_left_on_target" ||
        cfg.dual_stream_split_mode === "left_on_source_right_on_target" ||
        cfg.dual_stream_split_mode === "off"
      ) {
        setDualStreamSplitMode(cfg.dual_stream_split_mode);
      }
    },
    getSummary: () => {
      const kind = clipType === "fusion" ? "Fusion" : "Compound";
      const src = sourceName.trim() || "macOS_screen";
      const dst = targetName.trim() || "facecam";
      return `V${sourceTrack}→V${targetTrack} · ${src} & ${dst} (${kind})`;
    },
    getTrackIndex: () => sourceTrack,
  });

  const filteredCompoundClips = useMemo(() => {
    const all = context?.compound_clips ?? [];
    const q = clipSearch.trim().toLowerCase();
    return all.filter((c) => {
      if (locationFilter !== "all" && c.location !== locationFilter) return false;
      if (!q) return true;
      return (
        c.name.toLowerCase().includes(q) ||
        c.bin_path.toLowerCase().includes(q) ||
        c.clip_type.toLowerCase().includes(q)
      );
    });
  }, [context?.compound_clips, clipSearch, locationFilter]);

  const srcTrackSummary = useMemo(
    () => context?.tracks.find((t) => t.track_index === sourceTrack) ?? null,
    [context?.tracks, sourceTrack]
  );

  const dstTrackSummary = useMemo(
    () => context?.tracks.find((t) => t.track_index === targetTrack) ?? null,
    [context?.tracks, targetTrack]
  );

  const handleSaveDefaults = async () => {
    onError(null);
    onSuccess(null);
    try {
      const saved = await updateCompoundSplitSettings({
        source_track: sourceTrack,
        target_track: targetTrack,
        source_name: sourceName.trim() || "macOS_screen",
        target_name: targetName.trim() || "facecam",
        clip_type: clipType,
        duplicate_to_target: duplicateToTarget,
        wrap_source: wrapSource,
        wrap_target: wrapTarget,
        append_timeline_prefix: appendTimelinePrefix,
        dual_stream_split_mode: dualStreamSplitMode,
      });
      setSourceName(saved.source_name);
      setTargetName(saved.target_name);
      onSuccess(
        `Saved permanent Track Split & Compound defaults: V${saved.source_track} (${saved.source_name}) → V${saved.target_track} (${saved.target_name}).`
      );
      await loadContext();
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleApply = async () => {
    if (duplicateToTarget && sourceTrack === targetTrack) {
      onError("Source track and Target duplicate track must be different (e.g. V2 → V3).");
      return;
    }
    onError(null);
    onSuccess(null);
    const kindLabel = clipType === "fusion" ? "Fusion Clips" : "Compound Clips";
    onBusyChange(
      `Duplicating V${sourceTrack}→V${targetTrack} (video only) & creating native ${kindLabel}...`
    );
    try {
      const res = await applyCompoundSplit({
        source_track: sourceTrack,
        target_track: targetTrack,
        source_name: sourceName.trim() || "macOS_screen",
        target_name: targetName.trim() || "facecam",
        clip_type: clipType,
        duplicate_to_target: duplicateToTarget,
        wrap_source: wrapSource,
        wrap_target: wrapTarget,
        append_timeline_prefix: appendTimelinePrefix,
        skip_if_already_compound: true,
        dual_stream_split_mode: dualStreamSplitMode,
        save_as_default: false,
      });
      onSuccess(res.message);
      onApplied?.();
      onRefreshHealth();
      await loadContext();
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleRemoveTarget = async () => {
    onError(null);
    onSuccess(null);
    onBusyChange(`Removing duplicated clip(s) from Track V${targetTrack}...`);
    try {
      const res = await removeCompoundSplit({
        target_track: targetTrack,
        target_name: targetName.trim(),
      });
      onSuccess(res.message);
      onRefreshHealth();
      await loadContext();
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const kindLabel = clipType === "fusion" ? "Fusion Clip" : "Compound Clip";

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      {/* Left Column: Track Split & Compound Configuration */}
      <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-5">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-white">Track Split &amp; Compound</h2>
            <p className="text-[11px] text-zinc-400">
              Duplicate V2 → V3 (video only) &amp; wrap each into native Compound/Fusion clips
            </p>
          </div>
          <button
            type="button"
            onClick={() => void loadContext()}
            disabled={loadingCtx}
            title="Rescan DaVinci Resolve Timeline & Compound Clips"
            className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs font-medium text-zinc-300 hover:bg-zinc-800 hover:text-white disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loadingCtx ? "animate-spin" : ""}`} />
            Scan
          </button>
        </div>

        {/* Track Mapping & Compound Names */}
        <div className="space-y-3 rounded-xl border border-amber-500/30 bg-amber-500/5 p-3">
          <div className="flex items-center justify-between text-xs">
            <span className="font-semibold text-amber-200">Track &amp; Clip Naming</span>
            <button
              type="button"
              onClick={handleSaveDefaults}
              className="inline-flex items-center gap-1 rounded-md border border-amber-400/50 bg-amber-500/15 px-2.5 py-1 text-[11px] font-semibold text-amber-200 hover:bg-amber-500/25"
            >
              <Save className="h-3 w-3" />
              Save Defaults
            </button>
          </div>

          <div className="grid grid-cols-2 gap-2.5 text-xs">
            <label className="space-y-1">
              <span className="text-zinc-400">Source Track</span>
              <select
                value={sourceTrack}
                onChange={(e) => setSourceTrack(Number(e.target.value))}
                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 font-mono text-zinc-200"
              >
                {[1, 2, 3, 4, 5, 6].map((n) => (
                  <option key={n} value={n}>
                    V{n} {n === 2 ? "(Default)" : ""}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1">
              <span className="text-zinc-400">Duplicate Target Track</span>
              <select
                value={targetTrack}
                onChange={(e) => setTargetTrack(Number(e.target.value))}
                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 font-mono text-zinc-200"
              >
                {[2, 3, 4, 5, 6, 7].map((n) => (
                  <option key={n} value={n}>
                    V{n} {n === 3 ? "(Default)" : ""}
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="grid grid-cols-2 gap-2.5 text-xs">
            <label className="space-y-1">
              <span className="text-zinc-400">V{sourceTrack} Clip Name</span>
              <input
                type="text"
                value={sourceName}
                onChange={(e) => setSourceName(e.target.value)}
                placeholder="macOS_screen"
                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 font-mono text-xs text-white focus:border-amber-400 focus:outline-none"
              />
            </label>
            <label className="space-y-1">
              <span className="text-zinc-400">V{targetTrack} Clip Name</span>
              <input
                type="text"
                value={targetName}
                onChange={(e) => setTargetName(e.target.value)}
                placeholder="facecam"
                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 font-mono text-xs text-white focus:border-amber-400 focus:outline-none"
              />
            </label>
          </div>

          {/* Wrapper Type Selector */}
          <div className="space-y-1.5 pt-1">
            <div className="text-[11px] font-medium text-zinc-400">Native Resolve Wrapper Type</div>
            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setClipType("compound")}
                className={`flex items-center justify-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition ${
                  clipType === "compound"
                    ? "border-emerald-400/70 bg-emerald-500/15 text-emerald-200"
                    : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200"
                }`}
              >
                <Boxes className="h-3.5 w-3.5" />
                Compound Clip
              </button>
              <button
                type="button"
                onClick={() => setClipType("fusion")}
                className={`flex items-center justify-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition ${
                  clipType === "fusion"
                    ? "border-purple-400/70 bg-purple-500/15 text-purple-200"
                    : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200"
                }`}
              >
                <Sparkles className="h-3.5 w-3.5" />
                Fusion Clip
              </button>
            </div>
          </div>
        </div>

        {/* Step Toggles */}
        <div className="space-y-2.5 border-t border-zinc-800 pt-3 text-xs text-zinc-300">
          <label className="flex cursor-pointer items-start gap-2">
            <input
              type="checkbox"
              checked={duplicateToTarget}
              onChange={(e) => setDuplicateToTarget(e.target.checked)}
              className="mt-0.5 rounded border-zinc-700 bg-zinc-950 accent-emerald-400"
            />
            <span>
              <strong className="font-medium text-white">
                Duplicate V{sourceTrack} → V{targetTrack} (Video Only)
              </strong>
              <span className="block text-[10px] text-zinc-400">
                Alt-drag equivalent via Resolve API (<code className="text-zinc-300">mediaType=1</code>). Exact frame alignment, zero duplicate audio.
              </span>
            </span>
          </label>
          <label className="flex cursor-pointer items-start gap-2">
            <input
              type="checkbox"
              checked={wrapSource}
              onChange={(e) => setWrapSource(e.target.checked)}
              className="mt-0.5 rounded border-zinc-700 bg-zinc-950 accent-emerald-400"
            />
            <span>
              <strong className="font-medium text-white">
                Merge all V{sourceTrack} clips into {kindLabel} &ldquo;{sourceName || "macOS_screen"}&rdquo;
              </strong>
            </span>
          </label>
          <label className="flex cursor-pointer items-start gap-2">
            <input
              type="checkbox"
              checked={wrapTarget}
              onChange={(e) => setWrapTarget(e.target.checked)}
              className="mt-0.5 rounded border-zinc-700 bg-zinc-950 accent-emerald-400"
            />
            <span>
              <strong className="font-medium text-white">
                Merge all V{targetTrack} clips into {kindLabel} &ldquo;{targetName || "facecam"}&rdquo;
              </strong>
            </span>
          </label>
          <label className="flex cursor-pointer items-start gap-2">
            <input
              type="checkbox"
              checked={appendTimelinePrefix}
              onChange={(e) => setAppendTimelinePrefix(e.target.checked)}
              className="mt-0.5 rounded border-zinc-700 bg-zinc-950 accent-sky-400"
            />
            <span>
              <strong className="font-medium text-zinc-200">
                Prefix with Timeline Name
              </strong>
              <span className="block text-[10px] text-zinc-400">
                Optional: avoids name clashes across multiple timelines in the same Resolve project (auto-suffixes _2, _3 even when off).
              </span>
            </span>
          </label>
          <div className="space-y-1 pt-1">
            <label className="block text-[11px] font-medium text-zinc-300">
              3840×1080 Dual-Stream 1:1 Native Pre-Frame
            </label>
            <select
              value={dualStreamSplitMode}
              onChange={(e) => setDualStreamSplitMode(e.target.value as DualStreamSplitMode)}
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs text-white focus:border-emerald-500 focus:outline-none"
            >
              <option value="auto">Auto (V{sourceTrack} = Right Screen · V{targetTrack} = Left Facecam)</option>
              <option value="right_on_source_left_on_target">Force V{sourceTrack} = Right Half · V{targetTrack} = Left Half</option>
              <option value="left_on_source_right_on_target">Swap V{sourceTrack} = Left Half · V{targetTrack} = Right Half</option>
              <option value="off">Off (Do not pre-frame ultrawide clips)</option>
            </select>
            <span className="block text-[10px] text-zinc-400">
              Sets Scaling=Crop (1:1) + Pan=±960 before compounding so Resolve never crushes 3840×1080 to 960×540.
            </span>
          </div>
        </div>

        {/* Apply & Remove Buttons */}
        <div className="space-y-2 pt-1">
          <button
            type="button"
            disabled={
              !bridgeConnected ||
              Boolean(busyLabel) ||
              (duplicateToTarget && sourceTrack === targetTrack)
            }
            onClick={handleApply}
            className="flex w-full items-center justify-center gap-2 rounded-lg bg-emerald-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 transition hover:bg-emerald-400 disabled:opacity-40"
          >
            <Copy className="h-4 w-4" />
            Duplicate V{sourceTrack}→V{targetTrack} &amp; Create {kindLabel}s
          </button>

          <div className="flex items-center justify-between gap-2 rounded-lg border border-zinc-800 bg-zinc-950/60 px-3 py-2">
            <span className="text-[11px] text-zinc-400">
              Undo V{targetTrack} duplicate clip(s)
            </span>
            <button
              type="button"
              disabled={!bridgeConnected || Boolean(busyLabel)}
              onClick={handleRemoveTarget}
              className="inline-flex items-center gap-1.5 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-1 text-xs font-medium text-red-300 hover:bg-red-500/20 disabled:opacity-40"
            >
              <Trash2 className="h-3.5 w-3.5" />
              Remove V{targetTrack}
            </button>
          </div>
        </div>
      </section>

      {/* Right Column: Live Split Plan + All Compound & Fusion Clips Inspector */}
      <section className="space-y-4 lg:col-span-7">
        {/* Live Dry-Run Split & Compound Map */}
        <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <h3 className="text-sm font-semibold text-white">Live Split &amp; Compound Preview</h3>
              {context?.timeline_name && (
                <span className="font-mono text-[11px] text-zinc-400">
                  {context.timeline_name} · {context.timeline_fps} fps
                </span>
              )}
            </div>
            <span className="inline-flex items-center gap-1 rounded-full border border-sky-500/35 bg-sky-500/10 px-2.5 py-0.5 text-[10px] font-medium text-sky-300">
              <ShieldCheck className="h-3 w-3" />
              100% Native Resolve API · 1:1 Pixel-Lossless Split
            </span>
          </div>

          {context?.plan.legacy_crushed_warning && (
            <div className="mb-3 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
              <strong className="font-semibold">Legacy Compound Clip detected:</strong> Existing Compound Clips created before v2.7.2 may have baked 3840×1080 footage at 960×540 (blurry). Open the Compound Clip in Timeline and set inner clips to <code>Scaling = Crop</code>, <code>Zoom = 1.0</code>, <code>Pan = -960</code> (screen) / <code>+960</code> (facecam), or decompose &amp; re-split.
            </div>
          )}

          {context?.plan.summary && (
            <div
              className={`mb-3 rounded-lg border px-3 py-2 text-xs ${
                !context.plan.can_run
                  ? "border-amber-500/35 bg-amber-500/10 text-amber-200"
                  : context.plan.source_already_compound && context.plan.target_already_compound
                    ? "border-sky-500/35 bg-sky-500/10 text-sky-200"
                    : "border-emerald-500/35 bg-emerald-500/10 text-emerald-200"
              }`}
            >
              {context.plan.summary}
            </div>
          )}

          {/* Resulting Track Architecture Cards */}
          <div className="space-y-2">
            <div className="flex items-center justify-between gap-3 rounded-lg border border-purple-500/35 bg-purple-500/10 px-3 py-2.5 text-xs">
              <div className="flex min-w-0 items-center gap-2">
                <span className="w-8 shrink-0 rounded bg-purple-500 py-0.5 text-center font-mono text-[11px] font-bold text-white">
                  V{targetTrack}
                </span>
                <div className="min-w-0">
                  <div className="truncate font-semibold text-purple-100">
                    {targetName.trim() || "facecam"} ({kindLabel})
                  </div>
                  <div className="text-[10px] text-purple-200/75">
                    {dstTrackSummary && dstTrackSummary.clip_count > 0
                      ? `Currently ${dstTrackSummary.clip_count} clip(s): ${dstTrackSummary.clip_names.slice(0, 2).join(", ")}`
                      : `Duplicated from V${sourceTrack} (${srcTrackSummary?.clip_count ?? 0} clips, video only)`}
                  </div>
                </div>
              </div>
              <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-purple-400/40 bg-purple-500/20 px-2.5 py-0.5 text-[10px] font-semibold text-purple-200">
                {dstTrackSummary?.has_compound_clip || dstTrackSummary?.has_fusion_clip ? (
                  <>
                    <CheckCircle2 className="h-3 w-3" /> Wrapped
                  </>
                ) : (
                  <>
                    V{sourceTrack} <ArrowRight className="h-3 w-3" /> V{targetTrack}
                  </>
                )}
              </span>
            </div>

            <div className="flex items-center justify-between gap-3 rounded-lg border border-emerald-500/35 bg-emerald-500/10 px-3 py-2.5 text-xs">
              <div className="flex min-w-0 items-center gap-2">
                <span className="w-8 shrink-0 rounded bg-emerald-500 py-0.5 text-center font-mono text-[11px] font-bold text-zinc-950">
                  V{sourceTrack}
                </span>
                <div className="min-w-0">
                  <div className="truncate font-semibold text-emerald-100">
                    {sourceName.trim() || "macOS_screen"} ({kindLabel})
                  </div>
                  <div className="text-[10px] text-emerald-200/75">
                    {srcTrackSummary
                      ? `${srcTrackSummary.clip_count} clip(s) on track${srcTrackSummary.is_locked ? " · Locked" : ""}`
                      : "Waiting for Resolve connection"}
                  </div>
                </div>
              </div>
              <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-emerald-400/40 bg-emerald-500/20 px-2.5 py-0.5 text-[10px] font-semibold text-emerald-200">
                {srcTrackSummary?.has_compound_clip || srcTrackSummary?.has_fusion_clip ? (
                  <>
                    <CheckCircle2 className="h-3 w-3" /> Wrapped
                  </>
                ) : (
                  <>Wrap All ({srcTrackSummary?.clip_count ?? 0})</>
                )}
              </span>
            </div>

            {context?.tracks
              .filter((t) => t.track_index === 1 && sourceTrack !== 1 && targetTrack !== 1)
              .map((v1) => (
                <div
                  key={v1.track_index}
                  className="flex items-center justify-between gap-3 rounded-lg border border-zinc-800 bg-zinc-950/75 px-3 py-2 text-xs"
                >
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="w-8 shrink-0 rounded bg-zinc-800 py-0.5 text-center font-mono text-[11px] font-bold text-zinc-300">
                      V1
                    </span>
                    <span className="truncate text-zinc-400">
                      {v1.clip_count > 0
                        ? `Background Wallpaper (${v1.clip_count} tile(s))`
                        : "Empty track"}
                    </span>
                  </div>
                  {v1.is_locked && (
                    <span className="inline-flex items-center gap-1 rounded bg-zinc-800 px-2 py-0.5 text-[10px] text-amber-300">
                      <Lock className="h-2.5 w-2.5" /> Locked · Untouched
                    </span>
                  )}
                </div>
              ))}
          </div>
        </div>

        {/* Universal Compound & Fusion Clips Inspector (Timeline + Media Pool) */}
        <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="flex items-center gap-1.5 text-sm font-semibold text-white">
                <Layers className="h-4 w-4 text-amber-400" />
                Live Compound &amp; Fusion Clips in Resolve ({context?.compound_clips.length ?? 0})
              </h3>
              <p className="text-[11px] text-zinc-400">
                Automatically detects every Compound Clip &amp; Fusion Clip across your active timeline and Media Pool — even when names change per video.
              </p>
            </div>
            <div className="flex items-center gap-1 rounded-lg border border-zinc-800 bg-zinc-950 p-0.5 text-[11px]">
              {(
                [
                  ["all", "All"],
                  ["timeline", "Timeline"],
                  ["media_pool", "Media Pool"],
                ] as const
              ).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  onClick={() => setLocationFilter(key)}
                  className={`rounded-md px-2 py-1 font-medium transition ${
                    locationFilter === key
                      ? "bg-amber-500/20 text-amber-200"
                      : "text-zinc-400 hover:text-zinc-200"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          <div className="relative mb-3">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-zinc-500" />
            <input
              type="text"
              value={clipSearch}
              onChange={(e) => setClipSearch(e.target.value)}
              placeholder="Filter Compound or Fusion clips by name, track, or bin..."
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 py-1.5 pl-8 pr-3 text-xs text-zinc-200 placeholder:text-zinc-600 focus:border-amber-400 focus:outline-none"
            />
          </div>

          <div className="max-h-64 space-y-1.5 overflow-y-auto pr-1">
            {!bridgeConnected ? (
              <div className="rounded-lg border border-zinc-800 bg-zinc-950/60 p-4 text-center text-xs text-zinc-500">
                Connect DaVinci Resolve (Workspace → Scripts → SilenceCut) to inspect all Compound &amp; Fusion Clips.
              </div>
            ) : filteredCompoundClips.length === 0 ? (
              <div className="rounded-lg border border-zinc-800 bg-zinc-950/60 p-4 text-center text-xs text-zinc-500">
                No Compound or Fusion Clips found matching this filter yet. Click{" "}
                <strong className="text-zinc-300">Duplicate &amp; Create Compound Clips</strong> to generate them automatically.
              </div>
            ) : (
              filteredCompoundClips.map((clip, idx) => (
                <div
                  key={`${clip.location}-${clip.media_id}-${clip.name}-${clip.track_index ?? idx}`}
                  className="flex items-center justify-between gap-3 rounded-lg border border-zinc-800 bg-zinc-950/75 px-3 py-2 text-xs"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5 truncate font-medium text-zinc-100">
                      <Film className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                      <span className="truncate">{clip.name}</span>
                    </div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[10px] text-zinc-400">
                      <span className="inline-flex items-center gap-0.5">
                        <FolderOpen className="h-2.5 w-2.5" />
                        {clip.bin_path}
                      </span>
                      <span>· {fmtDur(clip.duration_sec)}</span>
                      <span>· {clip.fps.toFixed(0)} fps</span>
                      {clip.width > 0 && clip.height > 0 && (
                        <span>
                          · {clip.width}×{clip.height}
                        </span>
                      )}
                    </div>
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    <span
                      className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${
                        clip.location === "timeline"
                          ? "border-emerald-400/40 bg-emerald-500/15 text-emerald-200"
                          : "border-zinc-700 bg-zinc-900 text-zinc-300"
                      }`}
                    >
                      {clip.location === "timeline"
                        ? `Timeline V${clip.track_index ?? "?"}`
                        : "Media Pool"}
                    </span>
                    <span
                      className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold ${
                        clip.clip_type.toLowerCase().includes("fusion")
                          ? "border-purple-400/40 bg-purple-500/15 text-purple-200"
                          : "border-sky-400/40 bg-sky-500/15 text-sky-200"
                      }`}
                    >
                      {clip.clip_type}
                    </span>
                  </div>
                </div>
              ))
            )}
          </div>
        </div>
      </section>
    </div>
  );
}
