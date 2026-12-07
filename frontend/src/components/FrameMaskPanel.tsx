import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Check,
  Circle,
  Crosshair,
  Frame,
  Hand,
  Layers,
  Loader2,
  Monitor,
  Move,
  Play,
  RefreshCw,
  RotateCcw,
  Sparkles,
  Square,
  Trash2,
  Wand2,
} from "lucide-react";
import {
  applyFrameMask,
  fetchFrameMaskContext,
  fetchFrameMaskPresets,
  fetchFrameMaskPreview,
  removeFrameMask,
  type FrameMaskContextResponse,
  type FrameMaskParams,
  type FrameMaskPresetInfo,
  type FrameMaskPreviewResponse,
  type MaskShapeType,
  type PopAnimationStyle,
  type TargetScope,
} from "../frameMaskApi";

interface FrameMaskPanelProps {
  resolveConnected: boolean;
}

const DEFAULT_PARAMS: FrameMaskParams = {
  preset_id: "circular_facecam",
  shape_type: "circle",
  mask_width: 0.78,
  mask_height: 0.78,
  lock_square: true,
  corner_radius_pct: 100,
  soft_edge: 0.001,
  inner_pan_x: 0,
  inner_pan_y: 0,
  inner_zoom: 1.18,
  pos_x: 0.84,
  pos_y: 0.76,
  outer_scale: 0.34,
  border_enabled: true,
  border_color: "#FFFFFF",
  border_width_px: 6,
  border_opacity: 0.95,
  shadow_enabled: true,
  shadow_opacity: 0.45,
  shadow_blur: 0.035,
  shadow_offset_x: 0,
  shadow_offset_y: 0.015,
  animation_enabled: true,
  animation_style: "pop_scale",
  pop_in_sec: 0.35,
  pop_out_sec: 0.3,
};

const BORDER_SWATCHES = ["#FFFFFF", "#F59E0B", "#38BDF8", "#10B981", "#F43F5E", "#18181B"];

function fmtTime(sec: number): string {
  const s = Math.max(0, sec);
  const mins = Math.floor(s / 60);
  const rem = s - mins * 60;
  return `${String(mins).padStart(2, "0")}:${rem.toFixed(1).padStart(4, "0")}`;
}

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

