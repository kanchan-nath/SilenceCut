export type MaskShapeType = "rounded_rect" | "circle" | "ellipse" | "pill";
export type PopAnimationStyle = "pop_scale" | "smooth_zoom" | "none";
export type TargetScope = "marked_range" | "selected_clips" | "entire_track";

export interface FrameMaskParams {
  preset_id: string;
  shape_type: MaskShapeType;
  mask_width: number;
  mask_height: number;
  lock_square: boolean;
  fit_to_source_aspect?: boolean;
  source_aspect_ratio?: number | null;
  corner_radius_pct: number;
  soft_edge: number;
  source_crop_left?: number;
  source_crop_right?: number;
  source_crop_top?: number;
  source_crop_bottom?: number;
  inner_pan_x: number;
  inner_pan_y: number;
  inner_zoom: number;
  pos_x: number;
  pos_y: number;
  outer_scale: number;
  border_enabled: boolean;
  border_color: string;
  border_width_px: number;
  border_opacity: number;
  shadow_enabled: boolean;
  shadow_opacity: number;
  shadow_blur: number;
  shadow_offset_x: number;
  shadow_offset_y: number;
  animation_enabled: boolean;
  animation_style: PopAnimationStyle;
  pop_in_sec: number;
  pop_out_sec: number;
}

export interface FrameMaskPresetInfo {
  id: string;
  name: string;
  category: "facecam" | "screen" | "creative";
  tagline: string;
  description: string;
  params: FrameMaskParams;
}

export interface FrameMaskClipInfo {
  clip_index: number;
  name: string;
  file_path: string;
  tl_start: number;
  tl_end: number;
  duration_sec: number;
  src_start_frame: number;
  src_end_frame: number;
  clip_fps: number;
  source_width?: number | null;
  source_height?: number | null;
  in_marked_range: boolean;
  has_fusion_comp: boolean;
  has_frame_mask: boolean;
  is_image?: boolean;
}

export interface FrameMaskContextResponse {
  connected: boolean;
  project_name: string;
  timeline_name: string;
  timeline_fps: number;
  timeline_start_frame: number;
  timeline_width: number;
  timeline_height: number;
  track_index: number;
  bg_track_index: number;
  video_track_count: number;
  playhead_sec: number;
  has_mark_in_out: boolean;
  mark_in_sec: number | null;
  mark_out_sec: number | null;
  clips: FrameMaskClipInfo[];
  bg_clip_name: string | null;
  bg_clip_file_path: string | null;
  auto_restored_clips?: number;
}

export interface FrameMaskPreviewResponse {
  job_id: string;
  timeline_width: number;
  timeline_height: number;
  sample_time_sec: number;
  fg_clip_name: string;
  fg_source_width?: number | null;
  fg_source_height?: number | null;
  bg_clip_name: string | null;
  fg_preview_url: string;
  bg_preview_url: string | null;
}

export interface FrameMaskApplyResponse {
  track_index: number;
  applied_clips: number;
  skipped_clips: number;
  scoped_to_mark_in_out: boolean;
  project_saved?: boolean | null;
  bridge_result: Record<string, unknown>;
  message: string;
}

export interface FrameMaskRemoveResponse {
  track_index: number;
  removed_clips: number;
  project_saved?: boolean | null;
  bridge_result: Record<string, unknown>;
  message: string;
}

async function handleJson<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (body?.detail) {
        detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
      }
    } catch {
      // ignore non-json error body
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export async function fetchFrameMaskPresets(): Promise<FrameMaskPresetInfo[]> {
  const res = await fetch("/api/frame-mask/presets");
  return handleJson<FrameMaskPresetInfo[]>(res);
}

export async function fetchFrameMaskContext(
  trackIndex: number,
  bgTrackIndex: number
): Promise<FrameMaskContextResponse> {
  const res = await fetch(
    `/api/frame-mask/context?track_index=${encodeURIComponent(trackIndex)}&bg_track_index=${encodeURIComponent(bgTrackIndex)}`
  );
  return handleJson<FrameMaskContextResponse>(res);
}

export async function fetchFrameMaskPreview(payload: {
  track_index: number;
  bg_track_index: number;
  clip_index?: number | null;
  sample_time_sec?: number | null;
  use_mark_in_out: boolean;
  include_background: boolean;
  job_id?: string | null;
}): Promise<FrameMaskPreviewResponse> {
  const res = await fetch("/api/frame-mask/preview-frame", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleJson<FrameMaskPreviewResponse>(res);
}

export async function applyFrameMask(payload: {
  track_index: number;
  scope: TargetScope;
  clip_indices: number[];
  use_mark_in_out: boolean;
  mark_in_sec: number | null;
  mark_out_sec: number | null;
  timeline_fps: number;
  timeline_width: number;
  timeline_height: number;
  params: FrameMaskParams;
}): Promise<FrameMaskApplyResponse> {
  const res = await fetch("/api/frame-mask/apply", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleJson<FrameMaskApplyResponse>(res);
}

export async function removeFrameMask(payload: {
  track_index: number;
  clip_indices: number[];
  scope?: TargetScope;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}): Promise<FrameMaskRemoveResponse> {
  const res = await fetch("/api/frame-mask/remove", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleJson<FrameMaskRemoveResponse>(res);
}
