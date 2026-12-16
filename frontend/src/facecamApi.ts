/** Typed API client for Tab 10: Facecam Pro Enhancer (3D LUT Color Suite + Low-Light Polish). */

export type FacecamPresetId =
  | "crisp_studio"
  | "warm_broadcast"
  | "clean_daylight"
  | "lowlight_rescue";

export type FacecamMode = "resolve_color_page" | "ffmpeg_lowlight";

export type LightingClass =
  | "daylight_balanced"
  | "warm_indoor"
  | "cool_dim"
  | "low_light_noisy"
  | "overexposed_flat";

export interface ColorWheelValues {
  r: number;
  g: number;
  b: number;
  master: number;
}

export interface HslBandAdjustment {
  hue: number;
  sat: number;
  lum: number;
}

export type HslBandKey = "red" | "orange" | "yellow" | "green" | "cyan" | "blue";

export interface HslAdjustments {
  red: HslBandAdjustment;
  orange: HslBandAdjustment;
  yellow: HslBandAdjustment;
  green: HslBandAdjustment;
  cyan: HslBandAdjustment;
  blue: HslBandAdjustment;
}

export interface ProColorGrade {
  exposure_ev: number;
  temperature: number;
  tint: number;
  lift: ColorWheelValues;
  gamma: ColorWheelValues;
  gain: ColorWheelValues;
  offset: ColorWheelValues;
  contrast: number;
  pivot: number;
  highlights: number;
  shadows: number;
  whites: number;
  blacks: number;
  highlight_rolloff: number;
  saturation: number;
  vibrance: number;
  skin_protect: number;
  hsl: HslAdjustments;
}

export const NEUTRAL_WHEEL: ColorWheelValues = { r: 0, g: 0, b: 0, master: 0 };
export const NEUTRAL_HSL_BAND: HslBandAdjustment = { hue: 0, sat: 0, lum: 0 };

export function createNeutralProColorGrade(): ProColorGrade {
  return {
    exposure_ev: 0,
    temperature: 0,
    tint: 0,
    lift: { ...NEUTRAL_WHEEL },
    gamma: { ...NEUTRAL_WHEEL },
    gain: { ...NEUTRAL_WHEEL },
    offset: { ...NEUTRAL_WHEEL },
    contrast: 1.0,
    pivot: 0.435,
    highlights: 0,
    shadows: 0,
    whites: 0,
    blacks: 0,
    highlight_rolloff: 0.3,
    saturation: 1.0,
    vibrance: 0,
    skin_protect: 0.78,
    hsl: {
      red: { ...NEUTRAL_HSL_BAND },
      orange: { ...NEUTRAL_HSL_BAND },
      yellow: { ...NEUTRAL_HSL_BAND },
      green: { ...NEUTRAL_HSL_BAND },
      cyan: { ...NEUTRAL_HSL_BAND },
      blue: { ...NEUTRAL_HSL_BAND },
    },
  };
}

export interface FacecamPresetInfo {
  preset_id: FacecamPresetId;
  name: string;
  tagline: string;
  description: string;
  default_sharpness: number;
  default_contrast: number;
  default_saturation: number;
  default_warmth: number;
  default_vignette: number;
  default_denoise: number;
  drx_filename: string;
}

export interface FacecamOverrides {
  preset_id: FacecamPresetId;
  mode: FacecamMode | "auto";
  auto_lighting: boolean;
  exposure_bias: number;
  warmth_bias: number;
  contrast_boost: number;
  saturation_boost: number;
  sharpness: number;
  denoise: number;
  vignette: number;
  use_3d_lut: boolean;
  per_clip_auto: boolean;
  lut_size: number;
  pro_color: ProColorGrade | null;
}

export interface LightingTelemetry {
  sample_count: number;
  luma_mean: number;
  luma_p5: number;
  luma_p95: number;
  dynamic_range_span: number;
  wb_shift_rg: number;
  wb_shift_bg: number;
  sharpness_score: number;
  noise_floor_est: number;
  skin_pixel_ratio?: number;
  skin_luma_mean?: number;
  skin_sat_mean?: number;
  skin_hue_deg?: number;
  lighting_class: LightingClass;
  recommended_mode: FacecamMode;
  summary: string;
}

