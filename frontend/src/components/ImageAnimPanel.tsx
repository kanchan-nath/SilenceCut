import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CheckCircle2,
  Crosshair,
  Image as ImageIcon,
  Layers,
  Play,
  RefreshCw,
  Repeat,
  RotateCcw,
  Sparkles,
  Trash2,
  Volume2,
  VolumeX,
  Wand2,
} from "lucide-react";
import {
  applyImageAnim,
  applyImageAnimBatch,
  fetchImageAnimContext,
  fetchImageAnimPresets,
  fetchImageAnimPreviewFrame,
  fetchImageAnimSfxCatalog,
  removeImageAnim,
  removeImageAnimBatch,
  undoImageAnim,
  type ImageAnimClipInfo,
  type ImageAnimContextResponse,
  type ImageAnimDirection,
  type ImageAnimExit,
  type ImageAnimParams,
  type ImageAnimPresetId,
  type ImageAnimPresetInfo,
  type ImageAnimSfxCatalogResponse,
} from "../imageAnimApi";
import {
  DEFAULT_MARK_IN_OUT,
  MarkInOutRangeBar,
  toRangePayload,
  type MarkInOutState,
} from "./MarkInOutRangeBar";
import { useWorkflowStepBinding } from "../workflowContext";

interface ImageAnimPanelProps {
  bridgeConnected: boolean;
  onBusyChange: (label: string | null) => void;
  onError: (msg: string | null) => void;
  onSuccess: (msg: string | null) => void;
  onApplied?: () => void;
}

const DEFAULT_PARAMS: ImageAnimParams = {
  preset_id: "pop_up",
  duration_sec: 0.26,
  direction: "bottom",
  motion_blur: false,
  exit_animation: "none",
  exit_duration_sec: 0.22,
  sfx_enabled: true,
  sfx_asset_id: null,
  sfx_gain_offset_db: 0.0,
  audio_track_index: 3,
};

const DEFAULT_BATCH_CYCLE: ImageAnimPresetId[] = [
  "pop_up",
  "ball_drop",
  "slam_impact",
  "icon_tilt_pop",
];

function fmtTime(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(1).padStart(4, "0");
  return `${m}:${s}`;
}

function getPreviewKeyframes(
  preset: ImageAnimPresetId,
  direction: ImageAnimDirection
): { keyframes: Keyframe[]; impactFraction: number } {
  const dirX = direction === "left" ? -120 : direction === "right" ? 120 : 0;
  const dirY = direction === "bottom" ? 110 : direction === "top" ? -110 : 0;

  switch (preset) {
    case "pop_up":
      return {
        impactFraction: 0.0,
        keyframes: [
          { transform: "scale(0)", opacity: 0.2, offset: 0 },
          { transform: "scale(1.13)", opacity: 1, offset: 0.56 },
          { transform: "scale(0.97)", opacity: 1, offset: 0.8 },
          { transform: "scale(1)", opacity: 1, offset: 1 },
        ],
      };
    case "slide_up_pop":
      return {
        impactFraction: 0.42,
        keyframes: [
          {
            transform: `translate(${dirX}px, ${dirY}px) scale(0.72)`,
            opacity: 0,
            offset: 0,
          },
          { opacity: 1, offset: 0.22 },
          {
            transform: `translate(${-dirX * 0.1}px, ${-dirY * 0.1}px) scale(1.06)`,
            opacity: 1,
            offset: 0.68,
          },
          { transform: "translate(0px, 0px) scale(1)", opacity: 1, offset: 1 },
        ],
      };
    case "ball_drop":
      return {
        impactFraction: 0.34,
        keyframes: [
          { transform: "translateY(-135px) scale(0.92, 1.08)", opacity: 0, offset: 0 },
          { transform: "translateY(-100px) scale(0.90, 1.12)", opacity: 1, offset: 0.14 },
          { transform: "translateY(0px) scale(1.18, 0.80)", opacity: 1, offset: 0.34 },
          { transform: "translateY(-46px) scale(0.96, 1.05)", opacity: 1, offset: 0.56 },
          { transform: "translateY(0px) scale(1.09, 0.90)", opacity: 1, offset: 0.73 },
          { transform: "translateY(-15px) scale(0.98, 1.02)", opacity: 1, offset: 0.85 },
          { transform: "translateY(0px) scale(1.03, 0.97)", opacity: 1, offset: 0.94 },
          { transform: "translateY(0px) scale(1, 1)", opacity: 1, offset: 1 },
        ],
      };
    case "slam_impact":
      return {
        impactFraction: 0.36,
        keyframes: [
          { transform: "scale(1.85) rotate(0deg)", opacity: 0, offset: 0 },
          { opacity: 1, offset: 0.18 },
          { transform: "scale(0.94) translate(0px, 0px) rotate(-1.8deg)", opacity: 1, offset: 0.36 },
          { transform: "scale(1.02) translate(6px, 5px) rotate(1.2deg)", opacity: 1, offset: 0.52 },
          { transform: "scale(1.0) translate(-4px, -3px) rotate(-0.5deg)", opacity: 1, offset: 0.74 },
          { transform: "scale(1) translate(0px, 0px) rotate(0deg)", opacity: 1, offset: 1 },
        ],
      };
    case "elastic_whip": {
      const tilt = direction === "left" ? 9 : -9;
      return {
        impactFraction: 0.36,
        keyframes: [
          {
            transform: `translate(${dirX * 1.4}px, ${dirY * 1.4}px) rotate(${tilt}deg)`,
            opacity: 0,
            offset: 0,
          },
          { opacity: 1, offset: 0.16 },
          {
            transform: `translate(${-dirX * 0.16}px, ${-dirY * 0.16}px) rotate(${-tilt * 0.33}deg)`,
            opacity: 1,
            offset: 0.56,
          },
          {
            transform: `translate(${dirX * 0.05}px, ${dirY * 0.05}px) rotate(${tilt * 0.12}deg)`,
            opacity: 1,
            offset: 0.8,
          },
          { transform: "translate(0px, 0px) rotate(0deg)", opacity: 1, offset: 1 },
        ],
      };
    }
    case "icon_tilt_pop":
      return {
        impactFraction: 0.0,
        keyframes: [
          { transform: "scale(0) rotate(-18deg)", opacity: 0.2, offset: 0 },
          { transform: "scale(1.14) rotate(5deg)", opacity: 1, offset: 0.56 },
          { transform: "scale(0.97) rotate(-1.5deg)", opacity: 1, offset: 0.8 },
          { transform: "scale(1) rotate(0deg)", opacity: 1, offset: 1 },
        ],
      };
    case "cash_ping":
      return {
        impactFraction: 0.14,
        keyframes: [
          { transform: "translateY(34px) scale(0.58)", opacity: 0, offset: 0 },
          { transform: "translateY(-6px) scale(1.09)", opacity: 1, offset: 0.44 },
          { transform: "translateY(2px) scale(0.99)", opacity: 1, offset: 0.74 },
          { transform: "translateY(0px) scale(1)", opacity: 1, offset: 1 },
        ],
      };
    case "zoom_out_settle":
      return {
        impactFraction: 0.0,
        keyframes: [
          { transform: "scale(1.28)", opacity: 0, offset: 0 },
          { transform: "scale(1.03)", opacity: 1, offset: 0.65 },
          { transform: "scale(1)", opacity: 1, offset: 1 },
        ],
      };
    case "tech_glitch":
      return {
        impactFraction: 0.0,
        keyframes: [
          { transform: "translateX(12px) scale(0.93)", opacity: 0, offset: 0 },
          { transform: "translateX(-10px) scale(1.04)", opacity: 1, offset: 0.2 },
          { transform: "translateX(8px) scale(0.98)", opacity: 0.18, offset: 0.38 },
          { transform: "translateX(-5px) scale(1.02)", opacity: 1, offset: 0.56 },
          { transform: "translateX(3px) scale(1.0)", opacity: 0.38, offset: 0.74 },
          { transform: "translateX(0px) scale(1)", opacity: 1, offset: 1 },
        ],
      };
  }
}

