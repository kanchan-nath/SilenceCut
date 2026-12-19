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
  Sun,
  Volume2,
  Zap,
} from "lucide-react";
import {
  applyTransitions,
  autoPickTransitionCuts,
  fetchTimelineCuts,
  fetchTransitionPresets,
  previewTransitionSfx,
  type CutDetectionMode,
  type FlashDirection,
  type TimelineCutPoint,
  type TransitionApplyResponse,
  type TransitionAutoMode,
  type TransitionPresetId,
  type TransitionPresetInfo,
  type TransitionResolution,
  type TransitionSfxId,
} from "../transitionsApi";
import {
  DEFAULT_MARK_IN_OUT,
  MarkInOutRangeBar,
  toRangePayload,
  type MarkInOutState,
} from "./MarkInOutRangeBar";
import { useWorkflowStepBinding } from "../workflowContext";

interface TransitionsPanelProps {
  fps: number;
  bridgeConnected: boolean;
  busyLabel: string | null;
  onBusyChange: (label: string | null) => void;
  onError: (msg: string | null) => void;
  onSuccess: (msg: string | null) => void;
  onRefreshHealth: () => void;
}

const FLASH_COLOR_PRESETS: Array<{ label: string; hex: string }> = [
  { label: "Blue Flashlight", hex: "#38BDF8" },
  { label: "Ice Cyan", hex: "#00E5FF" },
  { label: "Pure White", hex: "#FFFFFF" },
  { label: "Warm Gold", hex: "#F59E0B" },
  { label: "Electric Violet", hex: "#A855F7" },
];

const FLASH_DIRECTIONS: Array<{ id: FlashDirection; label: string }> = [
  { id: "bottom_to_top", label: "↑ Bottom → Top" },
  { id: "top_to_bottom", label: "↓ Top → Bottom" },
  { id: "full_bloom", label: "✦ Full Bloom" },
  { id: "left_to_right", label: "→ Left → Right" },
  { id: "right_to_left", label: "← Right → Left" },
];

function fmtSec(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(2).padStart(5, "0");
  return `${m}:${s}`;
}

