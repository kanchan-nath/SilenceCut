export type ZoomPattern = "hold_zoom_hold" | "continuous_breathe" | "punch_ease";
export type ZoomEasing = "smootherstep" | "cosine" | "smoothstep";
export type ZoomEdgeMode = "Duplicate" | "Mirror" | "Canvas";
export type DynamicZoomScope = "entire_track" | "marked_range" | "selected_clips";

export interface DynamicZoomParams {
  preset_id: string;
  pattern: ZoomPattern;
  easing: ZoomEasing;
  min_zoom: number;
  max_zoom: number;
  hold_out_sec: number;
  zoom_in_sec: number;
  hold_in_sec: number;
  zoom_out_sec: number;
  cycle_sec: number;
  start_delay_sec: number;
  center_x: number;
  center_y: number;
  edge_mode: ZoomEdgeMode;
}

export interface DynamicZoomPresetInfo {
  id: string;
  name: string;
  tagline: string;
  description: string;
  params: DynamicZoomParams;
}

export interface DynamicZoomCurvePoint {
  time_sec: number;
  zoom: number;
  phase: string;
}

export interface DynamicZoomPreviewResponse {
  total_cycle_sec: number;
  fusion_expression: string;
  points: DynamicZoomCurvePoint[];
}

export interface DynamicZoomClipInfo {
  clip_index: number;
  name: string;
  tl_start: number;
  tl_end: number;
  duration_sec: number;
  in_marked_range: boolean;
  has_fusion_comp: boolean;
  has_dynamic_zoom: boolean;
}

export interface DynamicZoomContextResponse {
  connected: boolean;
  project_name: string;
  timeline_name: string;
  timeline_fps: number;
  track_index: number;
  video_track_count: number;
  total_duration_sec: number;
  has_mark_in_out: boolean;
  mark_in_sec: number | null;
  mark_out_sec: number | null;
  clips: DynamicZoomClipInfo[];
}

export interface DynamicZoomApplyResponse {
  track_index: number;
  applied_clips: number;
  skipped_clips: number;
  scoped_to_mark_in_out: boolean;
  total_cycle_sec: number;
  fusion_expression: string;
  bridge_result?: Record<string, unknown> | null;
  message: string;
}

export interface DynamicZoomRemoveResponse {
  track_index: number;
  removed_clips: number;
  bridge_result?: Record<string, unknown> | null;
  message: string;
}

async function handleJson<T>(res: Response): Promise<T> {
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail =
      typeof data?.detail === "string"
        ? data.detail
        : `Request failed (${res.status})`;
    throw new Error(detail);
  }
  return data as T;
}

export async function fetchDynamicZoomPresets(): Promise<DynamicZoomPresetInfo[]> {
  const res = await fetch("/api/dynamic-zoom/presets");
  return handleJson<DynamicZoomPresetInfo[]>(res);
}

export async function fetchDynamicZoomContext(
  trackIndex: number
): Promise<DynamicZoomContextResponse> {
  const res = await fetch(`/api/dynamic-zoom/context?track_index=${trackIndex}`);
  return handleJson<DynamicZoomContextResponse>(res);
}

export async function previewDynamicZoomCurve(
  params: DynamicZoomParams,
  fps: number,
  previewDurationSec = 14.0,
  sampleCount = 120
): Promise<DynamicZoomPreviewResponse> {
  const res = await fetch("/api/dynamic-zoom/preview-curve", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      params,
      fps,
      preview_duration_sec: previewDurationSec,
      sample_count: sampleCount,
    }),
  });
  return handleJson<DynamicZoomPreviewResponse>(res);
}

export async function applyDynamicZoom(payload: {
  track_index: number;
  scope?: DynamicZoomScope;
  clip_indices?: number[];
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
  timeline_fps: number;
  params: DynamicZoomParams;
}): Promise<DynamicZoomApplyResponse> {
  const res = await fetch("/api/dynamic-zoom/apply", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleJson<DynamicZoomApplyResponse>(res);
}

export async function removeDynamicZoom(payload: {
  track_index: number;
  scope?: DynamicZoomScope;
  clip_indices?: number[];
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}): Promise<DynamicZoomRemoveResponse> {
  const res = await fetch("/api/dynamic-zoom/remove", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleJson<DynamicZoomRemoveResponse>(res);
}
