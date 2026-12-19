import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowRight,
  BookmarkPlus,
  Check,
  Circle,
  Crop,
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
  Scan,
  Sparkles,
  Square,
  Trash2,
  Wand2,
  X,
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
import { useWorkflowStepBinding } from "../workflowContext";

interface FrameMaskPanelProps {
  resolveConnected: boolean;
}

type StageMode = "crop" | "frame";
type CropDragHandle = "move" | "n" | "s" | "e" | "w" | "nw" | "ne" | "sw" | "se";

const CUSTOM_PRESETS_KEY = "silencecut.frame_mask.custom_presets.v1";

const DEFAULT_PARAMS: FrameMaskParams = {
  preset_id: "circular_facecam",
  shape_type: "circle",
  mask_width: 0.78,
  mask_height: 0.78,
  lock_square: true,
  corner_radius_pct: 100,
  soft_edge: 0.001,
  source_crop_left: 0,
  source_crop_right: 0,
  source_crop_top: 0,
  source_crop_bottom: 0,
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

function loadCustomPresets(): FrameMaskPresetInfo[] {
  try {
    const raw = window.localStorage.getItem(CUSTOM_PRESETS_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? (parsed as FrameMaskPresetInfo[]) : [];
  } catch {
    return [];
  }
}

function persistCustomPresets(list: FrameMaskPresetInfo[]): void {
  try {
    window.localStorage.setItem(CUSTOM_PRESETS_KEY, JSON.stringify(list));
  } catch {
    // ignore storage quota errors
  }
}

export function FrameMaskPanel({ resolveConnected }: FrameMaskPanelProps) {
  const [presets, setPresets] = useState<FrameMaskPresetInfo[]>([]);
  const [customPresets, setCustomPresets] = useState<FrameMaskPresetInfo[]>(() =>
    loadCustomPresets()
  );
  const [savingPresetOpen, setSavingPresetOpen] = useState(false);
  const [newPresetName, setNewPresetName] = useState("");

  const [params, setParams] = useState<FrameMaskParams>(DEFAULT_PARAMS);
  const [trackIndex, setTrackIndex] = useState<number>(2);
  const [bgTrackIndex, setBgTrackIndex] = useState<number>(1);
  const [includeBg, setIncludeBg] = useState<boolean>(true);
  const [scope, setScope] = useState<TargetScope>("marked_range");
  const [selectedClipIndices, setSelectedClipIndices] = useState<number[]>([]);

  const workflowHydratedRef = useRef(false);

  useWorkflowStepBinding("frame_mask", {
    getConfig: () => ({
      track_index: trackIndex,
      bg_track_index: bgTrackIndex,
      include_bg: includeBg,
      scope,
      clip_indices: selectedClipIndices,
      params: { ...params },
    }),
    loadConfig: (cfg) => {
      workflowHydratedRef.current = true;
      if (typeof cfg.track_index === "number") setTrackIndex(cfg.track_index);
      if (typeof cfg.bg_track_index === "number") setBgTrackIndex(cfg.bg_track_index);
      if (typeof cfg.include_bg === "boolean") setIncludeBg(cfg.include_bg);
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
        setParams((prev) => ({ ...prev, ...(cfg.params as Partial<FrameMaskParams>) }));
      }
    },
    getSummary: () => {
      const shapeLabel =
        params.shape_type === "rounded_rect"
          ? "Rounded Rect"
          : params.shape_type === "circle"
            ? "Circle"
            : params.shape_type;
      const animLabel = params.animation_enabled
        ? `Pop ${params.pop_in_sec.toFixed(2)}s/${params.pop_out_sec.toFixed(2)}s`
        : "No Pop";
      return `V${trackIndex} · ${shapeLabel} (${Math.round(params.outer_scale * 100)}%) · ${animLabel}`;
    },
    getTrackIndex: () => trackIndex,
  });

  const [ctx, setCtx] = useState<FrameMaskContextResponse | null>(null);
  const [preview, setPreview] = useState<FrameMaskPreviewResponse | null>(null);
  const [fgNaturalSize, setFgNaturalSize] = useState<{ w: number; h: number } | null>(null);

  // Step 1 (Crop Source) vs Step 2 (Frame & Position)
  const [stageMode, setStageMode] = useState<StageMode>("frame");
  const [dragMode, setDragMode] = useState<"position" | "pan_face">("pan_face");

  const [loadingCtx, setLoadingCtx] = useState(false);
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [autoTrimming, setAutoTrimming] = useState(false);
  const [applying, setApplying] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);

  // Live pop-in / pop-out animation playback preview state
  const [animPlaying, setAnimPlaying] = useState(false);
  const [animScaleFactor, setAnimScaleFactor] = useState(1.0);
  const animRafRef = useRef<number | null>(null);

  const stageRef = useRef<HTMLDivElement | null>(null);
  const cropStageRef = useRef<HTMLDivElement | null>(null);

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

  const cropDragRef = useRef<{
    active: boolean;
    handle: CropDragHandle;
    startX: number;
    startY: number;
    origL: number;
    origR: number;
    origT: number;
    origB: number;
  }>({
    active: false,
    handle: "move",
    startX: 0,
    startY: 0,
    origL: 0,
    origR: 0,
    origT: 0,
    origB: 0,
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

  const lastMarkKeyRef = useRef<string>("");
  const silentSyncInFlightRef = useRef<boolean>(false);

  const refreshContext = useCallback(
    async (tIdx = trackIndex, bgIdx = bgTrackIndex, silent = false): Promise<FrameMaskContextResponse | null> => {
      if (!resolveConnected) return null;
      if (silent && silentSyncInFlightRef.current) return null;
      if (silent) {
        silentSyncInFlightRef.current = true;
      } else {
        setLoadingCtx(true);
        setError(null);
      }
      try {
        const res = await fetchFrameMaskContext(tIdx, bgIdx);
        setCtx(res);
        const markKey = `${res.has_mark_in_out}:${res.mark_in_sec ?? "null"}:${res.mark_out_sec ?? "null"}`;
        const markChanged = lastMarkKeyRef.current !== "" && lastMarkKeyRef.current !== markKey;
        lastMarkKeyRef.current = markKey;

        const marked = res.clips.filter((c) => c.in_marked_range).map((c) => c.clip_index);
        if ((!silent || markChanged) && !workflowHydratedRef.current) {
          setSelectedClipIndices(marked.length > 0 ? marked : res.clips.map((c) => c.clip_index));
        }
        if (res.auto_restored_clips && res.auto_restored_clips > 0) {
          setStatusMsg(
            `Auto-restored ${res.auto_restored_clips} persisted Frame & Mask clip(s) from vault after Resolve reopen.`
          );
        }
        return res;
      } catch (err) {
        if (!silent) {
          setError(err instanceof Error ? err.message : "Failed to inspect Resolve timeline.");
        }
        return null;
      } finally {
        if (silent) {
          silentSyncInFlightRef.current = false;
        } else {
          setLoadingCtx(false);
        }
      }
    },
    [resolveConnected, trackIndex, bgTrackIndex]
  );

  const prevTrackRef = useRef<number>(trackIndex);
  const hadPreviewRef = useRef<boolean>(false);
  const previewJobIdRef = useRef<string | null>(null);
  const lastPreviewClipKeyRef = useRef<string>("");

  useEffect(() => {
    if (preview) {
      hadPreviewRef.current = true;
      previewJobIdRef.current = preview.job_id;
    }
  }, [preview]);

  useEffect(() => {
    if (resolveConnected) {
      void refreshContext(trackIndex, bgTrackIndex, false);
    }
  }, [resolveConnected, trackIndex, bgTrackIndex, refreshContext]);

  // Bug 1 fix: Auto-sync Mark In/Out whenever the user switches back from DaVinci Resolve
  // (window focus / tab visibility) and on a gentle 3.5s background poll.
  useEffect(() => {
    if (!resolveConnected) return;
    const onFocusOrVisible = () => {
      if (document.visibilityState === "visible") {
        void refreshContext(trackIndex, bgTrackIndex, true);
      }
    };
    window.addEventListener("focus", onFocusOrVisible);
    document.addEventListener("visibilitychange", onFocusOrVisible);
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible" && !applying && !removing && !loadingPreview) {
        void refreshContext(trackIndex, bgTrackIndex, true);
      }
    }, 3500);
    return () => {
      window.removeEventListener("focus", onFocusOrVisible);
      document.removeEventListener("visibilitychange", onFocusOrVisible);
      window.clearInterval(timer);
    };
  }, [resolveConnected, trackIndex, bgTrackIndex, applying, removing, loadingPreview, refreshContext]);

  const loadLivePreview = useCallback(
    async (overrideTrackIndex?: number) => {
      if (!resolveConnected) {
        setError("Connect DaVinci Resolve first to pull a live frame from your timeline.");
        return;
      }
      const targetTrack = overrideTrackIndex ?? trackIndex;
      setLoadingPreview(true);
      setError(null);
      try {
        // Bug 1 fix: Always sync fresh Resolve context (and live Mark In/Out) before pulling a frame
        const freshCtx = await refreshContext(targetTrack, bgTrackIndex, true);
        const useMarkRange = scope === "marked_range" || (freshCtx?.has_mark_in_out === true && scope !== "entire_track");
        const res = await fetchFrameMaskPreview({
          track_index: targetTrack,
          bg_track_index: includeBg ? bgTrackIndex : 0,
          clip_index:
            overrideTrackIndex === undefined &&
            scope === "selected_clips" &&
            !useMarkRange &&
            selectedClipIndices.length > 0
              ? selectedClipIndices[0]
              : null,
          use_mark_in_out: useMarkRange,
          include_background: includeBg,
          job_id: previewJobIdRef.current,
        });
        setPreview(res);
        setFgNaturalSize(null);
        const clipKey = `${targetTrack}:${res.fg_clip_name}:${res.fg_source_width ?? 0}x${res.fg_source_height ?? 0}`;
        const switchedClip =
          lastPreviewClipKeyRef.current !== "" && lastPreviewClipKeyRef.current !== clipKey;
        lastPreviewClipKeyRef.current = clipKey;
        let cropResetNote = "";
        if (switchedClip) {
          setParams((prev) => {
            const prevHasCrop =
              (prev.source_crop_left ?? 0) > 0.0005 ||
              (prev.source_crop_right ?? 0) > 0.0005 ||
              (prev.source_crop_top ?? 0) > 0.0005 ||
              (prev.source_crop_bottom ?? 0) > 0.0005;
            if (!prevHasCrop) return prev;
            cropResetNote = " · Reset previous clip's Step-1 crop";
            return {
              ...prev,
              source_crop_left: 0,
              source_crop_right: 0,
              source_crop_top: 0,
              source_crop_bottom: 0,
            };
          });
        }
        const srcDimsNote =
          res.fg_source_width && res.fg_source_height
            ? ` (${res.fg_source_width}×${res.fg_source_height})`
            : "";
        setStatusMsg(
          `Loaded Track V${targetTrack} frame from "${res.fg_clip_name}"${srcDimsNote} at ${fmtTime(
            res.sample_time_sec
          )}${res.bg_clip_name ? ` over "${res.bg_clip_name}"` : ""}${cropResetNote}.`
        );
      } catch (err) {
        setError(err instanceof Error ? err.message : "Failed to extract live preview frame.");
      } finally {
        setLoadingPreview(false);
      }
    },
    [resolveConnected, trackIndex, bgTrackIndex, includeBg, scope, selectedClipIndices, refreshContext]
  );

  // Clear stale preview immediately when Target Clip Track changes and auto-refresh if already live
  useEffect(() => {
    if (prevTrackRef.current !== trackIndex) {
      prevTrackRef.current = trackIndex;
      setPreview(null);
      setFgNaturalSize(null);
      if (resolveConnected && hadPreviewRef.current) {
        void loadLivePreview(trackIndex);
      }
    }
  }, [trackIndex, resolveConnected, loadLivePreview]);

  // Normalized Step-1 Source Crop values
  const cropL = clamp(params.source_crop_left ?? 0, 0, 0.95);
  const cropR = clamp(params.source_crop_right ?? 0, 0, 0.95);
  const cropT = clamp(params.source_crop_top ?? 0, 0, 0.95);
  const cropB = clamp(params.source_crop_bottom ?? 0, 0, 0.95);
  const cropWFrac = Math.max(0.05, 1.0 - cropL - cropR);
  const cropHFrac = Math.max(0.05, 1.0 - cropT - cropB);
  const hasSourceCrop = cropL > 0.0005 || cropR > 0.0005 || cropT > 0.0005 || cropB > 0.0005;

  const tlW = preview?.timeline_width ?? ctx?.timeline_width ?? 1920;
  const tlH = preview?.timeline_height ?? ctx?.timeline_height ?? 1080;
  const aspect = tlW / Math.max(1, tlH);

  // Raw source clip dimensions (e.g. 3840x1080 for OBS dual recording)
  const rawSourceDims = useMemo(() => {
    if (preview?.fg_source_width && preview?.fg_source_height) {
      return { w: preview.fg_source_width, h: preview.fg_source_height };
    }
    const clips = ctx?.clips ?? [];
    const chosen =
      (scope === "selected_clips" && selectedClipIndices.length > 0
        ? clips.find((c) => c.clip_index === selectedClipIndices[0])
        : undefined) ??
      (scope === "marked_range" ? clips.find((c) => c.in_marked_range) : undefined) ??
      clips[0];
    if (chosen?.source_width && chosen?.source_height && chosen.source_height > 0) {
      return { w: chosen.source_width, h: chosen.source_height };
    }
    if (fgNaturalSize && fgNaturalSize.w > 0 && fgNaturalSize.h > 0) {
      return fgNaturalSize;
    }
    return null;
  }, [preview, ctx?.clips, scope, selectedClipIndices, fgNaturalSize]);

  const rawSourceAspect = rawSourceDims
    ? rawSourceDims.w / Math.max(1, rawSourceDims.h)
    : hasSourceCrop
      ? 3840 / 1080
      : aspect;

  // Aspect ratio of the CROPPED source region (matches Fusion Crop node output 1:1)
  const croppedSourceAspect = rawSourceAspect * (cropWFrac / Math.max(0.05, cropHFrac));

  const croppedPixelDims = useMemo(() => {
    if (!rawSourceDims) return null;
    return {
      w: Math.max(16, Math.round(rawSourceDims.w * cropWFrac)),
      h: Math.max(16, Math.round(rawSourceDims.h * cropHFrac)),
    };
  }, [rawSourceDims, cropWFrac, cropHFrac]);

  // Compute exact aspect-corrected geometry matching backend compute_fusion_mask_payload() & SilenceCut.lua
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
      const effectiveSrcAspect = hasSourceCrop
        ? croppedSourceAspect
        : (rawSourceDims ? rawSourceDims.w / rawSourceDims.h : null) ??
          params.source_aspect_ratio ??
          2560 / 1664;
      const fitW = aspect >= effectiveSrcAspect ? effectiveSrcAspect / aspect : 1.0;
      const fitH = aspect >= effectiveSrcAspect ? 1.0 : aspect / effectiveSrcAspect;
      normW = clamp(fitW * params.mask_width, 0.1, 1.0);
      normH = clamp(fitH * params.mask_height, 0.1, 1.0);
    }
    const radiusPct =
      params.shape_type === "circle" ||
      params.shape_type === "ellipse" ||
      params.shape_type === "pill"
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
    hasSourceCrop,
    croppedSourceAspect,
    rawSourceDims,
  ]);

  // Size of the cropped source fitted inside the timeline canvas (mirrors Fusion Merge fit_merge_scale)
  const fittedContent = useMemo(() => {
    if (aspect >= croppedSourceAspect) {
      return { w: croppedSourceAspect / aspect, h: 1.0 };
    }
    return { w: 1.0, h: aspect / Math.max(0.05, croppedSourceAspect) };
  }, [aspect, croppedSourceAspect]);

  const applyPreset = (preset: FrameMaskPresetInfo) => {
    const isObsSplit = preset.id.startsWith("obs_");
    const targetNotUltrawide =
      rawSourceDims !== null && rawSourceDims.w / Math.max(1, rawSourceDims.h) < 2.4;
    const skipObsCrop = isObsSplit && targetNotUltrawide;
    setParams({
      ...DEFAULT_PARAMS,
      ...preset.params,
      source_crop_left: skipObsCrop ? 0 : (preset.params.source_crop_left ?? 0),
      source_crop_right: skipObsCrop ? 0 : (preset.params.source_crop_right ?? 0),
      source_crop_top: skipObsCrop ? 0 : (preset.params.source_crop_top ?? 0),
      source_crop_bottom: skipObsCrop ? 0 : (preset.params.source_crop_bottom ?? 0),
    });
    if (preset.category === "screen") {
      setDragMode("position");
    } else {
      setDragMode("pan_face");
    }
    setStatusMsg(
      skipObsCrop && rawSourceDims
        ? `Loaded preset: ${preset.name} (skipped 3840×1080 split-crop because Track V${trackIndex} is ${rawSourceDims.w}×${rawSourceDims.h}).`
        : `Loaded preset: ${preset.name}`
    );
  };

  const handleSaveCustomPreset = () => {
    const trimmed = newPresetName.trim();
    if (!trimmed) return;
    const id = `custom_${Date.now().toString(36)}`;
    const cropTag = hasSourceCrop
      ? `Crop ${Math.round(cropWFrac * 100)}×${Math.round(cropHFrac * 100)}%`
      : "Full Frame";
    const entry: FrameMaskPresetInfo = {
      id,
      name: trimmed,
      category: params.shape_type === "rounded_rect" && !params.lock_square ? "screen" : "facecam",
      tagline: `${cropTag} · ${Math.round(params.outer_scale * 100)}% scale`,
      description: `Saved custom preset (${cropTag})`,
      params: { ...params, preset_id: id },
    };
    const next = [entry, ...customPresets];
    setCustomPresets(next);
    persistCustomPresets(next);
    setParams((prev) => ({ ...prev, preset_id: id }));
    setNewPresetName("");
    setSavingPresetOpen(false);
    setStatusMsg(`Saved custom preset "${trimmed}".`);
  };

  const handleDeleteCustomPreset = (id: string) => {
    const next = customPresets.filter((p) => p.id !== id);
    setCustomPresets(next);
    persistCustomPresets(next);
    setStatusMsg("Deleted custom preset.");
  };

  const updateParam = <K extends keyof FrameMaskParams>(key: K, value: FrameMaskParams[K]) => {
    setParams((prev) => ({ ...prev, preset_id: "custom", [key]: value }));
  };

  const setSourceCrop = (l: number, r: number, t: number, b: number) => {
    let cl = clamp(l, 0, 0.95);
    let cr = clamp(r, 0, 0.95);
    if (cl + cr > 0.95) {
      cr = Math.max(0, 0.95 - cl);
    }
    let ct = clamp(t, 0, 0.95);
    let cb = clamp(b, 0, 0.95);
    if (ct + cb > 0.95) {
      cb = Math.max(0, 0.95 - ct);
    }
    setParams((prev) => ({
      ...prev,
      preset_id: "custom",
      source_crop_left: Number(cl.toFixed(4)),
      source_crop_right: Number(cr.toFixed(4)),
      source_crop_top: Number(ct.toFixed(4)),
      source_crop_bottom: Number(cb.toFixed(4)),
    }));
  };

  // Auto-Trim Black Bars inside the current crop window using offscreen HTML5 Canvas
  const handleAutoTrimBlackBars = async () => {
    if (!preview?.fg_preview_url) {
      setError('Click "Pull Live Frame" first so Auto-Trim can detect black bars.');
      return;
    }
    setAutoTrimming(true);
    setError(null);
    try {
      const img = await new Promise<HTMLImageElement>((resolve, reject) => {
        const el = new Image();
        el.crossOrigin = "anonymous";
        el.onload = () => resolve(el);
        el.onerror = () => reject(new Error("Could not load preview image for black-bar scan."));
        el.src = preview.fg_preview_url;
      });
      const w = img.naturalWidth;
      const h = img.naturalHeight;
      if (w < 16 || h < 16) throw new Error("Preview image is too small to analyze.");

      const canvas = document.createElement("canvas");
      canvas.width = w;
      canvas.height = h;
      const g = canvas.getContext("2d");
      if (!g) throw new Error("Canvas 2D context unavailable.");
      g.drawImage(img, 0, 0, w, h);
      const data = g.getImageData(0, 0, w, h).data;

      // Scan inside current crop bounds (so Right Half -> Auto-Trim trims pillarboxes in right half!)
      const x0 = Math.floor(cropL * w);
      const x1 = Math.max(x0 + 4, Math.ceil((1 - cropR) * w) - 1);
      const y0 = Math.floor(cropT * h);
      const y1 = Math.max(y0 + 4, Math.ceil((1 - cropB) * h) - 1);

      const LUMA_THRESHOLD = 16;
      const MIN_ACTIVE_RATIO = 0.03;

      const colHasContent = (x: number) => {
        let active = 0;
        const span = Math.max(1, y1 - y0 + 1);
        for (let y = y0; y <= y1; y += 2) {
          const idx = (y * w + x) * 4;
          const luma = 0.299 * data[idx] + 0.587 * data[idx + 1] + 0.114 * data[idx + 2];
          if (luma > LUMA_THRESHOLD) active++;
        }
        return active / (span / 2) >= MIN_ACTIVE_RATIO;
      };

      const rowHasContent = (y: number) => {
        let active = 0;
        const span = Math.max(1, x1 - x0 + 1);
        for (let x = x0; x <= x1; x += 2) {
          const idx = (y * w + x) * 4;
          const luma = 0.299 * data[idx] + 0.587 * data[idx + 1] + 0.114 * data[idx + 2];
          if (luma > LUMA_THRESHOLD) active++;
        }
        return active / (span / 2) >= MIN_ACTIVE_RATIO;
      };

      let leftPx = x0;
      while (leftPx < x1 - 4 && !colHasContent(leftPx)) leftPx++;
      let rightPx = x1;
      while (rightPx > leftPx + 4 && !colHasContent(rightPx)) rightPx--;
      let topPx = y0;
      while (topPx < y1 - 4 && !rowHasContent(topPx)) topPx++;
      let bottomPx = y1;
      while (bottomPx > topPx + 4 && !rowHasContent(bottomPx)) bottomPx--;

      const newL = leftPx / w;
      const newR = (w - 1 - rightPx) / w;
      const newT = topPx / h;
      const newB = (h - 1 - bottomPx) / h;
      setSourceCrop(newL, newR, newT, newB);
      setStatusMsg(
        `Auto-trimmed black bars → L ${(newL * 100).toFixed(1)}%, R ${(newR * 100).toFixed(
          1
        )}%, T ${(newT * 100).toFixed(1)}%, B ${(newB * 100).toFixed(1)}%.`
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Auto-trim failed.");
    } finally {
      setAutoTrimming(false);
    }
  };

  const snapPosition = (px: number, py: number) => {
    setParams((prev) => ({ ...prev, pos_x: px, pos_y: py }));
  };

  // Step 1: Interactive Crop Handle Dragging
  const startCropDrag = (handle: CropDragHandle, e: React.PointerEvent) => {
    e.stopPropagation();
    e.preventDefault();
    (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
    cropDragRef.current = {
      active: true,
      handle,
      startX: e.clientX,
      startY: e.clientY,
      origL: cropL,
      origR: cropR,
      origT: cropT,
      origB: cropB,
    };
  };

  const moveCropDrag = (e: React.PointerEvent) => {
    if (!cropDragRef.current.active || !cropStageRef.current) return;
    const rect = cropStageRef.current.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;

    const dx = (e.clientX - cropDragRef.current.startX) / rect.width;
    const dy = (e.clientY - cropDragRef.current.startY) / rect.height;
    const { handle, origL, origR, origT, origB } = cropDragRef.current;

    const minSize = 0.05;
    let l = origL;
    let r = origR;
    let t = origT;
    let b = origB;

    if (handle === "move") {
      const boxW = Math.max(minSize, 1 - origL - origR);
      const boxH = Math.max(minSize, 1 - origT - origB);
      l = clamp(origL + dx, 0, 1 - boxW);
      r = 1 - l - boxW;
      t = clamp(origT + dy, 0, 1 - boxH);
      b = 1 - t - boxH;
    } else {
      if (handle.includes("w")) {
        l = clamp(origL + dx, 0, 1 - origR - minSize);
      }
      if (handle.includes("e")) {
        r = clamp(origR - dx, 0, 1 - origL - minSize);
      }
      if (handle.includes("n")) {
        t = clamp(origT + dy, 0, 1 - origB - minSize);
      }
      if (handle.includes("s")) {
        b = clamp(origB - dy, 0, 1 - origT - minSize);
      }
    }

    setSourceCrop(l, r, t, b);
  };

  const endCropDrag = (e: React.PointerEvent) => {
    if (cropDragRef.current.active) {
      cropDragRef.current.active = false;
      try {
        (e.currentTarget as HTMLElement).releasePointerCapture(e.pointerId);
      } catch {
        // ignore
      }
    }
  };

  // Step 2: Interactive mouse dragging on the live composite preview stage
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
      // Pass null for mark_in_sec/mark_out_sec when scoped to marked_range so Resolve
      // always reads the live Mark In/Out directly instead of any cached browser value.
      const res = await applyFrameMask({
        track_index: trackIndex,
        scope,
        clip_indices: scope === "selected_clips" ? selectedClipIndices : [],
        use_mark_in_out: scope === "marked_range",
        mark_in_sec: null,
        mark_out_sec: null,
        timeline_fps: ctx?.timeline_fps ?? 24.0,
        timeline_width: tlW,
        timeline_height: tlH,
        params: {
          ...params,
          source_crop_left: cropL,
          source_crop_right: cropR,
          source_crop_top: cropT,
          source_crop_bottom: cropB,
        },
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
        scope,
        clip_indices: scope === "selected_clips" ? selectedClipIndices : [],
        use_mark_in_out: scope === "marked_range",
        mark_in_sec: null,
        mark_out_sec: null,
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

  // CSS border-radius string for Step 2 live preview box
  const boxWidthPct = maskGeo.normW * 100 * params.outer_scale * animScaleFactor;
  const boxHeightPct = maskGeo.normH * 100 * params.outer_scale * animScaleFactor;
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
    ? `${(params.shadow_offset_x * 600).toFixed(1)}px ${(params.shadow_offset_y * 600).toFixed(
        1
      )}px ${(params.shadow_blur * 900).toFixed(
        1
      )}px rgba(0, 0, 0, ${params.shadow_opacity.toFixed(2)})`
    : "none";

  // Cropped foreground container size inside the Step 2 mask box (1:1 match with Fusion Crop + Merge)
  const contentContainerWPct = (fittedContent.w / Math.max(0.05, maskGeo.normW)) * 100;
  const contentContainerHPct = (fittedContent.h / Math.max(0.05, maskGeo.normH)) * 100;

  const allPresets = useMemo(() => [...customPresets, ...presets], [customPresets, presets]);

  return (
    <div className="space-y-4">
      {/* Top Header + Built-in & Saved Presets */}
      <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 className="flex items-center gap-2 text-base font-semibold text-white">
              <Frame className="h-4 w-4 text-amber-400" />
              Frame &amp; Mask Studio
              <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
                Native Fusion · Crop + Mask · 0 MB Disk
              </span>
            </h2>
            <p className="text-xs text-zinc-400">
              Step 1: Crop your 3840×1080 OBS screen or facecam cleanly. Step 2: Apply 4-corner
              radius, size, shadow, position, and pop animation over your V1 wallpaper.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => setSavingPresetOpen((v) => !v)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-1.5 text-xs font-medium text-zinc-200 transition hover:border-amber-500/50 hover:text-amber-200"
            >
              <BookmarkPlus className="h-3.5 w-3.5 text-amber-400" />
              Save Preset
            </button>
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
              onClick={() => void loadLivePreview()}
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

        {/* Inline Save Custom Preset Drawer */}
        {savingPresetOpen && (
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-amber-500/30 bg-amber-500/5 p-2.5 text-xs">
            <input
              type="text"
              value={newPresetName}
              onChange={(e) => setNewPresetName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") handleSaveCustomPreset();
              }}
              placeholder='Preset name (e.g. "My OBS Browser Crop")'
              className="min-w-[220px] flex-1 rounded-md border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs text-white placeholder:text-zinc-500 focus:border-amber-400 focus:outline-none"
            />
            <button
              type="button"
              onClick={handleSaveCustomPreset}
              disabled={!newPresetName.trim()}
              className="rounded-md bg-amber-500 px-3 py-1.5 text-xs font-semibold text-zinc-950 transition hover:bg-amber-400 disabled:opacity-40"
            >
              Save Current Crop &amp; Mask
            </button>
            <button
              type="button"
              onClick={() => setSavingPresetOpen(false)}
              className="rounded-md border border-zinc-700 px-2 py-1.5 text-zinc-400 hover:text-zinc-200"
            >
              Cancel
            </button>
          </div>
        )}

        {/* Built-in + Custom Presets Grid */}
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-4">
          {allPresets.map((preset) => {
            const active = params.preset_id === preset.id;
            const isCustom = preset.id.startsWith("custom_");
            const isObs = preset.id.startsWith("obs_");
            const Icon =
              preset.category === "screen"
                ? Monitor
                : preset.params.shape_type === "circle" || preset.params.shape_type === "ellipse"
                  ? Circle
                  : Square;
            return (
              <div
                key={preset.id}
                onClick={() => applyPreset(preset)}
                role="button"
                tabIndex={0}
                onKeyDown={(e) => {
                  if (e.key === "Enter" || e.key === " ") applyPreset(preset);
                }}
                className={`group relative flex cursor-pointer flex-col items-start rounded-lg border p-2.5 text-left transition ${
                  active
                    ? "border-amber-400 bg-amber-500/15 text-amber-200 shadow-[0_0_12px_rgba(245,158,11,0.18)]"
                    : "border-zinc-800 bg-zinc-950/70 text-zinc-300 hover:border-zinc-600"
                }`}
              >
                <div className="flex w-full items-center justify-between gap-1">
                  <Icon className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                  <div className="flex items-center gap-1">
                    {isObs && (
                      <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[9px] font-semibold uppercase tracking-wide text-amber-300">
                        OBS 3840
                      </span>
                    )}
                    {isCustom ? (
                      <>
                        <span className="rounded bg-sky-500/20 px-1.5 py-0.5 text-[9px] uppercase tracking-wide text-sky-300">
                          Saved
                        </span>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            handleDeleteCustomPreset(preset.id);
                          }}
                          title="Delete saved preset"
                          className="rounded p-0.5 text-zinc-500 hover:bg-rose-500/20 hover:text-rose-300"
                        >
                          <X className="h-3 w-3" />
                        </button>
                      </>
                    ) : (
                      <span className="rounded bg-zinc-900 px-1.5 py-0.5 text-[9px] uppercase tracking-wide text-zinc-400">
                        {preset.category}
                      </span>
                    )}
                  </div>
                </div>
                <span className="mt-1.5 text-xs font-semibold text-white">{preset.name}</span>
                <span className="mt-0.5 line-clamp-1 text-[10px] text-zinc-400">
                  {preset.tagline}
                </span>
              </div>
            );
          })}
        </div>
      </div>

      {/* Main Two-Column Workspace: Left = Step 1/2 Stage + Target Clips, Right = Controls */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        {/* LEFT COLUMN (7 cols): Interactive Step 1 (Crop) / Step 2 (Frame) Stage + Track Selector */}
        <div className="space-y-4 lg:col-span-7">
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-3">
            {/* Step 1 -> Step 2 Mode Switcher */}
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1 rounded-lg border border-zinc-800 bg-zinc-950 p-1">
                <button
                  type="button"
                  onClick={() => setStageMode("crop")}
                  className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                    stageMode === "crop"
                      ? "bg-amber-500 text-zinc-950"
                      : "text-zinc-300 hover:text-white"
                  }`}
                >
                  <Crop className="h-3.5 w-3.5" />
                  Step 1: Crop Source
                  {hasSourceCrop && (
                    <span
                      className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${
                        stageMode === "crop"
                          ? "bg-zinc-950/20 text-zinc-950"
                          : "bg-amber-500/20 text-amber-300"
                      }`}
                    >
                      {Math.round(cropWFrac * 100)}×{Math.round(cropHFrac * 100)}%
                    </span>
                  )}
                </button>
                <button
                  type="button"
                  onClick={() => setStageMode("frame")}
                  className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                    stageMode === "frame"
                      ? "bg-amber-500 text-zinc-950"
                      : "text-zinc-300 hover:text-white"
                  }`}
                >
                  <Frame className="h-3.5 w-3.5" />
                  Step 2: Frame &amp; Position
                </button>
              </div>

              {stageMode === "frame" ? (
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
                    {preview?.fg_clip_name ? `V${trackIndex}: ${preview.fg_clip_name} · ` : `V${trackIndex} · `}
                    {rawSourceDims ? `${rawSourceDims.w}×${rawSourceDims.h}` : `${tlW}×${tlH}`}
                  </span>
                </div>
              ) : (
                <button
                  type="button"
                  onClick={() => setStageMode("frame")}
                  className="inline-flex items-center gap-1 rounded-lg border border-amber-500/40 bg-amber-500/15 px-2.5 py-1 text-xs font-semibold text-amber-300 transition hover:bg-amber-500/25"
                >
                  Done Cropping → Frame
                  <ArrowRight className="h-3 w-3" />
                </button>
              )}
            </div>

            {/* ===================== STEP 1: INTERACTIVE SOURCE CROP STAGE ===================== */}
            {stageMode === "crop" ? (
              <div className="space-y-3">
                {/* Raw Source Frame + Draggable 8-Handle Crop Box */}
                <div className="flex items-center justify-center rounded-lg border border-zinc-700 bg-zinc-950 p-2">
                  <div
                    ref={cropStageRef}
                    style={{ aspectRatio: `${rawSourceAspect}` }}
                    className="relative w-full select-none overflow-hidden rounded bg-zinc-900"
                  >
                    {preview?.fg_preview_url ? (
                      <img
                        src={preview.fg_preview_url}
                        alt="Raw Source Frame"
                        draggable={false}
                        onLoad={(e) => {
                          const el = e.currentTarget;
                          if (el.naturalWidth > 0 && el.naturalHeight > 0) {
                            setFgNaturalSize({ w: el.naturalWidth, h: el.naturalHeight });
                          }
                        }}
                        className="pointer-events-none block h-full w-full object-fill"
                      />
                    ) : (
                      <div className="flex h-full w-full flex-col items-center justify-center bg-gradient-to-r from-zinc-900 via-zinc-950 to-zinc-900 p-6 text-center">
                        <Crop className="h-6 w-6 text-amber-400/80" />
                        <span className="mt-1.5 text-xs font-medium text-zinc-200">
                          Click &quot;Pull Live Frame&quot; to inspect your 3840×1080 recording
                        </span>
                        <span className="mt-0.5 text-[10px] text-zinc-400">
                          You can still adjust the crop box or pick a 1-click shortcut below.
                        </span>
                      </div>
                    )}

                    {/* Darkened outer scrim outside the selected crop box */}
                    <div
                      className="pointer-events-none absolute left-0 top-0 bg-black/65"
                      style={{ width: "100%", height: `${cropT * 100}%` }}
                    />
                    <div
                      className="pointer-events-none absolute bottom-0 left-0 bg-black/65"
                      style={{ width: "100%", height: `${cropB * 100}%` }}
                    />
                    <div
                      className="pointer-events-none absolute left-0 bg-black/65"
                      style={{
                        top: `${cropT * 100}%`,
                        height: `${cropHFrac * 100}%`,
                        width: `${cropL * 100}%`,
                      }}
                    />
                    <div
                      className="pointer-events-none absolute right-0 bg-black/65"
                      style={{
                        top: `${cropT * 100}%`,
                        height: `${cropHFrac * 100}%`,
                        width: `${cropR * 100}%`,
                      }}
                    />

                    {/* Draggable Crop Box */}
                    <div
                      onPointerDown={(e) => startCropDrag("move", e)}
                      onPointerMove={moveCropDrag}
                      onPointerUp={endCropDrag}
                      style={{
                        left: `${cropL * 100}%`,
                        top: `${cropT * 100}%`,
                        width: `${cropWFrac * 100}%`,
                        height: `${cropHFrac * 100}%`,
                      }}
                      className="absolute cursor-move border-2 border-amber-400 shadow-[0_0_0_1px_rgba(0,0,0,0.6)]"
                    >
                      {/* Rule-of-thirds subtle guide lines */}
                      <div className="pointer-events-none absolute inset-0 grid grid-cols-3 grid-rows-3">
                        <div className="border-b border-r border-amber-300/20" />
                        <div className="border-b border-r border-amber-300/20" />
                        <div className="border-b border-amber-300/20" />
                        <div className="border-b border-r border-amber-300/20" />
                        <div className="border-b border-r border-amber-300/20" />
                        <div className="border-b border-amber-300/20" />
                        <div className="border-r border-amber-300/20" />
                        <div className="border-r border-amber-300/20" />
                        <div />
                      </div>

                      {/* 4 Corner Handles */}
                      {(
                        [
                          { h: "nw", cls: "-left-1.5 -top-1.5 cursor-nwse-resize" },
                          { h: "ne", cls: "-right-1.5 -top-1.5 cursor-nesw-resize" },
                          { h: "sw", cls: "-bottom-1.5 -left-1.5 cursor-nesw-resize" },
                          { h: "se", cls: "-bottom-1.5 -right-1.5 cursor-nwse-resize" },
                        ] as { h: CropDragHandle; cls: string }[]
                      ).map((item) => (
                        <div
                          key={item.h}
                          onPointerDown={(e) => startCropDrag(item.h, e)}
                          onPointerMove={moveCropDrag}
                          onPointerUp={endCropDrag}
                          className={`absolute h-3.5 w-3.5 rounded-sm border border-zinc-950 bg-amber-400 shadow ${item.cls}`}
                        />
                      ))}

                      {/* 4 Edge Handles */}
                      {(
                        [
                          { h: "n", cls: "left-1/2 -top-1.5 -translate-x-1/2 h-2.5 w-7 cursor-ns-resize" },
                          { h: "s", cls: "left-1/2 -bottom-1.5 -translate-x-1/2 h-2.5 w-7 cursor-ns-resize" },
                          { h: "w", cls: "-left-1.5 top-1/2 -translate-y-1/2 h-7 w-2.5 cursor-ew-resize" },
                          { h: "e", cls: "-right-1.5 top-1/2 -translate-y-1/2 h-7 w-2.5 cursor-ew-resize" },
                        ] as { h: CropDragHandle; cls: string }[]
                      ).map((item) => (
                        <div
                          key={item.h}
                          onPointerDown={(e) => startCropDrag(item.h, e)}
                          onPointerMove={moveCropDrag}
                          onPointerUp={endCropDrag}
                          className={`absolute rounded-full border border-zinc-950 bg-amber-300 shadow ${item.cls}`}
                        />
                      ))}

                      {/* Live Cropped Resolution Badge */}
                      <div className="pointer-events-none absolute bottom-1.5 left-1/2 -translate-x-1/2 whitespace-nowrap rounded bg-zinc-950/85 px-2 py-0.5 font-mono text-[10px] text-amber-200 backdrop-blur-sm">
                        {croppedPixelDims
                          ? `${croppedPixelDims.w}×${croppedPixelDims.h}px`
                          : `${(cropWFrac * 100).toFixed(1)}%×${(cropHFrac * 100).toFixed(1)}%`}{" "}
                        · {croppedSourceAspect.toFixed(2)}:1
                      </div>
                    </div>
                  </div>
                </div>

                {/* 1-Click OBS Crop Shortcuts + Auto-Trim Black Bars */}
                <div className="flex flex-wrap items-center gap-1.5 text-xs">
                  <span className="text-[11px] text-zinc-400">Quick Crop:</span>
                  <button
                    type="button"
                    onClick={() => setSourceCrop(0, 0, 0, 0)}
                    className="rounded-md border border-zinc-800 bg-zinc-950 px-2.5 py-1 text-[11px] text-zinc-300 transition hover:border-zinc-600 hover:text-white"
                  >
                    Full Frame
                  </button>
                  <button
                    type="button"
                    onClick={() => setSourceCrop(0, 0.5, 0, 0)}
                    className="rounded-md border border-zinc-800 bg-zinc-950 px-2.5 py-1 text-[11px] text-zinc-300 transition hover:border-amber-500/50 hover:text-amber-200"
                  >
                    Left Half (Facecam)
                  </button>
                  <button
                    type="button"
                    onClick={() => setSourceCrop(0.5, 0, 0, 0)}
                    className="rounded-md border border-zinc-800 bg-zinc-950 px-2.5 py-1 text-[11px] text-zinc-300 transition hover:border-amber-500/50 hover:text-amber-200"
                  >
                    Right Half (macOS Screen)
                  </button>
                  <button
                    type="button"
                    onClick={() => setSourceCrop(0.5337, 0.0337, 0, 0)}
                    className="rounded-md border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 text-[11px] font-medium text-amber-200 transition hover:bg-amber-500/20"
                  >
                    OBS MacBook 13.6&quot;
                  </button>
                  <button
                    type="button"
                    onClick={handleAutoTrimBlackBars}
                    disabled={!preview?.fg_preview_url || autoTrimming}
                    className="inline-flex items-center gap-1 rounded-md border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-1 text-[11px] font-semibold text-emerald-300 transition hover:bg-emerald-500/25 disabled:opacity-40"
                  >
                    {autoTrimming ? (
                      <Loader2 className="h-3 w-3 animate-spin" />
                    ) : (
                      <Scan className="h-3 w-3" />
                    )}
                    Auto-Trim Black Bars
                  </button>
                </div>

                {/* Fine-Tune Left / Right / Top / Bottom Sliders */}
                <div className="grid grid-cols-2 gap-3 rounded-lg border border-zinc-800/80 bg-zinc-950/60 p-3 text-xs sm:grid-cols-4">
                  <label className="space-y-1">
                    <div className="flex justify-between text-[11px]">
                      <span className="text-zinc-400">Crop Left</span>
                      <span className="font-mono text-amber-300">{(cropL * 100).toFixed(1)}%</span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={95}
                      step={0.1}
                      value={Number((cropL * 100).toFixed(1))}
                      onChange={(e) => setSourceCrop(Number(e.target.value) / 100, cropR, cropT, cropB)}
                      className="w-full accent-amber-500"
                    />
                  </label>
                  <label className="space-y-1">
                    <div className="flex justify-between text-[11px]">
                      <span className="text-zinc-400">Crop Right</span>
                      <span className="font-mono text-amber-300">{(cropR * 100).toFixed(1)}%</span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={95}
                      step={0.1}
                      value={Number((cropR * 100).toFixed(1))}
                      onChange={(e) => setSourceCrop(cropL, Number(e.target.value) / 100, cropT, cropB)}
                      className="w-full accent-amber-500"
                    />
                  </label>
                  <label className="space-y-1">
                    <div className="flex justify-between text-[11px]">
                      <span className="text-zinc-400">Crop Top</span>
                      <span className="font-mono text-amber-300">{(cropT * 100).toFixed(1)}%</span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={95}
                      step={0.1}
                      value={Number((cropT * 100).toFixed(1))}
                      onChange={(e) => setSourceCrop(cropL, cropR, Number(e.target.value) / 100, cropB)}
                      className="w-full accent-amber-500"
                    />
                  </label>
                  <label className="space-y-1">
                    <div className="flex justify-between text-[11px]">
                      <span className="text-zinc-400">Crop Bottom</span>
                      <span className="font-mono text-amber-300">{(cropB * 100).toFixed(1)}%</span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={95}
                      step={0.1}
                      value={Number((cropB * 100).toFixed(1))}
                      onChange={(e) => setSourceCrop(cropL, cropR, cropT, Number(e.target.value) / 100)}
                      className="w-full accent-amber-500"
                    />
                  </label>
                </div>
              </div>
            ) : (
              /* ===================== STEP 2: LIVE COMPOSITE FRAME & POSITION STAGE ===================== */
              <>
                {/* Drag Mode Bar */}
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
                      Slide Inside Mask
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

                  {hasSourceCrop && (
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => setStageMode("crop")}
                        className="inline-flex items-center gap-1 rounded-md border border-amber-500/30 bg-amber-500/10 px-2 py-1 text-[11px] text-amber-200 hover:bg-amber-500/20"
                      >
                        <Crop className="h-3 w-3" />
                        Source Cropped ({Math.round(cropWFrac * 100)}×{Math.round(cropHFrac * 100)}%)
                      </button>
                      <button
                        type="button"
                        onClick={() => setSourceCrop(0, 0, 0, 0)}
                        title="Reset Step-1 source crop back to 100% full frame"
                        className="inline-flex items-center gap-1 rounded-md border border-rose-500/40 bg-rose-500/15 px-2 py-1 text-[11px] font-medium text-rose-200 hover:bg-rose-500/25"
                      >
                        <RotateCcw className="h-3 w-3" />
                        Reset Crop
                      </button>
                    </div>
                  )}
                </div>

                {/* Interactive Timeline Composite Stage */}
                <div
                  ref={stageRef}
                  onPointerDown={handleStagePointerDown}
                  onPointerMove={handleStagePointerMove}
                  onPointerUp={handleStagePointerUp}
                  style={{ aspectRatio: `${tlW} / ${tlH}` }}
                  className="relative w-full select-none overflow-hidden rounded-lg border border-zinc-700 bg-zinc-950 cursor-grab active:cursor-grabbing"
                >
                  {/* Background Layer (V1 macOS wallpaper or studio grid fallback) */}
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

                  {/* Masked Foreground Layer (shows CROPPED source region cleanly!) */}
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
                      outlineOffset:
                        previewBorderPx > 0 ? `-${(previewBorderPx * 0.5).toFixed(1)}px` : "0px",
                    }}
                  >
                    {preview?.fg_preview_url ? (
                      <div
                        style={{
                          position: "absolute",
                          left: "50%",
                          top: "50%",
                          width: `${contentContainerWPct.toFixed(3)}%`,
                          height: `${contentContainerHPct.toFixed(3)}%`,
                          overflow: "hidden",
                          transform: `translate(calc(-50% + ${(params.inner_pan_x * 100).toFixed(
                            2
                          )}%), calc(-50% + ${(params.inner_pan_y * 100).toFixed(
                            2
                          )}%)) scale(${params.inner_zoom.toFixed(3)})`,
                        }}
                      >
                        <img
                          src={preview.fg_preview_url}
                          alt="Cropped Foreground Clip Preview"
                          draggable={false}
                          onLoad={(e) => {
                            const el = e.currentTarget;
                            if (el.naturalWidth > 0 && el.naturalHeight > 0) {
                              setFgNaturalSize({ w: el.naturalWidth, h: el.naturalHeight });
                            }
                          }}
                          style={{
                            position: "absolute",
                            left: `${(-(cropL / cropWFrac) * 100).toFixed(3)}%`,
                            top: `${(-(cropT / cropHFrac) * 100).toFixed(3)}%`,
                            width: `${(100 / cropWFrac).toFixed(3)}%`,
                            height: `${(100 / cropHFrac).toFixed(3)}%`,
                            maxWidth: "none",
                          }}
                        />
                      </div>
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
                          Drag to test {dragMode === "pan_face" ? "inner pan" : "screen placement"}
                        </span>
                      </div>
                    )}
                  </div>

                  {/* Subtle HUD hint */}
                  <div className="pointer-events-none absolute bottom-2 left-2 rounded-md bg-zinc-950/80 px-2 py-1 text-[10px] text-zinc-300 backdrop-blur-sm">
                    {dragMode === "pan_face"
                      ? `Drag to slide video inside shape (Pan X: ${(
                          params.inner_pan_x * 100
                        ).toFixed(0)}%, Y: ${(params.inner_pan_y * 100).toFixed(0)}%)`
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
              </>
            )}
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
                      Track V{n}{" "}
                      {n === 1 ? "(Wallpaper / Base)" : n === 2 ? "(macOS Screen / Cam)" : ""}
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
                      Track V{n} {n === 1 ? "(Wallpaper)" : ""}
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
                  Auto-fit rounded corners to cropped screen edges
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

          {/* 2. Inner Video Displacement & Screen Placement */}
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/50 p-4 space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
                2. Inner Pan &amp; Screen Size
              </h3>
              <button
                type="button"
                onClick={() => {
                  updateParam("inner_pan_x", 0);
                  updateParam("inner_pan_y", 0);
                  updateParam("inner_zoom", params.shape_type === "rounded_rect" ? 1.0 : 1.15);
                }}
                className="inline-flex items-center gap-1 text-[11px] text-zinc-400 hover:text-amber-300"
              >
                <RotateCcw className="h-3 w-3" />
                Reset Pan
              </button>
            </div>

            <div className="grid grid-cols-2 gap-3 text-xs">
              <label className="space-y-1">
                <div className="flex justify-between">
                  <span className="text-zinc-400">Slide Left/Right</span>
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
                  <span className="text-zinc-400">Slide Up/Down</span>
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
                  <span className="text-zinc-400">Inner Zoom</span>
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
                  max={1.2}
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
                      min={0}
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
                      min={0}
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