export interface ComputedCdl {
  node_index: number;
  slope: [number, number, number];
  offset: [number, number, number];
  power: [number, number, number];
  saturation: number;
}

export interface FacecamCropRegion {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface FacecamClipInfo {
  clip_index: number;
  name: string;
  file_path: string;
  tl_start: number;
  tl_end: number;
  duration_sec: number;
  src_start_frame: number;
  src_end_frame: number;
  clip_fps: number;
  in_marked_range: boolean;
  is_compound_clip?: boolean;
  has_frame_mask?: boolean;
}

export interface FacecamContextResponse {
  connected: boolean;
  timeline_name: string;
  timeline_fps: number;
  timeline_start_frame: number;
  track_index: number;
  video_track_count: number;
  has_mark_in_out: boolean;
  mark_in_sec: number | null;
  mark_out_sec: number | null;
  clips: FacecamClipInfo[];
}

export interface FacecamAnalyzeRequest {
  source_mode: "resolve_timeline" | "file";
  file_path?: string | null;
  track_index: number;
  use_mark_in_out: boolean;
  range_start_sec?: number | null;
  range_end_sec?: number | null;
  overrides: FacecamOverrides;
  crop_region?: FacecamCropRegion | null;
  job_id?: string | null;
}

export interface FacecamAnalyzeResponse {
  job_id: string;
  source_file_path: string;
  is_compound_source?: boolean;
  detected_subject_box?: FacecamCropRegion | null;
  applied_crop_region?: FacecamCropRegion | null;
  range_start_sec: number;
  range_end_sec: number;
  duration_sec: number;
  target_clip_indices: number[];
  total_track_clips: number;
  telemetry: LightingTelemetry;
  effective_mode: FacecamMode;
  cdl: ComputedCdl;
  pro_grade: ProColorGrade | null;
  lut_path: string | null;
  raw_preview_url: string;
  enhanced_preview_url: string;
  full_frame_preview_url?: string | null;
  filter_chain_summary: string;
}

export interface FacecamApplyRequest {
  job_id?: string | null;
  source_mode: "resolve_timeline" | "file";
  file_path?: string | null;
  source_track_index: number;
  target_video_track: number;
  use_mark_in_out: boolean;
  apply_scope: "entire_track" | "marked_range";
  range_start_sec?: number | null;
  range_end_sec?: number | null;
  target_clip_indices?: number[];
  overrides: FacecamOverrides;
  crop_region?: FacecamCropRegion | null;
  backup_version_name?: string;
  grade_version_name?: string;
  bin_name?: string;
  replace_existing?: boolean;
  timeline_fps: number;
}

export interface FacecamApplyResponse {
  job_id: string;
  effective_mode: FacecamMode;
  is_compound_source?: boolean;
  telemetry: LightingTelemetry;
  cdl: ComputedCdl;
  pro_grade: ProColorGrade | null;
  lut_path: string | null;
  lut_applied_clips: number;
  applied_clips: number;
  output_video_path: string | null;
  drx_path_used: string | null;
  bridge_result: Record<string, unknown> | null;
  message: string;
}

async function _json<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      if (data?.detail) detail = String(data.detail);
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export async function fetchFacecamPresets(): Promise<FacecamPresetInfo[]> {
  return _json<FacecamPresetInfo[]>(await fetch("/api/facecam/presets"));
}

export async function fetchFacecamContext(trackIndex = 1): Promise<FacecamContextResponse> {
  return _json<FacecamContextResponse>(
    await fetch(`/api/facecam/context?track_index=${encodeURIComponent(trackIndex)}`)
  );
}

export async function analyzeFacecam(payload: FacecamAnalyzeRequest): Promise<FacecamAnalyzeResponse> {
  return _json<FacecamAnalyzeResponse>(
    await fetch("/api/facecam/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
  );
}

export async function applyFacecamEnhancement(
  payload: FacecamApplyRequest
): Promise<FacecamApplyResponse> {
  return _json<FacecamApplyResponse>(
    await fetch("/api/facecam/apply", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    })
  );
}
