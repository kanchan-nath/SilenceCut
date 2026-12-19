import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ChevronDown,
  ChevronUp,
  Code2,
  Crosshair,
  Film,
  Layers,
  Pause,
  Play,
  RefreshCw,
  Sparkles,
  Trash2,
  ZoomIn,
} from "lucide-react";
import {
  applyDynamicZoom,
  fetchDynamicZoomContext,
  fetchDynamicZoomPresets,
  previewDynamicZoomCurve,
  removeDynamicZoom,
  type DynamicZoomContextResponse,
  type DynamicZoomParams,
  type DynamicZoomPresetInfo,
  type DynamicZoomScope,
  type ZoomEasing,
  type ZoomEdgeMode,
  type ZoomPattern,
} from "../dynamicZoomApi";
import { useWorkflowStepBinding } from "../workflowContext";

interface DynamicZoomPanelProps {
  fps: number;
  bridgeConnected: boolean;
  busyLabel: string | null;
  onBusyChange: (label: string | null) => void;
  onError: (msg: string | null) => void;
  onSuccess: (msg: string | null) => void;
  onRefreshHealth: () => void;
  onApplied?: () => void;
}

const DEFAULT_PARAMS: DynamicZoomParams = {
  preset_id: "creator_hold_zoom",
  pattern: "hold_zoom_hold",
  easing: "smootherstep",
  min_zoom: 1.0,
  max_zoom: 1.08,
  hold_out_sec: 2.0,
  zoom_in_sec: 1.6,
  hold_in_sec: 1.2,
  zoom_out_sec: 1.6,
  cycle_sec: 6.4,
  start_delay_sec: 0.0,
  center_x: 0.5,
  center_y: 0.54,
  edge_mode: "Duplicate",
};

function applyEasingJs(u: number, easing: ZoomEasing): number {
  const x = Math.max(0, Math.min(1, u));
  if (easing === "smootherstep") {
    return x * x * x * (x * (x * 6 - 15) + 10);
  }
  if (easing === "cosine") {
    return 0.5 - 0.5 * Math.cos(Math.PI * x);
  }
  return x * x * (3 - 2 * x);
}

function getCycleSecJs(p: DynamicZoomParams): number {
  if (p.pattern === "continuous_breathe") {
    return Math.max(1.5, p.cycle_sec);
  }
  return Math.max(
    0.5,
    Math.max(0, p.hold_out_sec) +
      Math.max(0.25, p.zoom_in_sec) +
      Math.max(0, p.hold_in_sec) +
      Math.max(0.25, p.zoom_out_sec)
  );
}

function evaluateZoomJs(
  tSec: number,
  params: DynamicZoomParams
): { zoom: number; phase: string } {
  const delta = Math.max(0, params.max_zoom - params.min_zoom);
  if (tSec < params.start_delay_sec) {
    return { zoom: params.min_zoom, phase: "delay" };
  }
  const t = Math.max(0, tSec - params.start_delay_sec);
  const period = getCycleSecJs(params);
  const p = t - Math.floor(t / period) * period;

  if (params.pattern === "continuous_breathe") {
    const half = period * 0.5;
    if (p < half) {
      return {
        zoom: params.min_zoom + delta * applyEasingJs(p / half, params.easing),
        phase: "zoom_in",
      };
    }
    return {
      zoom: params.min_zoom + delta * (1 - applyEasingJs((p - half) / half, params.easing)),
      phase: "zoom_out",
    };
  }

  const t1 = Math.max(0, params.hold_out_sec);
  const zIn = Math.max(0.25, params.zoom_in_sec);
  const t2 = t1 + zIn;
  const t3 = t2 + Math.max(0, params.hold_in_sec);
  const zOut = Math.max(0.25, params.zoom_out_sec);

  if (p < t1) return { zoom: params.min_zoom, phase: "hold_out" };
  if (p < t2) {
    return {
      zoom: params.min_zoom + delta * applyEasingJs((p - t1) / zIn, params.easing),
      phase: "zoom_in",
    };
  }
  if (p < t3) return { zoom: params.max_zoom, phase: "hold_in" };
  return {
    zoom: params.min_zoom + delta * (1 - applyEasingJs((p - t3) / zOut, params.easing)),
    phase: "zoom_out",
  };
}

