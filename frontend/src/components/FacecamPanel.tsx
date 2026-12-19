import { useCallback, useEffect, useRef, useState } from "react";
import {
  Camera,
  ChevronDown,
  ChevronUp,
  Cpu,
  Crop,
  Eye,
  Layers,
  Palette,
  RefreshCw,
  RotateCcw,
  ScanFace,
  SlidersHorizontal,
  Sparkles,
  Sun,
  Wand2,
} from "lucide-react";
import {
  analyzeFacecam,
  applyFacecamEnhancement,
  createNeutralProColorGrade,
  fetchFacecamContext,
  fetchFacecamPresets,
  type FacecamAnalyzeResponse,
  type FacecamContextResponse,
  type FacecamCropRegion,
  type FacecamMode,
  type FacecamOverrides,
  type FacecamPresetInfo,
  type HslBandKey,
  type ProColorGrade,
} from "../facecamApi";
import { ColorWheelControl } from "./ColorWheelControl";
import { useWorkflowStepBinding } from "../workflowContext";

interface FacecamPanelProps {
  sourceMode: "resolve_timeline" | "file";
  filePath: string;
  fps: number;
  bridgeConnected: boolean;
  busyLabel: string | null;
  onBusyChange: (label: string | null) => void;
  onError: (msg: string | null) => void;
  onSuccess: (msg: string | null) => void;
  onRefreshHealth: () => void;
}

const DEFAULT_OVERRIDES: FacecamOverrides = {
  preset_id: "crisp_studio",
  mode: "auto",
  auto_lighting: true,
  exposure_bias: 0.0,
  warmth_bias: 0.0,
  contrast_boost: 1.09,
  saturation_boost: 1.06,
  sharpness: 0.5,
  denoise: 0.3,
  vignette: 0.22,
  use_3d_lut: true,
  per_clip_auto: false,
  lut_size: 33,
  pro_color: null,
};

const FULL_FRAME_CROP: FacecamCropRegion = { x: 0, y: 0, w: 1, h: 1 };

const OBS_CROP_PRESETS: { key: string; label: string; region: FacecamCropRegion }[] = [
  { key: "full", label: "Full Frame", region: { x: 0, y: 0, w: 1, h: 1 } },
  { key: "left", label: "Left Half", region: { x: 0, y: 0, w: 0.5, h: 1 } },
  { key: "right", label: "Right Half", region: { x: 0.5, y: 0, w: 0.5, h: 1 } },
  { key: "tl", label: "Top-Left", region: { x: 0, y: 0, w: 0.5, h: 0.5 } },
  { key: "tr", label: "Top-Right", region: { x: 0.5, y: 0, w: 0.5, h: 0.5 } },
  { key: "bl", label: "Bottom-Left", region: { x: 0, y: 0.5, w: 0.5, h: 0.5 } },
  { key: "br", label: "Bottom-Right", region: { x: 0.5, y: 0.5, w: 0.5, h: 0.5 } },
];

const HSL_BANDS: { key: HslBandKey; label: string; dotClass: string }[] = [
  { key: "red", label: "Red", dotClass: "bg-red-500" },
  { key: "orange", label: "Orange (Skin)", dotClass: "bg-orange-400" },
  { key: "yellow", label: "Yellow", dotClass: "bg-yellow-400" },
  { key: "green", label: "Green", dotClass: "bg-emerald-500" },
  { key: "cyan", label: "Cyan", dotClass: "bg-cyan-400" },
  { key: "blue", label: "Blue", dotClass: "bg-blue-500" },
];

type DragHandle = "move" | "nw" | "ne" | "sw" | "se";

function fmtSec(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(1).padStart(4, "0");
  return `${m}:${s}`;
}

function clampCrop(r: FacecamCropRegion): FacecamCropRegion {
  const minSize = 0.08;
  const w = Math.max(minSize, Math.min(1, r.w));
  const h = Math.max(minSize, Math.min(1, r.h));
  const x = Math.max(0, Math.min(1 - w, r.x));
  const y = Math.max(0, Math.min(1 - h, r.y));
  return {
    x: Math.round(x * 1000) / 1000,
    y: Math.round(y * 1000) / 1000,
    w: Math.round(w * 1000) / 1000,
    h: Math.round(h * 1000) / 1000,
  };
}

function cropsMatch(a: FacecamCropRegion | null | undefined, b: FacecamCropRegion): boolean {
  if (!a) return false;
  return (
    Math.abs(a.x - b.x) < 0.015 &&
    Math.abs(a.y - b.y) < 0.015 &&
    Math.abs(a.w - b.w) < 0.015 &&
    Math.abs(a.h - b.h) < 0.015
  );
}