function hexToRgb(hex: string): [number, number, number] {
  const clean = hex.replace("#", "").trim();
  if (clean.length === 6) {
    const r = parseInt(clean.slice(0, 2), 16);
    const g = parseInt(clean.slice(2, 4), 16);
    const b = parseInt(clean.slice(4, 6), 16);
    if (!Number.isNaN(r) && !Number.isNaN(g) && !Number.isNaN(b)) {
      return [r, g, b];
    }
  }
  return [56, 189, 248];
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
  const [selectedPresetId, setSelectedPresetId] = useState<TransitionPresetId>("bright_flash");

  // Timeline cuts / cross-track triggers state
  const [sourceVideoTrack, setSourceVideoTrack] = useState(2);
  const [range, setRange] = useState<MarkInOutState>(DEFAULT_MARK_IN_OUT);
  const [detectionMode, setDetectionMode] = useState<CutDetectionMode>("clip_starts");
  const [videoTrackCount, setVideoTrackCount] = useState(2);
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

  // Bright Flash Light customizer state
  const [accentHex, setAccentHex] = useState("#38BDF8");
  const [flashDirection, setFlashDirection] = useState<FlashDirection>("bottom_to_top");
  const [flashIntensity, setFlashIntensity] = useState(1.0);
  const [flashSoftness, setFlashSoftness] = useState(0.55);

  // Live Flash preview animation state
  const [previewProgress, setPreviewProgress] = useState<number | null>(null);
  const [previewFlipped, setPreviewFlipped] = useState(false);
  const rafRef = useRef<number | null>(null);

  const [lastResult, setLastResult] = useState<TransitionApplyResponse | null>(null);
  const sfxAudioRef = useRef<HTMLAudioElement | null>(null);

  useWorkflowStepBinding("transitions", {
    getConfig: () => ({
      tier_filter: tierFilter,
      selected_preset_id: selectedPresetId,
      source_video_track: sourceVideoTrack,
      detection_mode: detectionMode,
      auto_mode: autoMode,
      min_spacing_sec: minSpacingSec,
      duration_frames: durationFrames,
      alignment,
      overlay_duration_sec: overlayDurationSec,
      overlay_fps: overlayFps,
      overlay_res: overlayRes,
      sfx_style: sfxStyle,
      sfx_volume_db: sfxVolumeDb,
      overlay_video_track: overlayVideoTrack,
      overlay_audio_track: overlayAudioTrack,
      accent_hex: accentHex,
      flash_direction: flashDirection,
      flash_intensity: flashIntensity,
      flash_softness: flashSoftness,
      range,
    }),
    loadConfig: (cfg) => {
      if (cfg.tier_filter === "all" || cfg.tier_filter === "overlay" || cfg.tier_filter === "native") {
        setTierFilter(cfg.tier_filter);
      }
      if (typeof cfg.selected_preset_id === "string") setSelectedPresetId(cfg.selected_preset_id as TransitionPresetId);
      if (typeof cfg.source_video_track === "number") setSourceVideoTrack(cfg.source_video_track);
      if (typeof cfg.detection_mode === "string") setDetectionMode(cfg.detection_mode as CutDetectionMode);
      if (typeof cfg.auto_mode === "string") setAutoMode(cfg.auto_mode as TransitionAutoMode);
      if (typeof cfg.min_spacing_sec === "number") setMinSpacingSec(cfg.min_spacing_sec);
      if (typeof cfg.duration_frames === "number") setDurationFrames(cfg.duration_frames);
      if (cfg.alignment === "left" || cfg.alignment === "center" || cfg.alignment === "right") {
        setAlignment(cfg.alignment);
      }
      if (typeof cfg.overlay_duration_sec === "number") setOverlayDurationSec(cfg.overlay_duration_sec);
      if (typeof cfg.overlay_fps === "number") setOverlayFps(cfg.overlay_fps);
      if (typeof cfg.overlay_res === "string") setOverlayRes(cfg.overlay_res as TransitionResolution);
      if (typeof cfg.sfx_style === "string") setSfxStyle(cfg.sfx_style as TransitionSfxId);
      if (typeof cfg.sfx_volume_db === "number") setSfxVolumeDb(cfg.sfx_volume_db);
      if (typeof cfg.overlay_video_track === "number") setOverlayVideoTrack(cfg.overlay_video_track);
      if (typeof cfg.overlay_audio_track === "number") setOverlayAudioTrack(cfg.overlay_audio_track);
      if (typeof cfg.accent_hex === "string") setAccentHex(cfg.accent_hex);
      if (typeof cfg.flash_direction === "string") setFlashDirection(cfg.flash_direction as FlashDirection);
      if (typeof cfg.flash_intensity === "number") setFlashIntensity(cfg.flash_intensity);
      if (typeof cfg.flash_softness === "number") setFlashSoftness(cfg.flash_softness);
      if (cfg.range && typeof cfg.range === "object") {
        setRange({ ...DEFAULT_MARK_IN_OUT, ...(cfg.range as Partial<MarkInOutState>) });
      }
    },
    getSummary: () => `Transitions · ${selectedPresetId} · V${sourceVideoTrack}→V${overlayVideoTrack}`,
    getTrackIndex: () => overlayVideoTrack,
  });

  useEffect(() => {
    fetchTransitionPresets()
      .then((list) => setPresets(list))
      .catch((err) => onError(err instanceof Error ? err.message : String(err)));
  }, [onError]);

  useEffect(() => {
    return () => {
      if (rafRef.current !== null) {
        cancelAnimationFrame(rafRef.current);
      }
    };
  }, []);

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
      const data = await fetchTimelineCuts(sourceVideoTrack, detectionMode, 0, toRangePayload(range));
      setCuts(data.cuts);
      setVideoTrackCount(Math.max(2, data.video_track_count));
      if (detectionMode === "adjacent_cuts") {
        setSelectedCutIndices(data.cuts.length > 0 ? [data.cuts[0].cut_index] : []);
      } else {
        setSelectedCutIndices(data.cuts.map((c) => c.cut_index));
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    }
  }, [bridgeConnected, sourceVideoTrack, detectionMode, range, onError]);

  useEffect(() => {
    if (bridgeConnected) {
      loadCuts();
    }
  }, [bridgeConnected, loadCuts]);

  const handleSelectPreset = (p: TransitionPresetInfo) => {
    setSelectedPresetId(p.id);
    setDurationFrames(p.default_duration_frames);
    setOverlayDurationSec(p.default_duration_sec);
    setAccentHex(p.accent_hex);
    if (p.tier === "native" && detectionMode !== "adjacent_cuts") {
      setDetectionMode("adjacent_cuts");
    }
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
        `Auto-picked ${res.selected_count} of ${res.total_cuts} trigger points (min ${res.min_spacing_sec}s spacing).`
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
        sfxAudioRef.current.currentTime = 0;
        await sfxAudioRef.current.play();
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    }
  };

  const handlePreviewFlashVisualAndSfx = async () => {
    if (rafRef.current !== null) {
      cancelAnimationFrame(rafRef.current);
      rafRef.current = null;
    }

    if (sfxStyle !== "none") {
      void handlePreviewSfx();
    }

    const durMs = Math.max(220, overlayDurationSec * 1000);
    const startTs = performance.now();
    const startFlipped = previewFlipped;
    let swapped = false;

    const step = (now: number) => {
      const u = Math.min(1, (now - startTs) / durMs);
      setPreviewProgress(u);
      if (u >= 0.5 && !swapped) {
        swapped = true;
        setPreviewFlipped(!startFlipped);
      }
      if (u < 1) {
        rafRef.current = requestAnimationFrame(step);
      } else {
        setPreviewProgress(null);
        rafRef.current = null;
      }
    };
    rafRef.current = requestAnimationFrame(step);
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
        ...toRangePayload(range),
        overlay_settings: {
          preset_id: activePreset.id,
          duration_sec: overlayDurationSec,
          fps: overlayFps,
          resolution: overlayRes,
          sfx_style: sfxStyle,
          sfx_volume_db: sfxVolumeDb,
          accent_hex: accentHex,
          seed: 42,
          flash_direction: flashDirection,
          flash_intensity: flashIntensity,
          flash_softness: flashSoftness,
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
            ? `Placed "${activePreset.label}" (${res.file_size_mb} MB${res.cached ? ", cached" : ""}) at ${res.requested_cuts} point(s) on Track V${overlayVideoTrack} + A${overlayAudioTrack}.`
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

  // Compute live CSS gradient style for the Bright Flash preview overlay
  const flashOverlayStyle = useMemo(() => {
    if (previewProgress === null) return { opacity: 0 };
    const u = previewProgress;
    const [r, g, b] = hexToRgb(accentHex);
    const flashEnv = u <= 0.48 ? Math.pow(u / 0.48, 1.15) : Math.pow(Math.max(0, 1 - (u - 0.48) / 0.52), 1.35);
    const seamBloom = Math.exp(-Math.pow((u - 0.5) / (0.14 + 0.08 * flashSoftness), 2));
    const opacity = Math.min(1, (0.55 * flashEnv + 0.72 * seamBloom) * flashIntensity);
    const spreadPct = Math.round(18 + 38 * flashSoftness + 26 * seamBloom);
    const posPct =
      flashDirection === "bottom_to_top" || flashDirection === "right_to_left"
        ? Math.round((1.15 - 1.3 * u) * 100)
        : Math.round((-0.15 + 1.3 * u) * 100);

    if (flashDirection === "full_bloom") {
      return {
        opacity,
        background: `radial-gradient(circle at 50% 50%, rgba(255,255,255,0.98) 0%, rgba(255,255,255,0.85) ${Math.round(
          30 + 35 * seamBloom
        )}%, rgba(${r},${g},${b},0.85) 75%, rgba(${r},${g},${b},0.35) 100%)`,
      };
    }

    const angle =
      flashDirection === "bottom_to_top" || flashDirection === "top_to_bottom" ? "180deg" : "90deg";
    const c1 = Math.max(-30, posPct - spreadPct);
    const c2 = Math.max(-15, posPct - Math.round(spreadPct * 0.38));
    const c3 = Math.min(115, posPct + Math.round(spreadPct * 0.38));
    const c4 = Math.min(130, posPct + spreadPct);

    return {
      opacity,
      background: `linear-gradient(${angle}, rgba(${r},${g},${b},0) ${c1}%, rgba(${r},${g},${b},0.78) ${c2}%, rgba(255,255,255,0.98) ${posPct}%, rgba(${r},${g},${b},0.78) ${c3}%, rgba(${r},${g},${b},0) ${c4}%)`,
      boxShadow: seamBloom > 0.35 ? `inset 0 0 40px rgba(${r},${g},${b},0.65)` : undefined,
    };
  }, [previewProgress, accentHex, flashDirection, flashIntensity, flashSoftness]);

  const isBrightFlash = activePreset?.id === "bright_flash";

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      <audio ref={sfxAudioRef} className="hidden" />

      {/* Left: Hybrid Transition Catalog + Control Panel */}
      <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-5">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
              <Shuffle className="h-4 w-4 text-amber-400" />
              Tech &amp; Doc Video Transitions
            </h2>
            <p className="text-[11px] text-zinc-400">
              Bright Flash Light · Ishan Sharma · Ali Abdaal · Johnny Harris · Fireship
            </p>
          </div>
          <span className="rounded-full border border-sky-500/30 bg-sky-500/10 px-2 py-0.5 text-[10px] font-medium text-sky-300">
            Tab 9
          </span>
        </div>

        <MarkInOutRangeBar
          value={range}
          onChange={setRange}
          compact
          hint="Full Track detects cuts across the entire video track; toggle Mark In / Out to target only cuts in your range."
        />

        {/* Tier Filter */}
        <div className="grid grid-cols-3 gap-1.5 text-[11px]">
          {(
            [
              ["all", `All (${presets.length || 15})`],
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
        <div className="grid max-h-64 grid-cols-2 gap-1.5 overflow-y-auto pr-1">
          {filteredPresets.map((p) => (
            <button
              key={p.id}
              type="button"
              onClick={() => handleSelectPreset(p)}
              title={p.description}
              className={`rounded-lg border p-2.5 text-left transition ${
                selectedPresetId === p.id
                  ? p.id === "bright_flash"
                    ? "border-sky-400 bg-sky-500/15 text-white"
                    : "border-amber-400 bg-amber-500/15 text-white"
                  : "border-zinc-800 bg-zinc-950/70 text-zinc-300 hover:border-zinc-700"
              }`}
            >
              <div className="flex items-center justify-between gap-1">
                <span className="truncate text-xs font-semibold">{p.label}</span>
                <span
                  className={`shrink-0 rounded px-1.5 py-0.5 text-[9px] font-semibold uppercase ${
                    p.tier === "native"
                      ? "bg-emerald-500/15 text-emerald-300"
                      : p.id === "bright_flash"
                        ? "bg-sky-500/20 text-sky-300"
                        : "bg-purple-500/15 text-purple-300"
                  }`}
                >
                  {p.tier === "native" ? "GPU" : p.id === "bright_flash" ? "Flash" : "Alpha"}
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
              <div className="space-y-3">
                {/* Dedicated Bright Flash Light Control Panel */}
                {isBrightFlash && (
                  <div className="space-y-2.5 rounded-lg border border-sky-500/30 bg-sky-950/20 p-3">
                    <div className="flex items-center justify-between">
                      <span className="flex items-center gap-1.5 text-[11px] font-semibold text-sky-200">
                        <Sun className="h-3.5 w-3.5 text-sky-400" />
                        Bright Flash Control Panel
                      </span>
                      <button
                        type="button"
                        onClick={handlePreviewFlashVisualAndSfx}
                        className="inline-flex items-center gap-1 rounded-md border border-sky-400/40 bg-sky-500/20 px-2 py-1 text-[11px] font-medium text-sky-100 hover:bg-sky-500/30"
                      >
                        <Play className="h-3 w-3" /> Preview Flash + SFX
                      </button>
                    </div>

                    {/* Live 16:9 Mini Preview Stage */}
                    <div className="relative h-24 w-full overflow-hidden rounded-md border border-zinc-800 bg-zinc-950">
                      {!previewFlipped ? (
                        <div className="flex h-full w-full items-center justify-center bg-gradient-to-br from-zinc-900 via-slate-900 to-zinc-950">
                          <div className="text-center">
                            <div className="text-[11px] font-semibold text-zinc-200">
                              Full-Screen Facecam
                            </div>
                            <div className="text-[10px] text-zinc-500">Track V1</div>
                          </div>
                        </div>
                      ) : (
                        <div className="relative flex h-full w-full items-center justify-center bg-gradient-to-br from-slate-900 via-sky-950/60 to-zinc-950">
                          <div className="text-center">
                            <div className="text-[11px] font-semibold text-sky-200">
                              macOS Screen Recording
                            </div>
                            <div className="text-[10px] text-zinc-400">Track V2 Active</div>
                          </div>
                          <div className="absolute bottom-2 right-2 flex h-8 w-8 items-center justify-center rounded-full border border-sky-400/60 bg-zinc-900 text-[8px] font-semibold text-zinc-200 shadow">
                            CAM
                          </div>
                        </div>
                      )}
                      <div
                        className="pointer-events-none absolute inset-0"
                        style={flashOverlayStyle}
                      />
                    </div>

                    {/* Sweep Direction */}
                    <div className="space-y-1">
                      <span className="text-[11px] text-zinc-300">Flash Sweep Direction</span>
                      <div className="grid grid-cols-3 gap-1 text-[10px]">
                        {FLASH_DIRECTIONS.map((d) => (
                          <button
                            key={d.id}
                            type="button"
                            onClick={() => setFlashDirection(d.id)}
                            className={`rounded border px-1.5 py-1 font-medium transition ${
                              flashDirection === d.id
                                ? "border-sky-400 bg-sky-500/25 text-sky-100"
                                : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200"
                            }`}
                          >
                            {d.label}
                          </button>
                        ))}
                      </div>
                    </div>

                    {/* Flashlight Glow Tint */}
                    <div className="space-y-1">
                      <div className="flex items-center justify-between text-[11px] text-zinc-300">
                        <span>Flashlight Glow Color</span>
                        <span className="font-mono text-[10px] text-sky-300">
                          {accentHex.toUpperCase()}
                        </span>
                      </div>
                      <div className="flex flex-wrap items-center gap-1.5">
                        {FLASH_COLOR_PRESETS.map((c) => (
                          <button
                            key={c.hex}
                            type="button"
                            title={c.label}
                            onClick={() => setAccentHex(c.hex)}
                            className={`flex items-center gap-1 rounded border px-1.5 py-1 text-[10px] ${
                              accentHex.toUpperCase() === c.hex.toUpperCase()
                                ? "border-sky-400 bg-sky-500/20 text-white"
                                : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:border-zinc-700"
                            }`}
                          >
                            <span
                              className="h-2.5 w-2.5 rounded-full border border-white/30"
                              style={{ backgroundColor: c.hex }}
                            />
                            {c.label.split(" ")[0]}
                          </button>
                        ))}
                        <input
                          type="color"
                          value={accentHex}
                          onChange={(e) => setAccentHex(e.target.value)}
                          title="Pick custom flashlight color"
                          className="h-6 w-7 cursor-pointer rounded border border-zinc-700 bg-zinc-950 p-0.5"
                        />
                      </div>
                    </div>

                    {/* Intensity & Bloom Softness */}
                    <div className="grid grid-cols-2 gap-2.5">
                      <label className="space-y-1">
                        <div className="flex justify-between text-[11px] text-zinc-300">
                          <span>Brightness</span>
                          <span className="font-mono text-sky-300">
                            {Math.round(flashIntensity * 100)}%
                          </span>
                        </div>
                        <input
                          type="range"
                          min={0.5}
                          max={1.5}
                          step={0.05}
                          value={flashIntensity}
                          onChange={(e) => setFlashIntensity(Number(e.target.value))}
                          className="w-full"
                        />
                      </label>
                      <label className="space-y-1">
                        <div className="flex justify-between text-[11px] text-zinc-300">
                          <span>Glow Spread</span>
                          <span className="font-mono text-sky-300">
                            {Math.round(flashSoftness * 100)}%
                          </span>
                        </div>
                        <input
                          type="range"
                          min={0.2}
                          max={1.0}
                          step={0.05}
                          value={flashSoftness}
                          onChange={(e) => setFlashSoftness(Number(e.target.value))}
                          className="w-full"
                        />
                      </label>
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-2 gap-2.5">
                  <label className="space-y-1">
                    <div className="flex justify-between text-zinc-300">
                      <span>Duration</span>
                      <span className="font-mono text-amber-300">
                        {overlayDurationSec.toFixed(2)}s
                      </span>
                    </div>
                    <input
                      type="range"
                      min={0.25}
                      max={1.0}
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
                    <option value="flash_lens_flare">Lens Flare Flash (Real SFX)</option>
                    <option value="flash_swoosh">Clean Fast Swoosh (Real SFX)</option>
                    <option value="flash_wind">Cinematic Wind Swoosh (Real SFX)</option>
                    <option value="flash_synth">Flash Shimmer + Impact (Synth)</option>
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

      {/* Right: Smart Cut / Cross-Track Clip Trigger Picker & Resolve Dispatch */}
      <section className="space-y-4 lg:col-span-7">
        <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="flex items-center gap-2 text-sm font-semibold text-white">
              <Film className="h-4 w-4 text-amber-400" />
              Trigger Points ({selectedCutIndices.length}/{cuts.length} selected)
            </h3>

            <div className="flex flex-wrap items-center gap-2 text-xs">
              <select
                value={detectionMode}
                onChange={(e) => setDetectionMode(e.target.value as CutDetectionMode)}
                className="rounded border border-sky-500/40 bg-zinc-950 px-2 py-1 text-sky-200"
                title="Choose how transitions are triggered on the scanned track"
              >
                <option value="clip_starts">Clip Starts (Track In)</option>
                <option value="clip_both">Clip Starts &amp; Ends (In + Out)</option>
                <option value="clip_ends">Clip Ends (Track Out)</option>
                <option value="adjacent_cuts">Adjacent Cuts (Same Track)</option>
              </select>
              <span className="text-zinc-400">Track:</span>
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
                title="Refresh trigger points from Resolve"
              >
                <RefreshCw className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          {detectionMode !== "adjacent_cuts" && (
            <div className="rounded-lg border border-sky-500/20 bg-sky-500/5 px-3 py-2 text-[11px] text-sky-200/90">
              Cross-track mode: triggers a flash overlay on{" "}
              <span className="font-semibold text-white">V{overlayVideoTrack}</span> + SFX on{" "}
              <span className="font-semibold text-white">A{overlayAudioTrack}</span> whenever a clip
              on <span className="font-semibold text-white">V{sourceVideoTrack}</span>{" "}
              {detectionMode === "clip_starts"
                ? "enters the timeline."
                : detectionMode === "clip_ends"
                  ? "exits the timeline."
                  : "enters or exits the timeline."}
            </div>
          )}

          {/* Smart Auto-Pick Bar */}
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-zinc-800 bg-zinc-950/60 p-2.5 text-xs">
            <Sparkles className="h-3.5 w-3.5 text-amber-400" />
            <select
              value={autoMode}
              onChange={(e) => setAutoMode(e.target.value as TransitionAutoMode)}
              className="rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-zinc-200"
            >
              <option value="all_spaced">Smart Spaced</option>
              <option value="broll_edges">B-Roll / Clip Changes</option>
              <option value="every_2nd">Every 2nd Point</option>
              <option value="every_3rd">Every 3rd Point</option>
            </select>
            <label className="flex items-center gap-1.5 text-zinc-400">
              Min Gap:
              <input
                type="number"
                min={0.5}
                max={30}
                step={0.5}
                value={minSpacingSec}
                onChange={(e) => setMinSpacingSec(Number(e.target.value) || 4)}
                className="w-16 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 font-mono text-zinc-200"
              />
              s
            </label>
            <div className="ml-auto flex items-center gap-1.5">
              <button
                type="button"
                disabled={cuts.length === 0}
                onClick={() => setSelectedCutIndices(cuts.map((c) => c.cut_index))}
                className="rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-300 hover:bg-zinc-800 disabled:opacity-40"
              >
                All
              </button>
              <button
                type="button"
                disabled={selectedCutIndices.length === 0}
                onClick={() => setSelectedCutIndices([])}
                className="rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-300 hover:bg-zinc-800 disabled:opacity-40"
              >
                Clear
              </button>
              <button
                type="button"
                disabled={cuts.length === 0}
                onClick={handleAutoPick}
                className="inline-flex items-center gap-1 rounded-md bg-amber-500/20 px-2.5 py-1 font-medium text-amber-200 hover:bg-amber-500/30 disabled:opacity-40"
              >
                <Zap className="h-3 w-3" /> Auto-Pick
              </button>
            </div>
          </div>

          {/* Cut / Trigger List */}
          <div className="max-h-64 space-y-1.5 overflow-y-auto pr-1">
            {cuts.length === 0 ? (
              <p className="py-6 text-center text-xs text-zinc-500">
                {bridgeConnected
                  ? detectionMode === "adjacent_cuts"
                    ? `No adjacent cut seams found on Track V${sourceVideoTrack}. Switch to "Clip Starts (Track In)" if clips have gaps between them, or place directly at the Playhead.`
                    : `No clips found on Track V${sourceVideoTrack}. Pick the track holding your macOS screen recordings (e.g. V1 or V2), or place directly at the Playhead.`
                  : "Connect DaVinci Resolve bridge (Workspace → Scripts → SilenceCut) to scan tracks, or render a standalone Overlay .mov below."}
              </p>
            ) : (
              cuts.map((c) => {
                const checked = selectedCutIndices.includes(c.cut_index);
                const badge =
                  c.edge_kind === "clip_start"
                    ? { text: "IN", cls: "bg-sky-500/20 text-sky-300" }
                    : c.edge_kind === "clip_end"
                      ? { text: "OUT", cls: "bg-purple-500/20 text-purple-300" }
                      : c.has_handles
                        ? { text: "Handles OK", cls: "bg-emerald-500/15 text-emerald-300" }
                        : { text: "0 Handles (Alpha)", cls: "bg-amber-500/15 text-amber-300" };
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
                    <span className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium ${badge.cls}`}>
                      {badge.text}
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
              Apply to {selectedCutIndices.length} Selected Point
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
