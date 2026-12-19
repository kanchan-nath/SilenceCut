import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Brain,
  Film,
  FolderOpen,
  Play,
  RefreshCw,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Volume2,
  Wand2,
  Zap,
} from "lucide-react";
import {
  detectVisualCues,
  fetchResolveSfxContext,
  fetchSfxCatalog,
  generateSfxPlan,
  reindexSfxCatalog,
  renderAndApplySfx,
  type SfxAsset,
  type SfxCatalogResponse,
  type SfxCue,
  type SfxDensity,
  type SfxPlannerProvider,
  type VisualCue,
} from "../sfxApi";
import {
  DEFAULT_MARK_IN_OUT,
  MarkInOutRangeBar,
  toRangePayload,
  type MarkInOutState,
} from "./MarkInOutRangeBar";
import type { SilenceAnalyzeResponse, WordTiming } from "../types";
import { useWorkflowStepBinding } from "../workflowContext";

interface AutoSfxPanelProps {
  sourceMode: "resolve_timeline" | "file";
  filePath: string;
  fps: number;
  bridgeConnected: boolean;
  words: WordTiming[];
  analysis: SilenceAnalyzeResponse | null;
  referenceScript: string;
  busyLabel: string | null;
  onBusyChange: (label: string | null) => void;
  onError: (msg: string | null) => void;
  onSuccess: (msg: string | null) => void;
  onRefreshHealth: () => void;
}

function fmtSec(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(1).padStart(4, "0");
  return `${m}:${s}`;
}

const CATEGORY_BADGE: Record<string, string> = {
  whoosh: "border-sky-400/40 bg-sky-500/15 text-sky-300",
  pop: "border-amber-400/40 bg-amber-500/15 text-amber-300",
  click: "border-zinc-500/40 bg-zinc-500/15 text-zinc-200",
  riser: "border-purple-400/40 bg-purple-500/15 text-purple-300",
  hit: "border-rose-400/40 bg-rose-500/15 text-rose-300",
  ui: "border-emerald-400/40 bg-emerald-500/15 text-emerald-300",
  ambient: "border-teal-400/40 bg-teal-500/15 text-teal-300",
};