export function FacecamPanel({
  sourceMode,
  filePath,
  fps,
  bridgeConnected,
  busyLabel,
  onBusyChange,
  onError,
  onSuccess,
  onRefreshHealth,
}: FacecamPanelProps) {
  const [presets, setPresets] = useState<FacecamPresetInfo[]>([]);
  const [ctx, setCtx] = useState<FacecamContextResponse | null>(null);
  const [sourceTrack, setSourceTrack] = useState(1);
  const [targetOverlayTrack, setTargetOverlayTrack] = useState(2);
  const [useMarkInOut, setUseMarkInOut] = useState(true);
  const [applyScope, setApplyScope] = useState<"entire_track" | "marked_range">("entire_track");
  const [overrides, setOverrides] = useState<FacecamOverrides>(DEFAULT_OVERRIDES);
  const [proColor, setProColor] = useState<ProColorGrade>(() => createNeutralProColorGrade());
  const [proSuiteOpen, setProSuiteOpen] = useState(true);
  const [proTab, setProTab] = useState<"wheels" | "tone" | "hsl">("wheels");
  const [selectedHslBand, setSelectedHslBand] = useState<HslBandKey>("orange");
  const [proDirty, setProDirty] = useState(false);
  const [analysis, setAnalysis] = useState<FacecamAnalyzeResponse | null>(null);
  const [splitPercent, setSplitPercent] = useState(50);

  // FaceCam ROI Crop state (non-destructive: analysis & preview only)
  const [cropRegion, setCropRegion] = useState<FacecamCropRegion | null>(null);

  useWorkflowStepBinding("facecam", {
    getConfig: () => ({
      source_track: sourceTrack,
      target_overlay_track: targetOverlayTrack,
      use_mark_in_out: useMarkInOut,
      apply_scope: applyScope,
      overrides,
      pro_color: proColor,
      pro_dirty: proDirty,
      crop_region: cropRegion,
    }),
    loadConfig: (cfg) => {
      if (typeof cfg.source_track === "number") setSourceTrack(cfg.source_track);
      if (typeof cfg.target_overlay_track === "number") setTargetOverlayTrack(cfg.target_overlay_track);
      if (typeof cfg.use_mark_in_out === "boolean") setUseMarkInOut(cfg.use_mark_in_out);
      if (cfg.apply_scope === "entire_track" || cfg.apply_scope === "marked_range") {
        setApplyScope(cfg.apply_scope);
      }
      if (cfg.overrides && typeof cfg.overrides === "object") {
        setOverrides({ ...DEFAULT_OVERRIDES, ...(cfg.overrides as Partial<FacecamStyleOverrides>) });
      }
      if (cfg.pro_color && typeof cfg.pro_color === "object") {
        setProColor({ ...createNeutralProColorGrade(), ...(cfg.pro_color as Partial<ProColorGrade>) });
      }
      if (typeof cfg.pro_dirty === "boolean") setProDirty(cfg.pro_dirty);
      if (cfg.crop_region === null || (cfg.crop_region && typeof cfg.crop_region === "object")) {
        setCropRegion(cfg.crop_region as FacecamCropRegion | null);
      }
    },
    getSummary: () =>
      `Facecam Pro · V${sourceTrack} · ${applyScope === "entire_track" ? "Entire Track" : "Marked"} · ${overrides.preset_id}`,
    getTrackIndex: () => sourceTrack,
  });
  const [previewView, setPreviewView] = useState<"split" | "crop">("split");
  const cropStageRef = useRef<HTMLDivElement | null>(null);
  const dragStateRef = useRef<{
    handle: DragHandle;
    startClientX: number;
    startClientY: number;
    startRect: FacecamCropRegion;
  } | null>(null);

  const loadContext = useCallback(async (trackIdx: number) => {
    try {
      const data = await fetchFacecamContext(trackIdx);
      setCtx(data);
    } catch {
      // Ignore while bridge disconnected
    }
  }, []);

  useEffect(() => {
    fetchFacecamPresets().then(setPresets).catch(() => {});
  }, []);

  useEffect(() => {
    if (sourceMode === "resolve_timeline" && bridgeConnected) {
      loadContext(sourceTrack);
    }
  }, [sourceMode, bridgeConnected, sourceTrack, loadContext]);

  const activeCrop: FacecamCropRegion =
    cropRegion ?? analysis?.applied_crop_region ?? FULL_FRAME_CROP;

  const cropNeedsReanalyze = Boolean(
    analysis &&
      cropRegion &&
      analysis.applied_crop_region &&
      !cropsMatch(analysis.applied_crop_region, cropRegion)
  );

  const compoundClipsCount = ctx ? ctx.clips.filter((c) => c.is_compound_clip).length : 0;
  const frameMaskClipsCount = ctx ? ctx.clips.filter((c) => c.has_frame_mask).length : 0;
  const isCompoundLocked = Boolean(
    analysis?.is_compound_source ||
      (sourceMode === "resolve_timeline" && compoundClipsCount > 0)
  );

  const updateProColor = (updater: (prev: ProColorGrade) => ProColorGrade) => {
    setProDirty(true);
    setProColor((prev) => updater(prev));
  };

  const handleResetProSuite = () => {
    setProColor(createNeutralProColorGrade());
    setProDirty(false);
  };

  const buildEffectiveOverrides = (): FacecamOverrides => ({
    ...overrides,
    pro_color: proDirty ? proColor : null,
  });

  const handleSelectPreset = (p: FacecamPresetInfo) => {
    setOverrides((prev) => ({
      ...prev,
      preset_id: p.preset_id,
      contrast_boost: p.default_contrast,
      saturation_boost: p.default_saturation,
      sharpness: p.default_sharpness,
      denoise: p.default_denoise,
      vignette: p.default_vignette,
      warmth_bias: 0.0,
      exposure_bias: 0.0,
    }));
  };

  const handleCropPointerDown = (
    e: React.PointerEvent,
    handle: DragHandle
  ) => {
    e.preventDefault();
    e.stopPropagation();
    const startRect = clampCrop(activeCrop);
    dragStateRef.current = {
      handle,
      startClientX: e.clientX,
      startClientY: e.clientY,
      startRect,
    };

    const onPointerMove = (ev: PointerEvent) => {
      const ds = dragStateRef.current;
      const el = cropStageRef.current;
      if (!ds || !el) return;
      const bounds = el.getBoundingClientRect();
      if (bounds.width <= 0 || bounds.height <= 0) return;

      const dx = (ev.clientX - ds.startClientX) / bounds.width;
      const dy = (ev.clientY - ds.startClientY) / bounds.height;
      const s = ds.startRect;
      const minS = 0.08;

      if (ds.handle === "move") {
        setCropRegion(
          clampCrop({
            x: s.x + dx,
            y: s.y + dy,
            w: s.w,
            h: s.h,
          })
        );
        return;
      }

      let left = s.x;
      let top = s.y;
      let right = s.x + s.w;
      let bottom = s.y + s.h;

      if (ds.handle === "nw" || ds.handle === "sw") {
        left = Math.max(0, Math.min(right - minS, s.x + dx));
      }
      if (ds.handle === "ne" || ds.handle === "se") {
        right = Math.min(1, Math.max(left + minS, s.x + s.w + dx));
      }
      if (ds.handle === "nw" || ds.handle === "ne") {
        top = Math.max(0, Math.min(bottom - minS, s.y + dy));
      }
      if (ds.handle === "sw" || ds.handle === "se") {
        bottom = Math.min(1, Math.max(top + minS, s.y + s.h + dy));
      }

      setCropRegion(
        clampCrop({
          x: left,
          y: top,
          w: right - left,
          h: bottom - top,
        })
      );
    };

    const onPointerUp = () => {
      dragStateRef.current = null;
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerUp);
    };

    window.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", onPointerUp);
  };

  const handleAnalyze = async (overrideCrop?: FacecamCropRegion | null) => {
    onError(null);
    onSuccess(null);
    const cropToSend = overrideCrop !== undefined ? overrideCrop : cropRegion;
    onBusyChange(
      isCompoundLocked || frameMaskClipsCount > 0
        ? "Exporting live Resolve stills (Compound Clip / Frame & Mask), analyzing FaceCam & compiling 3D LUT..."
        : "Sampling 5 frames, compiling 33×33×33 3D LUT & rendering Before/After preview..."
    );
    try {
      const res = await analyzeFacecam({
        source_mode: sourceMode,
        file_path: sourceMode === "file" ? filePath.trim() : null,
        track_index: sourceTrack,
        use_mark_in_out: useMarkInOut,
        overrides: buildEffectiveOverrides(),
        crop_region: cropToSend,
        job_id: analysis?.job_id ?? null,
      });
      setAnalysis(res);
      if (overrideCrop !== undefined) {
        setCropRegion(res.applied_crop_region ?? overrideCrop);
      } else if (cropRegion === null && res.applied_crop_region) {
        setCropRegion(res.applied_crop_region);
      }
      setPreviewView("split");
      const compoundNote = res.is_compound_source
        ? " · Compound Clip (Mode A Color Page 3D LUT)"
        : "";
      const boxNote = res.detected_subject_box
        ? " · Frame & Mask subject auto-detected"
        : "";
      onSuccess(
        `Analyzed ${res.duration_sec.toFixed(1)}s (${res.telemetry.lighting_class.replace(/_/g, " ")})${compoundNote}${boxNote} · Effective mode: ${
          res.effective_mode === "resolve_color_page"
            ? "Mode A (Native Resolve Color Page 3D LUT)"
            : "Mode B (VideoToolbox 3D Denoise + 3D LUT + CAS)"
        }.`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleApply = async () => {
    onError(null);
    onSuccess(null);
    const effMode: FacecamMode = isCompoundLocked
      ? "resolve_color_page"
      : overrides.mode === "auto"
      ? analysis?.effective_mode ?? "resolve_color_page"
      : overrides.mode;

    const scopeText =
      applyScope === "entire_track"
        ? `all clips on Track V${sourceTrack}`
        : `marked In/Out range on Track V${sourceTrack}`;
    onBusyChange(
      effMode === "resolve_color_page"
        ? overrides.per_clip_auto && !isCompoundLocked
          ? `Analyzing clips & applying per-clip 3D LUTs to ${scopeText} on Resolve Color Page...`
          : `Compiling 33×33×33 3D LUT & applying to ${scopeText} on Resolve Color Page...`
        : `Rendering M2 VideoToolbox 3D Denoise + 3D LUT + CAS for ${scopeText} onto Track V${targetOverlayTrack}...`
    );
    try {
      const res = await applyFacecamEnhancement({
        job_id: analysis?.job_id ?? null,
        source_mode: sourceMode,
        file_path: sourceMode === "file" ? filePath.trim() : null,
        source_track_index: sourceTrack,
        target_video_track: targetOverlayTrack,
        use_mark_in_out: useMarkInOut,
        apply_scope: applyScope,
        target_clip_indices: analysis?.target_clip_indices ?? [],
        overrides: buildEffectiveOverrides(),
        crop_region: cropRegion,
        timeline_fps: ctx?.timeline_fps || fps,
      });
      onSuccess(res.message);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
      onRefreshHealth();
    }
  };

  const trackOptions = Array.from(
    { length: Math.max(4, ctx?.video_track_count ?? 4) },
    (_, i) => i + 1
  );
  const inRangeClipsCount = ctx
    ? ctx.clips.filter((c) => !useMarkInOut || !ctx.has_mark_in_out || c.in_marked_range).length
    : 0;

  const activeHsl = proColor.hsl[selectedHslBand];

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      {/* LEFT COLUMN: Quick Controls, OBS FaceCam Region & Presets */}
      <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Camera className="h-4 w-4 text-amber-400" />
            <h2 className="text-sm font-semibold text-white">Facecam Pro Enhancer</h2>
          </div>
          <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
            33³ 3D LUT Engine
          </span>
        </div>

        {/* Resolve Track & In/Out Status */}
        {sourceMode === "resolve_timeline" && (
          <div className="space-y-2 rounded-xl border border-zinc-800 bg-zinc-950/60 p-3 text-xs">
            <div className="flex items-center justify-between gap-2">
              <label className="flex items-center gap-2 text-zinc-300">
                <span>Facecam Track:</span>
                <select
                  value={sourceTrack}
                  onChange={(e) => {
                    setSourceTrack(Number(e.target.value));
                    setCropRegion(null);
                  }}
                  className="rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-zinc-100"
                >
                  {trackOptions.map((t) => (
                    <option key={t} value={t}>
                      V{t}
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                onClick={() => loadContext(sourceTrack)}
                className="inline-flex items-center gap-1 rounded-lg border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-300 hover:bg-zinc-800"
              >
                <RefreshCw className="h-3 w-3" /> Sync In/Out
              </button>
            </div>

            <label className="flex items-center gap-2 text-zinc-300">
              <input
                type="checkbox"
                checked={useMarkInOut}
                onChange={(e) => setUseMarkInOut(e.target.checked)}
                className="rounded border-zinc-700 bg-zinc-950"
              />
              Use Resolve Timeline Mark In / Out
            </label>

            <div className="flex items-center justify-between text-[11px] text-zinc-400">
              <span>
                {ctx?.has_mark_in_out && ctx.mark_in_sec != null && ctx.mark_out_sec != null
                  ? `Marked: ${fmtSec(ctx.mark_in_sec)} – ${fmtSec(ctx.mark_out_sec)}`
                  : "No In/Out marks (using full track)"}
              </span>
              <span className="font-mono text-amber-300">{inRangeClipsCount} clip(s)</span>
            </div>

            {(compoundClipsCount > 0 || frameMaskClipsCount > 0) && (
              <div className="flex flex-wrap gap-1.5 pt-1">
                {compoundClipsCount > 0 && (
                  <span className="rounded-full border border-sky-500/40 bg-sky-500/15 px-2 py-0.5 text-[10px] font-medium text-sky-200">
                    {compoundClipsCount} Compound Clip{compoundClipsCount === 1 ? "" : "s"} · Mode A LUT
                  </span>
                )}
                {frameMaskClipsCount > 0 && (
                  <span className="rounded-full border border-emerald-500/40 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-medium text-emerald-200">
                    Frame &amp; Mask Active (Auto-Analyzed)
                  </span>
                )}
              </div>
            )}
          </div>
        )}

        {/* OBS 3840x2160 FaceCam Region Presets (Analysis & Preview Only) */}
        <div className="space-y-2 rounded-xl border border-zinc-800 bg-zinc-950/60 p-3 text-xs">
          <div className="flex items-center justify-between">
            <span className="inline-flex items-center gap-1.5 font-medium text-zinc-200">
              <Crop className="h-3.5 w-3.5 text-amber-400" />
              FaceCam Region (OBS 4K / PiP)
            </span>
            <span className="font-mono text-[10px] text-amber-300">
              {Math.round(activeCrop.w * 100)}%×{Math.round(activeCrop.h * 100)}%
            </span>
          </div>
          <p className="text-[10px] leading-relaxed text-zinc-500">
            Non-destructive: isolates lighting &amp; skin analysis + preview only. Resolve crop &amp;
            Frame &amp; Mask stay untouched.
          </p>

          <div className="grid grid-cols-3 gap-1.5 text-[11px]">
            {OBS_CROP_PRESETS.map((preset) => {
              const selected = cropsMatch(activeCrop, preset.region);
              return (
                <button
                  key={preset.key}
                  type="button"
                  onClick={() => setCropRegion(preset.region)}
                  className={`rounded-lg border px-2 py-1.5 text-center font-medium transition ${
                    selected
                      ? "border-amber-400 bg-amber-500/15 text-amber-100"
                      : "border-zinc-800 bg-zinc-900 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                  }`}
                >
                  {preset.label}
                </button>
              );
            })}
            {analysis?.detected_subject_box && (
              <button
                type="button"
                onClick={() => setCropRegion(analysis.detected_subject_box ?? null)}
                className={`col-span-2 inline-flex items-center justify-center gap-1 rounded-lg border px-2 py-1.5 font-medium transition ${
                  cropsMatch(activeCrop, analysis.detected_subject_box)
                    ? "border-emerald-400 bg-emerald-500/15 text-emerald-100"
                    : "border-emerald-500/35 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20"
                }`}
              >
                <ScanFace className="h-3.5 w-3.5" /> Auto-Fit Frame &amp; Mask
              </button>
            )}
          </div>
        </div>

        {/* Hybrid Engine Mode Selector */}
        <div className="space-y-1.5">
          <div className="flex items-center justify-between text-xs font-medium text-zinc-400">
            <span>Enhancement Engine Mode</span>
            {isCompoundLocked && (
              <span className="text-[10px] text-sky-300">Compound Clip → Mode A</span>
            )}
          </div>
          <div className="grid grid-cols-3 gap-1.5 text-[11px]">
            {(
              [
                ["auto", "Auto Smart", "Adapts to noise"],
                ["resolve_color_page", "Mode A: Color", "3D LUT · Metal"],
                ["ffmpeg_lowlight", "Mode B: Polish", "Denoise + LUT"],
              ] as const
            ).map(([key, title, sub]) => {
              const disabled = isCompoundLocked && key === "ffmpeg_lowlight";
              const active = isCompoundLocked
                ? key === "resolve_color_page"
                : overrides.mode === key;
              return (
                <button
                  key={key}
                  type="button"
                  disabled={disabled}
                  onClick={() => setOverrides((o) => ({ ...o, mode: key }))}
                  className={`flex flex-col items-start rounded-lg border p-2 text-left transition ${
                    active
                      ? "border-amber-400 bg-amber-500/15 text-amber-100"
                      : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                  } disabled:cursor-not-allowed disabled:opacity-35`}
                >
                  <span className="font-semibold">{title}</span>
                  <span className="text-[10px] opacity-75">{sub}</span>
                </button>
              );
            })}
          </div>
        </div>

        {/* 4 Curated Presets */}
        <div className="space-y-1.5">
          <div className="text-xs font-medium text-zinc-400">DSLR Look Preset</div>
          <div className="grid grid-cols-2 gap-1.5 text-xs">
            {presets.map((p) => (
              <button
                key={p.preset_id}
                type="button"
                onClick={() => handleSelectPreset(p)}
                className={`flex flex-col items-start rounded-lg border p-2 text-left transition ${
                  overrides.preset_id === p.preset_id
                    ? "border-amber-400 bg-amber-500/15 text-amber-100"
                    : "border-zinc-800 bg-zinc-950 text-zinc-300 hover:border-zinc-700"
                }`}
              >
                <span className="font-semibold">{p.name}</span>
                <span className="text-[10px] text-zinc-400">{p.tagline}</span>
              </button>
            ))}
          </div>
        </div>

        {/* Adaptive Lighting + Per-Clip Auto Toggles */}
        <div className="space-y-2.5 border-t border-zinc-800/80 pt-3 text-xs">
          <label className="flex items-center gap-2 font-medium text-emerald-300">
            <input
              type="checkbox"
              checked={overrides.auto_lighting}
              onChange={(e) => setOverrides((o) => ({ ...o, auto_lighting: e.target.checked }))}
              className="rounded border-zinc-700 bg-zinc-950"
            />
            <Sun className="h-3.5 w-3.5" />
            Auto-Adapt Exposure, WB &amp; Skin Tones
          </label>

          {sourceMode === "resolve_timeline" && !isCompoundLocked && (
            <label className="flex items-start gap-2 text-zinc-300">
              <input
                type="checkbox"
                checked={overrides.per_clip_auto}
                onChange={(e) => setOverrides((o) => ({ ...o, per_clip_auto: e.target.checked }))}
                className="mt-0.5 rounded border-zinc-700 bg-zinc-950"
              />
              <span>
                <span className="inline-flex items-center gap-1 font-medium text-amber-300">
                  <Layers className="h-3 w-3" /> Per-Clip Adaptive Auto-Grade
                </span>
                <span className="block text-[10px] text-zinc-500">
                  Generates a tailored 3D LUT per clip/scene for changing room light
                </span>
              </span>
            </label>
          )}

          <label className="block space-y-1">
            <div className="flex justify-between text-zinc-300">
              <span>Sharpness / Micro-Clarity (Mode B)</span>
              <span className="font-mono text-amber-400">
                {Math.round(overrides.sharpness * 100)}%
              </span>
            </div>
            <input
              type="range"
              min={0}
              max={1}
              step={0.05}
              value={overrides.sharpness}
              onChange={(e) => setOverrides((o) => ({ ...o, sharpness: Number(e.target.value) }))}
              className="w-full"
            />
          </label>

          <div className="grid grid-cols-2 gap-2.5">
            <label className="block space-y-1">
              <div className="flex justify-between text-zinc-300">
                <span>Exposure</span>
                <span className="font-mono text-amber-400">
                  {overrides.exposure_bias >= 0 ? "+" : ""}
                  {overrides.exposure_bias.toFixed(2)}
                </span>
              </div>
              <input
                type="range"
                min={-0.3}
                max={0.3}
                step={0.02}
                value={overrides.exposure_bias}
                onChange={(e) =>
                  setOverrides((o) => ({ ...o, exposure_bias: Number(e.target.value) }))
                }
                className="w-full"
              />
            </label>

            <label className="block space-y-1">
              <div className="flex justify-between text-zinc-300">
                <span>Warmth</span>
                <span className="font-mono text-amber-400">
                  {overrides.warmth_bias >= 0 ? "+" : ""}
                  {overrides.warmth_bias.toFixed(2)}
                </span>
              </div>
              <input
                type="range"
                min={-0.2}
                max={0.2}
                step={0.02}
                value={overrides.warmth_bias}
                onChange={(e) =>
                  setOverrides((o) => ({ ...o, warmth_bias: Number(e.target.value) }))
                }
                className="w-full"
              />
            </label>
          </div>

          <div className="grid grid-cols-2 gap-2.5">
            <label className="block space-y-1">
              <div className="flex justify-between text-zinc-300">
                <span>Contrast</span>
                <span className="font-mono text-amber-400">
                  {overrides.contrast_boost.toFixed(2)}×
                </span>
              </div>
              <input
                type="range"
                min={0.85}
                max={1.3}
                step={0.02}
                value={overrides.contrast_boost}
                onChange={(e) =>
                  setOverrides((o) => ({ ...o, contrast_boost: Number(e.target.value) }))
                }
                className="w-full"
              />
            </label>

            <label className="block space-y-1">
              <div className="flex justify-between text-zinc-300">
                <span>Saturation</span>
                <span className="font-mono text-amber-400">
                  {overrides.saturation_boost.toFixed(2)}×
                </span>
              </div>
              <input
                type="range"
                min={0.75}
                max={1.35}
                step={0.02}
                value={overrides.saturation_boost}
                onChange={(e) =>
                  setOverrides((o) => ({ ...o, saturation_boost: Number(e.target.value) }))
                }
                className="w-full"
              />
            </label>
          </div>

          <div className="grid grid-cols-2 gap-2.5">
            <label className="block space-y-1">
              <div className="flex justify-between text-zinc-300">
                <span>Denoise (Mode B)</span>
                <span className="font-mono text-sky-300">
                  {Math.round(overrides.denoise * 100)}%
                </span>
              </div>
              <input
                type="range"
                min={0}
                max={1}
                step={0.05}
                value={overrides.denoise}
                onChange={(e) => setOverrides((o) => ({ ...o, denoise: Number(e.target.value) }))}
                className="w-full"
              />
            </label>

            <label className="block space-y-1">
              <div className="flex justify-between text-zinc-300">
                <span>Vignette (Mode B)</span>
                <span className="font-mono text-amber-400">
                  {Math.round(overrides.vignette * 100)}%
                </span>
              </div>
              <input
                type="range"
                min={0}
                max={0.8}
                step={0.04}
                value={overrides.vignette}
                onChange={(e) => setOverrides((o) => ({ ...o, vignette: Number(e.target.value) }))}
                className="w-full"
              />
            </label>
          </div>
        </div>

        <button
          type="button"
          disabled={Boolean(busyLabel)}
          onClick={() => handleAnalyze()}
          className="flex w-full items-center justify-center gap-2 rounded-lg bg-amber-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 transition hover:bg-amber-400 disabled:opacity-50"
        >
          <Eye className="h-4 w-4" />
          Analyze Lighting &amp; Preview 3D LUT
        </button>
      </section>

      {/* RIGHT COLUMN: Preview + Interactive FaceCam Box + Pro Color Page Suite + Telemetry + Apply */}
      <section className="space-y-4 lg:col-span-8">
        {/* Before / After Split-Slider & Interactive FaceCam Box Viewer */}
        <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <SlidersHorizontal className="h-4 w-4 text-amber-400" />
              <h3 className="text-sm font-semibold text-white">
                {previewView === "crop"
                  ? "Select FaceCam Box (Drag Corners or Move)"
                  : "Before / After Split Preview"}
              </h3>
            </div>

            {analysis && (
              <div className="flex flex-wrap items-center gap-2">
                <div className="inline-flex rounded-lg border border-zinc-800 bg-zinc-950 p-0.5 text-[11px]">
                  <button
                    type="button"
                    onClick={() => setPreviewView("split")}
                    className={`rounded-md px-2.5 py-1 font-medium transition ${
                      previewView === "split"
                        ? "bg-amber-500/20 text-amber-200"
                        : "text-zinc-400 hover:text-zinc-200"
                    }`}
                  >
                    Before / After
                  </button>
                  <button
                    type="button"
                    onClick={() => setPreviewView("crop")}
                    className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 font-medium transition ${
                      previewView === "crop"
                        ? "bg-amber-500/20 text-amber-200"
                        : "text-zinc-400 hover:text-zinc-200"
                    }`}
                  >
                    <Crop className="h-3 w-3" /> Select FaceCam Box
                  </button>
                </div>

                {analysis.lut_path && (
                  <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
                    1:1 Resolve 3D LUT Match
                  </span>
                )}
                <span className="rounded-full border border-zinc-700 bg-zinc-950 px-2.5 py-0.5 font-mono text-[11px] text-zinc-300">
                  Range {fmtSec(analysis.range_start_sec)}–{fmtSec(analysis.range_end_sec)}
                </span>
              </div>
            )}
          </div>

          {!analysis ? (
            <div className="flex h-64 flex-col items-center justify-center rounded-xl border border-dashed border-zinc-800 bg-zinc-950/60 px-6 text-center text-xs text-zinc-500">
              <Camera className="mb-2 h-8 w-8 text-zinc-600" />
              <p>
                Pick your FaceCam track (regular clip or <strong>Frame &amp; Mask Compound Clip</strong>),
                optionally pick an OBS preset on the left, then click{" "}
                <strong>Analyze Lighting &amp; Preview 3D LUT</strong>.
              </p>
            </div>
          ) : previewView === "crop" ? (
            <div className="space-y-3">
              <div className="relative mx-auto flex max-h-[380px] w-full items-center justify-center overflow-hidden rounded-xl border border-zinc-800 bg-black select-none">
                <div ref={cropStageRef} className="relative inline-block max-h-[380px]">
                  <img
                    src={analysis.full_frame_preview_url || analysis.raw_preview_url}
                    alt="Full Frame FaceCam Selector"
                    draggable={false}
                    className="block max-h-[380px] w-auto object-contain"
                  />

                  {/* Interactive FaceCam ROI Drag-Box */}
                  <div
                    onPointerDown={(e) => handleCropPointerDown(e, "move")}
                    style={{
                      left: `${activeCrop.x * 100}%`,
                      top: `${activeCrop.y * 100}%`,
                      width: `${activeCrop.w * 100}%`,
                      height: `${activeCrop.h * 100}%`,
                      boxShadow: "0 0 0 9999px rgba(0,0,0,0.55)",
                    }}
                    className="absolute cursor-move border-2 border-amber-400 bg-amber-400/5"
                  >
                    <span className="pointer-events-none absolute top-1.5 left-1.5 rounded bg-amber-500 px-1.5 py-0.5 font-mono text-[10px] font-semibold text-zinc-950">
                      FaceCam ROI · {Math.round(activeCrop.w * 100)}%×{Math.round(activeCrop.h * 100)}%
                    </span>

                    {/* 4 Corner Resize Handles */}
                    {(
                      [
                        ["nw", "-top-1.5 -left-1.5 cursor-nwse-resize"],
                        ["ne", "-top-1.5 -right-1.5 cursor-nesw-resize"],
                        ["sw", "-bottom-1.5 -left-1.5 cursor-nesw-resize"],
                        ["se", "-bottom-1.5 -right-1.5 cursor-nwse-resize"],
                      ] as const
                    ).map(([handle, posClass]) => (
                      <div
                        key={handle}
                        onPointerDown={(e) => handleCropPointerDown(e, handle)}
                        className={`absolute h-3.5 w-3.5 rounded-sm border-2 border-zinc-950 bg-amber-400 shadow ${posClass}`}
                      />
                    ))}
                  </div>
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                <span className="font-mono text-[11px] text-zinc-400">
                  X {Math.round(activeCrop.x * 100)}% · Y {Math.round(activeCrop.y * 100)}% · W{" "}
                  {Math.round(activeCrop.w * 100)}% · H {Math.round(activeCrop.h * 100)}%
                </span>
                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => setCropRegion(FULL_FRAME_CROP)}
                    className="rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1 text-[11px] text-zinc-300 hover:bg-zinc-800"
                  >
                    Reset Full Frame
                  </button>
                  <button
                    type="button"
                    disabled={Boolean(busyLabel)}
                    onClick={() => handleAnalyze(activeCrop)}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-amber-500 px-3 py-1 text-[11px] font-semibold text-zinc-950 hover:bg-amber-400 disabled:opacity-50"
                  >
                    <Eye className="h-3.5 w-3.5" /> Re-Analyze This Box
                  </button>
                </div>
              </div>
            </div>
          ) : (
            <div className="space-y-3">
              {cropNeedsReanalyze && (
                <div className="flex items-center justify-between gap-2 rounded-lg border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-xs text-amber-200">
                  <span>FaceCam region updated — click Re-Analyze to update lighting &amp; preview.</span>
                  <button
                    type="button"
                    disabled={Boolean(busyLabel)}
                    onClick={() => handleAnalyze(activeCrop)}
                    className="rounded-md bg-amber-500 px-2.5 py-1 text-[11px] font-semibold text-zinc-950 hover:bg-amber-400 disabled:opacity-50"
                  >
                    Re-Analyze
                  </button>
                </div>
              )}

              <div className="relative mx-auto flex max-h-[380px] w-full items-center justify-center overflow-hidden rounded-xl border border-zinc-800 bg-black select-none">
                <img
                  src={analysis.enhanced_preview_url}
                  alt="Enhanced Facecam"
                  className="max-h-[380px] w-auto object-contain"
                />
                <div
                  className="pointer-events-none absolute inset-0 flex items-center justify-center"
                  style={{ clipPath: `inset(0 ${100 - splitPercent}% 0 0)` }}
                >
                  <img
                    src={analysis.raw_preview_url}
                    alt="Original MacBook Facecam"
                    className="max-h-[380px] w-auto object-contain"
                  />
                </div>
                <div
                  className="pointer-events-none absolute inset-y-0 w-0.5 bg-amber-400 shadow-[0_0_10px_rgba(251,191,36,0.9)]"
                  style={{ left: `${splitPercent}%` }}
                />
                <span className="pointer-events-none absolute top-2.5 left-2.5 rounded bg-black/70 px-2 py-0.5 text-[11px] font-medium text-zinc-200">
                  Before (Raw)
                </span>
                <span className="pointer-events-none absolute top-2.5 right-2.5 rounded bg-amber-500/90 px-2 py-0.5 text-[11px] font-semibold text-zinc-950">
                  After (3D LUT Pro)
                </span>
              </div>

              <div className="flex items-center gap-3 text-xs text-zinc-400">
                <span>Before</span>
                <input
                  type="range"
                  min={0}
                  max={100}
                  value={splitPercent}
                  onChange={(e) => setSplitPercent(Number(e.target.value))}
                  className="flex-1"
                />
                <span className="text-amber-300">After</span>
              </div>
            </div>
          )}
        </div>

        {/* PRO COLOR PAGE SUITE (3-Way Color Wheels, Tone & WB, 6-Band HSL) */}
        <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <button
              type="button"
              onClick={() => setProSuiteOpen((o) => !o)}
              className="flex items-center gap-2 text-left"
            >
              <Palette className="h-4 w-4 text-amber-400" />
              <div>
                <div className="flex items-center gap-2 text-sm font-semibold text-white">
                  Pro Color Page Suite (3D LUT)
                  {proDirty && (
                    <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
                      Custom Tweaks Active
                    </span>
                  )}
                </div>
                <div className="text-[11px] text-zinc-400">
                  3-Way Color Wheels · Tone &amp; Filmic Roll-Off · 6-Band HSL · Skin Protection
                </div>
              </div>
              {proSuiteOpen ? (
                <ChevronUp className="ml-1 h-4 w-4 text-zinc-400" />
              ) : (
                <ChevronDown className="ml-1 h-4 w-4 text-zinc-400" />
              )}
            </button>

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={handleResetProSuite}
                disabled={!proDirty}
                className="inline-flex items-center gap-1 rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1 text-[11px] text-zinc-300 hover:bg-zinc-800 disabled:opacity-40"
              >
                <RotateCcw className="h-3 w-3" /> Reset Suite
              </button>
              <button
                type="button"
                disabled={Boolean(busyLabel)}
                onClick={() => handleAnalyze()}
                className="inline-flex items-center gap-1 rounded-lg border border-amber-500/40 bg-amber-500/15 px-2.5 py-1 text-[11px] font-medium text-amber-200 hover:bg-amber-500/25 disabled:opacity-40"
              >
                <RefreshCw className="h-3 w-3" /> Update Preview
              </button>
            </div>
          </div>

          {proSuiteOpen && (
            <div className="mt-4 space-y-4">
              {/* Sub-Tabs */}
              <div className="flex gap-1.5 border-b border-zinc-800 pb-2 text-xs">
                {(
                  [
                    ["wheels", "3-Way Color Wheels"],
                    ["tone", "Tone, WB & Skin"],
                    ["hsl", "6-Band HSL Qualifier"],
                  ] as const
                ).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setProTab(key)}
                    className={`rounded-lg px-3 py-1.5 font-medium transition ${
                      proTab === key
                        ? "bg-amber-500/20 text-amber-200 border border-amber-500/40"
                        : "text-zinc-400 hover:bg-zinc-800/70 hover:text-zinc-200"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>

              {/* TAB 1: 3-Way Color Wheels (Lift, Gamma, Gain, Offset) */}
              {proTab === "wheels" && (
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                  <ColorWheelControl
                    label="Lift"
                    subtitle="Shadows"
                    value={proColor.lift}
                    onChange={(lift) => updateProColor((p) => ({ ...p, lift }))}
                  />
                  <ColorWheelControl
                    label="Gamma"
                    subtitle="Midtones"
                    value={proColor.gamma}
                    onChange={(gamma) => updateProColor((p) => ({ ...p, gamma }))}
                  />
                  <ColorWheelControl
                    label="Gain"
                    subtitle="Highlights"
                    value={proColor.gain}
                    onChange={(gain) => updateProColor((p) => ({ ...p, gain }))}
                  />
                  <ColorWheelControl
                    label="Offset"
                    subtitle="Master"
                    value={proColor.offset}
                    onChange={(offset) => updateProColor((p) => ({ ...p, offset }))}
                  />
                </div>
              )}

              {/* TAB 2: Tone, White Balance, Filmic Roll-Off & Skin Protection */}
              {proTab === "tone" && (
                <div className="grid grid-cols-2 gap-x-4 gap-y-3 text-xs sm:grid-cols-3">
                  <label className="space-y-1">
                    <div className="flex justify-between text-zinc-300">
                      <span>Exposure (EV)</span>
                      <span className="font-mono text-amber-400">
                        {proColor.exposure_ev >= 0 ? "+" : ""}
                        {proColor.exposure_ev.toFixed(2)}
                      </span>
                    </div>
                    <input
                      type="range"
                      min={-1.5}
                      max={1.5}
                      step={0.05}
                      value={proColor.exposure_ev}
                      onChange={(e) =>
                        updateProColor((p) => ({ ...p, exposure_ev: Number(e.target.value) }))
                      }
                      className="w-full"
                    />
                  </label>

                  <label className="space-y-1">
                    <div className="flex justify-between text-zinc-300">
                      <span>Temperature</span>
                      <span className="font-mono text-amber-400">
                        {proColor.temperature >= 0 ? "+" : ""}
                        {proColor.temperature.toFixed(2)}
                      </span>
                    </div>
                    <input
                      type="range"
                      min={-0.8}
                      max={0.8}
                      step={0.02}
                      value={proColor.temperature}
                      onChange={(e) =>
                        updateProColor((p) => ({ ...p, temperature: Number(e.target.value) }))
                      }
                      className="w-full"
                    />
                  </label>

                  <label className="space-y-1">
                    <div className="flex justify-between text-zinc-300">
                      <span>Tint (G ↔ M)</span>
                      <span className="font-mono text-amber-400">
                        {proColor.tint >= 0 ? "+" : ""}
                        {proColor.tint.toFixed(2)}
                      </span>
                    </div>
                    <input
                      type="range"
                      min={-0.6}
                      max={0.6}
                      step={0.02}
                      value={proColor.tint}
                      onChange={(e) =>
                        updateProColor((p) => ({ ...p, tint: Number(e.target.value) }))
                      }
                      className="w-full"
                    />
                  </label>

                  <label className="space-y-1">
                    <div className="flex justify-between text-zinc-300">
                      <span>Highlights</span>
                      <span className="font-mono text-amber-400">
                        {proColor.highlights >= 0 ? "+" : ""}
                        {proColor.highlights.toFixed(2)}
                      </span>
                    </div>
                    <input
                      type="range"
                      min={-0.8}
                      max={0.8}
                      step={0.02}
                      value={proColor.highlights}
                      onChange={(e) =>
                        updateProColor((p) => ({ ...p, highlights: Number(e.target.value) }))
                      }
                      className="w-full"
                    />
                  </label>

                  <label className="space-y-1">
                    <div className="flex justify-between text-zinc-300">
                      <span>Shadows</span>
                      <span className="font-mono text-amber-400">
                        {proColor.shadows >= 0 ? "+" : ""}
                        {proColor.shadows.toFixed(2)}
                      </span>
                    </div>
                    <input
                      type="range"
                      min={-0.8}
                      max={0.8}
                      step={0.02}
                      value={proColor.shadows}
                      onChange={(e) =>
                        updateProColor((p) => ({ ...p, shadows: Number(e.target.value) }))
                      }
                      className="w-full"
                    />
                  </label>

                  <label className="space-y-1">
                    <div className="flex justify-between text-zinc-300">
                      <span>Pivot</span>
                      <span className="font-mono text-amber-400">{proColor.pivot.toFixed(2)}</span>
                    </div>
                    <input
                      type="range"
                      min={0.2}
                      max={0.75}
                      step={0.01}
                      value={proColor.pivot}
                      onChange={(e) =>
                        updateProColor((p) => ({ ...p, pivot: Number(e.target.value) }))
                      }
                      className="w-full"
                    />
                  </label>

                  <label className="space-y-1">
                    <div className="flex justify-between text-zinc-300">
                      <span>Whites</span>
                      <span className="font-mono text-amber-400">
                        {proColor.whites >= 0 ? "+" : ""}
                        {proColor.whites.toFixed(2)}
                      </span>
                    </div>
                    <input
                      type="range"
                      min={-0.4}
                      max={0.4}
                      step={0.02}
                      value={proColor.whites}
                      onChange={(e) =>
                        updateProColor((p) => ({ ...p, whites: Number(e.target.value) }))
                      }
                      className="w-full"
                    />
                  </label>

                  <label className="space-y-1">
                    <div className="flex justify-between text-zinc-300">
                      <span>Blacks</span>
                      <span className="font-mono text-amber-400">
                        {proColor.blacks >= 0 ? "+" : ""}
                        {proColor.blacks.toFixed(2)}
                      </span>
                    </div>
                    <input
                      type="range"
                      min={-0.4}
                      max={0.4}
                      step={0.02}
                      value={proColor.blacks}
                      onChange={(e) =>
                        updateProColor((p) => ({ ...p, blacks: Number(e.target.value) }))
                      }
                      className="w-full"
                    />
                  </label>

                  <label className="space-y-1">
                    <div className="flex justify-between text-zinc-300">
                      <span>Filmic Roll-Off</span>
                      <span className="font-mono text-emerald-400">
                        {Math.round(proColor.highlight_rolloff * 100)}%
                      </span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={1}
                      step={0.05}
                      value={proColor.highlight_rolloff}
                      onChange={(e) =>
                        updateProColor((p) => ({ ...p, highlight_rolloff: Number(e.target.value) }))
                      }
                      className="w-full"
                    />
                  </label>

                  <label className="space-y-1">
                    <div className="flex justify-between text-zinc-300">
                      <span>Vibrance</span>
                      <span className="font-mono text-amber-400">
                        {proColor.vibrance >= 0 ? "+" : ""}
                        {proColor.vibrance.toFixed(2)}
                      </span>
                    </div>
                    <input
                      type="range"
                      min={-0.5}
                      max={0.6}
                      step={0.02}
                      value={proColor.vibrance}
                      onChange={(e) =>
                        updateProColor((p) => ({ ...p, vibrance: Number(e.target.value) }))
                      }
                      className="w-full"
                    />
                  </label>

                  <label className="space-y-1 sm:col-span-2">
                    <div className="flex justify-between text-zinc-300">
                      <span>Skin-Tone Protection (keeps face natural while boosting colors)</span>
                      <span className="font-mono text-emerald-400">
                        {Math.round(proColor.skin_protect * 100)}%
                      </span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={1}
                      step={0.05}
                      value={proColor.skin_protect}
                      onChange={(e) =>
                        updateProColor((p) => ({ ...p, skin_protect: Number(e.target.value) }))
                      }
                      className="w-full"
                    />
                  </label>
                </div>
              )}

              {/* TAB 3: 6-Band HSL Qualifier */}
              {proTab === "hsl" && (
                <div className="space-y-3 text-xs">
                  <div className="flex flex-wrap gap-1.5">
                    {HSL_BANDS.map((band) => {
                      const bVal = proColor.hsl[band.key];
                      const active = selectedHslBand === band.key;
                      const edited =
                        Math.abs(bVal.hue) > 0.1 ||
                        Math.abs(bVal.sat) > 0.005 ||
                        Math.abs(bVal.lum) > 0.005;
                      return (
                        <button
                          key={band.key}
                          type="button"
                          onClick={() => setSelectedHslBand(band.key)}
                          className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 transition ${
                            active
                              ? "border-amber-400 bg-amber-500/15 text-white"
                              : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                          }`}
                        >
                          <span className={`h-2 w-2 rounded-full ${band.dotClass}`} />
                          <span>{band.label}</span>
                          {edited && <span className="h-1.5 w-1.5 rounded-full bg-amber-400" />}
                        </button>
                      );
                    })}
                  </div>

                  <div className="grid grid-cols-1 gap-3 rounded-xl border border-zinc-800 bg-zinc-950/70 p-3 sm:grid-cols-3">
                    <label className="space-y-1">
                      <div className="flex justify-between text-zinc-300">
                        <span>Hue Shift</span>
                        <span className="font-mono text-amber-400">
                          {activeHsl.hue >= 0 ? "+" : ""}
                          {activeHsl.hue.toFixed(1)}°
                        </span>
                      </div>
                      <input
                        type="range"
                        min={-25}
                        max={25}
                        step={0.5}
                        value={activeHsl.hue}
                        onChange={(e) =>
                          updateProColor((p) => ({
                            ...p,
                            hsl: {
                              ...p.hsl,
                              [selectedHslBand]: { ...activeHsl, hue: Number(e.target.value) },
                            },
                          }))
                        }
                        className="w-full"
                      />
                    </label>

                    <label className="space-y-1">
                      <div className="flex justify-between text-zinc-300">
                        <span>Saturation</span>
                        <span className="font-mono text-amber-400">
                          {activeHsl.sat >= 0 ? "+" : ""}
                          {Math.round(activeHsl.sat * 100)}%
                        </span>
                      </div>
                      <input
                        type="range"
                        min={-0.5}
                        max={0.5}
                        step={0.02}
                        value={activeHsl.sat}
                        onChange={(e) =>
                          updateProColor((p) => ({
                            ...p,
                            hsl: {
                              ...p.hsl,
                              [selectedHslBand]: { ...activeHsl, sat: Number(e.target.value) },
                            },
                          }))
                        }
                        className="w-full"
                      />
                    </label>

                    <label className="space-y-1">
                      <div className="flex justify-between text-zinc-300">
                        <span>Luminance</span>
                        <span className="font-mono text-amber-400">
                          {activeHsl.lum >= 0 ? "+" : ""}
                          {Math.round(activeHsl.lum * 100)}%
                        </span>
                      </div>
                      <input
                        type="range"
                        min={-0.3}
                        max={0.3}
                        step={0.02}
                        value={activeHsl.lum}
                        onChange={(e) =>
                          updateProColor((p) => ({
                            ...p,
                            hsl: {
                              ...p.hsl,
                              [selectedHslBand]: { ...activeHsl, lum: Number(e.target.value) },
                            },
                          }))
                        }
                        className="w-full"
                      />
                    </label>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>

        {/* Lighting & Skin Telemetry Cards */}
        {analysis && (
          <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
            <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
              <div className="rounded-lg border border-zinc-800 bg-zinc-950/70 p-2.5">
                <div className="text-[11px] text-zinc-400">Detected Lighting</div>
                <div className="mt-0.5 text-sm font-semibold capitalize text-amber-300">
                  {analysis.telemetry.lighting_class.replace(/_/g, " ")}
                </div>
              </div>
              <div className="rounded-lg border border-zinc-800 bg-zinc-950/70 p-2.5">
                <div className="text-[11px] text-zinc-400">Exposure (Luma)</div>
                <div className="mt-0.5 font-mono text-sm font-semibold text-white">
                  {Math.round(analysis.telemetry.luma_mean * 100)}%
                  <span className="ml-1 text-[10px] text-zinc-500">
                    (span {Math.round(analysis.telemetry.dynamic_range_span * 100)}%)
                  </span>
                </div>
              </div>
              <div className="rounded-lg border border-zinc-800 bg-zinc-950/70 p-2.5">
                <div className="text-[11px] text-zinc-400">Noise Floor</div>
                <div
                  className={`mt-0.5 font-mono text-sm font-semibold ${
                    analysis.telemetry.noise_floor_est > 0.018
                      ? "text-sky-300"
                      : "text-emerald-400"
                  }`}
                >
                  {analysis.telemetry.noise_floor_est.toFixed(3)}
                </div>
              </div>
              <div className="rounded-lg border border-zinc-800 bg-zinc-950/70 p-2.5">
                <div className="text-[11px] text-zinc-400">Auto-Grade EV / Temp</div>
                <div className="mt-0.5 font-mono text-xs font-semibold text-zinc-200">
                  {analysis.pro_grade
                    ? `${analysis.pro_grade.exposure_ev >= 0 ? "+" : ""}${analysis.pro_grade.exposure_ev.toFixed(2)} EV · T ${analysis.pro_grade.temperature >= 0 ? "+" : ""}${analysis.pro_grade.temperature.toFixed(2)}`
                    : analysis.cdl.slope.map((v) => v.toFixed(2)).join(" / ")}
                </div>
              </div>
            </div>

            <div className="flex items-start gap-2 rounded-lg border border-emerald-500/20 bg-emerald-500/5 px-3 py-2 text-xs text-emerald-200">
              <Sparkles className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-400" />
              <span>{analysis.telemetry.summary}</span>
            </div>
          </div>
        )}

        {/* Apply Scope + Apply Bar */}
        <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          {sourceMode === "resolve_timeline" && (
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 text-xs">
              <button
                type="button"
                onClick={() => setApplyScope("entire_track")}
                className={`flex flex-col items-start rounded-lg border p-2.5 text-left transition ${
                  applyScope === "entire_track"
                    ? "border-emerald-400/70 bg-emerald-500/12 text-emerald-100"
                    : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                }`}
              >
                <span className="font-semibold">
                  Entire Facecam Track V{sourceTrack} (
                  {ctx?.clips.length ?? analysis?.total_track_clips ?? "all"} clips)
                </span>
                <span className="text-[10px] opacity-80">
                  {isCompoundLocked
                    ? `Applies 33³ 3D LUT natively to every Compound & regular clip on V${sourceTrack}`
                    : overrides.per_clip_auto
                    ? `Adaptive per-clip 3D LUT on every clip across V${sourceTrack}`
                    : `Compile 33³ 3D LUT once, apply natively across V${sourceTrack}`}
                </span>
              </button>
              <button
                type="button"
                onClick={() => setApplyScope("marked_range")}
                className={`flex flex-col items-start rounded-lg border p-2.5 text-left transition ${
                  applyScope === "marked_range"
                    ? "border-amber-400/70 bg-amber-500/12 text-amber-100"
                    : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                }`}
              >
                <span className="font-semibold">
                  Marked In/Out Only ({inRangeClipsCount} clip{inRangeClipsCount === 1 ? "" : "s"})
                </span>
                <span className="text-[10px] opacity-80">
                  Apply only inside your current timeline In/Out range
                </span>
              </button>
            </div>
          )}

          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-3 text-xs text-zinc-300">
              <span className="inline-flex items-center gap-1.5 text-zinc-400">
                <Cpu className="h-3.5 w-3.5 text-emerald-400" />
                {!isCompoundLocked &&
                (overrides.mode === "ffmpeg_lowlight" ||
                  (overrides.mode === "auto" && analysis?.effective_mode === "ffmpeg_lowlight"))
                  ? "Mode B · Apple Silicon VideoToolbox (Denoise + 3D LUT + CAS)"
                  : isCompoundLocked
                  ? "Mode A · Native Resolve Color Page 3D LUT (Compound Clip & Frame & Mask Safe)"
                  : "Mode A · Native Resolve Color Page 3D LUT (Metal GPU)"}
              </span>
              {!isCompoundLocked &&
                (overrides.mode === "ffmpeg_lowlight" ||
                  (overrides.mode === "auto" && analysis?.effective_mode === "ffmpeg_lowlight")) && (
                  <label className="flex items-center gap-1.5 text-zinc-300">
                    Overlay Track:
                    <select
                      value={targetOverlayTrack}
                      onChange={(e) => setTargetOverlayTrack(Number(e.target.value))}
                      className="rounded border border-zinc-700 bg-zinc-950 px-2 py-1 text-zinc-100"
                    >
                      <option value={2}>V2</option>
                      <option value={3}>V3</option>
                      <option value={4}>V4</option>
                      <option value={5}>V5</option>
                    </select>
                  </label>
                )}
            </div>

            <button
              type="button"
              disabled={Boolean(busyLabel)}
              onClick={handleApply}
              className="inline-flex items-center gap-2 rounded-lg bg-emerald-500 px-5 py-2.5 text-sm font-semibold text-zinc-950 transition hover:bg-emerald-400 disabled:opacity-40"
            >
              <Wand2 className="h-4 w-4" />
              {applyScope === "entire_track" && sourceMode === "resolve_timeline"
                ? `Apply 3D LUT to Track V${sourceTrack}`
                : "Apply 3D LUT to Marked In/Out"}
            </button>
          </div>
        </div>
      </section>
    </div>
  );
}
