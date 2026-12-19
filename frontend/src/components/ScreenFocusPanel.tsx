import { useCallback, useEffect, useRef, useState } from "react";
import {
  Clock,
  Crosshair,
  Eye,
  Film,
  ImagePlus,
  Layers,
  Loader2,
  MapPin,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Repeat,
  RotateCcw,
  RotateCw,
  Sliders,
  Sparkles,
  Square,
  Trash2,
  Video,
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
  fetchScreenFocusVideoPreview,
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
  type TimingMode,
} from "../screenFocusApi";
import { useWorkflowStepBinding } from "../workflowContext";

interface ScreenFocusPanelProps {
  resolveConnected: boolean;
  onApplied?: () => void;
}

const DEFAULT_PARAMS: ScreenFocusParams = {
  preset_id: "gmail_left_to_right",
  timing_mode: "auto_paced",
  waypoints: [
    { x: 0.26, y: 0.34, zoom: 1.6, hold_sec: 0.35 },
    { x: 0.72, y: 0.34, zoom: 1.6, hold_sec: 0.35 },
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
const PLAYBACK_SPEEDS = [0.5, 1, 1.5, 2] as const;

type BoxDragKind = "move" | "nw" | "ne" | "sw" | "se" | "n" | "s" | "e" | "w";

interface BoxDragSession {
  kind: BoxDragKind;
  wpIdx: number;
  startClientX: number;
  startClientY: number;
  stageW: number;
  stageH: number;
  origX: number;
  origY: number;
  origEffW: number;
  origEffH: number;
  origRawW: number;
  origRawH: number;
  shape: FocusBoxShape;
}

interface EvaluatedPose {
  zoom: number;
  fx: number;
  fy: number;
  boxW: number;
  boxH: number;
  cornerRadius: number;
  spotAlpha: number;
  hlAlpha: number;
}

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

function evaluatePoseAtTime(
  tSec: number,
  totalSec: number,
  params: ScreenFocusParams,
  tlW: number,
  tlH: number
): EvaluatedPose {
  const wps = params.waypoints;
  if (!wps.length) {
    return {
      zoom: 1,
      fx: 0.5,
      fy: 0.5,
      boxW: params.focus_box_width,
      boxH: params.focus_box_height,
      cornerRadius: params.focus_box_corner_radius,
      spotAlpha: 0,
      hlAlpha: 0,
    };
  }

  const dur = Math.max(0.5, totalSec);

  interface Stop {
    t: number;
    pose: EvaluatedPose;
  }
  const stops: Stop[] = [];

  const poseFor = (wp: FocusWaypoint): EvaluatedPose => {
    const v = resolveWaypointVisual(wp, params, tlW, tlH);
    return {
      zoom: wp.zoom,
      fx: wp.x,
      fy: wp.y,
      boxW: v.w,
      boxH: v.h,
      cornerRadius: v.cornerRadius,
      spotAlpha: v.spotAlpha,
      hlAlpha: v.hlAlpha,
    };
  };

  if (params.timing_mode === "timestamp_pinned") {
    const timed = wps
      .map((wp, idx) => ({
        t:
          wp.time_sec != null
            ? clamp(wp.time_sec, 0.05, Math.max(0.06, dur - 0.05))
            : clamp((dur * (idx + 1)) / (wps.length + 1), 0.05, Math.max(0.06, dur - 0.05)),
        wp,
      }))
      .sort((a, b) => a.t - b.t);

    const firstPose = poseFor(timed[0].wp);
    const unzoomedFirst: EvaluatedPose = { ...firstPose, zoom: 1, spotAlpha: 0, hlAlpha: 0 };
    stops.push({ t: 0, pose: unzoomedFirst });

    const zoomInDur = Math.max(0.08, Math.min(params.zoom_in_sec, timed[0].t));
    const zoomInStart = Math.max(0, timed[0].t - zoomInDur);
    if (zoomInStart > 0.03) {
      stops.push({ t: zoomInStart, pose: unzoomedFirst });
    }

    let lastHoldEnd = timed[0].t;
    for (let i = 0; i < timed.length; i++) {
      const { t, wp } = timed[i];
      const p = poseFor(wp);
      stops.push({ t, pose: p });
      const maxHold =
        i < timed.length - 1
          ? Math.max(0, timed[i + 1].t - t - 0.12)
          : Math.max(0, dur - t - 0.08);
      const effHold = Math.min(Math.max(0, wp.hold_sec), maxHold);
      lastHoldEnd = t + effHold;
      if (effHold > 0.03) {
        stops.push({ t: lastHoldEnd, pose: p });
      }
    }

    const lastPose = poseFor(timed[timed.length - 1].wp);
    const unzoomedLast: EvaluatedPose = { ...lastPose, zoom: 1, spotAlpha: 0, hlAlpha: 0 };
    const zoomOutDur = Math.max(0.08, Math.min(params.zoom_out_sec, Math.max(0.08, dur - lastHoldEnd)));
    const zoomOutEnd = Math.min(dur, lastHoldEnd + zoomOutDur);
    stops.push({ t: zoomOutEnd, pose: unzoomedLast });
    if (zoomOutEnd < dur - 0.02) {
      stops.push({ t: dur, pose: unzoomedLast });
    }
  } else {
    const totalHold = wps.reduce((acc, w) => acc + Math.max(0, w.hold_sec), 0);
    const rawPan = wps.length > 1 ? Math.max(0, params.pan_sec) : 0;
    const rawTotal = Math.max(0.1, params.zoom_in_sec) + totalHold + rawPan + Math.max(0.1, params.zoom_out_sec);
    const scale = rawTotal > dur * 0.98 ? (dur * 0.98) / rawTotal : 1;
    const tIn = Math.max(0.08, params.zoom_in_sec * scale);
    const tOut = Math.max(0.08, params.zoom_out_sec * scale);
    const tPan = rawPan * scale;
    let holds = wps.map((w) => Math.max(0, w.hold_sec * scale));
    const used = tIn + tOut + tPan + holds.reduce((a, b) => a + b, 0);
    const slack = Math.max(0, dur - used);
    if (slack > 0.02) {
      holds = holds.map((h) => h + slack / wps.length);
    }

    const p0 = poseFor(wps[0]);
    stops.push({ t: 0, pose: { ...p0, zoom: 1, spotAlpha: 0, hlAlpha: 0 } });

    let cursor = tIn;
    const segPan = wps.length > 1 ? tPan / (wps.length - 1) : 0;
    for (let i = 0; i < wps.length; i++) {
      const pi = poseFor(wps[i]);
      stops.push({ t: cursor, pose: pi });
      if (holds[i] > 0.03) {
        cursor += holds[i];
        stops.push({ t: cursor, pose: pi });
      }
      if (i < wps.length - 1) {
        cursor += segPan;
      }
    }
    const pLast = poseFor(wps[wps.length - 1]);
    stops.push({ t: Math.max(dur, cursor + tOut), pose: { ...pLast, zoom: 1, spotAlpha: 0, hlAlpha: 0 } });
  }

  const clampedT = clamp(tSec, 0, stops[stops.length - 1].t);
  for (let i = 0; i < stops.length - 1; i++) {
    const a = stops[i];
    const b = stops[i + 1];
    if (clampedT >= a.t && clampedT <= b.t) {
      const span = Math.max(0.0001, b.t - a.t);
      const u = smoothstep((clampedT - a.t) / span);
      return {
        zoom: a.pose.zoom + (b.pose.zoom - a.pose.zoom) * u,
        fx: a.pose.fx + (b.pose.fx - a.pose.fx) * u,
        fy: a.pose.fy + (b.pose.fy - a.pose.fy) * u,
        boxW: a.pose.boxW + (b.pose.boxW - a.pose.boxW) * u,
        boxH: a.pose.boxH + (b.pose.boxH - a.pose.boxH) * u,
        cornerRadius: a.pose.cornerRadius + (b.pose.cornerRadius - a.pose.cornerRadius) * u,
        spotAlpha: a.pose.spotAlpha + (b.pose.spotAlpha - a.pose.spotAlpha) * u,
        hlAlpha: a.pose.hlAlpha + (b.pose.hlAlpha - a.pose.hlAlpha) * u,
      };
    }
  }
  return stops[stops.length - 1].pose;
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
  const [previewVideoUrl, setPreviewVideoUrl] = useState<string | null>(null);
  const [videoDuration, setVideoDuration] = useState<number>(3.5);
  const [videoCurrentTime, setVideoCurrentTime] = useState<number>(0);
  const [videoPlaying, setVideoPlaying] = useState<boolean>(false);
  const [playbackRate, setPlaybackRate] = useState<number>(1);
  const [loopVideo, setLoopVideo] = useState<boolean>(true);
  const [viewMode, setViewMode] = useState<"edit_box" | "live_zoom">("edit_box");

  const [previewLabel, setPreviewLabel] = useState<string>("");
  const [attachedImagePath, setAttachedImagePath] = useState<string | null>(null);
  const [stageMediaDims, setStageMediaDims] = useState<{ w: number; h: number } | null>(null);

  const [activeWpIdx, setActiveWpIdx] = useState<number>(0);
  const [draggingWpIdx, setDraggingWpIdx] = useState<number | null>(null);
  const [boxDrag, setBoxDrag] = useState<BoxDragSession | null>(null);
  const [draggingPinIdx, setDraggingPinIdx] = useState<number | null>(null);

  const [loadingCtx, setLoadingCtx] = useState(false);
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [loadingVideo, setLoadingVideo] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [applying, setApplying] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  // Static-image animated preview playback state (when no video clip is loaded)
  const [playingStatic, setPlayingStatic] = useState(false);
  const [staticAnimPose, setStaticAnimPose] = useState<EvaluatedPose>({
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
  const videoRafRef = useRef<number | null>(null);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const scrubberRef = useRef<HTMLDivElement | null>(null);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const workflowHydratedRef = useRef(false);

  useWorkflowStepBinding("screen_focus", {
    getConfig: () => ({
      params,
      source_mode: sourceMode,
      track_index: trackIndex,
      audio_track_index: audioTrackIndex,
      use_mark_in_out: useMarkInOut,
      duration_sec: durationSec,
      selected_clip_indices: selectedClipIndices,
    }),
    loadConfig: (cfg) => {
      workflowHydratedRef.current = true;
      if (cfg.params && typeof cfg.params === "object") {
        const incoming = cfg.params as Partial<ScreenFocusParams>;
        setParams({
          ...DEFAULT_PARAMS,
          ...incoming,
          waypoints: Array.isArray(incoming.waypoints) ? incoming.waypoints : DEFAULT_PARAMS.waypoints,
        });
      }
      if (typeof cfg.source_mode === "string") setSourceMode(cfg.source_mode as ScreenFocusSourceMode);
      if (typeof cfg.track_index === "number") setTrackIndex(cfg.track_index);
      if (typeof cfg.audio_track_index === "number") setAudioTrackIndex(cfg.audio_track_index);
      if (typeof cfg.use_mark_in_out === "boolean") setUseMarkInOut(cfg.use_mark_in_out);
      if (typeof cfg.duration_sec === "number") setDurationSec(cfg.duration_sec);
      if (Array.isArray(cfg.selected_clip_indices)) {
        setSelectedClipIndices(cfg.selected_clip_indices.filter((n): n is number => typeof n === "number"));
      }
    },
    getSummary: () => `Screen Focus · V${trackIndex} · ${params.waypoints.length} wp · ${params.emphasis_mode}`,
    getTrackIndex: () => trackIndex,
  });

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
          if (!workflowHydratedRef.current) {
            setDurationSec(span);
          }
        }
        const marked = res.clips.filter((c) => c.in_marked_range).map((c) => c.clip_index);
        if (!silent && !workflowHydratedRef.current) {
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
      if (
        document.visibilityState === "visible" &&
        !applying &&
        !removing &&
        !loadingPreview &&
        !loadingVideo
      ) {
        void refreshContext(trackIndex, audioTrackIndex, true);
      }
    }, 3500);
    return () => {
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onFocus);
      window.clearInterval(timer);
    };
  }, [
    resolveConnected,
    trackIndex,
    audioTrackIndex,
    applying,
    removing,
    loadingPreview,
    loadingVideo,
    refreshContext,
  ]);

  // Smooth rAF time tracker while video is playing
  useEffect(() => {
    if (!videoPlaying) {
      if (videoRafRef.current) cancelAnimationFrame(videoRafRef.current);
      return;
    }
    const tick = () => {
      if (videoRef.current) {
        setVideoCurrentTime(videoRef.current.currentTime);
      }
      videoRafRef.current = requestAnimationFrame(tick);
    };
    videoRafRef.current = requestAnimationFrame(tick);
    return () => {
      if (videoRafRef.current) cancelAnimationFrame(videoRafRef.current);
    };
  }, [videoPlaying]);

  useEffect(() => {
    if (videoRef.current) {
      videoRef.current.playbackRate = playbackRate;
    }
  }, [playbackRate, previewVideoUrl]);

  const seekVideoTo = useCallback((targetSec: number) => {
    const v = videoRef.current;
    if (!v) return;
    const maxD = Number.isFinite(v.duration) && v.duration > 0 ? v.duration : videoDuration;
    const nextT = clamp(targetSec, 0, Math.max(0.01, maxD));
    v.currentTime = nextT;
    setVideoCurrentTime(nextT);
  }, [videoDuration]);

  const toggleVideoPlayPause = useCallback(() => {
    const v = videoRef.current;
    if (!v) return;
    if (v.paused) {
      if (v.currentTime >= (v.duration || videoDuration) - 0.05) {
        v.currentTime = 0;
      }
      void v.play().catch(() => {});
      setVideoPlaying(true);
    } else {
      v.pause();
      setVideoPlaying(false);
    }
  }, [videoDuration]);

  const stepVideoBy = useCallback(
    (deltaSec: number) => {
      const v = videoRef.current;
      if (!v) return;
      seekVideoTo(v.currentTime + deltaSec);
    },
    [seekVideoTo]
  );

  const handleLoadVideoClip = async () => {
    if (!resolveConnected) {
      setError("Connect DaVinci Resolve first to load the marked video clip.");
      return;
    }
    setLoadingVideo(true);
    setError(null);
    try {
      await refreshContext(trackIndex, audioTrackIndex, true);
      const res = await fetchScreenFocusVideoPreview({
        track_index: trackIndex,
        clip_index: !useMarkInOut && selectedClipIndices.length > 0 ? selectedClipIndices[0] : null,
        use_mark_in_out: useMarkInOut,
      });
      setSourceMode("timeline_clip");
      setPreviewVideoUrl(res.video_url);
      setPreviewUrl(null);
      setVideoDuration(res.duration_sec);
      setDurationSec(res.duration_sec);
      setVideoCurrentTime(0);
      setVideoPlaying(false);
      setViewMode("edit_box");
      setPreviewLabel(
        `V${trackIndex}: ${res.clip_name} (${fmtTime(res.segment_start_sec)} → ${fmtTime(res.segment_end_sec)}, Video-Only)`
      );

      // Default to timestamp-pinned mode when video clip is loaded and seed timestamps cleanly
      setParams((prev) => {
        const n = Math.max(1, prev.waypoints.length);
        const seeded = prev.waypoints.map((wp, idx) => ({
          ...wp,
          time_sec:
            wp.time_sec != null && wp.time_sec <= res.duration_sec
              ? wp.time_sec
              : Number(clamp((res.duration_sec * (idx + 1)) / (n + 1), 0.1, Math.max(0.2, res.duration_sec - 0.1)).toFixed(2)),
        }));
        return {
          ...prev,
          timing_mode: "timestamp_pinned",
          waypoints: seeded,
        };
      });

      setStatusMsg(
        `Loaded video-only clip "${res.clip_name}" (${res.duration_sec.toFixed(1)}s). Scrub or press Space to play, press W to pin a waypoint at the current time.`
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load marked video clip.");
    } finally {
      setLoadingVideo(false);
    }
  };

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
      setPreviewVideoUrl(null);
      setVideoPlaying(false);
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
      setPreviewVideoUrl(null);
      setVideoPlaying(false);
      setPreviewUrl(res.preview_url);
      setPreviewLabel(
        `${res.file_name}${res.width && res.height ? ` (${res.width}×${res.height})` : ""}`
      );
      setStatusMsg(`Attached screenshot "${file.name}". Drag corners of the focus box or waypoints.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to upload screenshot.");
    } finally {
      setUploading(false);
      e.target.value = "";
    }
  };

  const updateWaypoint = useCallback((idx: number, patch: Partial<FocusWaypoint>) => {
    setParams((prev) => {
      const next = prev.waypoints.map((wp, i) => (i === idx ? { ...wp, ...patch } : wp));
      return { ...prev, preset_id: "custom", waypoints: next };
    });
  }, []);

  const addWaypointAtTime = useCallback(
    (atSec?: number) => {
      setParams((prev) => {
        if (prev.waypoints.length >= 8) return prev;
        const last = prev.waypoints[prev.waypoints.length - 1] ?? {
          x: 0.5,
          y: 0.5,
          zoom: 1.6,
          hold_sec: 0.3,
        };
        const tVal =
          atSec != null
            ? Number(clamp(atSec, 0.05, Math.max(0.1, videoDuration - 0.05)).toFixed(2))
            : prev.timing_mode === "timestamp_pinned"
              ? Number(clamp(videoCurrentTime, 0.05, Math.max(0.1, videoDuration - 0.05)).toFixed(2))
              : undefined;
        const nextWp: FocusWaypoint = {
          x: Number(clamp(last.x + 0.1, 0.1, 0.9).toFixed(3)),
          y: Number(clamp(last.y + 0.06, 0.1, 0.9).toFixed(3)),
          zoom: last.zoom,
          hold_sec: 0.35,
          time_sec: tVal,
          box_shape: last.box_shape ?? "rect",
          box_width: last.box_width ?? prev.focus_box_width,
          box_height: last.box_height ?? prev.focus_box_height,
          emphasis_mode: last.emphasis_mode ?? null,
        };
        const nextList = [...prev.waypoints, nextWp];
        setActiveWpIdx(nextList.length - 1);
        return {
          ...prev,
          preset_id: "custom",
          waypoints: nextList,
        };
      });
    },
    [videoCurrentTime, videoDuration]
  );

  const removeWaypoint = useCallback((idx: number) => {
    setParams((prev) => {
      if (prev.waypoints.length <= 1) return prev;
      const next = prev.waypoints.filter((_, i) => i !== idx);
      setActiveWpIdx((cur) => Math.max(0, Math.min(cur, next.length - 1)));
      return { ...prev, preset_id: "custom", waypoints: next };
    });
  }, []);

  // Keyboard shortcuts: Space (Play/Pause), Left/Right (-1s/+1s), W (Pin Waypoint), Delete/Backspace (Remove Waypoint)
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      if (e.code === "Space" && previewVideoUrl) {
        e.preventDefault();
        toggleVideoPlayPause();
      } else if (e.key === "ArrowLeft" && previewVideoUrl) {
        e.preventDefault();
        stepVideoBy(-1);
      } else if (e.key === "ArrowRight" && previewVideoUrl) {
        e.preventDefault();
        stepVideoBy(1);
      } else if ((e.key === "w" || e.key === "W") && previewVideoUrl) {
        e.preventDefault();
        addWaypointAtTime(videoRef.current?.currentTime ?? videoCurrentTime);
      } else if ((e.key === "Delete" || e.key === "Backspace") && params.waypoints.length > 1) {
        e.preventDefault();
        removeWaypoint(activeWpIdx);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    previewVideoUrl,
    toggleVideoPlayPause,
    stepVideoBy,
    addWaypointAtTime,
    removeWaypoint,
    activeWpIdx,
    params.waypoints.length,
    videoCurrentTime,
  ]);

  // Pointer drag on preview canvas to position waypoints OR resize 8-handle focus box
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

  const tlW = ctx?.timeline_width ?? 1920;
  const tlH = ctx?.timeline_height ?? 1080;
  const stageW = stageMediaDims?.w ?? tlW;
  const stageH = stageMediaDims?.h ?? tlH;

  const startBoxDrag = (kind: BoxDragKind, e: React.PointerEvent) => {
    e.stopPropagation();
    if (!stageRef.current) return;
    const rect = stageRef.current.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const wp = params.waypoints[activeWpIdx] ?? params.waypoints[0];
    const vis = resolveWaypointVisual(wp, params, stageW, stageH);
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    setBoxDrag({
      kind,
      wpIdx: activeWpIdx,
      startClientX: e.clientX,
      startClientY: e.clientY,
      stageW: rect.width,
      stageH: rect.height,
      origX: wp.x,
      origY: wp.y,
      origEffW: vis.w,
      origEffH: vis.h,
      origRawW: wp.box_width ?? params.focus_box_width,
      origRawH: wp.box_height ?? params.focus_box_height,
      shape: vis.shape,
    });
  };

  const handleStagePointerMove = (e: React.PointerEvent) => {
    if (boxDrag) {
      const dx = (e.clientX - boxDrag.startClientX) / boxDrag.stageW;
      const dy = (e.clientY - boxDrag.startClientY) / boxDrag.stageH;

      if (boxDrag.kind === "move") {
        const nx = clamp(boxDrag.origX + dx, 0.04, 0.96);
        const ny = clamp(boxDrag.origY + dy, 0.04, 0.96);
        updateWaypoint(boxDrag.wpIdx, {
          x: Number(nx.toFixed(3)),
          y: Number(ny.toFixed(3)),
        });
        return;
      }

      const isUniform = boxDrag.shape === "square" || boxDrag.shape === "circle";
      if (isUniform) {
        // Uniform 1:1 resize for square/circle (keeps center cleanly anchored on target)
        let delta = 0;
        if (boxDrag.kind.includes("e")) delta += dx;
        if (boxDrag.kind.includes("w")) delta -= dx;
        if (boxDrag.kind.includes("s")) delta += dy;
        if (boxDrag.kind.includes("n")) delta -= dy;
        const axisDiv = boxDrag.kind.length === 2 ? 1.0 : 1.5;
        const baseSize = Math.max(boxDrag.origRawH, boxDrag.origRawW);
        const newSize = clamp(baseSize + (delta * 2) / axisDiv, 0.08, 0.88);
        const rounded = Number(newSize.toFixed(3));
        updateWaypoint(boxDrag.wpIdx, { box_width: rounded, box_height: rounded });
        return;
      }

      // Free rectangular mobile-crop resize: anchor opposite edge/corner!
      let left = boxDrag.origX - boxDrag.origEffW / 2;
      let right = boxDrag.origX + boxDrag.origEffW / 2;
      let top = boxDrag.origY - boxDrag.origEffH / 2;
      let bottom = boxDrag.origY + boxDrag.origEffH / 2;

      if (boxDrag.kind.includes("w")) left = clamp(left + dx, 0.01, right - 0.06);
      if (boxDrag.kind.includes("e")) right = clamp(right + dx, left + 0.06, 0.99);
      if (boxDrag.kind.includes("n")) top = clamp(top + dy, 0.01, bottom - 0.05);
      if (boxDrag.kind.includes("s")) bottom = clamp(bottom + dy, top + 0.05, 0.99);

      const newW = clamp(right - left, 0.06, 0.95);
      const newH = clamp(bottom - top, 0.05, 0.95);
      const newX = clamp((left + right) / 2, 0.04, 0.96);
      const newY = clamp((top + bottom) / 2, 0.04, 0.96);

      updateWaypoint(boxDrag.wpIdx, {
        x: Number(newX.toFixed(3)),
        y: Number(newY.toFixed(3)),
        box_width: Number(newW.toFixed(3)),
        box_height: Number(newH.toFixed(3)),
      });
      return;
    }

    if (draggingWpIdx !== null) {
      moveWaypointToEvent(draggingWpIdx, e);
    }
  };

  const handleStagePointerUp = () => {
    setBoxDrag(null);
    setDraggingWpIdx(null);
  };

  // Scrubber click/drag + waypoint pin drag
  const timeFromScrubberEvent = (e: React.PointerEvent | React.MouseEvent): number => {
    if (!scrubberRef.current) return 0;
    const rect = scrubberRef.current.getBoundingClientRect();
    if (rect.width <= 0) return 0;
    const frac = clamp((e.clientX - rect.left) / rect.width, 0, 1);
    return Number((frac * Math.max(0.25, videoDuration)).toFixed(2));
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

  // Interactive Live Animation Preview (for static screenshot / live frame mode)
  const playStaticPreviewAnimation = () => {
    if (previewVideoUrl) {
      setViewMode("live_zoom");
      if (videoRef.current) {
        videoRef.current.currentTime = 0;
        void videoRef.current.play().catch(() => {});
        setVideoPlaying(true);
      }
      playSfxSample(params.sfx_preset);
      return;
    }
    if (rafRef.current) cancelAnimationFrame(rafRef.current);
    if (!params.waypoints.length) return;

    setPlayingStatic(true);
    playSfxSample(params.sfx_preset);
    const totalSec = Math.max(1.2, durationSec);
    const tStart = performance.now();

    const tick = (now: number) => {
      const elapsed = (now - tStart) / 1000;
      if (elapsed >= totalSec) {
        setStaticAnimPose(evaluatePoseAtTime(0, totalSec, params, stageW, stageH));
        setPlayingStatic(false);
        return;
      }
      setStaticAnimPose(evaluatePoseAtTime(elapsed, totalSec, params, stageW, stageH));
      rafRef.current = requestAnimationFrame(tick);
    };
    rafRef.current = requestAnimationFrame(tick);
  };

  useEffect(() => {
    return () => {
      if (rafRef.current) cancelAnimationFrame(rafRef.current);
      if (videoRafRef.current) cancelAnimationFrame(videoRafRef.current);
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
        duration_sec: previewVideoUrl ? videoDuration : durationSec,
        timeline_fps: ctx?.timeline_fps ?? 24.0,
        timeline_width: stageW,
        timeline_height: stageH,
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

  const videoTracks = Array.from({ length: Math.max(4, ctx?.video_track_count ?? 4) }, (_, i) => i + 1);
  const audioTracks = Array.from({ length: Math.max(4, ctx?.audio_track_count ?? 4) }, (_, i) => i + 1);

  const activeWp = params.waypoints[activeWpIdx] ?? params.waypoints[0];
  const activeVisual = resolveWaypointVisual(activeWp, params, stageW, stageH);

  // Determine whether camera zoom is actively rendering on the stage
  const isLiveZoomRendered = (previewVideoUrl != null && viewMode === "live_zoom") || playingStatic;
  const activePose: EvaluatedPose = previewVideoUrl
    ? viewMode === "live_zoom"
      ? evaluatePoseAtTime(videoCurrentTime, videoDuration, params, stageW, stageH)
      : {
          zoom: 1,
          fx: activeWp.x,
          fy: activeWp.y,
          boxW: activeVisual.w,
          boxH: activeVisual.h,
          cornerRadius: activeVisual.cornerRadius,
          spotAlpha: activeVisual.spotAlpha,
          hlAlpha: activeVisual.hlAlpha,
        }
    : playingStatic
      ? staticAnimPose
      : {
          zoom: 1,
          fx: activeWp.x,
          fy: activeWp.y,
          boxW: activeVisual.w,
          boxH: activeVisual.h,
          cornerRadius: activeVisual.cornerRadius,
          spotAlpha: activeVisual.spotAlpha,
          hlAlpha: activeVisual.hlAlpha,
        };

  const maxShift = Math.max(0, (activePose.zoom - 1) * 50);
  const txPct = isLiveZoomRendered
    ? clamp((0.5 - activePose.fx) * activePose.zoom * 100, -maxShift, maxShift)
    : 0;
  const tyPct = isLiveZoomRendered
    ? clamp((0.5 - activePose.fy) * activePose.zoom * 100, -maxShift, maxShift)
    : 0;

  const liveBorderRadiusCss =
    activePose.cornerRadius >= 0.99 ? "9999px" : `${Math.round(activePose.cornerRadius * 28)}px`;
  const showInteractiveCropBox = !isLiveZoomRendered;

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
                Video Scrub · Mobile Crop Box · Lanczos 32-bit
              </span>
            </h2>
            <p className="text-xs text-zinc-400">
              Load your marked Resolve video clip (video-only), scrub to exact moments, drag the
              focus box corners directly on the preview, and animate with synced smooth SFX.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void handleLoadVideoClip()}
              disabled={!resolveConnected || loadingVideo}
              className="inline-flex items-center gap-1.5 rounded-lg bg-amber-500 px-3 py-1.5 text-xs font-semibold text-zinc-950 shadow-sm shadow-amber-500/20 transition hover:bg-amber-400 disabled:opacity-40"
            >
              {loadingVideo ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Video className="h-3.5 w-3.5" />
              )}
              Load Video Clip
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
              Pull Frame
            </button>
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
              onClick={() => void refreshContext()}
              disabled={!resolveConnected || loadingCtx}
              className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs font-medium text-zinc-200 transition hover:border-zinc-500 disabled:opacity-40"
            >
              {loadingCtx ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <RefreshCw className="h-3.5 w-3.5" />
              )}
              Sync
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
                  setParams((prev) => ({
                    ...preset.params,
                    timing_mode: prev.timing_mode,
                  }));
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
        {/* LEFT (7 cols): Interactive Video/Image Stage + Scrubber + Waypoints + Tracks */}
        <div className="space-y-4 lg:col-span-7">
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-3">
            {/* Stage Top Bar */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-xs font-semibold text-white">
                <Crosshair className="h-4 w-4 text-amber-400" />
                Interactive Focus Stage
                {previewLabel && (
                  <span className="max-w-[260px] truncate rounded bg-zinc-950 px-2 py-0.5 font-mono text-[10px] text-zinc-400">
                    {previewLabel}
                  </span>
                )}
              </div>

              <div className="flex flex-wrap items-center gap-1.5">
                {previewVideoUrl && (
                  <div className="inline-flex rounded-lg border border-zinc-700 bg-zinc-950 p-0.5 text-[11px]">
                    <button
                      type="button"
                      onClick={() => setViewMode("edit_box")}
                      className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 font-medium transition ${
                        viewMode === "edit_box"
                          ? "bg-amber-500 text-zinc-950"
                          : "text-zinc-400 hover:text-white"
                      }`}
                    >
                      <Sliders className="h-3 w-3" />
                      Edit Box
                    </button>
                    <button
                      type="button"
                      onClick={() => setViewMode("live_zoom")}
                      className={`inline-flex items-center gap-1 rounded-md px-2 py-0.5 font-medium transition ${
                        viewMode === "live_zoom"
                          ? "bg-emerald-500 text-zinc-950"
                          : "text-zinc-400 hover:text-white"
                      }`}
                    >
                      <Eye className="h-3 w-3" />
                      Live Zoom
                    </button>
                  </div>
                )}

                <button
                  type="button"
                  onClick={playStaticPreviewAnimation}
                  disabled={playingStatic}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-amber-500 px-2.5 py-1 text-xs font-semibold text-zinc-950 transition hover:bg-amber-400 disabled:opacity-50"
                >
                  <Play className="h-3 w-3" />
                  {playingStatic ? "Playing..." : "Preview + SFX"}
                </button>
              </div>
            </div>

            {/* Interactive Preview Stage — sized 1:1 to loaded media aspect so zero black pillarbox bars shift coordinates */}
            <div className="flex w-full justify-center rounded-lg border border-zinc-800/70 bg-zinc-950/60">
              <div
                ref={stageRef}
                onPointerMove={handleStagePointerMove}
                onPointerUp={handleStagePointerUp}
                onClick={(e) => {
                  if (!isLiveZoomRendered && draggingWpIdx === null && !boxDrag) {
                    moveWaypointToEvent(activeWpIdx, e as unknown as React.PointerEvent);
                  }
                }}
                style={{ aspectRatio: `${stageW} / ${stageH}`, maxHeight: "520px" }}
                className="relative w-full max-w-full select-none overflow-hidden rounded-lg border border-zinc-700 bg-zinc-950 cursor-crosshair"
              >
              {/* Animated Camera Layer */}
              <div
                style={{
                  transform: isLiveZoomRendered
                    ? `translate(${txPct.toFixed(2)}%, ${tyPct.toFixed(2)}%) scale(${activePose.zoom.toFixed(3)})`
                    : "none",
                  transformOrigin: "50% 50%",
                }}
                className="relative h-full w-full"
              >
                {previewVideoUrl ? (
                  <video
                    ref={videoRef}
                    src={previewVideoUrl}
                    muted
                    playsInline
                    loop={loopVideo}
                    onLoadedMetadata={(e) => {
                      const d = e.currentTarget.duration;
                      if (Number.isFinite(d) && d > 0) {
                        setVideoDuration(Number(d.toFixed(2)));
                      }
                      const vw = e.currentTarget.videoWidth;
                      const vh = e.currentTarget.videoHeight;
                      if (vw > 0 && vh > 0) {
                        setStageMediaDims({ w: vw, h: vh });
                      }
                      e.currentTarget.playbackRate = playbackRate;
                    }}
                    onTimeUpdate={(e) => setVideoCurrentTime(e.currentTarget.currentTime)}
                    onEnded={() => {
                      if (!loopVideo) setVideoPlaying(false);
                    }}
                    className="pointer-events-none h-full w-full"
                  />
                ) : previewUrl ? (
                  <img
                    src={previewUrl}
                    alt="Screen Focus Target"
                    draggable={false}
                    onLoad={(e) => {
                      const nw = e.currentTarget.naturalWidth;
                      const nh = e.currentTarget.naturalHeight;
                      if (nw > 0 && nh > 0) {
                        setStageMediaDims({ w: nw, h: nh });
                      }
                    }}
                    className="pointer-events-none h-full w-full"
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
                    <Video className="h-7 w-7 text-amber-400/80" />
                    <span className="mt-2 text-xs font-medium text-zinc-200">
                      Click &quot;Load Video Clip&quot; to play &amp; scrub your marked Resolve clip
                    </span>
                    <span className="mt-1 text-[11px] text-zinc-400">
                      Or pull a single frame / attach a macOS screenshot, then drag the focus box
                      corners directly on the preview.
                    </span>
                  </div>
                )}

                {/* Spotlight Dim Overlay */}
                {activePose.spotAlpha > 0.005 && (
                  <div className="pointer-events-none absolute inset-0">
                    <div
                      style={{
                        position: "absolute",
                        left: `${activePose.fx * 100}%`,
                        top: `${activePose.fy * 100}%`,
                        width: `${activePose.boxW * 100}%`,
                        height: `${activePose.boxH * 100}%`,
                        transform: "translate(-50%, -50%)",
                        borderRadius: liveBorderRadiusCss,
                        boxShadow: `0 0 0 9999px rgba(0, 0, 0, ${activePose.spotAlpha.toFixed(3)})`,
                        border: "1px dashed rgba(245,158,11,0.55)",
                      }}
                    />
                  </div>
                )}

                {/* Highlight Box Overlay */}
                {activePose.hlAlpha > 0.005 && (
                  <div
                    className="pointer-events-none absolute"
                    style={{
                      left: `${activePose.fx * 100}%`,
                      top: `${activePose.fy * 100}%`,
                      width: `${activePose.boxW * 100}%`,
                      height: `${activePose.boxH * 100}%`,
                      transform: "translate(-50%, -50%)",
                      borderRadius: liveBorderRadiusCss,
                      border: `${Math.max(2, params.highlight_border_px * 0.6)}px solid ${params.highlight_color}`,
                      opacity: activePose.hlAlpha,
                      boxShadow: `0 0 14px ${params.highlight_color}66`,
                    }}
                  />
                )}
              </div>

              {/* 8-Handle Mobile-Crop Interactive Focus Box (Edit Mode) */}
              {showInteractiveCropBox && (
                <div
                  onPointerDown={(e) => startBoxDrag("move", e)}
                  onClick={(e) => e.stopPropagation()}
                  style={{
                    left: `${activeWp.x * 100}%`,
                    top: `${activeWp.y * 100}%`,
                    width: `${activeVisual.w * 100}%`,
                    height: `${activeVisual.h * 100}%`,
                    transform: "translate(-50%, -50%)",
                    borderRadius: liveBorderRadiusCss,
                  }}
                  className="absolute cursor-move border border-sky-400/90 bg-sky-400/5 shadow-[0_0_0_1px_rgba(0,0,0,0.5)]"
                >
                  {/* Dimension badge */}
                  <div className="pointer-events-none absolute -top-5 left-1/2 -translate-x-1/2 whitespace-nowrap rounded bg-zinc-950/90 px-1.5 py-0.5 font-mono text-[9px] text-sky-300 border border-sky-500/40">
                    WP{activeWpIdx + 1} · {activeVisual.shape.toUpperCase()} ·{" "}
                    {Math.round(activeVisual.w * 100)}%×{Math.round(activeVisual.h * 100)}%
                  </div>

                  {/* 4 Corner Handles (Mobile-Crop L-brackets) */}
                  <div
                    onPointerDown={(e) => startBoxDrag("nw", e)}
                    title="Drag corner to resize"
                    className="absolute -left-2 -top-2 h-4 w-4 cursor-nwse-resize rounded-tl border-l-[3px] border-t-[3px] border-white drop-shadow"
                  />
                  <div
                    onPointerDown={(e) => startBoxDrag("ne", e)}
                    title="Drag corner to resize"
                    className="absolute -right-2 -top-2 h-4 w-4 cursor-nesw-resize rounded-tr border-r-[3px] border-t-[3px] border-white drop-shadow"
                  />
                  <div
                    onPointerDown={(e) => startBoxDrag("sw", e)}
                    title="Drag corner to resize"
                    className="absolute -bottom-2 -left-2 h-4 w-4 cursor-nesw-resize rounded-bl border-b-[3px] border-l-[3px] border-white drop-shadow"
                  />
                  <div
                    onPointerDown={(e) => startBoxDrag("se", e)}
                    title="Drag corner to resize"
                    className="absolute -bottom-2 -right-2 h-4 w-4 cursor-nwse-resize rounded-br border-b-[3px] border-r-[3px] border-white drop-shadow"
                  />

                  {/* 4 Edge Handles */}
                  <div
                    onPointerDown={(e) => startBoxDrag("n", e)}
                    title="Drag top edge to resize height"
                    className="absolute -top-1.5 left-1/2 h-2 w-7 -translate-x-1/2 cursor-ns-resize rounded-full bg-white/90 shadow"
                  />
                  <div
                    onPointerDown={(e) => startBoxDrag("s", e)}
                    title="Drag bottom edge to resize height"
                    className="absolute -bottom-1.5 left-1/2 h-2 w-7 -translate-x-1/2 cursor-ns-resize rounded-full bg-white/90 shadow"
                  />
                  <div
                    onPointerDown={(e) => startBoxDrag("w", e)}
                    title="Drag left edge to resize width"
                    className="absolute -left-1.5 top-1/2 h-7 w-2 -translate-y-1/2 cursor-ew-resize rounded-full bg-white/90 shadow"
                  />
                  <div
                    onPointerDown={(e) => startBoxDrag("e", e)}
                    title="Drag right edge to resize width"
                    className="absolute -right-1.5 top-1/2 h-7 w-2 -translate-y-1/2 cursor-ew-resize rounded-full bg-white/90 shadow"
                  />
                </div>
              )}

              {/* SVG Path Line + Draggable Waypoint Handles (Edit Mode) */}
              {!isLiveZoomRendered && (
                <>
                  <svg
                    viewBox="0 0 100 100"
                    preserveAspectRatio="none"
                    className="pointer-events-none absolute inset-0 h-full w-full"
                  >
                    {params.waypoints.length > 1 && (
                      <polyline
                        fill="none"
                        stroke="#F59E0B"
                        strokeWidth="2"
                        strokeDasharray="5 4"
                        vectorEffect="non-scaling-stroke"
                        points={params.waypoints
                          .map((wp) => `${(wp.x * 100).toFixed(2)},${(wp.y * 100).toFixed(2)}`)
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
            </div>

            {/* Video Player Transport + Scrubber with Clickable & Draggable Waypoint Pins */}
            {previewVideoUrl && (
              <div className="space-y-2.5 rounded-lg border border-zinc-800 bg-zinc-950/80 p-3">
                {/* Scrubber Bar with Draggable Waypoint Pins */}
                <div className="space-y-1">
                  <div
                    ref={scrubberRef}
                    onPointerDown={(e) => {
                      if (draggingPinIdx !== null) return;
                      seekVideoTo(timeFromScrubberEvent(e));
                    }}
                    onPointerMove={(e) => {
                      if (draggingPinIdx !== null) {
                        const newT = timeFromScrubberEvent(e);
                        updateWaypoint(draggingPinIdx, { time_sec: newT });
                        seekVideoTo(newT);
                      } else if (e.buttons === 1) {
                        seekVideoTo(timeFromScrubberEvent(e));
                      }
                    }}
                    onPointerUp={() => setDraggingPinIdx(null)}
                    className="relative h-7 w-full cursor-pointer select-none flex items-center"
                  >
                    {/* Track Rail */}
                    <div className="h-2 w-full overflow-hidden rounded-full bg-zinc-800">
                      <div
                        className="h-full bg-amber-500/80"
                        style={{
                          width: `${clamp((videoCurrentTime / Math.max(0.1, videoDuration)) * 100, 0, 100)}%`,
                        }}
                      />
                    </div>

                    {/* Playhead Thumb */}
                    <div
                      className="pointer-events-none absolute top-1/2 h-4 w-1.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-white shadow"
                      style={{
                        left: `${clamp((videoCurrentTime / Math.max(0.1, videoDuration)) * 100, 0, 100)}%`,
                      }}
                    />

                    {/* Clickable & Draggable Waypoint Pins */}
                    {params.waypoints.map((wp, idx) => {
                      const wpTime =
                        wp.time_sec != null
                          ? wp.time_sec
                          : (videoDuration * (idx + 1)) / (params.waypoints.length + 1);
                      const pct = clamp((wpTime / Math.max(0.1, videoDuration)) * 100, 1, 99);
                      const isSel = idx === activeWpIdx;
                      return (
                        <button
                          key={idx}
                          type="button"
                          title={`Waypoint ${idx + 1} @ ${fmtTime(wpTime)} — Click to jump, drag to re-time`}
                          onPointerDown={(e) => {
                            e.stopPropagation();
                            setActiveWpIdx(idx);
                            setDraggingPinIdx(idx);
                            seekVideoTo(wpTime);
                            (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
                          }}
                          onPointerUp={(e) => {
                            e.stopPropagation();
                            setDraggingPinIdx(null);
                          }}
                          style={{ left: `${pct}%` }}
                          className={`absolute top-1/2 flex h-5 w-5 -translate-x-1/2 -translate-y-1/2 cursor-ew-resize items-center justify-center rounded-full border text-[10px] font-bold shadow transition ${
                            isSel
                              ? "z-20 border-white bg-sky-400 text-zinc-950 scale-110"
                              : "z-10 border-amber-300 bg-zinc-900 text-amber-300 hover:scale-110"
                          }`}
                        >
                          {idx + 1}
                        </button>
                      );
                    })}
                  </div>
                </div>

                {/* Transport Controls Row */}
                <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      onClick={() => stepVideoBy(-1)}
                      title="Back 1 second (Left Arrow)"
                      className="inline-flex items-center gap-1 rounded-md border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] font-medium text-zinc-200 hover:border-amber-400"
                    >
                      <RotateCcw className="h-3 w-3" />
                      -1s
                    </button>
                    <button
                      type="button"
                      onClick={toggleVideoPlayPause}
                      title="Play / Pause (Space)"
                      className="inline-flex items-center gap-1 rounded-md bg-amber-500 px-3 py-1 text-[11px] font-semibold text-zinc-950 hover:bg-amber-400"
                    >
                      {videoPlaying ? (
                        <>
                          <Pause className="h-3 w-3" /> Pause
                        </>
                      ) : (
                        <>
                          <Play className="h-3 w-3" /> Play
                        </>
                      )}
                    </button>
                    <button
                      type="button"
                      onClick={() => stepVideoBy(1)}
                      title="Forward 1 second (Right Arrow)"
                      className="inline-flex items-center gap-1 rounded-md border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] font-medium text-zinc-200 hover:border-amber-400"
                    >
                      +1s
                      <RotateCw className="h-3 w-3" />
                    </button>
                    <span className="ml-1 font-mono text-[11px] text-zinc-300">
                      {fmtTime(videoCurrentTime)}{" "}
                      <span className="text-zinc-500">/ {fmtTime(videoDuration)}</span>
                    </span>
                  </div>

                  <div className="flex flex-wrap items-center gap-1.5">
                    {/* Speed Selector */}
                    <div className="inline-flex rounded-md border border-zinc-800 bg-zinc-900 p-0.5">
                      {PLAYBACK_SPEEDS.map((spd) => (
                        <button
                          key={spd}
                          type="button"
                          onClick={() => setPlaybackRate(spd)}
                          className={`rounded px-1.5 py-0.5 font-mono text-[10px] transition ${
                            playbackRate === spd
                              ? "bg-amber-500/25 text-amber-200"
                              : "text-zinc-400 hover:text-zinc-200"
                          }`}
                        >
                          {spd}×
                        </button>
                      ))}
                    </div>

                    {/* Loop Toggle */}
                    <button
                      type="button"
                      onClick={() => setLoopVideo((v) => !v)}
                      title="Toggle loop playback"
                      className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[10px] font-medium transition ${
                        loopVideo
                          ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                          : "border-zinc-700 bg-zinc-900 text-zinc-400"
                      }`}
                    >
                      <Repeat className="h-3 w-3" />
                      Loop
                    </button>

                    {/* Pin Waypoint Here */}
                    <button
                      type="button"
                      onClick={() => addWaypointAtTime(videoCurrentTime)}
                      disabled={params.waypoints.length >= 8}
                      title="Add waypoint at current timestamp (W)"
                      className="inline-flex items-center gap-1 rounded-md border border-sky-500/40 bg-sky-500/15 px-2.5 py-1 text-[11px] font-semibold text-sky-200 hover:bg-sky-500/25 disabled:opacity-40"
                    >
                      <MapPin className="h-3 w-3" />
                      Pin @ {fmtTime(videoCurrentTime)}
                    </button>
                  </div>
                </div>

                {/* Keyboard shortcut hint */}
                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-zinc-800/70 pt-1.5 text-[10px] text-zinc-500">
                  <span>
                    Shortcuts: <kbd className="rounded bg-zinc-900 px-1 text-zinc-300">Space</kbd>{" "}
                    Play/Pause · <kbd className="rounded bg-zinc-900 px-1 text-zinc-300">←/→</kbd>{" "}
                    ±1s · <kbd className="rounded bg-zinc-900 px-1 text-zinc-300">W</kbd> Pin
                    Waypoint · <kbd className="rounded bg-zinc-900 px-1 text-zinc-300">Del</kbd>{" "}
                    Remove
                  </span>
                  <span className="text-sky-400/90">Drag box corners directly to resize</span>
                </div>
              </div>
            )}

            {/* Waypoints List + Timing Mode Toggle + Add Extra Waypoint */}
            <div className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="text-xs font-semibold text-zinc-300">
                    Focus Waypoints ({params.waypoints.length})
                  </span>
                  <div className="inline-flex rounded-md border border-zinc-800 bg-zinc-950 p-0.5 text-[10px]">
                    {(
                      [
                        { id: "timestamp_pinned", label: "Timestamp-Pinned" },
                        { id: "auto_paced", label: "Auto-Paced" },
                      ] as { id: TimingMode; label: string }[]
                    ).map((tm) => (
                      <button
                        key={tm.id}
                        type="button"
                        onClick={() => setParams((p) => ({ ...p, timing_mode: tm.id }))}
                        className={`inline-flex items-center gap-1 rounded px-2 py-0.5 font-medium transition ${
                          params.timing_mode === tm.id
                            ? "bg-sky-500/25 text-sky-200"
                            : "text-zinc-400 hover:text-zinc-200"
                        }`}
                      >
                        <Clock className="h-2.5 w-2.5" />
                        {tm.label}
                      </button>
                    ))}
                  </div>
                </div>

                <button
                  type="button"
                  onClick={() => addWaypointAtTime()}
                  disabled={params.waypoints.length >= 8}
                  className="inline-flex items-center gap-1 rounded-md border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 text-[11px] font-medium text-amber-300 transition hover:bg-amber-500/20 disabled:opacity-40"
                >
                  <Plus className="h-3 w-3" />
                  Add Waypoint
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
                  const wpShape: FocusBoxShape = wp.box_shape ?? "rect";
                  const wpMode: EmphasisMode = wp.emphasis_mode ?? params.emphasis_mode;
                  const wpW = wp.box_width ?? params.focus_box_width;
                  const wpH = wp.box_height ?? params.focus_box_height;
                  const isUniform = wpShape === "square" || wpShape === "circle";
                  return (
                    <div
                      key={idx}
                      onClick={() => {
                        setActiveWpIdx(idx);
                        if (previewVideoUrl && wp.time_sec != null) {
                          seekVideoTo(wp.time_sec);
                        }
                      }}
                      className={`cursor-pointer rounded-lg border p-2.5 text-xs transition ${
                        isSel
                          ? "border-amber-400 bg-amber-500/10"
                          : "border-zinc-800 bg-zinc-950/70 hover:border-zinc-700"
                      }`}
                    >
                      <div className="flex items-center justify-between">
                        <span className="font-semibold text-white">{label}</span>
                        <div className="flex items-center gap-1.5">
                          {params.timing_mode === "timestamp_pinned" && (
                            <span className="rounded bg-sky-500/15 px-1.5 py-0.5 font-mono text-[10px] text-sky-300 border border-sky-500/30">
                              @ {fmtTime(wp.time_sec ?? 0)}
                            </span>
                          )}
                          <span className="font-mono text-[10px] text-zinc-400">
                            {Math.round(wp.x * 100)}%,{Math.round(wp.y * 100)}%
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

                      {params.timing_mode === "timestamp_pinned" && (
                        <div
                          className="mt-1.5 flex items-center gap-2"
                          onClick={(e) => e.stopPropagation()}
                        >
                          <span className="text-[10px] text-zinc-400">Time</span>
                          <input
                            type="range"
                            min={0.05}
                            max={Math.max(0.5, previewVideoUrl ? videoDuration : durationSec)}
                            step={0.05}
                            value={wp.time_sec ?? 0.5}
                            onChange={(e) => {
                              const t = Number(e.target.value);
                              updateWaypoint(idx, { time_sec: t });
                              if (previewVideoUrl) seekVideoTo(t);
                            }}
                            className="flex-1 accent-sky-500"
                          />
                          {previewVideoUrl && (
                            <button
                              type="button"
                              onClick={() =>
                                updateWaypoint(idx, {
                                  time_sec: Number(videoCurrentTime.toFixed(2)),
                                })
                              }
                              className="rounded border border-sky-500/40 bg-sky-500/10 px-1.5 py-0.5 text-[9px] font-medium text-sky-300 hover:bg-sky-500/20"
                              title="Set this waypoint to the current video playhead"
                            >
                              Set Now
                            </button>
                          )}
                        </div>
                      )}

                      <div className="mt-2 grid grid-cols-2 gap-2" onClick={(e) => e.stopPropagation()}>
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
                                  <span className="font-mono text-sky-300">
                                    {Math.round(wpH * 100)}%
                                  </span>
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
                                    <span className="font-mono text-sky-300">
                                      {Math.round(wpW * 100)}%
                                    </span>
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
                                    <span className="font-mono text-sky-300">
                                      {Math.round(wpH * 100)}%
                                    </span>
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

        {/* RIGHT (5 cols): Timing, Global Visual Emphasis Mode, Synced SFX, Apply / Undo */}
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
                  disabled={params.timing_mode === "timestamp_pinned"}
                  onChange={(e) => setParams((p) => ({ ...p, pan_sec: Number(e.target.value) }))}
                  className="w-full accent-amber-500 disabled:opacity-35"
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

          {/* 2. Global Visual Emphasis Mode */}
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-3 text-xs">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
              2. Global Visual Emphasis Defaults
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

            <div className="space-y-2.5 rounded-lg border border-zinc-800/80 bg-zinc-950/60 p-3">
              <div className="grid grid-cols-2 gap-2">
                <label className="space-y-0.5">
                  <div className="flex justify-between text-[11px] text-zinc-400">
                    <span>Default Width</span>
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
                    <span>Default Height</span>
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

              <label className="space-y-0.5 block">
                <div className="flex justify-between text-[11px] text-zinc-400">
                  <span>Spotlight Outside Darkness</span>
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

              <div className="space-y-2 border-t border-zinc-800/70 pt-2">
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
                    <span>Highlight Border Thickness</span>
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
            </div>
          </div>

          {/* 3. Synced Smooth SFX */}
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-3 text-xs">
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
                3. Synced Smooth SFX (Resolve Output)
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
