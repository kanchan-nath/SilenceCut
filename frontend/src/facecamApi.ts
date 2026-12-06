/** Typed API client for Tab 10: Facecam Pro Enhancer (Hybrid Color Page + Low-Light Polish). */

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
  job_id?: string | null;
}

export interface FacecamAnalyzeResponse {
  job_id: string;
  source_file_path: string;
  range_start_sec: number;
  range_end_sec: number;
  duration_sec: number;
  target_clip_indices: number[];
  total_track_clips: number;
  telemetry: LightingTelemetry;
  effective_mode: FacecamMode;
  cdl: ComputedCdl;
  raw_preview_url: string;
  enhanced_preview_url: string;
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
  backup_version_name?: string;
  grade_version_name?: string;
  bin_name?: string;
  replace_existing?: boolean;
  timeline_fps: number;
}

export interface FacecamApplyResponse {
  job_id: string;
  effective_mode: FacecamMode;
  telemetry: LightingTelemetry;
  cdl: ComputedCdl;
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