export function AutoSfxPanel({
  sourceMode,
  filePath,
  fps,
  bridgeConnected,
  words,
  analysis,
  referenceScript,
  busyLabel,
  onBusyChange,
  onError,
  onSuccess,
  onRefreshHealth,
}: AutoSfxPanelProps) {
  const [catalog, setCatalog] = useState<SfxCatalogResponse | null>(null);
  const [provider, setProvider] = useState<SfxPlannerProvider>("heuristic");
  const [density, setDensity] = useState<SfxDensity>("balanced");
  const [dialogueLufs, setDialogueLufs] = useState(-16);
  const [globalGainOffsetDb, setGlobalGainOffsetDb] = useState(0);
  const [sceneThreshold, setSceneThreshold] = useState(0.3);
  const [scriptNotes, setScriptNotes] = useState(referenceScript);
  const [visualCues, setVisualCues] = useState<VisualCue[]>([]);
  const [plannedCues, setPlannedCues] = useState<SfxCue[]>([]);
  const [providerUsed, setProviderUsed] = useState<string | null>(null);
  const [timelineStartFrame, setTimelineStartFrame] = useState<number>(() => Math.round(3600 * fps));
  const [range, setRange] = useState<MarkInOutState>(DEFAULT_MARK_IN_OUT);
  const [playingAssetId, setPlayingAssetId] = useState<string | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  useWorkflowStepBinding("sfx", {
    getConfig: () => ({
      provider,
      density,
      dialogue_lufs: dialogueLufs,
      global_gain_offset_db: globalGainOffsetDb,
      scene_threshold: sceneThreshold,
      script_notes: scriptNotes,
      range: { ...range },
    }),
    loadConfig: (cfg) => {
      if (cfg.provider === "heuristic" || cfg.provider === "gemini" || cfg.provider === "ollama") {
        setProvider(cfg.provider);
      }
      if (cfg.density === "subtle" || cfg.density === "balanced" || cfg.density === "energetic") {
        setDensity(cfg.density);
      }
      if (typeof cfg.dialogue_lufs === "number") setDialogueLufs(cfg.dialogue_lufs);
      if (typeof cfg.global_gain_offset_db === "number") setGlobalGainOffsetDb(cfg.global_gain_offset_db);
      if (typeof cfg.scene_threshold === "number") setSceneThreshold(cfg.scene_threshold);
      if (typeof cfg.script_notes === "string") setScriptNotes(cfg.script_notes);
      if (cfg.range && typeof cfg.range === "object") {
        setRange((prev) => ({ ...prev, ...(cfg.range as Partial<MarkInOutState>) }));
      }
    },
    getSummary: () =>
      `${density} · ${provider} · ${dialogueLufs} LUFS (${globalGainOffsetDb >= 0 ? `+${globalGainOffsetDb}` : globalGainOffsetDb} dB)`,
    getTrackIndex: () => 3,
  });

  useEffect(() => {
    if (referenceScript && !scriptNotes) {
      setScriptNotes(referenceScript);
    }
  }, [referenceScript, scriptNotes]);

  const loadCatalog = useCallback(async () => {
    try {
      const data = await fetchSfxCatalog();
      setCatalog(data);
    } catch {
      // Backend may be restarting
    }
  }, []);

  useEffect(() => {
    loadCatalog();
  }, [loadCatalog]);

  const handleReindex = async (force = false) => {
    onError(null);
    onSuccess(null);
    onBusyChange("Scanning sfx_library/, stripping dead air & detecting peak offsets...");
    try {
      const data = await reindexSfxCatalog(force);
      setCatalog(data);
      onSuccess(
        `Indexed ${data.total_assets} trimmed SFX files in ${data.library_dir} (peaks & LUFS cached).`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleScanVisualCues = async () => {
    onError(null);
    onSuccess(null);
    let targetFile =
      sourceMode === "file"
        ? filePath.trim()
        : analysis?.kept_segments?.[0]?.file_path || filePath.trim();

    if (!targetFile && sourceMode === "resolve_timeline" && bridgeConnected) {
      onBusyChange("Reading active Resolve timeline media path...");
      try {
        const ctx = await fetchResolveSfxContext(1, toRangePayload(range));
        targetFile = ctx.file_paths[0] || "";
      } catch {
        // Handled below if still empty
      }
    }

    if (!targetFile) {
      onError("No media file found on the active Resolve timeline. Switch Source to Standalone Local File or open a timeline with clips.");
      onBusyChange(null);
      return;
    }

    const keptSegments =
      analysis?.kept_segments?.map((seg) => ({
        start_sec: seg.start_sec,
        end_sec: seg.end_sec,
      })) ?? [];

    onBusyChange("Analyzing video frames for cuts, UI popups, flashes & motion...");
    try {
      const res = await detectVisualCues({
        file_path: targetFile,
        scene_threshold: sceneThreshold,
        min_gap_sec: 1.5,
        sample_fps: 4.0,
        kept_segments: keptSegments,
      });
      setVisualCues(res.cues);
      const parts = Object.entries(res.by_kind ?? {})
        .map(([k, v]) => `${v} ${k.replace("_", " ")}`)
        .join(", ");
      const syncNote = res.remapped_to_timeline ? " (synced to post-SilenceCut timeline)" : "";
      onSuccess(
        `Detected ${res.total_cues} visual scene cues${parts ? `: ${parts}` : ""}${syncNote}.`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleGeneratePlan = async () => {
    onError(null);
    onSuccess(null);
    onBusyChange("Planning peak-synced, voice-leveled SFX cues across A2/A3...");
    try {
      // Build post-SilenceCut cut boundaries & speech intervals from Tab 1 / Tab 2 or live Resolve timeline
      let cutBoundaries: number[] = [];
      let speechIntervals: Array<{ start_sec: number; end_sec: number }> = [];
      let resolvedStartFrame = Math.round(3600 * fps);

      if (analysis?.kept_segments?.length) {
        let cursor = 0;
        for (const seg of analysis.kept_segments) {
          const dur = Math.max(0, seg.end_sec - seg.start_sec);
          speechIntervals.push({ start_sec: cursor, end_sec: cursor + dur });
          cursor += dur;
          cutBoundaries.push(Number(cursor.toFixed(3)));
        }
      } else if (sourceMode === "resolve_timeline" && bridgeConnected) {
        const ctx = await fetchResolveSfxContext(1, toRangePayload(range));
        cutBoundaries = ctx.cut_boundaries_sec;
        speechIntervals = ctx.speech_intervals;
        if (typeof ctx.timeline_start_frame === "number") {
          resolvedStartFrame = ctx.timeline_start_frame;
          setTimelineStartFrame(ctx.timeline_start_frame);
        }
      }

      if (words.length > 0 && speechIntervals.length === 0) {
        for (const w of words) {
          speechIntervals.push({ start_sec: w.start_ms / 1000, end_sec: w.end_ms / 1000 });
        }
      }

      const wordInputs = words.map((w) => ({
        word: w.text,
        start_sec: w.start_ms / 1000,
        end_sec: w.end_ms / 1000,
      }));

      const res = await generateSfxPlan({
        words: wordInputs,
        visual_cues: visualCues,
        speech_intervals: speechIntervals,
        cut_boundaries_sec: cutBoundaries,
        script_text: scriptNotes.trim() || null,
        timeline_fps: fps,
        timeline_start_frame: resolvedStartFrame,
        dialogue_lufs: dialogueLufs,
        density,
        global_gain_offset_db: globalGainOffsetDb,
        provider,
        model: null,
        ...toRangePayload(range),
      });

      setPlannedCues(res.cues);
      setProviderUsed(res.provider_used);
      if (res.catalog_count === 0) {
        onError(
          "Your sfx_library/ folders are empty. Drop free WAV/MP3 sounds into sfx_library/whoosh, pop, click, hit, ui, or riser and click Rescan Library."
        );
      } else {
        onSuccess(
          `Planned ${res.total_cues} synchronized SFX cues (${res.provider_used}) from ${res.catalog_count} indexed sounds.`
        );
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleAudition = (assetId: string) => {
    if (audioRef.current) {
      audioRef.current.pause();
      audioRef.current = null;
    }
    if (playingAssetId === assetId) {
      setPlayingAssetId(null);
      return;
    }
    const audio = new Audio(`/api/sfx/audio/${assetId}`);
    audio.volume = 0.7;
    audio.onended = () => setPlayingAssetId(null);
    audio.onerror = () => setPlayingAssetId(null);
    audioRef.current = audio;
    setPlayingAssetId(assetId);
    audio.play().catch(() => setPlayingAssetId(null));
  };

  const handleSwapAsset = (cueId: string, nextAssetId: string) => {
    const asset = catalog?.assets.find((a) => a.id === nextAssetId);
    if (!asset) return;
    setPlannedCues((prev) =>
      prev.map((c) => {
        if (c.id !== cueId) return c;
        const alignedSec = Math.max(0, c.timestamp_sec - asset.peak_offset_ms / 1000);
        return {
          ...c,
          asset_id: asset.id,
          asset_name: asset.name,
          category: asset.category,
          cached_wav_path: asset.cached_wav_path,
          sync_mode: asset.sync_mode,
          peak_offset_ms: asset.peak_offset_ms,
          duration_ms: asset.duration_ms,
          record_frame: timelineStartFrame + Math.round(alignedSec * fps),
        };
      })
    );
  };

  const handleRemoveCue = (cueId: string) => {
    setPlannedCues((prev) => prev.filter((c) => c.id !== cueId));
  };

  const handleRenderAndApply = async (dispatchToResolve: boolean) => {
    if (!plannedCues.length) return;
    onError(null);
    onSuccess(null);
    onBusyChange(
      dispatchToResolve
        ? `Pre-leveling ${plannedCues.length} SFX clips & placing onto Resolve A2/A3...`
        : `Rendering ${plannedCues.length} voice-relative leveled WAV files...`
    );
    try {
      const jobId = analysis?.job_id || `sfx_${Date.now()}`;
      const res = await renderAndApplySfx({
        job_id: jobId,
        cues: plannedCues,
        dialogue_lufs: dialogueLufs,
        timeline_fps: fps,
        global_gain_offset_db: globalGainOffsetDb,
        bin_name: "SilenceCut_SFX",
        dispatch_to_resolve: dispatchToResolve,
        ...toRangePayload(range),
      });
      setPlannedCues(res.cues);
      if (res.dispatched) {
        const br = (res.bridge_result as Record<string, unknown> | undefined) ?? {};
        const placedNum = Number(br.placed_clips ?? 0);
        const requestedNum = Number(br.requested_clips ?? res.rendered_count);
        if (placedNum === 0) {
          onError(
            `Imported SFX into Media Pool bin '${String(br.bin_name ?? "SilenceCut_SFX")}', but 0 of ${requestedNum} clips were placed on the timeline. Re-install/restart Workspace -> Scripts -> SilenceCut in Resolve and make sure Audio tracks A2/A3 are unlocked.`
          );
        } else {
          onSuccess(
            `Placed ${placedNum}/${requestedNum} voice-leveled SFX clips onto Tracks A2/A3 in DaVinci Resolve (bin: ${String(br.bin_name ?? "SilenceCut_SFX")}).`
          );
        }
      } else {
        onSuccess(
          `Rendered ${res.rendered_count} voice-leveled 48 kHz WAV clips to ${res.output_dir}.`
        );
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
      onRefreshHealth();
    }
  };

  const stats = useMemo(() => {
    const ducked = plannedCues.filter((c) => c.overlap_speech).length;
    const a2 = plannedCues.filter((c) => c.track_index === 2).length;
    const a3 = plannedCues.filter((c) => c.track_index === 3).length;
    return { ducked, a2, a3 };
  }, [plannedCues]);

  const allAssets: SfxAsset[] = catalog?.assets ?? [];

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      {/* Left Controls Column */}
      <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-4">
        <MarkInOutRangeBar
          value={range}
          onChange={setRange}
          compact
          hint="Full Track plans SFX across the whole timeline; toggle Mark In / Out to scope SFX to a range."
        />

        {/* Library Status */}
        <div className="space-y-2.5 rounded-xl border border-zinc-800 bg-zinc-950/60 p-3">
          <div className="flex items-center justify-between">
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-white">
              <FolderOpen className="h-3.5 w-3.5 text-amber-400" />
              Local SFX Library
            </span>
            <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
              {catalog ? `${catalog.total_assets} indexed` : "loading..."}
            </span>
          </div>

          {catalog && (
            <div className="flex flex-wrap gap-1.5 text-[10px]">
              {Object.entries(catalog.by_category).map(([cat, count]) => (
                <span
                  key={cat}
                  className={`rounded-md border px-1.5 py-0.5 font-mono ${
                    count > 0
                      ? CATEGORY_BADGE[cat] || "border-zinc-700 text-zinc-200"
                      : "border-zinc-800 bg-zinc-900 text-zinc-500"
                  }`}
                >
                  {cat}: {count}
                </span>
              ))}
            </div>
          )}

          <button
            type="button"
            disabled={Boolean(busyLabel)}
            onClick={() => handleReindex(false)}
            className="flex w-full items-center justify-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-200 hover:bg-zinc-800 disabled:opacity-40"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            Rescan &amp; Trim Dead Air
          </button>
        </div>

        {/* Planner Engine */}
        <div className="space-y-1.5">
          <div className="text-xs font-medium text-zinc-300">Cue Planner Engine</div>
          <div className="grid grid-cols-3 gap-1.5 text-[11px]">
            {(
              [
                { key: "heuristic" as SfxPlannerProvider, label: "Offline Fast", icon: <Zap className="h-3 w-3" /> },
                { key: "gemini" as SfxPlannerProvider, label: "Gemini Free", icon: <Sparkles className="h-3 w-3" /> },
                { key: "ollama" as SfxPlannerProvider, label: "Ollama", icon: <Brain className="h-3 w-3" /> },
              ]
            ).map((opt) => (
              <button
                key={opt.key}
                type="button"
                onClick={() => setProvider(opt.key)}
                className={`inline-flex items-center justify-center gap-1 rounded-lg border px-2 py-1.5 font-medium transition ${
                  provider === opt.key
                    ? "border-amber-400 bg-amber-500/15 text-amber-200"
                    : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200"
                }`}
              >
                {opt.icon}
                {opt.label}
              </button>
            ))}
          </div>
        </div>

        {/* Density / Cooldown Preset */}
        <div className="space-y-1.5">
          <div className="text-xs font-medium text-zinc-300">Pacing Density (Cooldown Guard)</div>
          <div className="grid grid-cols-3 gap-1.5 text-[11px]">
            {(
              [
                ["subtle", "Subtle (8s)"],
                ["balanced", "Balanced (5s)"],
                ["energetic", "Energetic (2.5s)"],
              ] as Array<[SfxDensity, string]>
            ).map(([key, label]) => (
              <button
                key={key}
                type="button"
                onClick={() => setDensity(key)}
                className={`rounded-lg border px-2 py-1.5 font-medium transition ${
                  density === key
                    ? "border-emerald-400 bg-emerald-500/15 text-emerald-200"
                    : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200"
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        </div>

        {/* Voice-Relative Volume Controls */}
        <div className="space-y-3 border-t border-zinc-800/80 pt-3 text-xs">
          <div className="flex items-center gap-1.5 font-medium text-zinc-200">
            <SlidersHorizontal className="h-3.5 w-3.5 text-amber-400" />
            Voice-Relative Leveling
          </div>

          <label className="block space-y-1">
            <div className="flex justify-between text-zinc-300">
              <span>Voiceover Target Loudness</span>
              <span className="font-mono text-amber-400">{dialogueLufs} LUFS</span>
            </div>
            <input
              type="range"
              min={-24}
              max={-10}
              step={1}
              value={dialogueLufs}
              onChange={(e) => setDialogueLufs(Number(e.target.value))}
              className="w-full"
            />
          </label>

          <label className="block space-y-1">
            <div className="flex justify-between text-zinc-300">
              <span>SFX Master Trim</span>
              <span className="font-mono text-emerald-400">
                {globalGainOffsetDb > 0 ? `+${globalGainOffsetDb} dB` : `${globalGainOffsetDb} dB`}
              </span>
            </div>
            <input
              type="range"
              min={-12}
              max={6}
              step={1}
              value={globalGainOffsetDb}
              onChange={(e) => setGlobalGainOffsetDb(Number(e.target.value))}
              className="w-full"
            />
          </label>

          <label className="block space-y-1">
            <div className="flex justify-between text-zinc-300">
              <span>Visual Scene Cut Sensitivity</span>
              <span className="font-mono text-sky-400">{sceneThreshold.toFixed(2)}</span>
            </div>
            <input
              type="range"
              min={0.15}
              max={0.65}
              step={0.05}
              value={sceneThreshold}
              onChange={(e) => setSceneThreshold(Number(e.target.value))}
              className="w-full"
            />
          </label>
        </div>

        {/* Optional Script Context */}
        <label className="block space-y-1 text-xs">
          <span className="text-zinc-400">Optional Script Context</span>
          <textarea
            rows={2}
            value={scriptNotes}
            onChange={(e) => setScriptNotes(e.target.value)}
            placeholder="Paste optional script notes to guide Gemini/Ollama SFX placement..."
            className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-200 placeholder:text-zinc-600"
          />
        </label>

        {/* Actions */}
        <div className="space-y-2 pt-1">
          <button
            type="button"
            disabled={Boolean(busyLabel)}
            onClick={handleScanVisualCues}
            className="flex w-full items-center justify-center gap-2 rounded-lg border border-sky-500/35 bg-sky-500/10 px-3 py-2 text-xs font-medium text-sky-200 hover:bg-sky-500/20 disabled:opacity-40"
          >
            <Film className="h-3.5 w-3.5" />
            Scan Visual Scenes ({visualCues.length})
          </button>

          <button
            type="button"
            disabled={Boolean(busyLabel)}
            onClick={handleGeneratePlan}
            className="flex w-full items-center justify-center gap-2 rounded-lg bg-amber-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 hover:bg-amber-400 disabled:opacity-50"
          >
            <Wand2 className="h-4 w-4" />
            Generate Auto-SFX Plan
          </button>
        </div>
      </section>

      {/* Right Preview & Apply Column */}
      <section className="space-y-4 lg:col-span-8">
        {/* Telemetry Cards */}
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
            <div className="text-xs text-zinc-400">Planned SFX</div>
            <div className="mt-1 font-mono text-lg font-semibold text-white">
              {plannedCues.length}
            </div>
          </div>
          <div className="rounded-xl border border-purple-500/25 bg-purple-500/5 p-3">
            <div className="text-xs text-purple-300">Speech-Ducked (-5dB)</div>
            <div className="mt-1 font-mono text-lg font-semibold text-purple-300">
              {stats.ducked}
            </div>
          </div>
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
            <div className="text-xs text-zinc-400">Track Split</div>
            <div className="mt-1 font-mono text-lg font-semibold text-emerald-400">
              A2: {stats.a2} · A3: {stats.a3}
            </div>
          </div>
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
            <div className="text-xs text-zinc-400">Input Context</div>
            <div className="mt-1 font-mono text-sm font-semibold text-amber-300">
              {words.length}w · {visualCues.length} cuts
            </div>
          </div>
        </div>

        {/* Cue List */}
        <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="text-sm font-semibold text-white">
                Synchronized SFX Timeline Cues ({plannedCues.length})
              </h3>
              <p className="text-[11px] text-zinc-400">
                Peak-offset aligned to {fps} fps · voice-relative leveled below {dialogueLufs} LUFS
                {providerUsed ? ` · planner: ${providerUsed}` : ""}
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={!plannedCues.length || Boolean(busyLabel)}
                onClick={() => handleRenderAndApply(false)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-xs font-medium text-zinc-200 hover:bg-zinc-800 disabled:opacity-40"
              >
                Render WAVs Only
              </button>
              <button
                type="button"
                disabled={!plannedCues.length || !bridgeConnected || Boolean(busyLabel)}
                onClick={() => handleRenderAndApply(true)}
                className="inline-flex items-center gap-2 rounded-lg bg-emerald-500 px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-emerald-400 disabled:opacity-40"
              >
                <Volume2 className="h-3.5 w-3.5" />
                Apply SFX to Resolve (A2/A3)
              </button>
            </div>
          </div>

          {plannedCues.length === 0 ? (
            <div className="rounded-lg border border-dashed border-zinc-800 bg-zinc-950/40 px-4 py-8 text-center text-xs text-zinc-400">
              <p className="font-medium text-zinc-300">No SFX cues planned yet.</p>
              <p className="mt-1">
                1. Drop free WAV/MP3 files into{" "}
                <code className="text-amber-300">sfx_library/whoosh</code>,{" "}
                <code className="text-amber-300">pop</code>,{" "}
                <code className="text-amber-300">click</code>,{" "}
                <code className="text-amber-300">hit</code>, or{" "}
                <code className="text-amber-300">ui</code> and click{" "}
                <strong>Rescan &amp; Trim Dead Air</strong>.
              </p>
              <p className="mt-1">
                2. Run Tab 1 or Tab 2 (or click <strong>Scan Visual Scene Cuts</strong>), then click{" "}
                <strong>Generate Auto-SFX Plan</strong>.
              </p>
            </div>
          ) : (
            <div className="max-h-[420px] space-y-2 overflow-y-auto pr-1">
              {plannedCues.map((cue) => (
                <div
                  key={cue.id}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-zinc-800 bg-zinc-950/70 px-3 py-2 text-xs"
                >
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => handleAudition(cue.asset_id)}
                      title="Preview trimmed SFX"
                      className={`inline-flex h-7 w-7 items-center justify-center rounded-md border transition ${
                        playingAssetId === cue.asset_id
                          ? "border-amber-400 bg-amber-500 text-zinc-950"
                          : "border-zinc-700 bg-zinc-900 text-zinc-300 hover:border-amber-400/60 hover:text-amber-300"
                      }`}
                    >
                      <Play className="h-3.5 w-3.5" />
                    </button>

                    <span className="w-14 font-mono text-zinc-300">{fmtSec(cue.timestamp_sec)}</span>

                    <span
                      className={`rounded-md border px-1.5 py-0.5 text-[10px] font-semibold uppercase ${
                        CATEGORY_BADGE[cue.category] || "border-zinc-700 text-zinc-200"
                      }`}
                    >
                      {cue.category}
                    </span>

                    <select
                      value={cue.asset_id}
                      onChange={(e) => handleSwapAsset(cue.id, e.target.value)}
                      className="max-w-44 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-xs text-zinc-100"
                    >
                      {allAssets.map((asset) => (
                        <option key={asset.id} value={asset.id}>
                          [{asset.category}] {asset.name}
                        </option>
                      ))}
                    </select>

                    <span className="text-[11px] text-zinc-400">{cue.reason}</span>
                  </div>

                  <div className="flex items-center gap-1.5 font-mono text-[10px]">
                    <span className="rounded border border-zinc-700 bg-zinc-900 px-1.5 py-0.5 text-emerald-300">
                      A{cue.track_index}
                    </span>
                    <span
                      title="Gain relative to voiceover"
                      className="rounded border border-zinc-700 bg-zinc-900 px-1.5 py-0.5 text-zinc-300"
                    >
                      {cue.target_gain_db > 0 ? `+${cue.target_gain_db}` : cue.target_gain_db} dB
                    </span>
                    {cue.peak_offset_ms > 0 && (
                      <span
                        title="Apex aligned to exact cut frame"
                        className="rounded border border-sky-500/30 bg-sky-500/10 px-1.5 py-0.5 text-sky-300"
                      >
                        -{cue.peak_offset_ms}ms peak
                      </span>
                    )}
                    {cue.overlap_speech && (
                      <span
                        title="Active speech detected — attenuated extra -5 dB"
                        className="rounded border border-purple-500/35 bg-purple-500/15 px-1.5 py-0.5 text-purple-300"
                      >
                        Ducked
                      </span>
                    )}
                    <button
                      type="button"
                      onClick={() => handleRemoveCue(cue.id)}
                      title="Remove SFX cue"
                      className="ml-1 rounded p-1 text-zinc-500 hover:bg-red-500/15 hover:text-red-300"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