export function FrameMaskPanel({ resolveConnected }: FrameMaskPanelProps) {
  const [presets, setPresets] = useState<FrameMaskPresetInfo[]>([]);
  const [params, setParams] = useState<FrameMaskParams>(DEFAULT_PARAMS);
  const [trackIndex, setTrackIndex] = useState<number>(2);
  const [bgTrackIndex, setBgTrackIndex] = useState<number>(1);
  const [includeBg, setIncludeBg] = useState<boolean>(true);
  const [scope, setScope] = useState<TargetScope>("marked_range");
  const [selectedClipIndices, setSelectedClipIndices] = useState<number[]>([]);

  const [ctx, setCtx] = useState<FrameMaskContextResponse | null>(null);
  const [preview, setPreview] = useState<FrameMaskPreviewResponse | null>(null);
  const [dragMode, setDragMode] = useState<"position" | "pan_face">("pan_face");

  const [loadingCtx, setLoadingCtx] = useState(false);
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [applying, setApplying] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  // Live pop-in / pop-out animation playback preview state
  const [animPlaying, setAnimPlaying] = useState(false);
  const [animScaleFactor, setAnimScaleFactor] = useState(1.0);
  const animRafRef = useRef<number | null>(null);

  const stageRef = useRef<HTMLDivElement | null>(null);
  const dragStateRef = useRef<{
    active: boolean;
    startX: number;
    startY: number;
    origPosX: number;
    origPosY: number;
    origPanX: number;
    origPanY: number;
  }>({
    active: false,
    startX: 0,
    startY: 0,
    origPosX: 0.84,
    origPosY: 0.76,
    origPanX: 0,
    origPanY: 0,
  });

  useEffect(() => {
    fetchFrameMaskPresets()
      .then((list) => {
        setPresets(list);
      })
      .catch((err) => {
        console.warn("Failed to load Frame & Mask presets:", err);
      });
  }, []);

  const refreshContext = useCallback(
    async (tIdx = trackIndex, bgIdx = bgTrackIndex) => {
      if (!resolveConnected) return;
      setLoadingCtx(true);
      setError(null);
      try {
        const res = await fetchFrameMaskContext(tIdx, bgIdx);
        setCtx(res);
        // Auto-select clips in Mark In/Out if present
        const marked = res.clips.filter((c) => c.in_marked_range).map((c) => c.clip_index);
        setSelectedClipIndices(marked.length > 0 ? marked : res.clips.map((c) => c.clip_index));
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to inspect Resolve timeline.");
      } finally {
        setLoadingCtx(false);
      }
    },
    [resolveConnected, trackIndex, bgTrackIndex]
  );

  useEffect(() => {
    if (resolveConnected) {
      refreshContext(trackIndex, bgTrackIndex);
    }
  }, [resolveConnected, trackIndex, bgTrackIndex, refreshContext]);

  const loadLivePreview = useCallback(async () => {
    if (!resolveConnected) {
      setError("Connect DaVinci Resolve first to pull a live frame from your timeline.");
      return;
    }
    setLoadingPreview(true);
    setError(null);
    try {
      const res = await fetchFrameMaskPreview({
        track_index: trackIndex,
        bg_track_index: includeBg ? bgTrackIndex : 0,
        clip_index:
          scope === "selected_clips" && selectedClipIndices.length > 0
            ? selectedClipIndices[0]
            : null,
        use_mark_in_out: scope === "marked_range",
        include_background: includeBg,
        job_id: preview?.job_id ?? null,
      });
      setPreview(res);
      setStatusMsg(
        `Loaded live frame from "${res.fg_clip_name}" at ${fmtTime(res.sample_time_sec)}${
          res.bg_clip_name ? ` over "${res.bg_clip_name}"` : ""
        }.`
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to extract live preview frame.");
    } finally {
      setLoadingPreview(false);
    }
  }, [resolveConnected, trackIndex, bgTrackIndex, includeBg, scope, selectedClipIndices, preview?.job_id]);

  // Compute exact aspect-corrected geometry matching backend compute_fusion_mask_payload()
  const tlW = preview?.timeline_width ?? ctx?.timeline_width ?? 1920;
  const tlH = preview?.timeline_height ?? ctx?.timeline_height ?? 1080;
  const aspect = tlW / Math.max(1, tlH);

  const activeClipAspect = useMemo(() => {
    const clips = ctx?.clips ?? [];
    const chosen =
      (scope === "selected_clips" && selectedClipIndices.length > 0
        ? clips.find((c) => c.clip_index === selectedClipIndices[0])
        : undefined) ??
      (scope === "marked_range" ? clips.find((c) => c.in_marked_range) : undefined) ??
      clips[0];
    if (chosen?.source_width && chosen?.source_height && chosen.source_height > 0) {
      return chosen.source_width / chosen.source_height;
    }
    return null;
  }, [ctx?.clips, scope, selectedClipIndices]);

  const maskGeo = useMemo(() => {
    let normW = params.mask_width;
    let normH = params.mask_height;
    if (params.shape_type === "circle" || params.lock_square) {
      if (aspect >= 1) {
        normH = clamp(params.mask_height, 0.1, 1.0);
        normW = clamp(normH / aspect, 0.05, 1.0);
      } else {
        normW = clamp(params.mask_width, 0.1, 1.0);
        normH = clamp(normW * aspect, 0.05, 1.0);
      }
    } else if (params.shape_type === "ellipse" || params.shape_type === "pill") {
      if (aspect >= 1) {
        normH = clamp(params.mask_height, 0.1, 1.0);
        normW = clamp(params.mask_width / aspect, 0.05, 1.0);
      } else {
        normW = clamp(params.mask_width, 0.1, 1.0);
        normH = clamp(params.mask_height * aspect, 0.05, 1.0);
      }
    } else if (params.fit_to_source_aspect) {
      const srcAspect = activeClipAspect ?? params.source_aspect_ratio ?? 2560 / 1664;
      const fitW = aspect >= srcAspect ? srcAspect / aspect : 1.0;
      const fitH = aspect >= srcAspect ? 1.0 : aspect / srcAspect;
      normW = clamp(fitW * params.mask_width, 0.1, 1.0);
      normH = clamp(fitH * params.mask_height, 0.1, 1.0);
    }
    const radiusPct =
      params.shape_type === "circle" || params.shape_type === "ellipse" || params.shape_type === "pill"
        ? 100
        : params.corner_radius_pct;
    return { normW, normH, radiusPct };
  }, [
    params.shape_type,
    params.mask_width,
    params.mask_height,
    params.lock_square,
    params.fit_to_source_aspect,
    params.source_aspect_ratio,
    params.corner_radius_pct,
    aspect,
    activeClipAspect,
  ]);

  const applyPreset = (preset: FrameMaskPresetInfo) => {
    setParams({ ...preset.params });
    if (preset.category === "screen") {
      setDragMode("position");
    } else {
      setDragMode("pan_face");
    }
    setStatusMsg(`Loaded preset: ${preset.name}`);
  };

  const updateParam = <K extends keyof FrameMaskParams>(key: K, value: FrameMaskParams[K]) => {
    setParams((prev) => ({ ...prev, preset_id: "custom", [key]: value }));
  };

  const snapPosition = (px: number, py: number) => {
    setParams((prev) => ({ ...prev, pos_x: px, pos_y: py }));
  };

  // Interactive mouse dragging on the live composite preview stage
  const handleStagePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!stageRef.current) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    dragStateRef.current = {
      active: true,
      startX: e.clientX,
      startY: e.clientY,
      origPosX: params.pos_x,
      origPosY: params.pos_y,
      origPanX: params.inner_pan_x,
      origPanY: params.inner_pan_y,
    };
  };

  const handleStagePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!dragStateRef.current.active || !stageRef.current) return;
    const rect = stageRef.current.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;

    const dx = (e.clientX - dragStateRef.current.startX) / rect.width;
    const dy = (e.clientY - dragStateRef.current.startY) / rect.height;

    if (dragMode === "position") {
      setParams((prev) => ({
        ...prev,
        pos_x: Number(clamp(dragStateRef.current.origPosX + dx, 0.05, 0.95).toFixed(3)),
        pos_y: Number(clamp(dragStateRef.current.origPosY + dy, 0.05, 0.95).toFixed(3)),
      }));
    } else {
      // Scale sensitivity inversely by outer_scale so dragging feels 1:1 with cursor inside the PiP bubble
      const sens = 1.0 / Math.max(0.2, params.outer_scale);
      setParams((prev) => ({
        ...prev,
        inner_pan_x: Number(clamp(dragStateRef.current.origPanX + dx * sens, -0.5, 0.5).toFixed(3)),
        inner_pan_y: Number(clamp(dragStateRef.current.origPanY + dy * sens, -0.5, 0.5).toFixed(3)),
      }));
    }
  };

  const handleStagePointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (dragStateRef.current.active) {
      dragStateRef.current.active = false;
      try {
        e.currentTarget.releasePointerCapture(e.pointerId);
      } catch {
        // ignore
      }
    }
  };

  // Play Pop-In -> Hold -> Pop-Out animation right on the live canvas
  const playPopAnimation = () => {
    if (animRafRef.current) cancelAnimationFrame(animRafRef.current);
    setAnimPlaying(true);
    const inMs = Math.max(80, params.pop_in_sec * 1000);
    const holdMs = 700;
    const outMs = Math.max(80, params.pop_out_sec * 1000);
    const totalMs = inMs + holdMs + outMs;
    const startVal = params.animation_style === "smooth_zoom" ? 0.82 : 0.0;
    const t0 = performance.now();

    const ease = (u: number) => u * u * (3 - 2 * u);
    const tick = (now: number) => {
      const dt = now - t0;
      if (dt >= totalMs) {
        setAnimScaleFactor(1.0);
        setAnimPlaying(false);
        return;
      }
      if (dt < inMs) {
        const u = ease(dt / inMs);
        setAnimScaleFactor(startVal + (1.0 - startVal) * u);
      } else if (dt < inMs + holdMs) {
        setAnimScaleFactor(1.0);
      } else {
        const u = ease((dt - inMs - holdMs) / outMs);
        setAnimScaleFactor(1.0 - (1.0 - startVal) * u);
      }
      animRafRef.current = requestAnimationFrame(tick);
    };
    animRafRef.current = requestAnimationFrame(tick);
  };

  useEffect(() => {
    return () => {
      if (animRafRef.current) cancelAnimationFrame(animRafRef.current);
    };
  }, []);

  const handleApply = async () => {
    if (!resolveConnected) {
      setError("DaVinci Resolve bridge is disconnected.");
      return;
    }
    setApplying(true);
    setError(null);
    setStatusMsg(null);
    try {
      const res = await applyFrameMask({
        track_index: trackIndex,
        scope,
        clip_indices: scope === "selected_clips" ? selectedClipIndices : [],
        use_mark_in_out: scope === "marked_range",
        mark_in_sec: ctx?.mark_in_sec ?? null,
        mark_out_sec: ctx?.mark_out_sec ?? null,
        timeline_fps: ctx?.timeline_fps ?? 24.0,
        timeline_width: tlW,
        timeline_height: tlH,
        params,
      });
      setStatusMsg(res.message);
      await refreshContext(trackIndex, bgTrackIndex);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to apply Frame & Mask in Resolve.");
    } finally {
      setApplying(false);
    }
  };

  const handleRemove = async () => {
    if (!resolveConnected) return;
    setRemoving(true);
    setError(null);
    setStatusMsg(null);
    try {
      const res = await removeFrameMask({
        track_index: trackIndex,
        clip_indices: scope === "selected_clips" ? selectedClipIndices : [],
      });
      setStatusMsg(`${res.message} Original unmasked video restored.`);
      await refreshContext(trackIndex, bgTrackIndex);
      if (preview) {
        await loadLivePreview();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to remove Frame & Mask.");
    } finally {
      setRemoving(false);
    }
  };

  const toggleClipIndex = (idx: number) => {
    setScope("selected_clips");
    setSelectedClipIndices((prev) =>
      prev.includes(idx) ? prev.filter((i) => i !== idx) : [...prev, idx]
    );
  };

  const trackOptions = Array.from(
    { length: Math.max(4, ctx?.video_track_count ?? 4) },
    (_, i) => i + 1
  );

  // CSS border-radius string for the live preview box
  const boxWidthPct = maskGeo.normW * 100 * params.outer_scale * animScaleFactor;
  const boxHeightPct = maskGeo.normH * 100 * params.outer_scale * animScaleFactor;
  // True circular corner arc matching DaVinci Resolve Fusion RectangleMask.CornerRadius
  const boxWpx = maskGeo.normW * tlW;
  const boxHpx = maskGeo.normH * tlH;
  const rPx = (maskGeo.radiusPct / 100) * 0.5 * Math.min(boxWpx, boxHpx);
  const rxPct = (rPx / Math.max(1, boxWpx)) * 100;
  const ryPct = (rPx / Math.max(1, boxHpx)) * 100;
  const cssBorderRadius =
    params.shape_type === "circle" || params.shape_type === "ellipse"
      ? "50%"
      : params.shape_type === "pill"
        ? "9999px"
        : `${rxPct.toFixed(2)}% / ${ryPct.toFixed(2)}%`;

  const previewBorderPx = params.border_enabled
    ? Math.max(0, params.border_width_px * params.outer_scale * 0.55)
    : 0;

  const previewShadow = params.shadow_enabled
    ? `${(params.shadow_offset_x * 600).toFixed(1)}px ${(params.shadow_offset_y * 600).toFixed(1)}px ${(
        params.shadow_blur * 900
      ).toFixed(1)}px rgba(0, 0, 0, ${params.shadow_opacity.toFixed(2)})`
    : "none";

  return (
    <div className="space-y-4">
      {/* Top Header + Built-in Presets */}
      <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="flex items-center gap-2 text-base font-semibold text-white">
              <Frame className="h-4 w-4 text-amber-400" />
              Frame &amp; Mask Studio
              <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
                Native Fusion · 0 MB Disk
              </span>
            </h2>
            <p className="text-xs text-zinc-400">
              Shape facecams into circles/ellipses, curve macOS 13&quot; screen recordings, slide
              your face inside the cutout, and place anywhere on your Resolve timeline.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => refreshContext()}
              disabled={!resolveConnected || loadingCtx}
              className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-1.5 text-xs font-medium text-zinc-200 transition hover:border-zinc-500 disabled:opacity-40"
            >
              {loadingCtx ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <RefreshCw className="h-3.5 w-3.5" />
              )}
              Sync Resolve
            </button>
            <button
              type="button"
              onClick={loadLivePreview}
              disabled={!resolveConnected || loadingPreview}
              className="inline-flex items-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 py-1.5 text-xs font-semibold text-amber-300 transition hover:bg-amber-500/25 disabled:opacity-40"
            >
              {loadingPreview ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Sparkles className="h-3.5 w-3.5" />
              )}
              Pull Live Frame
            </button>
          </div>
        </div>

        {/* Built-in Presets Grid */}
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
          {presets.map((preset) => {
            const active = params.preset_id === preset.id;
            const Icon =
              preset.category === "screen"
                ? Monitor
                : preset.params.shape_type === "circle" || preset.params.shape_type === "ellipse"
                  ? Circle
                  : Square;
            return (
              <button
                key={preset.id}
                type="button"
                onClick={() => applyPreset(preset)}
                className={`flex flex-col items-start rounded-lg border p-2.5 text-left transition ${
                  active
                    ? "border-amber-400 bg-amber-500/15 text-amber-200 shadow-[0_0_12px_rgba(245,158,11,0.18)]"
                    : "border-zinc-800 bg-zinc-950/70 text-zinc-300 hover:border-zinc-600"
                }`}
              >
                <div className="flex w-full items-center justify-between gap-1">
                  <Icon className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                  <span className="rounded bg-zinc-900 px-1.5 py-0.5 text-[9px] uppercase tracking-wide text-zinc-400">
                    {preset.category}
                  </span>
                </div>
                <span className="mt-1.5 text-xs font-semibold text-white">{preset.name}</span>
                <span className="mt-0.5 line-clamp-1 text-[10px] text-zinc-400">
                  {preset.tagline}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Main Two-Column Workspace: Left = Live Composite Stage + Target Clips, Right = Controls */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* LEFT COLUMN (7 cols): Live Composite Preview + Track/Mark In-Out Selector */}
        <div className="space-y-4 lg:col-span-7">
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-3">
            {/* Stage Toolbar */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 rounded-lg border border-zinc-800 bg-zinc-950 p-1">
                <button
                  type="button"
                  onClick={() => setDragMode("pan_face")}
                  className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition ${
                    dragMode === "pan_face"
                      ? "bg-amber-500 text-zinc-950"
                      : "text-zinc-400 hover:text-zinc-200"
                  }`}
                >
                  <Hand className="h-3.5 w-3.5" />
                  Slide Face Inside Mask
                </button>
                <button
                  type="button"
                  onClick={() => setDragMode("position")}
                  className={`inline-flex items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium transition ${
                    dragMode === "position"
                      ? "bg-amber-500 text-zinc-950"
                      : "text-zinc-400 hover:text-zinc-200"
                  }`}
                >
                  <Move className="h-3.5 w-3.5" />
                  Move Position on Screen
                </button>
              </div>

              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={playPopAnimation}
                  disabled={!params.animation_enabled || animPlaying}
                  className="inline-flex items-center gap-1 rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1 text-xs text-zinc-200 transition hover:border-zinc-500 disabled:opacity-40"
                >
                  <Play className="h-3 w-3 text-amber-400" />
                  Test Pop
                </button>
                <span className="font-mono text-[11px] text-zinc-400">
                  {tlW}×{tlH}
                </span>
              </div>
            </div>

            {/* Interactive 16:9 Live Composite Preview Stage */}
            <div
              ref={stageRef}
              onPointerDown={handleStagePointerDown}
              onPointerMove={handleStagePointerMove}
              onPointerUp={handleStagePointerUp}
              style={{ aspectRatio: `${tlW} / ${tlH}` }}
              className="relative w-full select-none overflow-hidden rounded-lg border border-zinc-700 bg-zinc-950 cursor-grab active:cursor-grabbing"
            >
              {/* Background Layer (V1 macOS screen recording or studio grid fallback) */}
              {includeBg && preview?.bg_preview_url ? (
                <img
                  src={preview.bg_preview_url}
                  alt="Background Track Preview"
                  draggable={false}
                  className="pointer-events-none absolute inset-0 h-full w-full object-cover"
                />
              ) : (
                <div
                  className="pointer-events-none absolute inset-0"
                  style={{
                    backgroundImage:
                      "radial-gradient(circle at 20% 20%, rgba(56,189,248,0.12), transparent 45%), radial-gradient(circle at 80% 80%, rgba(245,158,11,0.10), transparent 45%), linear-gradient(to right, rgba(255,255,255,0.03) 1px, transparent 1px), linear-gradient(to bottom, rgba(255,255,255,0.03) 1px, transparent 1px)",
                    backgroundSize: "100% 100%, 100% 100%, 24px 24px, 24px 24px",
                  }}
                />
              )}

              {/* Masked Foreground Layer */}
              <div
                style={{
                  position: "absolute",
                  left: `${params.pos_x * 100}%`,
                  top: `${params.pos_y * 100}%`,
                  width: `${boxWidthPct}%`,
                  height: `${boxHeightPct}%`,
                  transform: "translate(-50%, -50%)",
                  borderRadius: cssBorderRadius,
                  boxShadow: previewShadow,
                  overflow: "hidden",
                  outline:
                    previewBorderPx > 0
                      ? `${previewBorderPx.toFixed(1)}px solid ${params.border_color}`
                      : "1px dashed rgba(245,158,11,0.45)",
                  outlineOffset: previewBorderPx > 0 ? `-${(previewBorderPx * 0.5).toFixed(1)}px` : "0px",
                }}
              >
                {preview?.fg_preview_url ? (
                  <img
                    src={preview.fg_preview_url}
                    alt="Foreground Clip Preview"
                    draggable={false}
                    style={{
                      position: "absolute",
                      left: "50%",
                      top: "50%",
                      width: `${(100 / Math.max(0.05, maskGeo.normW)).toFixed(2)}%`,
                      height: `${(100 / Math.max(0.05, maskGeo.normH)).toFixed(2)}%`,
                      maxWidth: "none",
                      objectFit: "contain",
                      transform: `translate(calc(-50% + ${(params.inner_pan_x * 100).toFixed(2)}%), calc(-50% + ${(
                        params.inner_pan_y * 100
                      ).toFixed(2)}%)) scale(${params.inner_zoom.toFixed(3)})`,
                    }}
                  />
                ) : (
                  <div
                    style={{
                      transform: `translate(${(params.inner_pan_x * 100).toFixed(1)}%, ${(
                        params.inner_pan_y * 100
                      ).toFixed(1)}%) scale(${params.inner_zoom.toFixed(2)})`,
                    }}
                    className="flex h-full w-full flex-col items-center justify-center bg-gradient-to-br from-zinc-800 via-zinc-900 to-zinc-950 p-3 text-center"
                  >
                    <Crosshair className="h-6 w-6 text-amber-400/80" />
                    <span className="mt-1 text-[11px] font-medium text-zinc-200">
                      Click &quot;Pull Live Frame&quot;
                    </span>
                    <span className="text-[10px] text-zinc-400">
                      Drag to test {dragMode === "pan_face" ? "face pan" : "screen placement"}
                    </span>
                  </div>
                )}
              </div>

              {/* Subtle HUD hint */}
              <div className="pointer-events-none absolute bottom-2 left-2 rounded-md bg-zinc-950/80 px-2 py-1 text-[10px] text-zinc-300 backdrop-blur-sm">
                {dragMode === "pan_face"
                  ? `Drag to slide video inside shape (Pan X: ${(params.inner_pan_x * 100).toFixed(0)}%, Y: ${(
                      params.inner_pan_y * 100
                    ).toFixed(0)}%)`
                  : `Drag to move on screen (X: ${(params.pos_x * 100).toFixed(0)}%, Y: ${(
                      params.pos_y * 100
                    ).toFixed(0)}%)`}
              </div>
            </div>

            {/* Quick Corner Snap Buttons */}
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="text-zinc-400">Quick Place:</span>
              <div className="flex flex-wrap gap-1.5">
                {[
                  { label: "Bottom-Right", x: 0.84, y: 0.76 },
                  { label: "Bottom-Left", x: 0.16, y: 0.76 },
                  { label: "Top-Right", x: 0.84, y: 0.24 },
                  { label: "Top-Left", x: 0.16, y: 0.24 },
                  { label: "Center", x: 0.5, y: 0.5 },
                ].map((pt) => (
                  <button
                    key={pt.label}
                    type="button"
                    onClick={() => snapPosition(pt.x, pt.y)}
                    className="rounded-md border border-zinc-800 bg-zinc-950 px-2 py-1 text-[11px] text-zinc-300 transition hover:border-amber-500/50 hover:text-amber-200"
                  >
                    {pt.label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          {/* Target Track + Mark In/Out + Clip Selector Card */}
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-xs font-semibold text-white">
                <Layers className="h-4 w-4 text-amber-400" />
                Target Track &amp; Mark In/Out Scope
              </div>

              {ctx?.has_mark_in_out && ctx.mark_in_sec !== null && ctx.mark_out_sec !== null ? (
                <span className="rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-0.5 font-mono text-[11px] text-emerald-300">
                  Mark In/Out: {fmtTime(ctx.mark_in_sec)} → {fmtTime(ctx.mark_out_sec)}
                </span>
              ) : (
                <span className="rounded-full border border-zinc-700 bg-zinc-950 px-2.5 py-0.5 text-[11px] text-zinc-400">
                  No Mark In/Out set in Resolve (press I &amp; O)
                </span>
              )}
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3 text-xs">
              <label className="space-y-1">
                <span className="text-zinc-400">Target Clip Track</span>
                <select
                  value={trackIndex}
                  onChange={(e) => setTrackIndex(Number(e.target.value))}
                  className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200"
                >
                  {trackOptions.map((n) => (
                    <option key={n} value={n}>
                      Track V{n} {n === 2 ? "(Facecam)" : n === 1 ? "(Screen / Base)" : ""}
                    </option>
                  ))}
                </select>
              </label>

              <label className="space-y-1">
                <span className="text-zinc-400">Background Preview Track</span>
                <select
                  value={includeBg ? bgTrackIndex : 0}
                  onChange={(e) => {
                    const v = Number(e.target.value);
                    if (v === 0) {
                      setIncludeBg(false);
                    } else {
                      setIncludeBg(true);
                      setBgTrackIndex(v);
                    }
                  }}
                  className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200"
                >
                  <option value={0}>None (Dark Grid)</option>
                  {trackOptions.map((n) => (
                    <option key={n} value={n}>
                      Track V{n}
                    </option>
                  ))}
                </select>
              </label>

              <label className="space-y-1">
                <span className="text-zinc-400">Apply Scope</span>
                <select
                  value={scope}
                  onChange={(e) => setScope(e.target.value as TargetScope)}
                  className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200"
                >
                  <option value="marked_range">Mark In/Out Range (Recommended)</option>
                  <option value="selected_clips">Checked Clips Below</option>
                  <option value="entire_track">Entire Track V{trackIndex}</option>
                </select>
              </label>
            </div>

            {/* Clip List on Selected Track */}
            {ctx && ctx.clips.length > 0 && (
              <div className="max-h-40 space-y-1 overflow-y-auto rounded-lg border border-zinc-800 bg-zinc-950/70 p-2">
                {ctx.clips.map((clip) => {
                  const checked = selectedClipIndices.includes(clip.clip_index);
                  return (
                    <button
                      key={clip.clip_index}
                      type="button"
                      onClick={() => toggleClipIndex(clip.clip_index)}
                      className={`flex w-full items-center justify-between gap-2 rounded-md px-2.5 py-1.5 text-left text-xs transition ${
                        checked
                          ? "bg-amber-500/15 text-amber-100"
                          : "text-zinc-400 hover:bg-zinc-900 hover:text-zinc-200"
                      }`}
                    >
                      <div className="flex min-w-0 items-center gap-2">
                        <span
                          className={`flex h-4 w-4 shrink-0 items-center justify-center rounded border ${
                            checked
                              ? "border-amber-400 bg-amber-500 text-zinc-950"
                              : "border-zinc-700 bg-zinc-950"
                          }`}
                        >
                          {checked && <Check className="h-3 w-3 stroke-[3]" />}
                        </span>
                        <span className="truncate font-medium">{clip.name}</span>
                        {clip.in_marked_range && ctx.has_mark_in_out && (
                          <span className="rounded bg-emerald-500/20 px-1.5 py-0.5 text-[10px] text-emerald-300">
                            In/Out
                          </span>
                        )}
                        {clip.has_frame_mask && (
                          <span className="rounded bg-sky-500/20 px-1.5 py-0.5 text-[10px] text-sky-300">
                            Masked
                          </span>
                        )}
                      </div>
                      <span className="shrink-0 font-mono text-[11px] text-zinc-400">
                        {fmtTime(clip.tl_start)} – {fmtTime(clip.tl_end)}
                      </span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        </div>

        {/* RIGHT COLUMN (5 cols): Sliders & Controls */}
        <div className="space-y-4 lg:col-span-5">
          {/* 1. Shape & Border Radius Card */}
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-3">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
              1. Shape &amp; Corner Curviness
            </h3>

            <div className="grid grid-cols-4 gap-1.5 text-xs">
              {(
                [
                  { id: "circle", label: "Circle" },
                  { id: "ellipse", label: "Ellipse" },
                  { id: "rounded_rect", label: "Rounded" },
                  { id: "pill", label: "Pill" },
                ] as { id: MaskShapeType; label: string }[]
              ).map((sh) => (
                <button
                  key={sh.id}
                  type="button"
                  onClick={() => {
                    updateParam("shape_type", sh.id);
                    if (sh.id === "circle") {
                      updateParam("lock_square", true);
                      updateParam("corner_radius_pct", 100);
                    } else if (sh.id === "rounded_rect") {
                      updateParam("lock_square", false);
                    }
                  }}
                  className={`rounded-lg border px-2 py-1.5 font-medium transition ${
                    params.shape_type === sh.id
                      ? "border-amber-400 bg-amber-500/15 text-amber-200"
                      : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:border-zinc-600"
                  }`}
                >
                  {sh.label}
                </button>
              ))}
            </div>

            {params.shape_type === "rounded_rect" && (
              <div className="space-y-1.5">
                <div className="flex items-center justify-between text-xs">
                  <span className="text-zinc-300">Corner Radius (Curviness)</span>
                  <span className="font-mono text-amber-300">
                    {params.corner_radius_pct.toFixed(1)}%
                  </span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={100}
                  step={0.5}
                  value={params.corner_radius_pct}
                  onChange={(e) => updateParam("corner_radius_pct", Number(e.target.value))}
                  className="w-full accent-amber-500"
                />
                <div className="flex flex-wrap gap-1.5">
                  {[
                    { label: "Sharp 0%", val: 0 },
                    { label: 'MacBook 13.6" 5.5%', val: 5.5 },
                    { label: "Squircle 26%", val: 26 },
                    { label: "Full 100%", val: 100 },
                  ].map((q) => (
                    <button
                      key={q.label}
                      type="button"
                      onClick={() => updateParam("corner_radius_pct", q.val)}
                      className="rounded border border-zinc-800 bg-zinc-950 px-2 py-0.5 text-[10px] text-zinc-400 hover:border-amber-500/40 hover:text-amber-200"
                    >
                      {q.label}
                    </button>
                  ))}
                </div>
                <label className="flex items-center gap-2 pt-1 text-[11px] text-zinc-300">
                  <input
                    type="checkbox"
                    checked={Boolean(params.fit_to_source_aspect)}
                    onChange={(e) => {
                      updateParam("fit_to_source_aspect", e.target.checked);
                      if (e.target.checked && !params.source_aspect_ratio) {
                        updateParam("source_aspect_ratio", Number((2560 / 1664).toFixed(5)));
                      }
                    }}
                    className="accent-amber-500"
                  />
                  Auto-fit mask to MacBook 13.6&quot; / clip screen aspect
                </label>
              </div>
            )}

            <div className="grid grid-cols-2 gap-3 text-xs">
              <label className="space-y-1">
                <div className="flex justify-between">
                  <span className="text-zinc-400">
                    {params.shape_type === "circle" ? "Diameter" : "Mask Height"}
                  </span>
                  <span className="font-mono text-zinc-200">
                    {Math.round(params.mask_height * 100)}%
                  </span>
                </div>
                <input
                  type="range"
                  min={0.2}
                  max={1.0}
                  step={0.01}
                  value={params.mask_height}
                  onChange={(e) => {
                    const v = Number(e.target.value);
                    updateParam("mask_height", v);
                    if (params.shape_type === "circle" || params.lock_square) {
                      updateParam("mask_width", v);
                    }
                  }}
                  className="w-full accent-amber-500"
                />
              </label>

              {params.shape_type !== "circle" && (
                <label className="space-y-1">
                  <div className="flex justify-between">
                    <span className="text-zinc-400">Mask Width</span>
                    <span className="font-mono text-zinc-200">
                      {Math.round(params.mask_width * 100)}%
                    </span>
                  </div>
                  <input
                    type="range"
                    min={0.2}
                    max={1.0}
                    step={0.01}
                    value={params.mask_width}
                    onChange={(e) => updateParam("mask_width", Number(e.target.value))}
                    className="w-full accent-amber-500"
                  />
                </label>
              )}
            </div>
          </div>

          {/* 2. Inner Video Displacement (Face Centering) & Screen Placement */}
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
                2. Face Displacement &amp; Screen Placement
              </h3>
              <button
                type="button"
                onClick={() => {
                  updateParam("inner_pan_x", 0);
                  updateParam("inner_pan_y", 0);
                  updateParam("inner_zoom", 1.15);
                }}
                className="inline-flex items-center gap-1 text-[11px] text-zinc-400 hover:text-amber-300"
              >
                <RotateCcw className="h-3 w-3" />
                Recenter Face
              </button>
            </div>

            <div className="grid grid-cols-2 gap-3 text-xs">
              <label className="space-y-1">
                <div className="flex justify-between">
                  <span className="text-zinc-400">Slide Face Left/Right</span>
                  <span className="font-mono text-amber-300">
                    {(params.inner_pan_x * 100).toFixed(0)}%
                  </span>
                </div>
                <input
                  type="range"
                  min={-0.5}
                  max={0.5}
                  step={0.005}
                  value={params.inner_pan_x}
                  onChange={(e) => updateParam("inner_pan_x", Number(e.target.value))}
                  className="w-full accent-amber-500"
                />
              </label>

              <label className="space-y-1">
                <div className="flex justify-between">
                  <span className="text-zinc-400">Slide Face Up/Down</span>
                  <span className="font-mono text-amber-300">
                    {(params.inner_pan_y * 100).toFixed(0)}%
                  </span>
                </div>
                <input
                  type="range"
                  min={-0.5}
                  max={0.5}
                  step={0.005}
                  value={params.inner_pan_y}
                  onChange={(e) => updateParam("inner_pan_y", Number(e.target.value))}
                  className="w-full accent-amber-500"
                />
              </label>

              <label className="space-y-1">
                <div className="flex justify-between">
                  <span className="text-zinc-400">Inner Face Zoom</span>
                  <span className="font-mono text-zinc-200">{params.inner_zoom.toFixed(2)}×</span>
                </div>
                <input
                  type="range"
                  min={0.6}
                  max={2.5}
                  step={0.02}
                  value={params.inner_zoom}
                  onChange={(e) => updateParam("inner_zoom", Number(e.target.value))}
                  className="w-full accent-amber-500"
                />
              </label>

              <label className="space-y-1">
                <div className="flex justify-between">
                  <span className="text-zinc-400">Screen Size (Scale)</span>
                  <span className="font-mono text-zinc-200">
                    {Math.round(params.outer_scale * 100)}%
                  </span>
                </div>
                <input
                  type="range"
                  min={0.15}
                  max={1.0}
                  step={0.01}
                  value={params.outer_scale}
                  onChange={(e) => updateParam("outer_scale", Number(e.target.value))}
                  className="w-full accent-amber-500"
                />
              </label>
            </div>
          </div>

          {/* 3. Border Ring, Soft Drop Shadow & Pop Animation */}
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-3 text-xs">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
              3. Border, Shadow &amp; Pop Animation
            </h3>

            {/* Border Ring */}
            <div className="space-y-2 rounded-lg border border-zinc-800/80 bg-zinc-950/60 p-2.5">
              <div className="flex items-center justify-between">
                <label className="flex items-center gap-2 font-medium text-zinc-200">
                  <input
                    type="checkbox"
                    checked={params.border_enabled}
                    onChange={(e) => updateParam("border_enabled", e.target.checked)}
                    className="accent-amber-500"
                  />
                  Border / Outline Ring
                </label>
                {params.border_enabled && (
                  <div className="flex items-center gap-1">
                    {BORDER_SWATCHES.map((hex) => (
                      <button
                        key={hex}
                        type="button"
                        onClick={() => updateParam("border_color", hex)}
                        style={{ backgroundColor: hex }}
                        className={`h-4 w-4 rounded-full border ${
                          params.border_color.toUpperCase() === hex
                            ? "border-amber-400 ring-2 ring-amber-400/50"
                            : "border-zinc-600"
                        }`}
                      />
                    ))}
                  </div>
                )}
              </div>
              {params.border_enabled && (
                <div className="grid grid-cols-2 gap-2">
                  <label className="space-y-0.5">
                    <div className="flex justify-between text-[11px] text-zinc-400">
                      <span>Thickness</span>
                      <span className="font-mono">{params.border_width_px.toFixed(0)}px</span>
                    </div>
                    <input
                      type="range"
                      min={1}
                      max={24}
                      step={1}
                      value={params.border_width_px}
                      onChange={(e) => updateParam("border_width_px", Number(e.target.value))}
                      className="w-full accent-amber-500"
                    />
                  </label>
                  <label className="space-y-0.5">
                    <div className="flex justify-between text-[11px] text-zinc-400">
                      <span>Opacity</span>
                      <span className="font-mono">{Math.round(params.border_opacity * 100)}%</span>
                    </div>
                    <input
                      type="range"
                      min={0.1}
                      max={1.0}
                      step={0.05}
                      value={params.border_opacity}
                      onChange={(e) => updateParam("border_opacity", Number(e.target.value))}
                      className="w-full accent-amber-500"
                    />
                  </label>
                </div>
              )}
            </div>

            {/* Soft Drop Shadow */}
            <div className="space-y-2 rounded-lg border border-zinc-800/80 bg-zinc-950/60 p-2.5">
              <label className="flex items-center gap-2 font-medium text-zinc-200">
                <input
                  type="checkbox"
                  checked={params.shadow_enabled}
                  onChange={(e) => updateParam("shadow_enabled", e.target.checked)}
                  className="accent-amber-500"
                />
                Soft Drop Shadow
              </label>
              {params.shadow_enabled && (
                <div className="grid grid-cols-2 gap-2">
                  <label className="space-y-0.5">
                    <div className="flex justify-between text-[11px] text-zinc-400">
                      <span>Depth / Opacity</span>
                      <span className="font-mono">{Math.round(params.shadow_opacity * 100)}%</span>
                    </div>
                    <input
                      type="range"
                      min={0.1}
                      max={0.9}
                      step={0.05}
                      value={params.shadow_opacity}
                      onChange={(e) => updateParam("shadow_opacity", Number(e.target.value))}
                      className="w-full accent-amber-500"
                    />
                  </label>
                  <label className="space-y-0.5">
                    <div className="flex justify-between text-[11px] text-zinc-400">
                      <span>Softness</span>
                      <span className="font-mono">{Math.round(params.shadow_blur * 1000)}</span>
                    </div>
                    <input
                      type="range"
                      min={0.005}
                      max={0.1}
                      step={0.005}
                      value={params.shadow_blur}
                      onChange={(e) => updateParam("shadow_blur", Number(e.target.value))}
                      className="w-full accent-amber-500"
                    />
                  </label>
                </div>
              )}
            </div>

            {/* Pop-In / Pop-Out Animation */}
            <div className="space-y-2 rounded-lg border border-zinc-800/80 bg-zinc-950/60 p-2.5">
              <div className="flex items-center justify-between">
                <label className="flex items-center gap-2 font-medium text-zinc-200">
                  <input
                    type="checkbox"
                    checked={params.animation_enabled}
                    onChange={(e) => updateParam("animation_enabled", e.target.checked)}
                    className="accent-amber-500"
                  />
                  Smooth Pop-In / Pop-Out
                </label>
                {params.animation_enabled && (
                  <select
                    value={params.animation_style}
                    onChange={(e) =>
                      updateParam("animation_style", e.target.value as PopAnimationStyle)
                    }
                    className="rounded border border-zinc-700 bg-zinc-900 px-2 py-0.5 text-[11px] text-zinc-200"
                  >
                    <option value="pop_scale">Pop from 0%</option>
                    <option value="smooth_zoom">Subtle Zoom (82%→100%)</option>
                  </select>
                )}
              </div>
              {params.animation_enabled && (
                <div className="grid grid-cols-2 gap-2">
                  <label className="space-y-0.5">
                    <div className="flex justify-between text-[11px] text-zinc-400">
                      <span>Pop-In</span>
                      <span className="font-mono">{params.pop_in_sec.toFixed(2)}s</span>
                    </div>
                    <input
                      type="range"
                      min={0.1}
                      max={1.2}
                      step={0.05}
                      value={params.pop_in_sec}
                      onChange={(e) => updateParam("pop_in_sec", Number(e.target.value))}
                      className="w-full accent-amber-500"
                    />
                  </label>
                  <label className="space-y-0.5">
                    <div className="flex justify-between text-[11px] text-zinc-400">
                      <span>Pop-Out</span>
                      <span className="font-mono">{params.pop_out_sec.toFixed(2)}s</span>
                    </div>
                    <input
                      type="range"
                      min={0.1}
                      max={1.2}
                      step={0.05}
                      value={params.pop_out_sec}
                      onChange={(e) => updateParam("pop_out_sec", Number(e.target.value))}
                      className="w-full accent-amber-500"
                    />
                  </label>
                </div>
              )}
            </div>
          </div>

          {/* Status & Apply / Remove Buttons */}
          {error && (
            <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
              {error}
            </div>
          )}
          {statusMsg && (
            <div className="rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-200">
              {statusMsg}
            </div>
          )}

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={handleApply}
              disabled={!resolveConnected || applying}
              className="flex flex-1 items-center justify-center gap-2 rounded-xl bg-amber-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 shadow-lg shadow-amber-500/20 transition hover:bg-amber-400 disabled:opacity-40"
            >
              {applying ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Wand2 className="h-4 w-4" />
              )}
              Apply to Resolve Track V{trackIndex}
            </button>
            <button
              type="button"
              onClick={handleRemove}
              disabled={!resolveConnected || removing}
              title="Undo & remove all SilenceCut Frame & Mask nodes from target track/clips, restoring the original unmasked video"
              className="inline-flex items-center gap-1.5 rounded-xl border border-zinc-700 bg-zinc-950 px-3.5 py-2.5 text-xs font-medium text-zinc-300 transition hover:border-rose-500/50 hover:text-rose-300 disabled:opacity-40"
            >
              {removing ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Trash2 className="h-3.5 w-3.5" />
              )}
              Undo / Remove Mask
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