function phaseBadge(phase: string): { label: string; cls: string } {
  switch (phase) {
    case "zoom_in":
      return {
        label: "Smooth Zoom In",
        cls: "border-amber-400/45 bg-amber-500/15 text-amber-200",
      };
    case "hold_in":
      return {
        label: "Hold Zoomed",
        cls: "border-purple-400/45 bg-purple-500/15 text-purple-200",
      };
    case "zoom_out":
      return {
        label: "Smooth Zoom Out",
        cls: "border-sky-400/45 bg-sky-500/15 text-sky-200",
      };
    case "delay":
      return {
        label: "Start Delay",
        cls: "border-zinc-700 bg-zinc-900 text-zinc-300",
      };
    default:
      return {
        label: "Hold Base",
        cls: "border-emerald-400/40 bg-emerald-500/12 text-emerald-200",
      };
  }
}

function formatSec(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = sec - m * 60;
  return `${String(m).padStart(2, "0")}:${s.toFixed(1).padStart(4, "0")}`;
}

export function DynamicZoomPanel({
  fps,
  bridgeConnected,
  busyLabel,
  onBusyChange,
  onError,
  onSuccess,
  onRefreshHealth,
  onApplied,
}: DynamicZoomPanelProps) {
  const [presets, setPresets] = useState<DynamicZoomPresetInfo[]>([]);
  const [params, setParams] = useState<DynamicZoomParams>(DEFAULT_PARAMS);
  const [trackIndex, setTrackIndex] = useState<number>(1);
  const [scope, setScope] = useState<DynamicZoomScope>("marked_range");
  const [selectedClipIndices, setSelectedClipIndices] = useState<number[]>([]);

  const workflowHydratedRef = useRef(false);

  useWorkflowStepBinding("dynamic_zoom", {
    getConfig: () => ({
      track_index: trackIndex,
      scope,
      clip_indices: selectedClipIndices,
      params: { ...params },
    }),
    loadConfig: (cfg) => {
      workflowHydratedRef.current = true;
      if (typeof cfg.track_index === "number") setTrackIndex(cfg.track_index);
      if (
        cfg.scope === "marked_range" ||
        cfg.scope === "selected_clips" ||
        cfg.scope === "entire_track"
      ) {
        setScope(cfg.scope);
      }
      if (Array.isArray(cfg.clip_indices)) {
        setSelectedClipIndices(cfg.clip_indices.filter((n): n is number => typeof n === "number"));
      }
      if (cfg.params && typeof cfg.params === "object") {
        setParams((prev) => ({ ...prev, ...(cfg.params as Partial<DynamicZoomParams>) }));
      }
    },
    getSummary: () =>
      `V${trackIndex} · ${params.pattern === "continuous_breathe" ? "Subtle Breathe" : params.preset_id} (${params.min_zoom.toFixed(2)}×→${params.max_zoom.toFixed(2)}×, delay ${params.start_delay_sec.toFixed(1)}s)`,
    getTrackIndex: () => trackIndex,
  });
  const [context, setContext] = useState<DynamicZoomContextResponse | null>(null);
  const [fusionExpr, setFusionExpr] = useState<string>("");
  const [showExpr, setShowExpr] = useState(false);

  // Live 60fps preview animation state
  const [isPlaying, setIsPlaying] = useState(true);
  const [playTimeSec, setPlayTimeSec] = useState(0);
  const rafRef = useRef<number | null>(null);
  const lastTsRef = useRef<number | null>(null);

  const cycleSec = useMemo(() => getCycleSecJs(params), [params]);
  const graphDurationSec = useMemo(
    () => Math.max(cycleSec * 2 + params.start_delay_sec, 6.0),
    [cycleSec, params.start_delay_sec]
  );

  // Load presets on mount
  useEffect(() => {
    fetchDynamicZoomPresets()
      .then((list) => setPresets(list))
      .catch(() => {
        // Fallback silently to default params
      });
  }, []);

  const loadContext = useCallback(async () => {
    try {
      const ctx = await fetchDynamicZoomContext(trackIndex);
      setContext(ctx);
      if (workflowHydratedRef.current) return;
      if (ctx.has_mark_in_out) {
        setSelectedClipIndices(
          ctx.clips.filter((c) => c.in_marked_range).map((c) => c.clip_index)
        );
      } else {
        setSelectedClipIndices(ctx.clips.map((c) => c.clip_index));
      }
    } catch {
      // Ignore transient bridge errors
    }
  }, [trackIndex]);

  const toggleClipIndex = (idx: number) => {
    setSelectedClipIndices((prev) =>
      prev.includes(idx) ? prev.filter((item) => item !== idx) : [...prev, idx]
    );
  };

  useEffect(() => {
    loadContext();
  }, [loadContext, bridgeConnected]);

  // Fetch exact Fusion expression from backend whenever params or fps change
  useEffect(() => {
    let active = true;
    const timer = window.setTimeout(() => {
      previewDynamicZoomCurve(params, fps, graphDurationSec, 96)
        .then((res) => {
          if (active) setFusionExpr(res.fusion_expression);
        })
        .catch(() => {
          // Ignore preview error
        });
    }, 120);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [params, fps, graphDurationSec]);

  // Smooth 60fps live animation loop
  useEffect(() => {
    if (!isPlaying) {
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
      lastTsRef.current = null;
      return;
    }
    const tick = (now: number) => {
      if (lastTsRef.current !== null) {
        const dt = Math.min(0.1, (now - lastTsRef.current) / 1000);
        setPlayTimeSec((prev) => {
          const next = prev + dt;
          return next >= graphDurationSec ? next - graphDurationSec : next;
        });
      }
      lastTsRef.current = now;
      rafRef.current = requestAnimationFrame(tick);
    };
    rafRef.current = requestAnimationFrame(tick);
    return () => {
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    };
  }, [isPlaying, graphDurationSec]);

  const liveSample = useMemo(
    () => evaluateZoomJs(playTimeSec, params),
    [playTimeSec, params]
  );
  const badge = phaseBadge(liveSample.phase);

  // Build smooth SVG polyline path for 2 full cycles
  const svgCurve = useMemo(() => {
    const W = 600;
    const H = 140;
    const padX = 12;
    const padY = 16;
    const usableW = W - padX * 2;
    const usableH = H - padY * 2;
    const minY = Math.max(0.98, params.min_zoom - 0.01);
    const maxY = Math.max(params.max_zoom + 0.015, minY + 0.04);
    const steps = 140;

    const coords: string[] = [];
    for (let i = 0; i <= steps; i++) {
      const t = (graphDurationSec * i) / steps;
      const { zoom } = evaluateZoomJs(t, params);
      const x = padX + (t / graphDurationSec) * usableW;
      const y = padY + (1 - (zoom - minY) / (maxY - minY)) * usableH;
      coords.push(`${x.toFixed(1)},${y.toFixed(1)}`);
    }

    const playX = padX + (playTimeSec / graphDurationSec) * usableW;
    const playY =
      padY + (1 - (liveSample.zoom - minY) / (maxY - minY)) * usableH;

    const areaPath = `M ${coords[0]} L ${coords.join(" L ")} L ${(padX + usableW).toFixed(1)},${(H - padY).toFixed(1)} L ${padX.toFixed(1)},${(H - padY).toFixed(1)} Z`;

    return {
      W,
      H,
      padX,
      padY,
      usableW,
      usableH,
      linePoints: coords.join(" "),
      areaPath,
      playX,
      playY,
    };
  }, [params, graphDurationSec, playTimeSec, liveSample.zoom]);

  const handleSelectPreset = (preset: DynamicZoomPresetInfo) => {
    setParams({ ...preset.params });
    setPlayTimeSec(0);
  };

  const handlePreviewClick = (e: React.MouseEvent<HTMLDivElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    const relX = Math.max(0.2, Math.min(0.8, (e.clientX - rect.left) / rect.width));
    // Fusion Y=0 is bottom, Y=1 is top
    const relY = Math.max(
      0.2,
      Math.min(0.8, 1 - (e.clientY - rect.top) / rect.height)
    );
    setParams((p) => ({
      ...p,
      preset_id: "custom",
      center_x: Number(relX.toFixed(2)),
      center_y: Number(relY.toFixed(2)),
    }));
  };

  const handleApply = async () => {
    onError(null);
    onSuccess(null);
    if (scope === "selected_clips" && selectedClipIndices.length === 0) {
      onError("Select at least one clip on the right, or switch Apply Scope.");
      return;
    }
    const scopeDesc =
      scope === "marked_range"
        ? `Mark In/Out on Track V${trackIndex}`
        : scope === "selected_clips"
        ? `${selectedClipIndices.length} selected clip(s) on Track V${trackIndex}`
        : `entire Track V${trackIndex}`;
    onBusyChange(`Applying smooth Dynamic Zoom to ${scopeDesc}...`);
    try {
      const res = await applyDynamicZoom({
        track_index: trackIndex,
        scope,
        clip_indices: scope === "selected_clips" ? selectedClipIndices : [],
        use_mark_in_out: scope === "marked_range",
        mark_in_sec: context?.mark_in_sec ?? null,
        mark_out_sec: context?.mark_out_sec ?? null,
        timeline_fps: context?.timeline_fps || fps,
        params,
      });
      onSuccess(res.message);
      setFusionExpr(res.fusion_expression);
      onApplied?.();
      await loadContext();
      onRefreshHealth();
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleRemove = async () => {
    onError(null);
    onSuccess(null);
    onBusyChange(`Removing Dynamic Zoom from Track V${trackIndex}...`);
    try {
      const res = await removeDynamicZoom({
        track_index: trackIndex,
        scope,
        clip_indices: scope === "selected_clips" ? selectedClipIndices : [],
        use_mark_in_out: scope === "marked_range",
        mark_in_sec: context?.mark_in_sec ?? null,
        mark_out_sec: context?.mark_out_sec ?? null,
      });
      onSuccess(res.message);
      await loadContext();
      onRefreshHealth();
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const activeZoomCount = context?.clips.filter((c) => c.has_dynamic_zoom).length ?? 0;

  // CSS transform-origin uses Y=0 at top, Fusion uses Y=0 at bottom
  const cssOriginX = `${(params.center_x * 100).toFixed(1)}%`;
  const cssOriginY = `${((1 - params.center_y) * 100).toFixed(1)}%`;

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      {/* Left Column: Controls */}
      <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-5">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
              <ZoomIn className="h-4 w-4 text-amber-400" />
              Dynamic Zoom (Compound / Track)
            </h2>
            <p className="mt-0.5 text-[11px] text-zinc-400">
              Native Fusion math curve · 0 MB disk · persists in Resolve project
            </p>
          </div>
          <button
            type="button"
            onClick={loadContext}
            title="Refresh video track clips from Resolve"
            className="rounded-lg border border-zinc-800 bg-zinc-950 p-1.5 text-zinc-400 hover:bg-zinc-800 hover:text-zinc-200"
          >
            <RefreshCw className="h-3.5 w-3.5" />
          </button>
        </div>

        {/* Track & Mark In/Out Scope Selector */}
        <div className="space-y-2.5 rounded-xl border border-zinc-800 bg-zinc-950/70 p-3 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="flex items-center gap-1.5 font-medium text-zinc-200">
              <Layers className="h-3.5 w-3.5 text-amber-400" />
              Target Track &amp; Mark In/Out Scope
            </span>
            {context?.has_mark_in_out && context.mark_in_sec != null && context.mark_out_sec != null ? (
              <span className="rounded-full border border-emerald-500/35 bg-emerald-500/15 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
                Mark In/Out: {formatSec(context.mark_in_sec)} → {formatSec(context.mark_out_sec)}
              </span>
            ) : (
              <span className="text-[10px] text-zinc-500">
                No Mark In/Out set in Resolve (press I &amp; O)
              </span>
            )}
          </div>
          <div className="grid grid-cols-2 gap-2">
            <label className="space-y-1">
              <span className="text-[11px] text-zinc-400">Target Video Track</span>
              <select
                value={trackIndex}
                onChange={(e) => setTrackIndex(Number(e.target.value))}
                className="w-full rounded-lg border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-zinc-100"
              >
                {Array.from(
                  { length: Math.max(4, context?.video_track_count ?? 4) },
                  (_, i) => i + 1
                ).map((idx) => (
                  <option key={idx} value={idx}>
                    Track V{idx}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1">
              <span className="text-[11px] text-zinc-400">Apply Scope</span>
              <select
                value={scope}
                onChange={(e) => setScope(e.target.value as DynamicZoomScope)}
                className="w-full rounded-lg border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-zinc-100"
              >
                <option value="marked_range">Mark In/Out Range (Recommended)</option>
                <option value="selected_clips">
                  Checked Clips ({selectedClipIndices.length})
                </option>
                <option value="entire_track">Entire Track V{trackIndex}</option>
              </select>
            </label>
          </div>
          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-zinc-400">
            <span>
              {context?.connected
                ? `${context.clips.length} clip(s) · ${context.total_duration_sec.toFixed(1)}s total`
                : "Connect Resolve bridge to inspect track"}
            </span>
            {activeZoomCount > 0 && (
              <span className="rounded-full border border-emerald-500/35 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
                Active on {activeZoomCount} clip(s)
              </span>
            )}
          </div>
        </div>

        {/* Presets */}
        <div className="space-y-1.5">
          <div className="text-xs font-medium text-zinc-300">Zoom Presets</div>
          <div className="grid grid-cols-2 gap-2">
            {presets.map((preset) => {
              const selected = params.preset_id === preset.id;
              return (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => handleSelectPreset(preset)}
                  className={`flex flex-col items-start rounded-xl border p-2.5 text-left transition ${
                    selected
                      ? "border-amber-400/75 bg-amber-500/15 text-amber-100"
                      : "border-zinc-800 bg-zinc-950/60 text-zinc-300 hover:border-zinc-700"
                  }`}
                >
                  <span className="text-xs font-semibold">{preset.name}</span>
                  <span className="mt-0.5 text-[10px] text-zinc-400">
                    {preset.tagline}
                  </span>
                </button>
              );
            })}
          </div>
        </div>

        {/* Pattern & Easing Curve Selectors */}
        <div className="grid grid-cols-2 gap-2.5 text-xs">
          <label className="space-y-1">
            <span className="text-zinc-400">Animation Pattern</span>
            <select
              value={params.pattern}
              onChange={(e) =>
                setParams((p) => ({
                  ...p,
                  preset_id: "custom",
                  pattern: e.target.value as ZoomPattern,
                }))
              }
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200"
            >
              <option value="hold_zoom_hold">Hold → In → Hold → Out</option>
              <option value="continuous_breathe">Continuous Breathe</option>
              <option value="punch_ease">Punch In &amp; Glide Out</option>
            </select>
          </label>
          <label className="space-y-1">
            <span className="text-zinc-400">Smoothness Curve</span>
            <select
              value={params.easing}
              onChange={(e) =>
                setParams((p) => ({
                  ...p,
                  preset_id: "custom",
                  easing: e.target.value as ZoomEasing,
                }))
              }
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200"
            >
              <option value="smootherstep">Smootherstep (Perlin C²)</option>
              <option value="cosine">Raised Cosine (C²)</option>
              <option value="smoothstep">Cubic Smoothstep</option>
            </select>
          </label>
        </div>

        {/* Zoom Bounds Sliders */}
        <div className="space-y-3 border-t border-zinc-800/80 pt-3 text-xs">
          <div className="grid grid-cols-2 gap-3">
            <label className="block space-y-1">
              <div className="flex justify-between text-zinc-300">
                <span>Base Zoom</span>
                <span className="font-mono text-amber-400">
                  {params.min_zoom.toFixed(2)}×
                </span>
              </div>
              <input
                type="range"
                min={1.0}
                max={1.1}
                step={0.01}
                value={params.min_zoom}
                onChange={(e) => {
                  const v = Number(e.target.value);
                  setParams((p) => ({
                    ...p,
                    preset_id: "custom",
                    min_zoom: v,
                    max_zoom: Math.max(p.max_zoom, Number((v + 0.02).toFixed(2))),
                  }));
                }}
                className="w-full"
              />
            </label>

            <label className="block space-y-1">
              <div className="flex justify-between text-zinc-300">
                <span>Max Zoom</span>
                <span className="font-mono text-amber-400">
                  {params.max_zoom.toFixed(2)}×
                </span>
              </div>
              <input
                type="range"
                min={1.02}
                max={1.2}
                step={0.01}
                value={params.max_zoom}
                onChange={(e) => {
                  const v = Number(e.target.value);
                  setParams((p) => ({
                    ...p,
                    preset_id: "custom",
                    max_zoom: Math.max(v, Number((p.min_zoom + 0.02).toFixed(2))),
                  }));
                }}
                className="w-full"
              />
            </label>
          </div>

          {/* Phase Timing Sliders */}
          {params.pattern === "continuous_breathe" ? (
            <label className="block space-y-1">
              <div className="flex justify-between text-zinc-300">
                <span>Full Breathe Cycle (In + Out)</span>
                <span className="font-mono text-amber-400">
                  {params.cycle_sec.toFixed(1)}s
                </span>
              </div>
              <input
                type="range"
                min={2.0}
                max={20.0}
                step={0.5}
                value={params.cycle_sec}
                onChange={(e) =>
                  setParams((p) => ({
                    ...p,
                    preset_id: "custom",
                    cycle_sec: Number(e.target.value),
                  }))
                }
                className="w-full"
              />
            </label>
          ) : (
            <div className="grid grid-cols-2 gap-3">
              <label className="block space-y-1">
                <div className="flex justify-between text-zinc-300">
                  <span>Hold Base</span>
                  <span className="font-mono text-emerald-300">
                    {params.hold_out_sec.toFixed(1)}s
                  </span>
                </div>
                <input
                  type="range"
                  min={0.0}
                  max={8.0}
                  step={0.2}
                  value={params.hold_out_sec}
                  onChange={(e) =>
                    setParams((p) => ({
                      ...p,
                      preset_id: "custom",
                      hold_out_sec: Number(e.target.value),
                    }))
                  }
                  className="w-full"
                />
              </label>

              <label className="block space-y-1">
                <div className="flex justify-between text-zinc-300">
                  <span>Zoom In</span>
                  <span className="font-mono text-amber-300">
                    {params.zoom_in_sec.toFixed(1)}s
                  </span>
                </div>
                <input
                  type="range"
                  min={0.4}
                  max={6.0}
                  step={0.1}
                  value={params.zoom_in_sec}
                  onChange={(e) =>
                    setParams((p) => ({
                      ...p,
                      preset_id: "custom",
                      zoom_in_sec: Number(e.target.value),
                    }))
                  }
                  className="w-full"
                />
              </label>

              <label className="block space-y-1">
                <div className="flex justify-between text-zinc-300">
                  <span>Hold Zoomed</span>
                  <span className="font-mono text-purple-300">
                    {params.hold_in_sec.toFixed(1)}s
                  </span>
                </div>
                <input
                  type="range"
                  min={0.0}
                  max={8.0}
                  step={0.2}
                  value={params.hold_in_sec}
                  onChange={(e) =>
                    setParams((p) => ({
                      ...p,
                      preset_id: "custom",
                      hold_in_sec: Number(e.target.value),
                    }))
                  }
                  className="w-full"
                />
              </label>

              <label className="block space-y-1">
                <div className="flex justify-between text-zinc-300">
                  <span>Zoom Out</span>
                  <span className="font-mono text-sky-300">
                    {params.zoom_out_sec.toFixed(1)}s
                  </span>
                </div>
                <input
                  type="range"
                  min={0.4}
                  max={6.0}
                  step={0.1}
                  value={params.zoom_out_sec}
                  onChange={(e) =>
                    setParams((p) => ({
                      ...p,
                      preset_id: "custom",
                      zoom_out_sec: Number(e.target.value),
                    }))
                  }
                  className="w-full"
                />
              </label>
            </div>
          )}

          {/* Start Delay & Edge Mode */}
          <div className="grid grid-cols-2 gap-3 pt-1">
            <label className="block space-y-1">
              <div className="flex justify-between text-zinc-400">
                <span>Start Delay</span>
                <span className="font-mono text-zinc-200">
                  {params.start_delay_sec.toFixed(1)}s
                </span>
              </div>
              <input
                type="range"
                min={0.0}
                max={10.0}
                step={0.5}
                value={params.start_delay_sec}
                onChange={(e) =>
                  setParams((p) => ({
                    ...p,
                    preset_id: "custom",
                    start_delay_sec: Number(e.target.value),
                  }))
                }
                className="w-full"
              />
            </label>

            <label className="block space-y-1">
              <span className="text-zinc-400">Edge Handling</span>
              <select
                value={params.edge_mode}
                onChange={(e) =>
                  setParams((p) => ({
                    ...p,
                    edge_mode: e.target.value as ZoomEdgeMode,
                  }))
                }
                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2 py-1 text-zinc-200"
              >
                <option value="Duplicate">Duplicate (No Black Edge)</option>
                <option value="Mirror">Mirror</option>
                <option value="Canvas">Canvas</option>
              </select>
            </label>
          </div>
        </div>

        {/* Apply & Remove Buttons */}
        <div className="flex gap-2 pt-1">
          <button
            type="button"
            disabled={!bridgeConnected || Boolean(busyLabel)}
            onClick={handleApply}
            className="flex flex-1 items-center justify-center gap-2 rounded-lg bg-amber-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 transition hover:bg-amber-400 disabled:opacity-45"
          >
            <Sparkles className="h-4 w-4" />
            {scope === "marked_range"
              ? `Apply to Mark In/Out on V${trackIndex}`
              : scope === "selected_clips"
              ? `Apply to ${selectedClipIndices.length} Clip(s) on V${trackIndex}`
              : `Apply to Entire Track V${trackIndex}`}
          </button>
          <button
            type="button"
            disabled={!bridgeConnected || Boolean(busyLabel)}
            onClick={handleRemove}
            title="Remove SilenceCut_DynamicZoom node from all clips on this track"
            className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-red-500/35 bg-red-500/10 px-3 py-2.5 text-xs font-medium text-red-200 transition hover:bg-red-500/20 disabled:opacity-40"
          >
            <Trash2 className="h-4 w-4" />
            Remove
          </button>
        </div>
      </section>

      {/* Right Column: Live 60fps Animated Preview + Smoothness Curve Graph + Track Clips */}
      <section className="space-y-4 lg:col-span-7">
        {/* Live 60fps Framing Preview */}
        <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <h3 className="text-sm font-semibold text-white">
                Live 60fps Smoothness Preview
              </h3>
              <span
                className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${badge.cls}`}
              >
                {badge.label}
              </span>
            </div>
            <div className="flex items-center gap-2 text-xs">
              <span className="font-mono text-amber-300">
                {liveSample.zoom.toFixed(3)}×
              </span>
              <span className="text-zinc-500">·</span>
              <span className="font-mono text-zinc-400">
                {playTimeSec.toFixed(1)}s / {cycleSec.toFixed(1)}s cycle
              </span>
              <button
                type="button"
                onClick={() => setIsPlaying((v) => !v)}
                className="inline-flex items-center gap-1 rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1 text-zinc-200 hover:bg-zinc-800"
              >
                {isPlaying ? (
                  <>
                    <Pause className="h-3 w-3" /> Pause
                  </>
                ) : (
                  <>
                    <Play className="h-3 w-3" /> Play
                  </>
                )}
              </button>
            </div>
          </div>

          {/* 16:9 Interactive Focal Point Canvas */}
          <div
            onClick={handlePreviewClick}
            title="Click anywhere to set the zoom focal point (e.g. your eyes)"
            className="relative aspect-video w-full cursor-crosshair overflow-hidden rounded-xl border border-zinc-800 bg-gradient-to-br from-zinc-900 via-slate-900 to-zinc-950 select-none"
          >
            {/* Animated Facecam Stage */}
            <div
              className="absolute inset-0 will-change-transform"
              style={{
                transform: `scale(${liveSample.zoom})`,
                transformOrigin: `${cssOriginX} ${cssOriginY}`,
              }}
            >
              {/* Subtle studio background depth */}
              <div className="absolute inset-0 bg-[radial-gradient(circle_at_50%_38%,rgba(245,158,11,0.16),transparent_60%)]" />
              {/* Rule-of-thirds grid */}
              <div className="absolute inset-0 grid grid-cols-3 grid-rows-3 opacity-20">
                {Array.from({ length: 9 }).map((_, idx) => (
                  <div key={idx} className="border border-zinc-500/40" />
                ))}
              </div>
              {/* Simulated Desk / Monitor Accent */}
              <div className="absolute bottom-6 left-8 h-14 w-24 rounded-lg border border-sky-400/25 bg-sky-500/10" />
              <div className="absolute top-6 right-8 h-12 w-20 rounded-lg border border-purple-400/25 bg-purple-500/10" />
              {/* Simulated Talking-Head Silhouette */}
              <div className="absolute inset-0 flex flex-col items-center justify-end">
                <div className="mb-1 h-24 w-24 rounded-full border border-amber-400/35 bg-gradient-to-b from-zinc-700/80 to-zinc-800/90 shadow-lg" />
                <div className="h-24 w-56 rounded-t-[60px] border-x border-t border-amber-400/25 bg-gradient-to-b from-zinc-800/90 to-zinc-900" />
              </div>
            </div>

            {/* Static Focal Crosshair Overlay */}
            <div
              className="pointer-events-none absolute -translate-x-1/2 -translate-y-1/2"
              style={{ left: cssOriginX, top: cssOriginY }}
            >
              <div className="flex h-7 w-7 items-center justify-center rounded-full border border-amber-400/80 bg-amber-500/20 text-amber-300 shadow">
                <Crosshair className="h-4 w-4" />
              </div>
            </div>

            <div className="pointer-events-none absolute bottom-2.5 left-3 rounded-md bg-zinc-950/80 px-2 py-1 text-[10px] text-zinc-300 backdrop-blur">
              Click frame to move focal pivot · Pivot ({params.center_x.toFixed(2)},{" "}
              {params.center_y.toFixed(2)})
            </div>
          </div>
        </div>

        {/* Smoothness Animation Curve SVG Plot */}
        <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="mb-2 flex items-center justify-between text-xs">
            <span className="font-semibold text-white">
              Mathematical Animation Curve (2 Cycles)
            </span>
            <span className="font-mono text-[11px] text-zinc-400">
              {params.min_zoom.toFixed(2)}× ↔ {params.max_zoom.toFixed(2)}× ·{" "}
              {params.easing}
            </span>
          </div>

          <svg
            viewBox={`0 0 ${svgCurve.W} ${svgCurve.H}`}
            className="h-36 w-full rounded-lg border border-zinc-800/80 bg-zinc-950/80"
          >
            <defs>
              <linearGradient id="dzFill" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stopColor="#f59e0b" stopOpacity="0.32" />
                <stop offset="100%" stopColor="#f59e0b" stopOpacity="0.02" />
              </linearGradient>
            </defs>
            {/* Horizontal reference lines */}
            <line
              x1={svgCurve.padX}
              y1={svgCurve.padY}
              x2={svgCurve.W - svgCurve.padX}
              y2={svgCurve.padY}
              stroke="#27272a"
              strokeDasharray="4 4"
            />
            <line
              x1={svgCurve.padX}
              y1={svgCurve.H - svgCurve.padY}
              x2={svgCurve.W - svgCurve.padX}
              y2={svgCurve.H - svgCurve.padY}
              stroke="#27272a"
              strokeDasharray="4 4"
            />
            {/* Shaded curve area */}
            <path d={svgCurve.areaPath} fill="url(#dzFill)" />
            {/* Smooth zoom curve line */}
            <polyline
              fill="none"
              stroke="#f59e0b"
              strokeWidth="2.5"
              strokeLinejoin="round"
              strokeLinecap="round"
              points={svgCurve.linePoints}
            />
            {/* Live playhead vertical guide + dot */}
            <line
              x1={svgCurve.playX}
              y1={svgCurve.padY}
              x2={svgCurve.playX}
              y2={svgCurve.H - svgCurve.padY}
              stroke="#fbbf24"
              strokeOpacity="0.45"
              strokeWidth="1"
            />
            <circle
              cx={svgCurve.playX}
              cy={svgCurve.playY}
              r="5"
              fill="#fbbf24"
              stroke="#09090b"
              strokeWidth="2"
            />
          </svg>
        </div>

        {/* Detected Clips on Target Track + Fusion Expression */}
        <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 space-y-3">
          <div className="flex items-center justify-between text-xs">
            <span className="flex items-center gap-1.5 font-semibold text-white">
              <Film className="h-3.5 w-3.5 text-amber-400" />
              Clips on Track V{trackIndex} ({context?.clips.length ?? 0})
            </span>
            <span className="text-[11px] text-zinc-400">
              Works on Compound Clips, Fusion Clips &amp; regular cuts
            </span>
          </div>

          {!context?.connected ? (
            <p className="text-xs text-zinc-500">
              Launch <strong>Workspace → Scripts → SilenceCut</strong> inside DaVinci Resolve
              to inspect Track V{trackIndex}.
            </p>
          ) : context.clips.length === 0 ? (
            <p className="text-xs text-zinc-500">
              No video clips found on Track V{trackIndex}. Merge your facecam cuts into a
              Compound Clip and place it on this track.
            </p>
          ) : (
            <div className="max-h-40 space-y-1.5 overflow-y-auto pr-1 text-xs">
              {context.clips.map((clip) => {
                const checked = selectedClipIndices.includes(clip.clip_index);
                return (
                  <label
                    key={clip.clip_index}
                    className={`flex cursor-pointer items-center justify-between gap-2 rounded-lg border px-3 py-1.5 transition ${
                      checked
                        ? "border-amber-500/40 bg-amber-500/10 text-zinc-100"
                        : "border-zinc-800 bg-zinc-950/70 text-zinc-400 hover:border-zinc-700"
                    }`}
                  >
                    <span className="flex min-w-0 items-center gap-2">
                      <input
                        type="checkbox"
                        checked={checked}
                        onChange={() => {
                          toggleClipIndex(clip.clip_index);
                          if (scope !== "selected_clips") {
                            setScope("selected_clips");
                          }
                        }}
                        className="accent-amber-500"
                      />
                      <span className="truncate font-medium">{clip.name}</span>
                      {clip.in_marked_range && context.has_mark_in_out && (
                        <span className="shrink-0 rounded bg-emerald-500/20 px-1.5 py-0.5 text-[9px] font-medium text-emerald-300">
                          In/Out
                        </span>
                      )}
                    </span>
                    <span className="flex shrink-0 items-center gap-2">
                      <span className="font-mono text-[11px] text-zinc-500">
                        {formatSec(clip.tl_start)} – {formatSec(clip.tl_end)}
                      </span>
                      {clip.has_dynamic_zoom ? (
                        <span className="rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
                          Zoom Active
                        </span>
                      ) : (
                        <span className="rounded-full border border-zinc-700 bg-zinc-900 px-2 py-0.5 text-[10px] text-zinc-400">
                          Ready
                        </span>
                      )}
                    </span>
                  </label>
                );
              })}
            </div>
          )}

          {/* Collapsible Native Fusion Expression Viewer */}
          <div className="border-t border-zinc-800/80 pt-2">
            <button
              type="button"
              onClick={() => setShowExpr((v) => !v)}
              className="flex w-full items-center justify-between text-xs text-zinc-400 hover:text-zinc-200"
            >
              <span className="inline-flex items-center gap-1.5 font-medium">
                <Code2 className="h-3.5 w-3.5 text-sky-400" />
                Native Resolve Fusion Expression (Transform.Size)
              </span>
              {showExpr ? (
                <ChevronUp className="h-3.5 w-3.5" />
              ) : (
                <ChevronDown className="h-3.5 w-3.5" />
              )}
            </button>
            {showExpr && (
              <pre className="mt-2 overflow-x-auto rounded-lg border border-zinc-800 bg-zinc-950 p-2.5 font-mono text-[11px] text-sky-200">
                {fusionExpr || "Calculating Fusion expression..."}
              </pre>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}
