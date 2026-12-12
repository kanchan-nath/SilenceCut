import { useCallback, useEffect, useState } from "react";
import {
  Camera,
  ChevronDown,
  ChevronUp,
  Cpu,
  Eye,
  Layers,
  Palette,
  RefreshCw,
  RotateCcw,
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
  type FacecamMode,
  type FacecamOverrides,
  type FacecamPresetInfo,
  type HslBandKey,
  type ProColorGrade,
} from "../facecamApi";
import { ColorWheelControl } from "./ColorWheelControl";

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

const HSL_BANDS: { key: HslBandKey; label: string; dotClass: string }[] = [
  { key: "red", label: "Red", dotClass: "bg-red-500" },
  { key: "orange", label: "Orange (Skin)", dotClass: "bg-orange-400" },
  { key: "yellow", label: "Yellow", dotClass: "bg-yellow-400" },
  { key: "green", label: "Green", dotClass: "bg-emerald-500" },
  { key: "cyan", label: "Cyan", dotClass: "bg-cyan-400" },
  { key: "blue", label: "Blue", dotClass: "bg-blue-500" },
];

function fmtSec(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(1).padStart(4, "0");
  return `${m}:${s}`;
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

  const handleAnalyze = async () => {
    onError(null);
    onSuccess(null);
    onBusyChange("Sampling 5 frames, compiling 33×33×33 3D LUT & rendering Before/After preview...");
    try {
      const res = await analyzeFacecam({
        source_mode: sourceMode,
        file_path: sourceMode === "file" ? filePath.trim() : null,
        track_index: sourceTrack,
        use_mark_in_out: useMarkInOut,
        overrides: buildEffectiveOverrides(),
        job_id: analysis?.job_id ?? null,
      });
      setAnalysis(res);
      onSuccess(
        `Analyzed ${res.duration_sec.toFixed(1)}s (${res.telemetry.lighting_class.replace(/_/g, " ")}) · 3D LUT compiled · Effective mode: ${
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
    const effMode: FacecamMode =
      overrides.mode === "auto"
        ? analysis?.effective_mode ?? "resolve_color_page"
        : overrides.mode;

    const scopeText =
      applyScope === "entire_track"
        ? `all clips on Track V${sourceTrack}`
        : `marked In/Out range on Track V${sourceTrack}`;
    onBusyChange(
      effMode === "resolve_color_page"
        ? overrides.per_clip_auto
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
      {/* LEFT COLUMN: Quick Controls & Presets */}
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
                  onChange={(e) => setSourceTrack(Number(e.target.value))}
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
          </div>
        )}

        {/* Hybrid Engine Mode Selector */}
        <div className="space-y-1.5">
          <div className="text-xs font-medium text-zinc-400">Enhancement Engine Mode</div>
          <div className="grid grid-cols-3 gap-1.5 text-[11px]">
            {(
              [
                ["auto", "Auto Smart", "Adapts to noise"],
                ["resolve_color_page", "Mode A: Color", "3D LUT · Metal"],
                ["ffmpeg_lowlight", "Mode B: Polish", "Denoise + LUT"],
              ] as const
            ).map(([key, title, sub]) => (
              <button
                key={key}
                type="button"
                onClick={() => setOverrides((o) => ({ ...o, mode: key }))}
                className={`flex flex-col items-start rounded-lg border p-2 text-left transition ${
                  overrides.mode === key
                    ? "border-amber-400 bg-amber-500/15 text-amber-100"
                    : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                }`}
              >
                <span className="font-semibold">{title}</span>
                <span className="text-[10px] opacity-75">{sub}</span>
              </button>
            ))}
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

          {sourceMode === "resolve_timeline" && (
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
          onClick={handleAnalyze}
          className="flex w-full items-center justify-center gap-2 rounded-lg bg-amber-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 transition hover:bg-amber-400 disabled:opacity-50"
        >
          <Eye className="h-4 w-4" />
          Analyze Lighting &amp; Preview 3D LUT
        </button>
      </section>

      {/* RIGHT COLUMN: Preview + Pro Color Page Suite + Telemetry + Apply */}
      <section className="space-y-4 lg:col-span-8">
        {/* Before / After Split-Slider Viewer */}
        <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <SlidersHorizontal className="h-4 w-4 text-amber-400" />
              <h3 className="text-sm font-semibold text-white">
                Before / After Split Preview
              </h3>
            </div>
            {analysis && (
              <div className="flex items-center gap-2">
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
                Mark <strong>In (I)</strong> and <strong>Out (O)</strong> on your facecam in DaVinci
                Resolve, then click <strong>Analyze Lighting &amp; Preview 3D LUT</strong> to inspect
                the live Before/After Color Page grade.
              </p>
            </div>
          ) : (
            <div className="space-y-3">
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
                onClick={handleAnalyze}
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
                  {overrides.per_clip_auto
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
                {overrides.mode === "ffmpeg_lowlight" ||
                (overrides.mode === "auto" && analysis?.effective_mode === "ffmpeg_lowlight")
                  ? "Mode B · Apple Silicon VideoToolbox (Denoise + 3D LUT + CAS)"
                  : "Mode A · Native Resolve Color Page 3D LUT (Metal GPU)"}
              </span>
              {(overrides.mode === "ffmpeg_lowlight" ||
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
