import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CheckSquare,
  Download,
  Film,
  Layers,
  Play,
  RefreshCw,
  Send,
  Shuffle,
  Sparkles,
  Square,
  Volume2,
  Zap,
} from "lucide-react";
import {
  applyTransitions,
  autoPickTransitionCuts,
  fetchTimelineCuts,
  fetchTransitionPresets,
  previewTransitionSfx,
  type TimelineCutPoint,
  type TransitionAutoMode,
  type TransitionPresetId,
  type TransitionPresetInfo,
  type TransitionResolution,
  type TransitionSfxId,
  type TransitionApplyResponse,
} from "../transitionsApi";

interface TransitionsPanelProps {
  fps: number;
  bridgeConnected: boolean;
  busyLabel: string | null;
  onBusyChange: (label: string | null) => void;
  onError: (msg: string | null) => void;
  onSuccess: (msg: string | null) => void;
  onRefreshHealth: () => void;
}

function fmtSec(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(2).padStart(5, "0");
  return `${m}:${s}`;
}

export function TransitionsPanel({
  fps,
  bridgeConnected,
  busyLabel,
  onBusyChange,
  onError,
  onSuccess,
  onRefreshHealth,
}: TransitionsPanelProps) {
  const [presets, setPresets] = useState<TransitionPresetInfo[]>([]);
  const [tierFilter, setTierFilter] = useState<"all" | "overlay" | "native">("all");
  const [selectedPresetId, setSelectedPresetId] = useState<TransitionPresetId>("whip_pan_left");

  // Timeline cuts state
  const [sourceVideoTrack, setSourceVideoTrack] = useState(1);
  const [videoTrackCount, setVideoTrackCount] = useState(1);
  const [cuts, setCuts] = useState<TimelineCutPoint[]>([]);
  const [selectedCutIndices, setSelectedCutIndices] = useState<number[]>([]);

  // Auto-picker controls
  const [autoMode, setAutoMode] = useState<TransitionAutoMode>("all_spaced");
  const [minSpacingSec, setMinSpacingSec] = useState(4.0);

  // Native Tier A controls
  const [durationFrames, setDurationFrames] = useState(12);
  const [alignment, setAlignment] = useState<"left" | "center" | "right">("center");

  // Overlay Tier B controls
  const [overlayDurationSec, setOverlayDurationSec] = useState(0.42);
  const [overlayFps, setOverlayFps] = useState(30);
  const [overlayRes, setOverlayRes] = useState<TransitionResolution>("720p");
  const [sfxStyle, setSfxStyle] = useState<TransitionSfxId>("auto");
  const [sfxVolumeDb, setSfxVolumeDb] = useState(-9);
  const [overlayVideoTrack, setOverlayVideoTrack] = useState(4);
  const [overlayAudioTrack, setOverlayAudioTrack] = useState(3);

  const [lastResult, setLastResult] = useState<TransitionApplyResponse | null>(null);
  const sfxAudioRef = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    fetchTransitionPresets()
      .then((list) => setPresets(list))
      .catch((err) => onError(err instanceof Error ? err.message : String(err)));
  }, [onError]);

  const activePreset = useMemo(
    () => presets.find((p) => p.id === selectedPresetId) ?? presets[0] ?? null,
    [presets, selectedPresetId]
  );

  const filteredPresets = useMemo(
    () => (tierFilter === "all" ? presets : presets.filter((p) => p.tier === tierFilter)),
    [presets, tierFilter]
  );

  const loadCuts = useCallback(async () => {
    if (!bridgeConnected) return;
    onError(null);
    try {
      const data = await fetchTimelineCuts(sourceVideoTrack);
      setCuts(data.cuts);
      setVideoTrackCount(data.video_track_count);
      setSelectedCutIndices(data.cuts.length > 0 ? [data.cuts[0].cut_index] : []);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    }
  }, [bridgeConnected, sourceVideoTrack, onError]);

  useEffect(() => {
    if (bridgeConnected) {
      loadCuts();
    }
  }, [bridgeConnected, loadCuts]);

  const handleSelectPreset = (p: TransitionPresetInfo) => {
    setSelectedPresetId(p.id);
    setDurationFrames(p.default_duration_frames);
    setOverlayDurationSec(p.default_duration_sec);
  };

  const handleAutoPick = async () => {
    if (cuts.length === 0) return;
    onError(null);
    try {
      const res = await autoPickTransitionCuts({
        cuts,
        mode: autoMode,
        min_spacing_sec: minSpacingSec,
        max_count: 30,
      });
      setSelectedCutIndices(res.selected_cut_indices);
      onSuccess(
        `Auto-picked ${res.selected_count} of ${res.total_cuts} cuts (min ${res.min_spacing_sec}s spacing).`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    }
  };

  const handlePreviewSfx = async () => {
    if (!activePreset) return;
    onError(null);
    try {
      const res = await previewTransitionSfx({
        preset_id: activePreset.id,
        sfx_style: sfxStyle,
        duration_sec: overlayDurationSec,
        sfx_volume_db: sfxVolumeDb,
        seed: 42,
      });
      if (sfxAudioRef.current) {
        sfxAudioRef.current.src = res.audio_url;
        await sfxAudioRef.current.play();
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    }
  };

  const toggleCut = (cutIndex: number) => {
    setSelectedCutIndices((prev) =>
      prev.includes(cutIndex) ? prev.filter((i) => i !== cutIndex) : [...prev, cutIndex]
    );
  };

  const runApply = async (usePlayhead: boolean, dispatchToResolve: boolean) => {
    if (!activePreset) return;
    onError(null);
    onSuccess(null);
    const chosenCuts = cuts.filter((c) => selectedCutIndices.includes(c.cut_index));
    onBusyChange(
      activePreset.tier === "native"
        ? `Applying native "${activePreset.label}" across ${chosenCuts.length} cut(s)...`
        : dispatchToResolve
          ? `Rendering cached "${activePreset.label}" ProRes 4444 overlay & placing on V${overlayVideoTrack}...`
          : `Rendering cached "${activePreset.label}" ProRes 4444 overlay...`
    );
    try {
      const res = await applyTransitions({
        preset_id: activePreset.id,
        duration_frames: durationFrames,
        alignment,
        source_video_track: sourceVideoTrack,
        overlay_settings: {
          preset_id: activePreset.id,
          duration_sec: overlayDurationSec,
          fps: overlayFps,
          resolution: overlayRes,
          sfx_style: sfxStyle,
          sfx_volume_db: sfxVolumeDb,
          accent_hex: activePreset.accent_hex,
          seed: 42,
        },
        overlay_video_track: overlayVideoTrack,
        overlay_audio_track: overlayAudioTrack,
        bin_name: "SilenceCut_Transitions",
        cuts: usePlayhead ? [] : chosenCuts,
        use_playhead: usePlayhead,
        timeline_fps: fps,
        dispatch_to_resolve: dispatchToResolve,
      });
      setLastResult(res);
      if (res.tier === "native") {
        const applied = Number(res.bridge_result?.applied_transitions ?? res.requested_cuts);
        const skipped = Number(res.bridge_result?.skipped_cuts ?? 0);
        onSuccess(
          `Applied ${applied} native "${activePreset.label}" transition(s) on V${sourceVideoTrack}${
            skipped > 0 ? ` (${skipped} skipped due to missing handles)` : ""
          }.`
        );
      } else {
        onSuccess(
          dispatchToResolve
            ? `Placed "${activePreset.label}" (${res.file_size_mb} MB${res.cached ? ", cached" : ""}) on Track V${overlayVideoTrack}.`
            : `Rendered "${activePreset.label}" (${res.file_size_mb} MB${res.cached ? ", cached" : ""}) ready for Resolve or download.`
        );
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
      onRefreshHealth();
    }
  };

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      <audio ref={sfxAudioRef} className="hidden" />

      {/* Left: Hybrid Transition Catalog + Settings */}
      <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-5">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
              <Shuffle className="h-4 w-4 text-amber-400" />
              Tech &amp; Doc Video Transitions
            </h2>
            <p className="text-[11px] text-zinc-400">
              Ishan Sharma · Ali Abdaal · Johnny Harris · Fireship · MagnatesMedia
            </p>
          </div>
          <span className="rounded-full border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 text-[10px] font-medium text-sky-300">
            Tab 9
          </span>
        </div>

        {/* Tier Filter */}
        <div className="grid grid-cols-3 gap-1.5 text-[11px]">
          {(
            [
              ["all", "All (14)"],
              ["overlay", "Overlay FX (0-Handle)"],
              ["native", "Native GPU (0-Disk)"],
            ] as const
          ).map(([k, lbl]) => (
            <button
              key={k}
              type="button"
              onClick={() => setTierFilter(k)}
              className={`rounded-lg border px-2 py-1.5 font-medium ${
                tierFilter === k
                  ? "border-amber-400 bg-amber-500/15 text-amber-200"
                  : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200"
              }`}
            >
              {lbl}
            </button>
          ))}
        </div>

        {/* Preset Cards */}
        <div className="max-h-72 grid grid-cols-2 gap-1.5 overflow-y-auto pr-1">
          {filteredPresets.map((p) => (
            <button
              key={p.id}
              type="button"
              onClick={() => handleSelectPreset(p)}
              title={p.description}
              className={`rounded-lg border p-2.5 text-left transition ${
                selectedPresetId === p.id
                  ? "border-amber-400 bg-amber-500/15 text-white"
                  : "border-zinc-800 bg-zinc-950/70 text-zinc-300 hover:border-zinc-700"
              }`}
            >
              <div className="flex items-center justify-between gap-1">
                <span className="truncate text-xs font-semibold">{p.label}</span>
                <span
                  className={`shrink-0 rounded px-1.5 py-0.5 text-[9px] font-semibold uppercase ${
                    p.tier === "native"
                      ? "bg-emerald-500/15 text-emerald-300"
                      : "bg-purple-500/15 text-purple-300"
                  }`}
                >
                  {p.tier === "native" ? "GPU" : "Alpha"}
                </span>
              </div>
              <div className="mt-0.5 truncate text-[10px] text-zinc-400">{p.creator_style}</div>
            </button>
          ))}
        </div>

        {/* Active Preset Settings */}
        {activePreset && (
          <div className="space-y-3 border-t border-zinc-800 pt-3 text-xs">
            <p className="text-[11px] text-zinc-400">{activePreset.description}</p>

            {activePreset.tier === "native" ? (
              <div className="grid grid-cols-2 gap-3">
                <label className="space-y-1">
                  <div className="flex justify-between text-zinc-300">
                    <span>Duration</span>
                    <span className="font-mono text-amber-300">{durationFrames} frames</span>
                  </div>
                  <input
                    type="range"
                    min={4}
                    max={36}
                    step={2}
                    value={durationFrames}
                    onChange={(e) => setDurationFrames(Number(e.target.value))}
                    className="w-full"
                  />
                </label>
                <label className="space-y-1">
                  <span className="text-zinc-300">Alignment</span>
                  <select
                    value={alignment}
                    onChange={(e) => setAlignment(e.target.value as "left" | "center" | "right")}
                    className="w-full rounded border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-zinc-200"
                  >
                    <option value="center">Center on Cut</option>
                    <option value="left">End on Cut</option>
                    <option value="right">Start on Cut</option>
                  </select>
                </label>
              </div>
            ) : (
              <div className="space-y-2.5">
                <div className="grid grid-cols-2 gap-2.5">
                  <label className="space-y-1">
                    <div className="flex justify-between text-zinc-300">
                      <span>Duration</span>
                      <span className="font-mono text-amber-300">{overlayDurationSec.toFixed(2)}s</span>
                    </div>
                    <input
                      type="range"
                      min={0.25}
                      max={0.9}
                      step={0.03}
                      value={overlayDurationSec}
                      onChange={(e) => setOverlayDurationSec(Number(e.target.value))}
                      className="w-full"
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="text-zinc-300">Resolution / FPS</span>
                    <div className="flex gap-1.5">
                      <select
                        value={overlayRes}
                        onChange={(e) => setOverlayRes(e.target.value as TransitionResolution)}
                        className="w-1/2 rounded border border-zinc-700 bg-zinc-950 px-1.5 py-1 text-zinc-200"
                      >
                        <option value="720p">720p (Light)</option>
                        <option value="1080p">1080p</option>
                      </select>
                      <select
                        value={overlayFps}
                        onChange={(e) => setOverlayFps(Number(e.target.value))}
                        className="w-1/2 rounded border border-zinc-700 bg-zinc-950 px-1.5 py-1 text-zinc-200"
                      >
                        <option value={30}>30 fps</option>
                        <option value={60}>60 fps</option>
                      </select>
                    </div>
                  </label>
                </div>

                <div className="flex items-center gap-2">
                  <select
                    value={sfxStyle}
                    onChange={(e) => setSfxStyle(e.target.value as TransitionSfxId)}
                    className="flex-1 rounded border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-zinc-200"
                  >
                    <option value="auto">Paired SFX: Auto ({activePreset.paired_sfx})</option>
                    <option value="whoosh">Whoosh Sweep</option>
                    <option value="paper_rip">Paper Rip</option>
                    <option value="glitch">Digital Glitch</option>
                    <option value="shutter">Camera Shutter</option>
                    <option value="none">Silent (No SFX)</option>
                  </select>
                  <button
                    type="button"
                    disabled={sfxStyle === "none"}
                    onClick={handlePreviewSfx}
                    className="inline-flex items-center gap-1 rounded border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-zinc-200 hover:bg-zinc-800 disabled:opacity-40"
                  >
                    <Volume2 className="h-3.5 w-3.5 text-amber-400" /> Test SFX
                  </button>
                </div>

                {sfxStyle !== "none" && (
                  <label className="block space-y-1">
                    <div className="flex justify-between text-zinc-400">
                      <span>SFX Volume</span>
                      <span className="font-mono text-amber-300">{sfxVolumeDb} dB</span>
                    </div>
                    <input
                      type="range"
                      min={-24}
                      max={0}
                      step={1}
                      value={sfxVolumeDb}
                      onChange={(e) => setSfxVolumeDb(Number(e.target.value))}
                      className="w-full"
                    />
                  </label>
                )}

                <div className="grid grid-cols-2 gap-2.5">
                  <label className="space-y-1">
                    <span className="text-zinc-400">Overlay Video Track</span>
                    <select
                      value={overlayVideoTrack}
                      onChange={(e) => setOverlayVideoTrack(Number(e.target.value))}
                      className="w-full rounded border border-zinc-700 bg-zinc-950 px-2 py-1 text-zinc-200"
                    >
                      {[2, 3, 4, 5, 6].map((n) => (
                        <option key={n} value={n}>
                          Track V{n}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="space-y-1">
                    <span className="text-zinc-400">Paired SFX Track</span>
                    <select
                      value={overlayAudioTrack}
                      onChange={(e) => setOverlayAudioTrack(Number(e.target.value))}
                      className="w-full rounded border border-zinc-700 bg-zinc-950 px-2 py-1 text-zinc-200"
                    >
                      {[2, 3, 4, 5, 6].map((n) => (
                        <option key={n} value={n}>
                          Track A{n}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
              </div>
            )}
          </div>
        )}
      </section>

      {/* Right: Smart Cut Picker & Resolve Dispatch */}
      <section className="space-y-4 lg:col-span-7">
        <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="flex items-center gap-2 text-sm font-semibold text-white">
              <Film className="h-4 w-4 text-amber-400" />
              Timeline Cut Points ({selectedCutIndices.length}/{cuts.length} selected)
            </h3>

            <div className="flex items-center gap-2 text-xs">
              <span className="text-zinc-400">Scan Track:</span>
              <select
                value={sourceVideoTrack}
                onChange={(e) => setSourceVideoTrack(Number(e.target.value))}
                className="rounded border border-zinc-700 bg-zinc-950 px-2 py-1 text-zinc-200"
              >
                {Array.from({ length: Math.max(videoTrackCount, 4) }, (_, i) => i + 1).map((n) => (
                  <option key={n} value={n}>
                    Track V{n}
                  </option>
                ))}
              </select>
              <button
                type="button"
                onClick={loadCuts}
                disabled={!bridgeConnected}
                className="rounded border border-zinc-700 bg-zinc-900 p-1.5 text-zinc-300 hover:bg-zinc-800 disabled:opacity-40"
                title="Refresh cuts from Resolve"
              >
                <RefreshCw className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          {/* Smart Auto-Pick Bar */}
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-zinc-800 bg-zinc-950/60 p-2.5 text-xs">
            <Sparkles className="h-3.5 w-3.5 text-amber-400" />
            <select
              value={autoMode}
              onChange={(e) => setAutoMode(e.target.value as TransitionAutoMode)}
              className="rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-zinc-200"
            >
              <option value="all_spaced">Smart Spaced Cuts</option>
              <option value="broll_edges">B-Roll / Clip Changes</option>
              <option value="every_2nd">Every 2nd Cut</option>
              <option value="every_3rd">Every 3rd Cut</option>
            </select>
            <label className="flex items-center gap-1.5 text-zinc-400">
              Min Gap:
              <input
                type="number"
                min={1}
                max={30}
                step={0.5}
                value={minSpacingSec}
                onChange={(e) => setMinSpacingSec(Number(e.target.value) || 4)}
                className="w-16 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 font-mono text-zinc-200"
              />
              s
            </label>
            <button
              type="button"
              disabled={cuts.length === 0}
              onClick={handleAutoPick}
              className="ml-auto inline-flex items-center gap-1 rounded-md bg-amber-500/20 px-2.5 py-1 font-medium text-amber-200 hover:bg-amber-500/30 disabled:opacity-40"
            >
              <Zap className="h-3 w-3" /> Auto-Pick
            </button>
          </div>

          {/* Cut List */}
          <div className="max-h-60 space-y-1.5 overflow-y-auto pr-1">
            {cuts.length === 0 ? (
              <p className="py-6 text-center text-xs text-zinc-500">
                {bridgeConnected
                  ? `No adjacent cut seams found on Track V${sourceVideoTrack}. For Overlay transitions, you can still place directly at the Playhead.`
                  : "Connect DaVinci Resolve bridge (Workspace → Scripts → SilenceCut) to scan cuts, or render a standalone Overlay .mov below."}
              </p>
            ) : (
              cuts.map((c) => {
                const checked = selectedCutIndices.includes(c.cut_index);
                return (
                  <button
                    key={c.cut_index}
                    type="button"
                    onClick={() => toggleCut(c.cut_index)}
                    className={`flex w-full items-center justify-between rounded-lg border px-3 py-2 text-left text-xs transition ${
                      checked
                        ? "border-amber-400/70 bg-amber-500/10 text-white"
                        : "border-zinc-800 bg-zinc-950/60 text-zinc-300 hover:border-zinc-700"
                    }`}
                  >
                    <span className="inline-flex items-center gap-2 truncate">
                      {checked ? (
                        <CheckSquare className="h-3.5 w-3.5 text-amber-400" />
                      ) : (
                        <Square className="h-3.5 w-3.5 text-zinc-500" />
                      )}
                      <span className="font-mono text-[11px] text-amber-300">
                        {fmtSec(c.time_sec)}
                      </span>
                      <span className="truncate text-zinc-300">
                        {c.left_clip_name} → {c.right_clip_name}
                      </span>
                    </span>
                    <span
                      className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] ${
                        c.has_handles
                          ? "bg-emerald-500/15 text-emerald-300"
                          : "bg-amber-500/15 text-amber-300"
                      }`}
                    >
                      {c.has_handles ? "Handles OK" : "0 Handles (Use Alpha)"}
                    </span>
                  </button>
                );
              })
            )}
          </div>

          {/* Action Buttons */}
          <div className="flex flex-wrap items-center justify-end gap-2 border-t border-zinc-800 pt-3">
            {activePreset?.tier === "overlay" && (
              <>
                <button
                  type="button"
                  disabled={Boolean(busyLabel)}
                  onClick={() => runApply(true, false)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-xs font-medium text-zinc-200 hover:bg-zinc-800 disabled:opacity-40"
                >
                  <Layers className="h-3.5 w-3.5" />
                  Render .mov Only
                </button>
                <button
                  type="button"
                  disabled={Boolean(busyLabel) || !bridgeConnected}
                  onClick={() => runApply(true, true)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-500/15 px-3.5 py-2 text-xs font-semibold text-sky-200 hover:bg-sky-500/25 disabled:opacity-40"
                >
                  <Play className="h-3.5 w-3.5" />
                  Place at Playhead
                </button>
              </>
            )}
            <button
              type="button"
              disabled={
                Boolean(busyLabel) ||
                !bridgeConnected ||
                selectedCutIndices.length === 0
              }
              onClick={() => runApply(false, true)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-emerald-400 disabled:opacity-40"
            >
              <Send className="h-3.5 w-3.5" />
              Apply to {selectedCutIndices.length} Selected Cut
              {selectedCutIndices.length === 1 ? "" : "s"}
            </button>
          </div>
        </div>

        {/* Last Overlay Result Card */}
        {lastResult && lastResult.tier === "overlay" && lastResult.download_url && (
          <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-500/25 bg-emerald-500/5 p-3.5 text-xs">
            <div className="space-y-0.5">
              <div className="font-semibold text-emerald-200">
                {lastResult.mov_filename} ({lastResult.file_size_mb} MB
                {lastResult.cached ? " · Instant Cache Hit" : ""})
              </div>
              <div className="text-[11px] text-zinc-400">
                ProRes 4444 Alpha ({lastResult.has_alpha ? "Transparent" : "Opaque"}) ·{" "}
                {lastResult.has_audio ? "Synced PCM SFX Muxed" : "Video Only"}
              </div>
            </div>
            <a
              href={lastResult.download_url}
              download
              className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-400/40 bg-emerald-500/15 px-3 py-1.5 font-medium text-emerald-200 hover:bg-emerald-500/25"
            >
              <Download className="h-3.5 w-3.5" /> Download .mov
            </a>
          </div>
        )}
      </section>
    </div>
  );
}
