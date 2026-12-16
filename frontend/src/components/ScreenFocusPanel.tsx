import { useCallback, useEffect, useRef, useState } from "react";
import {
  Crosshair,
  Film,
  ImagePlus,
  Layers,
  Loader2,
  Play,
  Plus,
  RefreshCw,
  Sparkles,
  Square,
  Trash2,
  Volume2,
  VolumeX,
  Wand2,
  ZoomIn,
} from "lucide-react";
import {
  applyScreenFocus,
  fetchScreenFocusContext,
  fetchScreenFocusPresets,
  fetchScreenFocusPreview,
  removeScreenFocus,
  uploadScreenFocusImage,
  type EmphasisMode,
  type FocusBoxShape,
  type FocusWaypoint,
  type ScreenFocusContextResponse,
  type ScreenFocusParams,
  type ScreenFocusPresetInfo,
  type ScreenFocusSfxPresetInfo,
  type ScreenFocusSourceMode,
  type SfxPresetId,
} from "../screenFocusApi";

interface ScreenFocusPanelProps {
  resolveConnected: boolean;
  onApplied?: () => void;
}

const DEFAULT_PARAMS: ScreenFocusParams = {
  preset_id: "gmail_left_to_right",
  waypoints: [
    { x: 0.26, y: 0.34, zoom: 2.3, hold_sec: 0.35 },
    { x: 0.72, y: 0.34, zoom: 2.3, hold_sec: 0.35 },
  ],
  zoom_in_sec: 0.5,
  pan_sec: 1.4,
  zoom_out_sec: 0.5,
  easing: "ease_in_out",
  emphasis_mode: "spotlight_dim",
  dim_opacity: 0.62,
  focus_box_width: 0.34,
  focus_box_height: 0.18,
  focus_box_corner_radius: 0.08,
  highlight_color: "#F59E0B",
  highlight_border_px: 5,
  highlight_opacity: 0.95,
  sfx_preset: "soft_whoosh",
  sfx_volume_db: -6,
  sfx_muted: false,
};

const HIGHLIGHT_SWATCHES = ["#F59E0B", "#38BDF8", "#10B981", "#F43F5E", "#A855F7", "#FFFFFF"];

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

function fmtTime(sec: number): string {
  const s = Math.max(0, sec);
  const mins = Math.floor(s / 60);
  const rem = s - mins * 60;
  return `${String(mins).padStart(2, "0")}:${rem.toFixed(1).padStart(4, "0")}`;
}

function smoothstep(u: number): number {
  const t = clamp(u, 0, 1);
  return t * t * (3 - 2 * t);
}

function resolveWaypointVisual(
  wp: FocusWaypoint,
  params: ScreenFocusParams,
  tlW: number,
  tlH: number
) {
  const mode: EmphasisMode = wp.emphasis_mode ?? params.emphasis_mode;
  const shape: FocusBoxShape = wp.box_shape ?? "rect";
  const rawW = wp.box_width ?? params.focus_box_width;
  const rawH = wp.box_height ?? params.focus_box_height;
  const aspect = Math.max(1, tlW) / Math.max(1, tlH);

  let w: number;
  let h: number;
  if (shape === "square" || shape === "circle") {
    if (aspect >= 1) {
      h = clamp(rawH, 0.05, 0.95);
      w = clamp(h / aspect, 0.05, 0.95);
    } else {
      w = clamp(rawW, 0.05, 0.95);
      h = clamp(w * aspect, 0.05, 0.95);
    }
  } else {
    w = clamp(rawW, 0.05, 0.95);
    h = clamp(rawH, 0.05, 0.95);
  }

  const cornerRadius =
    shape === "circle" ? 1.0 : clamp(wp.box_corner_radius ?? params.focus_box_corner_radius, 0, 1);
  const spotAlpha = mode === "spotlight_dim" ? clamp(params.dim_opacity, 0.05, 0.95) : 0;
  const hlAlpha = mode === "highlight_box" ? clamp(params.highlight_opacity, 0.1, 1.0) : 0;
  return { mode, shape, w, h, cornerRadius, spotAlpha, hlAlpha };
}