export function ImageAnimPanel({
  bridgeConnected,
  onBusyChange,
  onError,
  onSuccess,
  onApplied,
}: ImageAnimPanelProps) {
  const [mode, setMode] = useState<"single" | "batch">("single");
  const [presets, setPresets] = useState<ImageAnimPresetInfo[]>([]);
  const [sfxCatalog, setSfxCatalog] = useState<ImageAnimSfxCatalogResponse | null>(null);
  const [ctx, setCtx] = useState<ImageAnimContextResponse | null>(null);
  const [selectedClipKey, setSelectedClipKey] = useState<string>("");
  const [batchTrackIndex, setBatchTrackIndex] = useState<number>(4);
  const [batchPresetIds, setBatchPresetIds] = useState<ImageAnimPresetId[]>(DEFAULT_BATCH_CYCLE);
  const [params, setParams] = useState<ImageAnimParams>(DEFAULT_PARAMS);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [previewJobId, setPreviewJobId] = useState<string | null>(null);
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [undoAvailable, setUndoAvailable] = useState(false);
  const [range, setRange] = useState<MarkInOutState>(DEFAULT_MARK_IN_OUT);

  const workflowHydratedRef = useRef(false);

  useWorkflowStepBinding("image_anim", {
    getConfig: () => ({
      mode,
      track_index: batchTrackIndex,
      preset_ids: mode === "batch" && batchPresetIds.length > 0 ? batchPresetIds : [params.preset_id],
      params: { ...params },
      range: { ...range },
    }),
    loadConfig: (cfg) => {
      workflowHydratedRef.current = true;
      if (cfg.mode === "single" || cfg.mode === "batch") setMode(cfg.mode);
      if (typeof cfg.track_index === "number") setBatchTrackIndex(cfg.track_index);
      if (Array.isArray(cfg.preset_ids) && cfg.preset_ids.length > 0) {
        setBatchPresetIds(cfg.preset_ids as ImageAnimPresetId[]);
      }
      if (cfg.params && typeof cfg.params === "object") {
        setParams((prev) => ({ ...prev, ...(cfg.params as Partial<ImageAnimParams>) }));
      }
      if (cfg.range && typeof cfg.range === "object") {
        setRange((prev) => ({ ...prev, ...(cfg.range as Partial<MarkInOutState>) }));
      }
    },
    getSummary: () =>
      mode === "batch"
        ? `V${batchTrackIndex} · ${batchPresetIds.length}-Style Cycle${params.sfx_enabled ? " + SFX" : ""}`
        : `V${batchTrackIndex} · ${params.preset_id}${params.sfx_enabled ? " + SFX" : ""}`,
    getTrackIndex: () => batchTrackIndex,
  });

  const previewNodeRef = useRef<HTMLDivElement | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const sfxTimerRef = useRef<number | null>(null);

  const clipKeyOf = (c: ImageAnimClipInfo) => `${c.track_index}:${c.clip_index}`;

  const presetMap = useMemo(() => {
    const m = new Map<ImageAnimPresetId, ImageAnimPresetInfo>();
    for (const p of presets) m.set(p.id, p);
    return m;
  }, [presets]);

  const selectedClip = useMemo(() => {
    if (!ctx?.clips.length) return null;
    if (selectedClipKey) {
      const found = ctx.clips.find((c) => clipKeyOf(c) === selectedClipKey);
      if (found) return found;
    }
    return ctx.active_clip ?? ctx.clips[0] ?? null;
  }, [ctx, selectedClipKey]);

  const trackOptions = useMemo(() => {
    const maxTrack = Math.min(16, Math.max(ctx?.video_track_count ?? 8, 8));
    const counts = new Map<number, number>();
    for (const c of ctx?.clips ?? []) {
      counts.set(c.track_index, (counts.get(c.track_index) ?? 0) + 1);
    }
    return Array.from({ length: maxTrack }, (_, idx) => {
      const track = idx + 1;
      return { track, count: counts.get(track) ?? 0 };
    });
  }, [ctx]);

  const batchTrackClips = useMemo(() => {
    if (!ctx?.clips.length) return [];
    return ctx.clips
      .filter((c) => c.track_index === batchTrackIndex)
      .slice()
      .sort((a, b) => a.tl_start_frame - b.tl_start_frame || a.clip_index - b.clip_index);
  }, [ctx, batchTrackIndex]);

  const batchAssignments = useMemo(() => {
    if (!batchTrackClips.length || !batchPresetIds.length) return [];
    return batchTrackClips.map((clip, idx) => {
      const cyclePos = idx % batchPresetIds.length;
      const presetId = batchPresetIds[cyclePos];
      const presetInfo = presetMap.get(presetId);
      return {
        clip,
        order: idx + 1,
        cycleStep: cyclePos + 1,
        presetId,
        presetName: presetInfo?.name ?? presetId,
      };
    });
  }, [batchTrackClips, batchPresetIds, presetMap]);

  const activePreset = useMemo(
    () => presets.find((p) => p.id === params.preset_id) ?? presets[0] ?? null,
    [presets, params.preset_id]
  );

  const resolvedSfxAsset = useMemo(() => {
    if (!sfxCatalog) return null;
    const targetId =
      params.sfx_asset_id ?? sfxCatalog.recommended_by_preset[params.preset_id] ?? null;
    if (!targetId) return null;
    return sfxCatalog.assets.find((a) => a.id === targetId) ?? null;
  }, [sfxCatalog, params.sfx_asset_id, params.preset_id]);

  // Load presets + SFX catalog once
  useEffect(() => {
    let active = true;
    Promise.all([fetchImageAnimPresets(), fetchImageAnimSfxCatalog()])
      .then(([pList, sfx]) => {
        if (!active) return;
        setPresets(pList);
        setSfxCatalog(sfx);
      })
      .catch((err) => {
        if (active) onError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      active = false;
    };
  }, [onError]);

  const loadPreviewForClip = useCallback(
    async (clip: ImageAnimClipInfo) => {
      setLoadingPreview(true);
      try {
        const res = await fetchImageAnimPreviewFrame({
          track_index: clip.track_index,
          clip_index: clip.clip_index,
          job_id: previewJobId,
        });
        setPreviewJobId(res.job_id);
        setPreviewUrl(`${res.preview_url}?t=${Date.now()}`);
      } catch {
        setPreviewUrl(null);
      } finally {
        setLoadingPreview(false);
      }
    },
    [previewJobId]
  );

  const handleRefreshContext = useCallback(
    async (autoFetchPreview = true) => {
      onError(null);
      try {
        const nextCtx = await fetchImageAnimContext(toRangePayload(range));
        setCtx(nextCtx);
        setUndoAvailable(nextCtx.undo_available);
        const picked = nextCtx.active_clip ?? nextCtx.clips[0] ?? null;
        if (picked) {
          setSelectedClipKey(clipKeyOf(picked));
          if (autoFetchPreview) {
            void loadPreviewForClip(picked);
          }
        }
        // Smart default for batch track: highest video track > 1 with clips, or active clip track
        if (!workflowHydratedRef.current) {
          const overlayTracks = nextCtx.clips
            .map((c) => c.track_index)
            .filter((t) => t >= 2);
          if (overlayTracks.length > 0) {
            const highestOverlayTrack = Math.max(...overlayTracks);
            setBatchTrackIndex((prev) => {
              const prevHasClips = nextCtx.clips.some((c) => c.track_index === prev);
              return prevHasClips ? prev : highestOverlayTrack;
            });
          } else if (picked) {
            setBatchTrackIndex(picked.track_index);
          }
        }
      } catch (err) {
        onError(err instanceof Error ? err.message : String(err));
      }
    },
    [loadPreviewForClip, onError]
  );

  useEffect(() => {
    if (bridgeConnected) {
      void handleRefreshContext(true);
    }
  }, [bridgeConnected]); // eslint-disable-line react-hooks/exhaustive-deps

  const playSfxNow = useCallback((url: string) => {
    try {
      if (audioRef.current) {
        audioRef.current.pause();
        audioRef.current.currentTime = 0;
      }
      const audio = new Audio(url);
      audio.volume = 0.85;
      audioRef.current = audio;
      void audio.play();
    } catch {
      // Ignore autoplay errors
    }
  }, []);

  const triggerLivePreview = useCallback(
    (overrideParams?: ImageAnimParams) => {
      const p = overrideParams ?? params;
      const el = previewNodeRef.current;
      if (!el) return;

      if (sfxTimerRef.current !== null) {
        window.clearTimeout(sfxTimerRef.current);
        sfxTimerRef.current = null;
      }

      const { keyframes, impactFraction } = getPreviewKeyframes(p.preset_id, p.direction);
      const durMs = Math.max(120, Math.round(p.duration_sec * 1000));

      el.getAnimations().forEach((a) => a.cancel());
      el.animate(keyframes, {
        duration: durMs,
        easing: "cubic-bezier(0.22, 1, 0.36, 1)",
        fill: "forwards",
      });

      if (p.sfx_enabled && sfxCatalog) {
        const targetId = p.sfx_asset_id ?? sfxCatalog.recommended_by_preset[p.preset_id];
        const asset = sfxCatalog.assets.find((a) => a.id === targetId);
        if (asset) {
          const beatMs = Math.round(durMs * impactFraction);
          const delayMs =
            asset.sync_mode === "peak"
              ? Math.max(0, beatMs - asset.peak_offset_ms)
              : beatMs;
          if (delayMs <= 10) {
            playSfxNow(asset.preview_url);
          } else {
            sfxTimerRef.current = window.setTimeout(() => {
              playSfxNow(asset.preview_url);
            }, delayMs);
          }
        }
      }
    },
    [params, sfxCatalog, playSfxNow]
  );

  const handleSelectPreset = (preset: ImageAnimPresetInfo) => {
    const nextParams: ImageAnimParams = {
      ...params,
      preset_id: preset.id,
      duration_sec: preset.default_duration_sec,
      direction: preset.default_direction,
      motion_blur: preset.default_motion_blur,
      sfx_asset_id: null,
    };
    setParams(nextParams);

    if (mode === "batch") {
      setBatchPresetIds((prev) => {
        if (prev.includes(preset.id)) {
          return prev.filter((id) => id !== preset.id);
        }
        return [...prev, preset.id];
      });
    }

    window.setTimeout(() => triggerLivePreview(nextParams), 30);
  };

  const handleApply = async () => {
    if (!selectedClip) return;
    onError(null);
    onSuccess(null);
    onBusyChange(
      `Applying '${activePreset?.name ?? params.preset_id}' + synced SFX to '${selectedClip.name}'...`
    );
    try {
      const res = await applyImageAnim({
        track_index: selectedClip.track_index,
        clip_index: selectedClip.clip_index,
        params,
      });
      setUndoAvailable(res.undo_available);
      onSuccess(res.message);
      onApplied?.();
      await handleRefreshContext(false);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleBatchApply = async () => {
    if (!batchTrackClips.length || !batchPresetIds.length) return;
    onError(null);
    onSuccess(null);
    onBusyChange(
      `Batch animating ${batchTrackClips.length} clip(s) on Track V${batchTrackIndex} (${batchPresetIds.length}-style rotation${params.sfx_enabled ? " + synced SFX" : ""})...`
    );
    try {
      const res = await applyImageAnimBatch({
        track_index: batchTrackIndex,
        preset_ids: batchPresetIds,
        direction: params.direction,
        motion_blur: params.motion_blur,
        exit_animation: params.exit_animation,
        exit_duration_sec: params.exit_duration_sec,
        sfx_enabled: params.sfx_enabled,
        sfx_gain_offset_db: params.sfx_gain_offset_db,
        audio_track_index: params.audio_track_index,
        ...toRangePayload(range),
      });
      onSuccess(res.message);
      onApplied?.();
      await handleRefreshContext(false);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleBatchRemove = async () => {
    if (!batchTrackClips.length) return;
    onError(null);
    onSuccess(null);
    onBusyChange(
      `Removing animations & linked SFX from all ${batchTrackClips.length} clip(s) on Track V${batchTrackIndex}...`
    );
    try {
      const res = await removeImageAnimBatch({
        track_index: batchTrackIndex,
        audio_track_index: params.audio_track_index,
        ...toRangePayload(range),
      });
      onSuccess(res.message);
      await handleRefreshContext(false);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleRemove = async () => {
    if (!selectedClip) return;
    onError(null);
    onSuccess(null);
    onBusyChange(`Removing animation & linked SFX from '${selectedClip.name}'...`);
    try {
      const res = await removeImageAnim({
        track_index: selectedClip.track_index,
        clip_index: selectedClip.clip_index,
        audio_track_index: selectedClip.applied_sfx_track ?? params.audio_track_index,
      });
      setUndoAvailable(res.undo_available);
      onSuccess(res.message);
      await handleRefreshContext(false);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleUndo = async () => {
    if (!selectedClip) return;
    onError(null);
    onSuccess(null);
    onBusyChange(`Undoing last Image Animation change on '${selectedClip.name}'...`);
    try {
      const res = await undoImageAnim({
        track_index: selectedClip.track_index,
        clip_index: selectedClip.clip_index,
      });
      setUndoAvailable(res.undo_remaining > 0);
      onSuccess(res.message);
      await handleRefreshContext(false);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const hasEditCrop = Boolean(
    selectedClip &&
      (selectedClip.edit_transform.crop_left > 0.05 ||
        selectedClip.edit_transform.crop_right > 0.05 ||
        selectedClip.edit_transform.crop_top > 0.05 ||
        selectedClip.edit_transform.crop_bottom > 0.05)
  );

  const hasDirectionalInBatch = useMemo(
    () => batchPresetIds.some((id) => presetMap.get(id)?.supports_direction),
    [batchPresetIds, presetMap]
  );

  return (
    <div className="space-y-4">
      <MarkInOutRangeBar
        value={range}
        onChange={setRange}
        label="Image Animation Timeline Range Scope"
        hint="Full Track animates all clips on the selected track; toggle Mark In / Out to apply or remove animations only inside your range."
      />
      {/* Mode Switcher + Target Bar */}
      <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/50 p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          {/* Single Clip vs Batch Track Cycle Toggle */}
          <div className="inline-flex rounded-lg border border-zinc-800 bg-zinc-950 p-1">
            <button
              type="button"
              onClick={() => setMode("single")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                mode === "single"
                  ? "bg-amber-500 text-zinc-950"
                  : "text-zinc-400 hover:text-zinc-100"
              }`}
            >
              <Crosshair className="h-3.5 w-3.5" />
              Single Clip
            </button>
            <button
              type="button"
              onClick={() => setMode("batch")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-semibold transition ${
                mode === "batch"
                  ? "bg-emerald-500 text-zinc-950"
                  : "text-zinc-400 hover:text-zinc-100"
              }`}
            >
              <Repeat className="h-3.5 w-3.5" />
              Batch Track Cycle
            </button>
          </div>

          {mode === "single" ? (
            selectedClip && (
              <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                {selectedClip.has_delta_keyer && (
                  <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-0.5 font-medium text-emerald-300">
                    <CheckCircle2 className="h-3 w-3" />
                    DeltaKeyer Preserved
                  </span>
                )}
                <span className="inline-flex items-center gap-1 rounded-full border border-sky-500/35 bg-sky-500/10 px-2.5 py-0.5 font-mono text-sky-200">
                  Zoom {selectedClip.edit_transform.zoom_x.toFixed(2)}× · X{" "}
                  {Math.round(selectedClip.edit_transform.pan)} · Y{" "}
                  {Math.round(selectedClip.edit_transform.tilt)}
                </span>
                {hasEditCrop && (
                  <span className="inline-flex items-center gap-1 rounded-full border border-amber-500/40 bg-amber-500/15 px-2.5 py-0.5 text-amber-200">
                    Crop Protected
                  </span>
                )}
                {selectedClip.has_image_anim && (
                  <span className="inline-flex items-center gap-1 rounded-full border border-purple-400/45 bg-purple-500/15 px-2.5 py-0.5 font-medium text-purple-200">
                    <Sparkles className="h-3 w-3" />
                    Active: {selectedClip.applied_preset_id || "Animated"}
                  </span>
                )}
              </div>
            )
          ) : (
            <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
              <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2.5 py-0.5 font-medium text-emerald-200">
                <Layers className="h-3 w-3" />
                {batchTrackClips.length} clip{batchTrackClips.length === 1 ? "" : "s"} on V
                {batchTrackIndex}
              </span>
              <span className="inline-flex items-center gap-1 rounded-full border border-amber-500/40 bg-amber-500/15 px-2.5 py-0.5 font-medium text-amber-200">
                <Repeat className="h-3 w-3" />
                {batchPresetIds.length}-style rotation cycle
              </span>
            </div>
          )}
        </div>

        {/* Target Selector Row */}
        {mode === "single" ? (
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              disabled={!bridgeConnected}
              onClick={() => void handleRefreshContext(true)}
              className="inline-flex items-center gap-2 rounded-lg bg-amber-500 px-3.5 py-2 text-xs font-semibold text-zinc-950 transition hover:bg-amber-400 disabled:opacity-40"
            >
              <Crosshair className="h-4 w-4" />
              Detect Playhead Clip
            </button>

            <select
              value={selectedClip ? clipKeyOf(selectedClip) : ""}
              onChange={(e) => {
                const key = e.target.value;
                setSelectedClipKey(key);
                const found = ctx?.clips.find((c) => clipKeyOf(c) === key);
                if (found) void loadPreviewForClip(found);
              }}
              disabled={!ctx?.clips.length}
              className="min-w-72 rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-xs text-zinc-100"
            >
              {!ctx?.clips.length ? (
                <option value="">No video clips detected on timeline</option>
              ) : (
                ctx.clips.map((c) => (
                  <option key={clipKeyOf(c)} value={clipKeyOf(c)}>
                    V{c.track_index} · {c.name} ({fmtTime(c.tl_start)}–{fmtTime(c.tl_end)})
                    {c.is_under_playhead ? " ★ Playhead" : ""}
                    {c.has_image_anim ? ` · [${c.applied_preset_id || "Animated"}]` : ""}
                  </option>
                ))
              )}
            </select>
          </div>
        ) : (
          <div className="flex flex-wrap items-center gap-3">
            <button
              type="button"
              disabled={!bridgeConnected}
              onClick={() => void handleRefreshContext(false)}
              className="inline-flex items-center gap-2 rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-xs font-medium text-zinc-200 transition hover:bg-zinc-800 disabled:opacity-40"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Refresh Tracks
            </button>

            <div className="flex items-center gap-2">
              <span className="text-xs font-medium text-zinc-300">Target Video Track:</span>
              <select
                value={batchTrackIndex}
                onChange={(e) => {
                  const nextTrack = Number(e.target.value);
                  setBatchTrackIndex(nextTrack);
                  const firstClip = ctx?.clips.find((c) => c.track_index === nextTrack);
                  if (firstClip) void loadPreviewForClip(firstClip);
                }}
                className="min-w-52 rounded-lg border border-emerald-500/40 bg-zinc-950 px-3 py-2 text-xs font-medium text-zinc-100"
              >
                {trackOptions.map(({ track, count }) => (
                  <option key={track} value={track}>
                    Track V{track} · {count} clip{count === 1 ? "" : "s"}
                  </option>
                ))}
              </select>
            </div>

            <span className="text-[11px] text-zinc-400">
              Clips rotate #1 → #2 → #3 → … → #1 with auto-matched SFX per style.
            </span>
          </div>
        )}
      </div>

      {/* Main 2-Column Workspace */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* LEFT COLUMN: 9-Preset Grid + Motion & SFX Controls */}
        <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
              <Sparkles className="h-4 w-4 text-amber-400" />
              {mode === "batch"
                ? `Pick Rotation Styles (${batchPresetIds.length} selected)`
                : `Popular Creator Animations (${presets.length})`}
            </h2>
            {mode === "batch" ? (
              <div className="flex items-center gap-1.5 text-[11px]">
                <button
                  type="button"
                  onClick={() => setBatchPresetIds(DEFAULT_BATCH_CYCLE)}
                  className="rounded-md border border-zinc-700 bg-zinc-950 px-2 py-0.5 text-zinc-300 hover:bg-zinc-800"
                >
                  4-Pack
                </button>
                <button
                  type="button"
                  onClick={() => setBatchPresetIds(presets.map((p) => p.id))}
                  className="rounded-md border border-zinc-700 bg-zinc-950 px-2 py-0.5 text-zinc-300 hover:bg-zinc-800"
                >
                  All 9
                </button>
                <button
                  type="button"
                  onClick={() => setBatchPresetIds([])}
                  className="rounded-md border border-zinc-700 bg-zinc-950 px-2 py-0.5 text-zinc-400 hover:bg-zinc-800"
                >
                  Clear
                </button>
              </div>
            ) : (
              <span className="text-[11px] text-zinc-400">
                Native GPU Fusion · Zero Heavy Load
              </span>
            )}
          </div>

          {/* 9 Presets Grid */}
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            {presets.map((preset) => {
              const batchOrderIdx = batchPresetIds.indexOf(preset.id);
              const isSelected =
                mode === "batch" ? batchOrderIdx !== -1 : params.preset_id === preset.id;
              return (
                <button
                  key={preset.id}
                  type="button"
                  onClick={() => handleSelectPreset(preset)}
                  className={`relative flex flex-col justify-between rounded-xl border p-2.5 text-left transition ${
                    isSelected
                      ? mode === "batch"
                        ? "border-emerald-400 bg-emerald-500/15 shadow-[0_0_14px_rgba(16,185,129,0.18)]"
                        : "border-amber-400 bg-amber-500/15 shadow-[0_0_14px_rgba(245,158,11,0.18)]"
                      : "border-zinc-800 bg-zinc-950/70 hover:border-zinc-700 hover:bg-zinc-900"
                  }`}
                >
                  {mode === "batch" && batchOrderIdx !== -1 && (
                    <span className="absolute right-2 top-2 inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-emerald-400 px-1.5 text-[10px] font-bold text-zinc-950">
                      #{batchOrderIdx + 1}
                    </span>
                  )}
                  <div className={mode === "batch" && batchOrderIdx !== -1 ? "pr-7" : ""}>
                    <div className="flex items-center justify-between gap-1">
                      <span
                        className={`text-xs font-semibold ${
                          isSelected
                            ? mode === "batch"
                              ? "text-emerald-200"
                              : "text-amber-200"
                            : "text-zinc-100"
                        }`}
                      >
                        {preset.name}
                      </span>
                    </div>
                    <p className="mt-1 text-[10px] leading-snug text-zinc-400">
                      {preset.short_desc}
                    </p>
                  </div>
                  <div className="mt-2 flex items-center justify-between gap-1">
                    <span className="rounded bg-zinc-800/90 px-1.5 py-0.5 text-[9px] font-medium text-zinc-300">
                      {preset.badge}
                    </span>
                    <span className="font-mono text-[10px] text-zinc-500">
                      {preset.default_duration_sec.toFixed(2)}s
                    </span>
                  </div>
                </button>
              );
            })}
          </div>

          {/* Motion Controls */}
          <div className="space-y-3 border-t border-zinc-800 pt-3">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {mode === "single" ? (
                <label className="block space-y-1 text-xs">
                  <div className="flex justify-between text-zinc-300">
                    <span>Animation Speed</span>
                    <span className="font-mono text-amber-400">
                      {params.duration_sec.toFixed(2)}s
                    </span>
                  </div>
                  <input
                    type="range"
                    min={0.14}
                    max={0.9}
                    step={0.02}
                    value={params.duration_sec}
                    onChange={(e) =>
                      setParams((p) => ({ ...p, duration_sec: Number(e.target.value) }))
                    }
                    className="w-full"
                  />
                </label>
              ) : (
                <div className="flex flex-col justify-center rounded-lg border border-zinc-800/90 bg-zinc-950/60 px-3 py-2 text-[11px] text-zinc-400">
                  <span className="font-medium text-zinc-200">Per-Style Tuned Speed</span>
                  <span>Each preset uses its optimal creator timing (0.24s–0.55s).</span>
                </div>
              )}

              <label className="block space-y-1 text-xs">
                <span className="text-zinc-300">Exit Animation</span>
                <select
                  value={params.exit_animation}
                  onChange={(e) =>
                    setParams((p) => ({
                      ...p,
                      exit_animation: e.target.value as ImageAnimExit,
                    }))
                  }
                  className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200"
                >
                  <option value="none">None (Stay Static Until Clip Ends)</option>
                  <option value="pop_out">Pop Out (Clean Shrink)</option>
                  <option value="slide_down">Slide Down &amp; Fade</option>
                </select>
              </label>
            </div>

            {((mode === "single" && activePreset?.supports_direction) ||
              (mode === "batch" && hasDirectionalInBatch)) && (
              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <span className="text-zinc-300">
                  {mode === "batch" ? "Entry Direction (Directional Styles)" : "Entry Direction"}
                </span>
                <div className="flex items-center gap-1.5">
                  {(["bottom", "top", "left", "right"] as ImageAnimDirection[]).map((dir) => (
                    <button
                      key={dir}
                      type="button"
                      onClick={() => {
                        const next = { ...params, direction: dir };
                        setParams(next);
                        window.setTimeout(() => triggerLivePreview(next), 20);
                      }}
                      className={`rounded-md border px-2.5 py-1 text-[11px] font-medium capitalize ${
                        params.direction === dir
                          ? "border-amber-400 bg-amber-500/20 text-amber-200"
                          : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200"
                      }`}
                    >
                      {dir}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <label className="flex items-center gap-2 text-xs text-zinc-300">
              <input
                type="checkbox"
                checked={params.motion_blur}
                onChange={(e) => setParams((p) => ({ ...p, motion_blur: e.target.checked }))}
                className="rounded border-zinc-700 bg-zinc-950"
              />
              Enable native Fusion Motion Blur (180° shutter for fast slides/drops)
            </label>
          </div>

          {/* Zero-Silence Synced SFX Controls */}
          <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-950/60 p-3.5">
            <div className="flex items-center justify-between">
              <label className="flex items-center gap-2 text-xs font-semibold text-white">
                <input
                  type="checkbox"
                  checked={params.sfx_enabled}
                  onChange={(e) => setParams((p) => ({ ...p, sfx_enabled: e.target.checked }))}
                  className="rounded border-zinc-700 bg-zinc-950"
                />
                {params.sfx_enabled ? (
                  <Volume2 className="h-4 w-4 text-emerald-400" />
                ) : (
                  <VolumeX className="h-4 w-4 text-zinc-500" />
                )}
                Auto-Synced Sound Effect (Zero Leading/Trailing Silence)
              </label>
              {resolvedSfxAsset && params.sfx_enabled && (
                <button
                  type="button"
                  onClick={() => playSfxNow(resolvedSfxAsset.preview_url)}
                  className="inline-flex items-center gap-1 rounded-md border border-emerald-500/40 bg-emerald-500/15 px-2 py-1 text-[11px] font-medium text-emerald-200 hover:bg-emerald-500/25"
                >
                  <Play className="h-3 w-3" />
                  Test SFX
                </button>
              )}
            </div>

            {params.sfx_enabled && (
              <div className="space-y-2.5 text-xs">
                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-12">
                  {mode === "single" ? (
                    <div className="sm:col-span-8">
                      <label className="mb-1 block text-[11px] text-zinc-400">
                        SFX Clip (Auto-matched from your local sfx_library)
                      </label>
                      <select
                        value={params.sfx_asset_id ?? ""}
                        onChange={(e) =>
                          setParams((p) => ({
                            ...p,
                            sfx_asset_id: e.target.value ? e.target.value : null,
                          }))
                        }
                        className="w-full rounded-lg border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-xs text-zinc-100"
                      >
                        <option value="">
                          Auto-Match:{" "}
                          {resolvedSfxAsset
                            ? `[${resolvedSfxAsset.category}] ${resolvedSfxAsset.name} (${resolvedSfxAsset.duration_ms}ms)`
                            : "Best match for preset"}
                        </option>
                        {(sfxCatalog?.assets ?? []).map((a) => (
                          <option key={a.id} value={a.id}>
                            [{a.category}] {a.name} ({a.duration_ms}ms)
                          </option>
                        ))}
                      </select>
                    </div>
                  ) : (
                    <div className="flex flex-col justify-center rounded-lg border border-zinc-800 bg-zinc-900/60 px-3 py-1.5 text-[11px] text-zinc-300 sm:col-span-8">
                      Each clip automatically gets the best-matched zero-silence SFX for its
                      assigned rotation preset.
                    </div>
                  )}

                  <div className="sm:col-span-4">
                    <label className="mb-1 block text-[11px] text-zinc-400">
                      Audio Track
                    </label>
                    <select
                      value={params.audio_track_index}
                      onChange={(e) =>
                        setParams((p) => ({
                          ...p,
                          audio_track_index: Number(e.target.value),
                        }))
                      }
                      className="w-full rounded-lg border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-xs text-zinc-100"
                    >
                      {[2, 3, 4, 5, 6, 7, 8].map((t) => (
                        <option key={t} value={t}>
                          Track A{t}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                <label className="block space-y-1">
                  <div className="flex justify-between text-[11px] text-zinc-400">
                    <span>SFX Volume Trim (relative to voiceover)</span>
                    <span className="font-mono text-emerald-300">
                      {params.sfx_gain_offset_db > 0
                        ? `+${params.sfx_gain_offset_db.toFixed(0)} dB`
                        : `${params.sfx_gain_offset_db.toFixed(0)} dB`}
                    </span>
                  </div>
                  <input
                    type="range"
                    min={-12}
                    max={6}
                    step={1}
                    value={params.sfx_gain_offset_db}
                    onChange={(e) =>
                      setParams((p) => ({
                        ...p,
                        sfx_gain_offset_db: Number(e.target.value),
                      }))
                    }
                    className="w-full"
                  />
                </label>
              </div>
            )}
          </div>
        </section>

        {/* RIGHT COLUMN: Live Animated Preview Stage + Batch Preview List + Apply / Undo / Remove */}
        <section className="flex flex-col justify-between space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-6">
          <div className="space-y-3">
            <div className="flex items-center justify-between">
              <h3 className="flex items-center gap-2 text-sm font-semibold text-white">
                <ImageIcon className="h-4 w-4 text-sky-400" />
                Live Animation + SFX Preview
              </h3>
              <div className="flex items-center gap-2">
                {selectedClip && (
                  <button
                    type="button"
                    disabled={loadingPreview}
                    onClick={() => void loadPreviewForClip(selectedClip)}
                    className="inline-flex items-center gap-1 rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1 text-[11px] text-zinc-300 hover:bg-zinc-800"
                  >
                    <RefreshCw
                      className={`h-3 w-3 ${loadingPreview ? "animate-spin" : ""}`}
                    />
                    Pull Frame
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => triggerLivePreview()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-500 px-3 py-1 text-xs font-semibold text-zinc-950 hover:bg-sky-400"
                >
                  <Play className="h-3.5 w-3.5" />
                  Play Preview
                </button>
              </div>
            </div>

            {/* 16:9 Stage */}
            <div className="relative flex aspect-video w-full items-center justify-center overflow-hidden rounded-xl border border-zinc-800 bg-[radial-gradient(#27272a_1px,transparent_1px)] [background-size:18px_18px] bg-zinc-950">
              <div
                ref={previewNodeRef}
                className="flex max-h-[75%] max-w-[75%] items-center justify-center"
              >
                {previewUrl ? (
                  <img
                    src={previewUrl}
                    alt={selectedClip?.name || "Clip preview"}
                    className="max-h-64 max-w-full rounded-lg object-contain drop-shadow-2xl"
                  />
                ) : (
                  <div className="flex flex-col items-center gap-2 rounded-2xl border border-amber-400/40 bg-gradient-to-br from-amber-500/20 to-zinc-900 px-8 py-6 text-center shadow-2xl">
                    <Layers className="h-10 w-10 text-amber-400" />
                    <div className="text-lg font-bold text-white">
                      {selectedClip ? selectedClip.name : "$20 / Icon Preview"}
                    </div>
                    <div className="text-[11px] text-zinc-400">
                      Click any preset or Play Preview to test motion + SFX
                    </div>
                  </div>
                )}
              </div>

              {/* Stage Corner Overlay Info */}
              <div className="pointer-events-none absolute bottom-2.5 left-3 right-3 flex items-center justify-between text-[10px] text-zinc-400">
                <span className="rounded bg-zinc-950/80 px-2 py-0.5 font-mono">
                  {activePreset?.name ?? params.preset_id} · {params.duration_sec.toFixed(2)}s
                </span>
                <span className="rounded bg-zinc-950/80 px-2 py-0.5">
                  {params.sfx_enabled && resolvedSfxAsset
                    ? `SFX: ${resolvedSfxAsset.name}`
                    : "SFX Muted"}
                </span>
              </div>
            </div>

            {mode === "batch" ? (
              <div className="space-y-2 rounded-xl border border-zinc-800 bg-zinc-950/60 p-3">
                <div className="flex items-center justify-between text-xs">
                  <span className="font-semibold text-zinc-100">
                    Track V{batchTrackIndex} Rotation Plan ({batchTrackClips.length} clips)
                  </span>
                  <span className="text-[11px] text-zinc-400">
                    DeltaKeyer + Position/Scale preserved
                  </span>
                </div>

                {batchTrackClips.length === 0 ? (
                  <p className="py-3 text-center text-xs text-zinc-500">
                    No clips found on Track V{batchTrackIndex}. Pick another track above or place
                    images via Step 19 (Auto Images).
                  </p>
                ) : batchPresetIds.length === 0 ? (
                  <p className="py-3 text-center text-xs text-amber-300">
                    Select at least 1 animation style on the left to build your rotation cycle.
                  </p>
                ) : (
                  <div className="max-h-44 space-y-1 overflow-y-auto pr-1 text-[11px]">
                    {batchAssignments.map((item) => (
                      <div
                        key={clipKeyOf(item.clip)}
                        className="flex items-center justify-between gap-2 rounded-lg border border-zinc-800/80 bg-zinc-900/70 px-2.5 py-1.5"
                      >
                        <div className="min-w-0 flex-1 truncate">
                          <span className="mr-1.5 font-mono text-zinc-500">
                            {item.order}.
                          </span>
                          <span className="font-medium text-zinc-200">
                            {item.clip.name}
                          </span>
                          <span className="ml-1.5 font-mono text-[10px] text-zinc-500">
                            ({fmtTime(item.clip.tl_start)}–{fmtTime(item.clip.tl_end)})
                          </span>
                        </div>
                        <span className="shrink-0 rounded-full border border-emerald-500/35 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-medium text-emerald-200">
                          #{item.cycleStep} {item.presetName}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ) : (
              activePreset && (
                <div className="rounded-lg border border-zinc-800/80 bg-zinc-950/60 px-3 py-2 text-xs text-zinc-400">
                  <strong className="text-zinc-200">Best for:</strong> {activePreset.best_for}.{" "}
                  Your Edit-page Position (X/Y) and Scale stay 100% locked as the final resting
                  spot.
                </div>
              )
            )}
          </div>

          {/* Action Bar */}
          {mode === "single" ? (
            <div className="space-y-2.5 border-t border-zinc-800 pt-3">
              <button
                type="button"
                disabled={!bridgeConnected || !selectedClip}
                onClick={() => void handleApply()}
                className="flex w-full items-center justify-center gap-2 rounded-xl bg-emerald-500 px-4 py-3 text-sm font-semibold text-zinc-950 transition hover:bg-emerald-400 disabled:opacity-40"
              >
                <Wand2 className="h-4 w-4" />
                Apply Animation{params.sfx_enabled ? " + Synced SFX" : ""} to Resolve
              </button>

              <div className="grid grid-cols-2 gap-2.5">
                <button
                  type="button"
                  disabled={!bridgeConnected || !selectedClip || !undoAvailable}
                  onClick={() => void handleUndo()}
                  title="Undo the last animation change on this clip"
                  className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2.5 text-xs font-semibold text-amber-200 transition hover:bg-amber-500/20 disabled:opacity-35"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  Undo Last Change
                </button>

                <button
                  type="button"
                  disabled={!bridgeConnected || !selectedClip}
                  onClick={() => void handleRemove()}
                  title="Remove animation Fusion nodes + delete linked SFX clip + restore original state"
                  className="inline-flex items-center justify-center gap-1.5 rounded-xl border border-red-500/40 bg-red-500/10 px-3 py-2.5 text-xs font-semibold text-red-200 transition hover:bg-red-500/20 disabled:opacity-35"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  Remove Anim &amp; SFX
                </button>
              </div>
            </div>
          ) : (
            <div className="space-y-2.5 border-t border-zinc-800 pt-3">
              <button
                type="button"
                disabled={
                  !bridgeConnected || !batchTrackClips.length || !batchPresetIds.length
                }
                onClick={() => void handleBatchApply()}
                className="flex w-full items-center justify-center gap-2 rounded-xl bg-emerald-500 px-4 py-3 text-sm font-semibold text-zinc-950 transition hover:bg-emerald-400 disabled:opacity-40"
              >
                <Repeat className="h-4 w-4" />
                Batch Animate {batchTrackClips.length} Clip
                {batchTrackClips.length === 1 ? "" : "s"} on V{batchTrackIndex} (
                {batchPresetIds.length}-Style Cycle{params.sfx_enabled ? " + SFX" : ""})
              </button>

              <button
                type="button"
                disabled={!bridgeConnected || !batchTrackClips.length}
                onClick={() => void handleBatchRemove()}
                title="Remove SilenceCut animations and linked SFX from every clip on this track"
                className="flex w-full items-center justify-center gap-1.5 rounded-xl border border-red-500/40 bg-red-500/10 px-3 py-2.5 text-xs font-semibold text-red-200 transition hover:bg-red-500/20 disabled:opacity-35"
              >
                <Trash2 className="h-3.5 w-3.5" />
                Remove All Animations &amp; SFX on Track V{batchTrackIndex}
              </button>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