export function ScreenFocusPanel({ resolveConnected, onApplied }: ScreenFocusPanelProps) {
  const [focusPresets, setFocusPresets] = useState<ScreenFocusPresetInfo[]>([]);
  const [sfxPresets, setSfxPresets] = useState<ScreenFocusSfxPresetInfo[]>([]);
  const [params, setParams] = useState<ScreenFocusParams>(DEFAULT_PARAMS);

  const [sourceMode, setSourceMode] = useState<ScreenFocusSourceMode>("timeline_clip");
  const [trackIndex, setTrackIndex] = useState<number>(2);
  const [audioTrackIndex, setAudioTrackIndex] = useState<number>(3);
  const [useMarkInOut, setUseMarkInOut] = useState<boolean>(true);
  const [durationSec, setDurationSec] = useState<number>(3.5);
  const [selectedClipIndices, setSelectedClipIndices] = useState<number[]>([]);

  const [ctx, setCtx] = useState<ScreenFocusContextResponse | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [previewLabel, setPreviewLabel] = useState<string>("");
  const [attachedImagePath, setAttachedImagePath] = useState<string | null>(null);

  const [activeWpIdx, setActiveWpIdx] = useState<number>(0);
  const [draggingWpIdx, setDraggingWpIdx] = useState<number | null>(null);

  const [loadingCtx, setLoadingCtx] = useState(false);
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [applying, setApplying] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  // Live animated preview playback state
  const [playing, setPlaying] = useState(false);
  const [animState, setAnimState] = useState<{
    zoom: number;
    fx: number;
    fy: number;
    boxW: number;
    boxH: number;
    cornerRadius: number;
    spotAlpha: number;
    hlAlpha: number;
  }>({
    zoom: 1,
    fx: 0.5,
    fy: 0.5,
    boxW: 0.34,
    boxH: 0.18,
    cornerRadius: 0.08,
    spotAlpha: 0,
    hlAlpha: 0,
  });
  const rafRef = useRef<number | null>(null);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);

  useEffect(() => {
    fetchScreenFocusPresets()
      .then((res) => {
        setFocusPresets(res.focus_presets);
        setSfxPresets(res.sfx_presets);
      })
      .catch((err) => console.warn("Failed to load Screen Focus presets:", err));
  }, []);

  const refreshContext = useCallback(
    async (tIdx = trackIndex, aIdx = audioTrackIndex, silent = false) => {
      if (!resolveConnected) return;
      if (!silent) {
        setLoadingCtx(true);
        setError(null);
      }
      try {
        const res = await fetchScreenFocusContext(tIdx, aIdx);
        setCtx(res);
        if (res.has_mark_in_out && res.mark_in_sec !== null && res.mark_out_sec !== null) {
          const span = Math.max(0.5, Number((res.mark_out_sec - res.mark_in_sec).toFixed(2)));
          setDurationSec(span);
        }
        const marked = res.clips.filter((c) => c.in_marked_range).map((c) => c.clip_index);
        if (!silent) {
          setSelectedClipIndices(marked.length > 0 ? marked : res.clips.map((c) => c.clip_index));
        }
      } catch (err) {
        if (!silent) {
          setError(err instanceof Error ? err.message : "Failed to inspect Resolve timeline.");
        }
      } finally {
        if (!silent) setLoadingCtx(false);
      }
    },
    [resolveConnected, trackIndex, audioTrackIndex]
  );

  useEffect(() => {
    if (resolveConnected) {
      void refreshContext(trackIndex, audioTrackIndex, false);
    }
  }, [resolveConnected, trackIndex, audioTrackIndex, refreshContext]);

  // Auto-sync Mark In/Out on window focus / tab visibility & gentle poll
  useEffect(() => {
    if (!resolveConnected) return;
    const onFocus = () => {
      if (document.visibilityState === "visible") {
        void refreshContext(trackIndex, audioTrackIndex, true);
      }
    };
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onFocus);
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible" && !applying && !removing && !loadingPreview) {
        void refreshContext(trackIndex, audioTrackIndex, true);
      }
    }, 3500);
    return () => {
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onFocus);
      window.clearInterval(timer);
    };
  }, [resolveConnected, trackIndex, audioTrackIndex, applying, removing, loadingPreview, refreshContext]);

  const handlePullLiveFrame = async () => {
    if (!resolveConnected) {
      setError("Connect DaVinci Resolve first to pull a live frame.");
      return;
    }
    setLoadingPreview(true);
    setError(null);
    try {
      await refreshContext(trackIndex, audioTrackIndex, true);
      const res = await fetchScreenFocusPreview({
        track_index: trackIndex,
        clip_index: !useMarkInOut && selectedClipIndices.length > 0 ? selectedClipIndices[0] : null,
        use_mark_in_out: useMarkInOut,
      });
      setSourceMode("timeline_clip");
      setPreviewUrl(res.preview_url);
      setPreviewLabel(`V${trackIndex}: ${res.clip_name} @ ${fmtTime(res.sample_time_sec)}`);
      setStatusMsg(`Pulled live frame from "${res.clip_name}" at ${fmtTime(res.sample_time_sec)}.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to pull live frame.");
    } finally {
      setLoadingPreview(false);
    }
  };

  const handleUploadImage = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setUploading(true);
    setError(null);
    try {
      const res = await uploadScreenFocusImage(file);
      setSourceMode("attached_image");
      setAttachedImagePath(res.file_path);
      setPreviewUrl(res.preview_url);
      setPreviewLabel(
        `${res.file_name}${res.width && res.height ? ` (${res.width}×${res.height})` : ""}`
      );
      setStatusMsg(`Attached screenshot "${file.name}". Click or drag waypoints on the preview.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to upload screenshot.");
    } finally {
      setUploading(false);
      e.target.value = "";
    }
  };

  const updateWaypoint = (idx: number, patch: Partial<FocusWaypoint>) => {
    setParams((prev) => {
      const next = prev.waypoints.map((wp, i) => (i === idx ? { ...wp, ...patch } : wp));
      return { ...prev, preset_id: "custom", waypoints: next };
    });
  };

  const addWaypoint = () => {
    if (params.waypoints.length >= 8) return;
    const last = params.waypoints[params.waypoints.length - 1] ?? {
      x: 0.5,
      y: 0.5,
      zoom: 2.2,
      hold_sec: 0.3,
    };
    const nextWp: FocusWaypoint = {
      x: Number(clamp(last.x + 0.14, 0.1, 0.9).toFixed(3)),
      y: Number(clamp(last.y + 0.08, 0.1, 0.9).toFixed(3)),
      zoom: last.zoom,
      hold_sec: 0.3,
    };
    setParams((prev) => ({
      ...prev,
      preset_id: "custom",
      waypoints: [...prev.waypoints, nextWp],
    }));
    setActiveWpIdx(params.waypoints.length);
  };

  const removeWaypoint = (idx: number) => {
    if (params.waypoints.length <= 1) return;
    setParams((prev) => ({
      ...prev,
      preset_id: "custom",
      waypoints: prev.waypoints.filter((_, i) => i !== idx),
    }));
    setActiveWpIdx((prev) => Math.max(0, Math.min(prev, params.waypoints.length - 2)));
  };

  // Pointer drag on preview canvas to position waypoints
  const moveWaypointToEvent = (idx: number, e: React.PointerEvent) => {
    if (!stageRef.current) return;
    const rect = stageRef.current.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const nx = clamp((e.clientX - rect.left) / rect.width, 0.04, 0.96);
    const ny = clamp((e.clientY - rect.top) / rect.height, 0.04, 0.96);
    updateWaypoint(idx, {
      x: Number(nx.toFixed(3)),
      y: Number(ny.toFixed(3)),
    });
  };

  const playSfxSample = (presetId: SfxPresetId) => {
    if (presetId === "none" || params.sfx_muted) return;
    const url = `/api/screen-focus/sfx-preview/${presetId}?v=${Date.now()}`;
    if (audioRef.current) {
      audioRef.current.pause();
    }
    const audio = new Audio(url);
    audio.volume = clamp(Math.pow(10, params.sfx_volume_db / 20), 0.05, 1.0);
    audioRef.current = audio;
    void audio.play().catch(() => {});
  };

  // Interactive Live Animation Preview right inside the browser (with per-waypoint shape & emphasis morphing)
  const playPreviewAnimation = () => {
    if (rafRef.current) cancelAnimationFrame(rafRef.current);
    const wps = params.waypoints;
    if (!wps.length) return;

    setPlaying(true);
    playSfxSample(params.sfx_preset);

    const previewW = ctx?.timeline_width ?? 1920;
    const previewH = ctx?.timeline_height ?? 1080;
    const tIn = Math.max(0.15, params.zoom_in_sec);
    const tOut = Math.max(0.15, params.zoom_out_sec);
    const segPan = wps.length > 1 ? Math.max(0.2, params.pan_sec) / (wps.length - 1) : 0;

    interface FramePose {
      z: number;
      x: number;
      y: number;
      w: number;
      h: number;
      cr: number;
      sa: number;
      ha: number;
    }
    interface Segment {
      t0: number;
      t1: number;
      from: FramePose;
      to: FramePose;
    }
    const resolved = wps.map((wp) => resolveWaypointVisual(wp, params, previewW, previewH));
    const poseAt = (i: number): FramePose => ({
      z: wps[i].zoom,
      x: wps[i].x,
      y: wps[i].y,
      w: resolved[i].w,
      h: resolved[i].h,
      cr: resolved[i].cornerRadius,
      sa: resolved[i].spotAlpha,
      ha: resolved[i].hlAlpha,
    });

    const segs: Segment[] = [];
    let cursor = 0;

    // 1. Zoom In to wp[0]
    const p0 = poseAt(0);
    segs.push({
      t0: cursor,
      t1: cursor + tIn,
      from: { ...p0, z: 1, sa: 0, ha: 0 },
      to: p0,
    });
    cursor += tIn;

    for (let i = 0; i < wps.length; i++) {
      const pi = poseAt(i);
      if (wps[i].hold_sec > 0.02) {
        segs.push({
          t0: cursor,
          t1: cursor + wps[i].hold_sec,
          from: pi,
          to: pi,
        });
        cursor += wps[i].hold_sec;
      }
      if (i < wps.length - 1) {
        const pNext = poseAt(i + 1);
        segs.push({
          t0: cursor,
          t1: cursor + segPan,
          from: pi,
          to: pNext,
        });
        cursor += segPan;
      }
    }

    const pLast = poseAt(wps.length - 1);
    segs.push({
      t0: cursor,
      t1: cursor + tOut,
      from: pLast,
      to: { ...pLast, z: 1, sa: 0, ha: 0 },
    });
    const totalSec = cursor + tOut;
    const tStart = performance.now();

    const tick = (now: number) => {
      const elapsed = (now - tStart) / 1000;
      if (elapsed >= totalSec) {
        setAnimState({
          zoom: 1,
          fx: 0.5,
          fy: 0.5,
          boxW: p0.w,
          boxH: p0.h,
          cornerRadius: p0.cr,
          spotAlpha: 0,
          hlAlpha: 0,
        });
        setPlaying(false);
        return;
      }
      const seg = segs.find((s) => elapsed >= s.t0 && elapsed <= s.t1) ?? segs[segs.length - 1];
      const u = smoothstep((elapsed - seg.t0) / Math.max(0.001, seg.t1 - seg.t0));
      setAnimState({
        zoom: seg.from.z + (seg.to.z - seg.from.z) * u,
        fx: seg.from.x + (seg.to.x - seg.from.x) * u,
        fy: seg.from.y + (seg.to.y - seg.from.y) * u,
        boxW: seg.from.w + (seg.to.w - seg.from.w) * u,
        boxH: seg.from.h + (seg.to.h - seg.from.h) * u,
        cornerRadius: seg.from.cr + (seg.to.cr - seg.from.cr) * u,
        spotAlpha: seg.from.sa + (seg.to.sa - seg.from.sa) * u,
        hlAlpha: seg.from.ha + (seg.to.ha - seg.from.ha) * u,
      });
      rafRef.current = requestAnimationFrame(tick);
    };
    rafRef.current = requestAnimationFrame(tick);
  };

  useEffect(() => {
    return () => {
      if (rafRef.current) cancelAnimationFrame(rafRef.current);
      if (audioRef.current) audioRef.current.pause();
    };
  }, []);

  const handleApply = async () => {
    if (!resolveConnected) {
      setError("DaVinci Resolve bridge is disconnected.");
      return;
    }
    if (sourceMode === "attached_image" && !attachedImagePath) {
      setError("Attach a macOS screenshot first, or switch to Timeline Clip mode.");
      return;
    }
    setApplying(true);
    setError(null);
    setStatusMsg(null);
    try {
      const res = await applyScreenFocus({
        source_mode: sourceMode,
        attached_image_path: sourceMode === "attached_image" ? attachedImagePath : null,
        track_index: trackIndex,
        audio_track_index: audioTrackIndex,
        clip_indices: !useMarkInOut ? selectedClipIndices : [],
        use_mark_in_out: useMarkInOut,
        mark_in_sec: null,
        mark_out_sec: null,
        duration_sec: durationSec,
        timeline_fps: ctx?.timeline_fps ?? 24.0,
        timeline_width: ctx?.timeline_width ?? 1920,
        timeline_height: ctx?.timeline_height ?? 1080,
        params,
      });
      setStatusMsg(res.message);
      await refreshContext(trackIndex, audioTrackIndex, true);
      onApplied?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to apply Screen Focus.");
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
      const res = await removeScreenFocus({
        track_index: trackIndex,
        audio_track_index: audioTrackIndex,
        clip_indices: !useMarkInOut ? selectedClipIndices : [],
        use_mark_in_out: useMarkInOut,
        mark_in_sec: null,
        mark_out_sec: null,
      });
      setStatusMsg(res.message);
      await refreshContext(trackIndex, audioTrackIndex, true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to remove Screen Focus.");
    } finally {
      setRemoving(false);
    }
  };

  const tlW = ctx?.timeline_width ?? 1920;
  const tlH = ctx?.timeline_height ?? 1080;
  const videoTracks = Array.from({ length: Math.max(4, ctx?.video_track_count ?? 4) }, (_, i) => i + 1);
  const audioTracks = Array.from({ length: Math.max(4, ctx?.audio_track_count ?? 4) }, (_, i) => i + 1);

  // Camera transform for live animated playback preview
  const maxShift = Math.max(0, (animState.zoom - 1) * 50);
  const txPct = playing ? clamp((0.5 - animState.fx) * animState.zoom * 100, -maxShift, maxShift) : 0;
  const tyPct = playing ? clamp((0.5 - animState.fy) * animState.zoom * 100, -maxShift, maxShift) : 0;

  const activeWp = params.waypoints[activeWpIdx] ?? params.waypoints[0];
  const activeVisual = resolveWaypointVisual(activeWp, params, tlW, tlH);
  const liveBoxW = playing ? animState.boxW : activeVisual.w;
  const liveBoxH = playing ? animState.boxH : activeVisual.h;
  const liveCornerRadius = playing ? animState.cornerRadius : activeVisual.cornerRadius;
  const liveSpotAlpha = playing ? animState.spotAlpha : activeVisual.spotAlpha;
  const liveHlAlpha = playing ? animState.hlAlpha : activeVisual.hlAlpha;
  const liveBorderRadiusCss = liveCornerRadius >= 0.99 ? "9999px" : `${Math.round(liveCornerRadius * 28)}px`;

  return (
    <div className="space-y-4">
      {/* Header + Presets */}
      <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="flex items-center gap-2 text-base font-semibold text-white">
              <ZoomIn className="h-4 w-4 text-amber-400" />
              Screen Zoom &amp; Pan Focus Animator
              <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
                Lanczos · 32-bit Float · Synced SFX
              </span>
            </h2>
            <p className="text-xs text-zinc-400">
              Attach a macOS screenshot (e.g. Gmail) or pull a live Resolve clip, place Start → End
              focus points, pick spotlight/highlight emphasis, and animate with synced smooth whoosh
              SFX.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <input
              ref={fileInputRef}
              type="file"
              accept="image/png,image/jpeg,image/webp"
              onChange={handleUploadImage}
              className="hidden"
            />
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={uploading}
              className="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-500/15 px-3 py-1.5 text-xs font-semibold text-sky-200 transition hover:bg-sky-500/25 disabled:opacity-40"
            >
              {uploading ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <ImagePlus className="h-3.5 w-3.5" />
              )}
              Attach Screenshot
            </button>
            <button
              type="button"
              onClick={() => void handlePullLiveFrame()}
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
            <button
              type="button"
              onClick={() => void refreshContext()}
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
          </div>
        </div>

        {/* Presets Row */}
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          {focusPresets.map((preset) => {
            const isActive = params.preset_id === preset.id;
            return (
              <button
                key={preset.id}
                type="button"
                onClick={() => {
                  setParams(preset.params);
                  setActiveWpIdx(0);
                  setStatusMsg(`Loaded preset: ${preset.name}`);
                }}
                className={`flex flex-col items-start rounded-lg border p-2.5 text-left transition ${
                  isActive
                    ? "border-amber-400 bg-amber-500/15 text-amber-200"
                    : "border-zinc-800 bg-zinc-950/70 text-zinc-300 hover:border-zinc-600"
                }`}
              >
                <span className="text-xs font-semibold text-white">{preset.name}</span>
                <span className="mt-0.5 line-clamp-1 text-[10px] text-zinc-400">
                  {preset.tagline}
                </span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Main 2-Column Workspace */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* LEFT (7 cols): Interactive Preview Stage + Timeline/Track Scope */}
        <div className="space-y-4 lg:col-span-7">
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-xs font-semibold text-white">
                <Crosshair className="h-4 w-4 text-amber-400" />
                Interactive Focus Path Preview
                {previewLabel && (
                  <span className="rounded bg-zinc-950 px-2 py-0.5 font-mono text-[10px] text-zinc-400">
                    {previewLabel}
                  </span>
                )}
              </div>

              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={playPreviewAnimation}
                  disabled={playing}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-amber-500 px-3 py-1 text-xs font-semibold text-zinc-950 transition hover:bg-amber-400 disabled:opacity-50"
                >
                  <Play className="h-3.5 w-3.5" />
                  {playing ? "Playing..." : "Preview Animation + SFX"}
                </button>
              </div>
            </div>

            {/* Interactive Stage */}
            <div
              ref={stageRef}
              onPointerMove={(e) => {
                if (draggingWpIdx !== null) moveWaypointToEvent(draggingWpIdx, e);
              }}
              onPointerUp={() => setDraggingWpIdx(null)}
              onClick={(e) => {
                if (!playing && draggingWpIdx === null) {
                  moveWaypointToEvent(activeWpIdx, e as unknown as React.PointerEvent);
                }
              }}
              style={{ aspectRatio: `${tlW} / ${tlH}` }}
              className="relative w-full select-none overflow-hidden rounded-lg border border-zinc-700 bg-zinc-950 cursor-crosshair"
            >
              {/* Animated Camera Layer */}
              <div
                style={{
                  transform: playing
                    ? `translate(${txPct.toFixed(2)}%, ${tyPct.toFixed(2)}%) scale(${animState.zoom.toFixed(3)})`
                    : "none",
                  transformOrigin: "50% 50%",
                }}
                className="relative h-full w-full"
              >
                {previewUrl ? (
                  <img
                    src={previewUrl}
                    alt="Screen Focus Target"
                    draggable={false}
                    className="pointer-events-none h-full w-full object-contain"
                  />
                ) : (
                  <div
                    className="flex h-full w-full flex-col items-center justify-center p-6 text-center"
                    style={{
                      backgroundImage:
                        "linear-gradient(to right, rgba(255,255,255,0.03) 1px, transparent 1px), linear-gradient(to bottom, rgba(255,255,255,0.03) 1px, transparent 1px)",
                      backgroundSize: "24px 24px",
                    }}
                  >
                    <ZoomIn className="h-7 w-7 text-amber-400/80" />
                    <span className="mt-2 text-xs font-medium text-zinc-200">
                      Attach a macOS screenshot or click &quot;Pull Live Frame&quot;
                    </span>
                    <span className="mt-1 text-[11px] text-zinc-400">
                      Drag points 1 → 2 (or add extra waypoints) to define your smooth zoom &amp; pan
                      path.
                    </span>
                  </div>
                )}

                {/* Emphasis Overlay Preview (Per-Waypoint Spotlight Dim & Highlight Box with Live Shape Morphing) */}
                {liveSpotAlpha > 0.005 && (
                  <div className="pointer-events-none absolute inset-0">
                    <div
                      style={{
                        position: "absolute",
                        left: `${(playing ? animState.fx : activeWp.x) * 100}%`,
                        top: `${(playing ? animState.fy : activeWp.y) * 100}%`,
                        width: `${liveBoxW * 100}%`,
                        height: `${liveBoxH * 100}%`,
                        transform: "translate(-50%, -50%)",
                        borderRadius: liveBorderRadiusCss,
                        boxShadow: `0 0 0 9999px rgba(0, 0, 0, ${liveSpotAlpha.toFixed(3)})`,
                        border: "1px dashed rgba(245,158,11,0.6)",
                      }}
                    />
                  </div>
                )}

                {liveHlAlpha > 0.005 && (
                  <div
                    className="pointer-events-none absolute"
                    style={{
                      left: `${(playing ? animState.fx : activeWp.x) * 100}%`,
                      top: `${(playing ? animState.fy : activeWp.y) * 100}%`,
                      width: `${liveBoxW * 100}%`,
                      height: `${liveBoxH * 100}%`,
                      transform: "translate(-50%, -50%)",
                      borderRadius: liveBorderRadiusCss,
                      border: `${Math.max(2, params.highlight_border_px * 0.6)}px solid ${params.highlight_color}`,
                      opacity: liveHlAlpha,
                      boxShadow: `0 0 14px ${params.highlight_color}66`,
                    }}
                  />
                )}
              </div>

              {/* SVG Path Line + Draggable Waypoint Handles (hidden during live playback) */}
              {!playing && (
                <>
                  <svg className="pointer-events-none absolute inset-0 h-full w-full">
                    {params.waypoints.length > 1 && (
                      <polyline
                        fill="none"
                        stroke="#F59E0B"
                        strokeWidth="2"
                        strokeDasharray="5 4"
                        points={params.waypoints
                          .map((wp) => `${wp.x * 100}%,${wp.y * 100}%`)
                          .join(" ")}
                      />
                    )}
                  </svg>
                  {params.waypoints.map((wp, idx) => {
                    const isSel = idx === activeWpIdx;
                    return (
                      <div
                        key={idx}
                        onPointerDown={(e) => {
                          e.stopPropagation();
                          setActiveWpIdx(idx);
                          setDraggingWpIdx(idx);
                          (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
                        }}
                        onClick={(e) => e.stopPropagation()}
                        style={{
                          left: `${wp.x * 100}%`,
                          top: `${wp.y * 100}%`,
                          transform: "translate(-50%, -50%)",
                        }}
                        className={`absolute flex h-7 w-7 cursor-grab items-center justify-center rounded-full border-2 text-xs font-bold shadow-lg transition active:cursor-grabbing ${
                          isSel
                            ? "border-white bg-amber-500 text-zinc-950 scale-110"
                            : "border-amber-300 bg-zinc-950/90 text-amber-300 hover:scale-105"
                        }`}
                      >
                        {idx + 1}
                      </div>
                    );
                  })}
                </>
              )}
            </div>

            {/* Waypoints List + Add Extra Waypoint */}
            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-zinc-300">
                  Focus Waypoints ({params.waypoints.length}) — Start → End
                </span>
                <button
                  type="button"
                  onClick={addWaypoint}
                  disabled={params.waypoints.length >= 8}
                  className="inline-flex items-center gap-1 rounded-md border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 text-[11px] font-medium text-amber-300 transition hover:bg-amber-500/20 disabled:opacity-40"
                >
                  <Plus className="h-3 w-3" />
                  Add Extra Waypoint
                </button>
              </div>

              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                {params.waypoints.map((wp, idx) => {
                  const isSel = idx === activeWpIdx;
                  const label =
                    idx === 0
                      ? "1. Start Focus"
                      : idx === params.waypoints.length - 1
                        ? `${idx + 1}. End Focus`
                        : `${idx + 1}. Waypoint`;
                  return (
                    <div
                      key={idx}
                      onClick={() => setActiveWpIdx(idx)}
                      className={`cursor-pointer rounded-lg border p-2.5 text-xs transition ${
                        isSel
                          ? "border-amber-400 bg-amber-500/10"
                          : "border-zinc-800 bg-zinc-950/70 hover:border-zinc-700"
                      }`}
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-white">{label}</span>
                        <div className="flex items-center gap-2">
                          <span className="font-mono text-[10px] text-zinc-400">
                            X {(wp.x * 100).toFixed(0)}% · Y {(wp.y * 100).toFixed(0)}%
                          </span>
                          {params.waypoints.length > 1 && (
                            <button
                              type="button"
                              onClick={(e) => {
                                e.stopPropagation();
                                removeWaypoint(idx);
                              }}
                              className="text-zinc-500 hover:text-rose-400"
                              title="Remove waypoint"
                            >
                              <Trash2 className="h-3 w-3" />
                            </button>
                          )}
                        </div>
                      </div>
                      <div className="mt-2 grid grid-cols-2 gap-2">
                        <label className="space-y-0.5">
                          <div className="flex justify-between text-[10px] text-zinc-400">
                            <span>Zoom</span>
                            <span className="font-mono text-amber-300">{wp.zoom.toFixed(2)}×</span>
                          </div>
                          <input
                            type="range"
                            min={1.1}
                            max={4.5}
                            step={0.05}
                            value={wp.zoom}
                            onChange={(e) => updateWaypoint(idx, { zoom: Number(e.target.value) })}
                            className="w-full accent-amber-500"
                          />
                        </label>
                        <label className="space-y-0.5">
                          <div className="flex justify-between text-[10px] text-zinc-400">
                            <span>Hold</span>
                            <span className="font-mono text-zinc-200">{wp.hold_sec.toFixed(2)}s</span>
                          </div>
                          <input
                            type="range"
                            min={0}
                            max={3}
                            step={0.05}
                            value={wp.hold_sec}
                            onChange={(e) => updateWaypoint(idx, { hold_sec: Number(e.target.value) })}
                            className="w-full accent-amber-500"
                          />
                        </label>
                      </div>

                      {/* Per-Waypoint Emphasis Mode & Shape Override */}
                      {(() => {
                        const wpShape: FocusBoxShape = wp.box_shape ?? "rect";
                        const wpMode: EmphasisMode = wp.emphasis_mode ?? params.emphasis_mode;
                        const wpW = wp.box_width ?? params.focus_box_width;
                        const wpH = wp.box_height ?? params.focus_box_height;
                        const isUniform = wpShape === "square" || wpShape === "circle";
                        return (
                          <div
                            className="mt-2 space-y-1.5 border-t border-zinc-800/80 pt-2"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <div className="flex items-center justify-between gap-1">
                              <span className="text-[10px] text-zinc-400">Emphasis</span>
                              <div className="flex items-center gap-1">
                                {(
                                  [
                                    { id: null, label: "Auto" },
                                    { id: "zoom_only", label: "Zoom" },
                                    { id: "spotlight_dim", label: "Spot" },
                                    { id: "highlight_box", label: "Box" },
                                  ] as { id: EmphasisMode | null; label: string }[]
                                ).map((opt) => (
                                  <button
                                    key={opt.label}
                                    type="button"
                                    onClick={() => updateWaypoint(idx, { emphasis_mode: opt.id })}
                                    className={`rounded px-1.5 py-0.5 text-[10px] font-medium transition ${
                                      (wp.emphasis_mode ?? null) === opt.id
                                        ? "bg-amber-500/25 text-amber-200 border border-amber-400/70"
                                        : "bg-zinc-900 text-zinc-400 border border-zinc-800 hover:text-zinc-200"
                                    }`}
                                  >
                                    {opt.label}
                                  </button>
                                ))}
                              </div>
                            </div>

                            {wpMode !== "zoom_only" && (
                              <>
                                <div className="flex items-center justify-between gap-1">
                                  <span className="text-[10px] text-zinc-400">Shape</span>
                                  <div className="flex items-center gap-1">
                                    {(
                                      [
                                        { id: "rect", label: "Rect" },
                                        { id: "square", label: "Square" },
                                        { id: "circle", label: "Circle" },
                                      ] as { id: FocusBoxShape; label: string }[]
                                    ).map((s) => (
                                      <button
                                        key={s.id}
                                        type="button"
                                        onClick={() =>
                                          updateWaypoint(idx, {
                                            box_shape: s.id,
                                            ...(s.id === "square" || s.id === "circle"
                                              ? { box_width: wpH, box_height: wpH }
                                              : {}),
                                          })
                                        }
                                        className={`rounded px-1.5 py-0.5 text-[10px] font-medium transition ${
                                          wpShape === s.id
                                            ? "bg-sky-500/25 text-sky-200 border border-sky-400/70"
                                            : "bg-zinc-900 text-zinc-400 border border-zinc-800 hover:text-zinc-200"
                                        }`}
                                      >
                                        {s.label}
                                      </button>
                                    ))}
                                  </div>
                                </div>

                                {isUniform ? (
                                  <label className="block space-y-0.5">
                                    <div className="flex justify-between text-[10px] text-zinc-400">
                                      <span>{wpShape === "circle" ? "Circle Size" : "Square Size"}</span>
                                      <span className="font-mono text-sky-300">{Math.round(wpH * 100)}%</span>
                                    </div>
                                    <input
                                      type="range"
                                      min={0.08}
                                      max={0.85}
                                      step={0.01}
                                      value={wpH}
                                      onChange={(e) => {
                                        const sz = Number(e.target.value);
                                        updateWaypoint(idx, { box_width: sz, box_height: sz });
                                      }}
                                      className="w-full accent-sky-500"
                                    />
                                  </label>
                                ) : (
                                  <div className="grid grid-cols-2 gap-2">
                                    <label className="space-y-0.5">
                                      <div className="flex justify-between text-[10px] text-zinc-400">
                                        <span>Width</span>
                                        <span className="font-mono text-sky-300">{Math.round(wpW * 100)}%</span>
                                      </div>
                                      <input
                                        type="range"
                                        min={0.08}
                                        max={0.9}
                                        step={0.01}
                                        value={wpW}
                                        onChange={(e) =>
                                          updateWaypoint(idx, { box_width: Number(e.target.value) })
                                        }
                                        className="w-full accent-sky-500"
                                      />
                                    </label>
                                    <label className="space-y-0.5">
                                      <div className="flex justify-between text-[10px] text-zinc-400">
                                        <span>Height</span>
                                        <span className="font-mono text-sky-300">{Math.round(wpH * 100)}%</span>
                                      </div>
                                      <input
                                        type="range"
                                        min={0.06}
                                        max={0.9}
                                        step={0.01}
                                        value={wpH}
                                        onChange={(e) =>
                                          updateWaypoint(idx, { box_height: Number(e.target.value) })
                                        }
                                        className="w-full accent-sky-500"
                                      />
                                    </label>
                                  </div>
                                )}
                              </>
                            )}
                          </div>
                        );
                      })()}
                    </div>
                  );
                })}
              </div>
            </div>
          </div>

          {/* Target Source & Tracks Card */}
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-3 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="flex items-center gap-2 font-semibold text-white">
                <Layers className="h-4 w-4 text-amber-400" />
                Source Mode, Track Dividing &amp; Mark In/Out
              </span>
              {ctx?.has_mark_in_out && ctx.mark_in_sec !== null && ctx.mark_out_sec !== null ? (
                <span className="rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-0.5 font-mono text-[11px] text-emerald-300">
                  Mark In/Out: {fmtTime(ctx.mark_in_sec)} → {fmtTime(ctx.mark_out_sec)}
                </span>
              ) : (
                <span className="rounded-full border border-zinc-700 bg-zinc-950 px-2.5 py-0.5 text-[11px] text-zinc-400">
                  No Mark In/Out set (press I &amp; O in Resolve)
                </span>
              )}
            </div>

            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setSourceMode("timeline_clip")}
                className={`flex items-center justify-center gap-1.5 rounded-lg border px-3 py-2 font-medium transition ${
                  sourceMode === "timeline_clip"
                    ? "border-amber-400 bg-amber-500/15 text-amber-200"
                    : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:border-zinc-600"
                }`}
              >
                <Film className="h-3.5 w-3.5" />
                Existing Timeline Clip
              </button>
              <button
                type="button"
                onClick={() => setSourceMode("attached_image")}
                className={`flex items-center justify-center gap-1.5 rounded-lg border px-3 py-2 font-medium transition ${
                  sourceMode === "attached_image"
                    ? "border-sky-400 bg-sky-500/15 text-sky-200"
                    : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:border-zinc-600"
                }`}
              >
                <ImagePlus className="h-3.5 w-3.5" />
                Attached Screenshot
              </button>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              <label className="space-y-1">
                <span className="text-zinc-400">Video Track</span>
                <select
                  value={trackIndex}
                  onChange={(e) => setTrackIndex(Number(e.target.value))}
                  className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200"
                >
                  {videoTracks.map((n) => (
                    <option key={n} value={n}>
                      Track V{n}
                    </option>
                  ))}
                </select>
              </label>

              <label className="space-y-1">
                <span className="text-zinc-400">Synced SFX Audio Track</span>
                <select
                  value={audioTrackIndex}
                  onChange={(e) => setAudioTrackIndex(Number(e.target.value))}
                  className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200"
                >
                  {audioTracks.map((n) => (
                    <option key={n} value={n}>
                      Track A{n}
                    </option>
                  ))}
                </select>
              </label>

              <label className="space-y-1">
                <span className="text-zinc-400">Fallback Duration</span>
                <input
                  type="number"
                  min={0.5}
                  max={30}
                  step={0.5}
                  value={durationSec}
                  onChange={(e) => setDurationSec(Math.max(0.5, Number(e.target.value)))}
                  className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 font-mono text-zinc-200"
                />
              </label>
            </div>

            <label className="flex items-center gap-2 text-zinc-300">
              <input
                type="checkbox"
                checked={useMarkInOut}
                onChange={(e) => setUseMarkInOut(e.target.checked)}
                className="accent-amber-500"
              />
              Scope strictly to Resolve Mark In / Out range (non-destructive track dividing)
            </label>
          </div>
        </div>

        {/* RIGHT (5 cols): Timing, Visual Emphasis Mode, Synced SFX, Apply / Undo */}
        <div className="space-y-4 lg:col-span-5">
          {/* 1. Animation Timing */}
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-3 text-xs">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
              1. Zoom &amp; Pan Timing
            </h3>
            <div className="grid grid-cols-3 gap-2">
              <label className="space-y-1">
                <div className="flex justify-between text-[11px]">
                  <span className="text-zinc-400">Zoom In</span>
                  <span className="font-mono text-amber-300">{params.zoom_in_sec.toFixed(2)}s</span>
                </div>
                <input
                  type="range"
                  min={0.15}
                  max={2.0}
                  step={0.05}
                  value={params.zoom_in_sec}
                  onChange={(e) =>
                    setParams((p) => ({ ...p, zoom_in_sec: Number(e.target.value) }))
                  }
                  className="w-full accent-amber-500"
                />
              </label>
              <label className="space-y-1">
                <div className="flex justify-between text-[11px]">
                  <span className="text-zinc-400">Pan Glide</span>
                  <span className="font-mono text-amber-300">{params.pan_sec.toFixed(2)}s</span>
                </div>
                <input
                  type="range"
                  min={0.2}
                  max={6.0}
                  step={0.1}
                  value={params.pan_sec}
                  onChange={(e) => setParams((p) => ({ ...p, pan_sec: Number(e.target.value) }))}
                  className="w-full accent-amber-500"
                />
              </label>
              <label className="space-y-1">
                <div className="flex justify-between text-[11px]">
                  <span className="text-zinc-400">Zoom Out</span>
                  <span className="font-mono text-amber-300">{params.zoom_out_sec.toFixed(2)}s</span>
                </div>
                <input
                  type="range"
                  min={0.15}
                  max={2.0}
                  step={0.05}
                  value={params.zoom_out_sec}
                  onChange={(e) =>
                    setParams((p) => ({ ...p, zoom_out_sec: Number(e.target.value) }))
                  }
                  className="w-full accent-amber-500"
                />
              </label>
            </div>
          </div>

          {/* 2. Visual Emphasis Mode */}
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-3 text-xs">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
              2. Visual Emphasis Mode
            </h3>
            <div className="grid grid-cols-3 gap-1.5">
              {(
                [
                  { id: "zoom_only", label: "Zoom Only" },
                  { id: "spotlight_dim", label: "Spotlight Dim" },
                  { id: "highlight_box", label: "Highlight Box" },
                ] as { id: EmphasisMode; label: string }[]
              ).map((m) => (
                <button
                  key={m.id}
                  type="button"
                  onClick={() => setParams((p) => ({ ...p, emphasis_mode: m.id }))}
                  className={`rounded-lg border px-2 py-1.5 font-medium transition ${
                    params.emphasis_mode === m.id
                      ? "border-amber-400 bg-amber-500/15 text-amber-200"
                      : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:border-zinc-600"
                  }`}
                >
                  {m.label}
                </button>
              ))}
            </div>

            {params.emphasis_mode !== "zoom_only" && (
              <div className="space-y-2.5 rounded-lg border border-zinc-800/80 bg-zinc-950/60 p-3">
                <div className="grid grid-cols-2 gap-2">
                  <label className="space-y-0.5">
                    <div className="flex justify-between text-[11px] text-zinc-400">
                      <span>Focus Width</span>
                      <span className="font-mono">{Math.round(params.focus_box_width * 100)}%</span>
                    </div>
                    <input
                      type="range"
                      min={0.08}
                      max={0.85}
                      step={0.01}
                      value={params.focus_box_width}
                      onChange={(e) =>
                        setParams((p) => ({ ...p, focus_box_width: Number(e.target.value) }))
                      }
                      className="w-full accent-amber-500"
                    />
                  </label>
                  <label className="space-y-0.5">
                    <div className="flex justify-between text-[11px] text-zinc-400">
                      <span>Focus Height</span>
                      <span className="font-mono">{Math.round(params.focus_box_height * 100)}%</span>
                    </div>
                    <input
                      type="range"
                      min={0.06}
                      max={0.85}
                      step={0.01}
                      value={params.focus_box_height}
                      onChange={(e) =>
                        setParams((p) => ({ ...p, focus_box_height: Number(e.target.value) }))
                      }
                      className="w-full accent-amber-500"
                    />
                  </label>
                </div>

                {params.emphasis_mode === "spotlight_dim" ? (
                  <label className="space-y-0.5 block">
                    <div className="flex justify-between text-[11px] text-zinc-400">
                      <span>Outside Dim Darkness</span>
                      <span className="font-mono">{Math.round(params.dim_opacity * 100)}%</span>
                    </div>
                    <input
                      type="range"
                      min={0.15}
                      max={0.9}
                      step={0.02}
                      value={params.dim_opacity}
                      onChange={(e) =>
                        setParams((p) => ({ ...p, dim_opacity: Number(e.target.value) }))
                      }
                      className="w-full accent-amber-500"
                    />
                  </label>
                ) : (
                  <div className="space-y-2">
                    <div className="flex items-center justify-between">
                      <span className="text-[11px] text-zinc-400">Highlight Color</span>
                      <div className="flex items-center gap-1.5">
                        {HIGHLIGHT_SWATCHES.map((hex) => (
                          <button
                            key={hex}
                            type="button"
                            onClick={() => setParams((p) => ({ ...p, highlight_color: hex }))}
                            style={{ backgroundColor: hex }}
                            className={`h-4 w-4 rounded-full border ${
                              params.highlight_color.toUpperCase() === hex
                                ? "border-white ring-2 ring-amber-400/60"
                                : "border-zinc-600"
                            }`}
                          />
                        ))}
                      </div>
                    </div>
                    <label className="space-y-0.5 block">
                      <div className="flex justify-between text-[11px] text-zinc-400">
                        <span>Border Thickness</span>
                        <span className="font-mono">{params.highlight_border_px.toFixed(0)}px</span>
                      </div>
                      <input
                        type="range"
                        min={2}
                        max={16}
                        step={1}
                        value={params.highlight_border_px}
                        onChange={(e) =>
                          setParams((p) => ({ ...p, highlight_border_px: Number(e.target.value) }))
                        }
                        className="w-full accent-amber-500"
                      />
                    </label>
                  </div>
                )}
              </div>
            )}
          </div>

          {/* 3. Synced Smooth SFX */}
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-3 text-xs">
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
                3. Synced Smooth SFX
              </h3>
              <button
                type="button"
                onClick={() => setParams((p) => ({ ...p, sfx_muted: !p.sfx_muted }))}
                className={`inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-[11px] ${
                  params.sfx_muted
                    ? "border-rose-500/40 bg-rose-500/10 text-rose-300"
                    : "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                }`}
              >
                {params.sfx_muted ? (
                  <>
                    <VolumeX className="h-3 w-3" /> Muted
                  </>
                ) : (
                  <>
                    <Volume2 className="h-3 w-3" /> Active
                  </>
                )}
              </button>
            </div>

            <div className="flex items-center gap-2">
              <select
                value={params.sfx_preset}
                onChange={(e) =>
                  setParams((p) => ({ ...p, sfx_preset: e.target.value as SfxPresetId }))
                }
                disabled={params.sfx_muted}
                className="flex-1 rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200 disabled:opacity-40"
              >
                {sfxPresets.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.name} — {s.tagline}
                  </option>
                ))}
              </select>
              <button
                type="button"
                onClick={() => playSfxSample(params.sfx_preset)}
                disabled={params.sfx_muted || params.sfx_preset === "none"}
                className="inline-flex items-center gap-1 rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200 hover:border-amber-400 disabled:opacity-40"
                title="Listen to SFX preset"
              >
                <Play className="h-3 w-3 text-amber-400" />
                Test
              </button>
            </div>

            {!params.sfx_muted && params.sfx_preset !== "none" && (
              <label className="space-y-0.5 block">
                <div className="flex justify-between text-[11px] text-zinc-400">
                  <span>SFX Volume</span>
                  <span className="font-mono text-amber-300">{params.sfx_volume_db.toFixed(0)} dB</span>
                </div>
                <input
                  type="range"
                  min={-24}
                  max={0}
                  step={1}
                  value={params.sfx_volume_db}
                  onChange={(e) =>
                    setParams((p) => ({ ...p, sfx_volume_db: Number(e.target.value) }))
                  }
                  className="w-full accent-amber-500"
                />
              </label>
            )}
          </div>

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

          {/* Apply & Undo/Remove Actions */}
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
              Apply Screen Focus to V{trackIndex}
            </button>
            <button
              type="button"
              onClick={handleRemove}
              disabled={!resolveConnected || removing}
              title="Undo & remove Screen Focus animation + synced SFX clips"
              className="inline-flex items-center gap-1.5 rounded-xl border border-zinc-700 bg-zinc-950 px-3.5 py-2.5 text-xs font-medium text-zinc-300 transition hover:border-rose-500/50 hover:text-rose-300 disabled:opacity-40"
            >
              {removing ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Square className="h-3.5 w-3.5" />
              )}
              Undo / Remove
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
