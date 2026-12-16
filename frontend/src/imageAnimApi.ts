/** Typed API client for Tab 18: Image Animation + Auto-Synced SFX. */

export type ImageAnimPresetId =
  | "pop_up"
  | "slide_up_pop"
  | "ball_drop"
  | "slam_impact"
  | "elastic_whip"
  | "icon_tilt_pop"
  | "cash_ping"
  | "zoom_out_settle"
  | "tech_glitch";

export type ImageAnimDirection = "bottom" | "top" | "left" | "right";
export type ImageAnimExit = "none" | "pop_out" | "slide_down";

export interface ImageAnimPresetInfo {
  id: ImageAnimPresetId;
  name: string;
  short_desc: string;
  best_for: string;
  default_duration_sec: number;
  supports_direction: boolean;
  default_direction: ImageAnimDirection;
  default_motion_blur: boolean;
  recommended_sfx_categories: string[];
  preferred_sfx_keywords: string[];
  badge: string;
}

export interface ImageAnimParams {
  preset_id: ImageAnimPresetId;
  duration_sec: number;
  direction: ImageAnimDirection;
  motion_blur: boolean;
  exit_animation: ImageAnimExit;
  exit_duration_sec: number;
  sfx_enabled: boolean;
  sfx_asset_id: string | null;
  sfx_gain_offset_db: number;
  audio_track_index: number;
}

export interface ImageAnimEditTransform {
  zoom_x: number;
  zoom_y: number;
  pan: number;
  tilt: number;
  crop_left: number;
  crop_right: number;
  crop_top: number;
  crop_bottom: number;
}

export interface ImageAnimClipInfo {
  track_index: number;
  clip_index: number;
  name: string;
  file_path: string;
  tl_start: number;
  tl_end: number;
  tl_start_frame: number;
  tl_end_frame: number;
  duration_sec: number;
  duration_frames: number;
  is_under_playhead: boolean;
  has_fusion_comp: boolean;
  has_delta_keyer: boolean;
  has_image_anim: boolean;
  applied_preset_id: string | null;
  applied_sfx_tag: string | null;
  applied_sfx_track: number | null;
  edit_transform: ImageAnimEditTransform;
}

export interface ImageAnimContextResponse {
  connected: boolean;
  project_name: string;
  timeline_name: string;
  timeline_fps: number;
  timeline_start_frame: number;
  timeline_width: number;
  timeline_height: number;
  video_track_count: number;
  audio_track_count: number;
  playhead_sec: number;
  playhead_frame: number;
  active_clip: ImageAnimClipInfo | null;
  clips: ImageAnimClipInfo[];
  undo_available: boolean;
}

export interface ImageAnimSfxOption {
  id: string;
  name: string;
  category: string;
  duration_ms: number;
  sync_mode: string;
  peak_offset_ms: number;
  preview_url: string;
}

export interface ImageAnimSfxCatalogResponse {
  total: number;
  assets: ImageAnimSfxOption[];
  recommended_by_preset: Record<string, string>;
}

export interface ImageAnimPreviewFrameResponse {
  job_id: string;
  clip_name: string;
  preview_url: string;
  timeline_width: number;
  timeline_height: number;
}

export interface ImageAnimApplyResponse {
  track_index: number;
  clip_index: number;
  clip_name: string;
  preset_id: ImageAnimPresetId;
  sfx_applied: boolean;
  sfx_asset_name: string | null;
  sfx_start_sec: number | null;
  sfx_duration_ms: number | null;
  sfx_tag: string | null;
  audio_track_index: number | null;
  undo_available: boolean;
  message: string;
}

export interface ImageAnimRemoveResponse {
  track_index: number;
  clip_index: number;
  removed_nodes: number;
  removed_sfx_clips: number;
  restored_crop: boolean;
  undo_available: boolean;
  message: string;
}

export interface ImageAnimUndoResponse {
  track_index: number;
  clip_index: number;
  restored_mode: "original" | "previous_animation";
  restored_preset_id: string | null;
  undo_remaining: number;
  message: string;
}

export interface ImageAnimBatchClipResult {
  clip_index: number;
  clip_name: string;
  preset_id: ImageAnimPresetId;
  sfx_applied: boolean;
  sfx_asset_name: string | null;
}

export interface ImageAnimBatchApplyResponse {
  track_index: number;
  total_clips: number;
  applied_count: number;
  sfx_applied_count: number;
  preset_cycle: ImageAnimPresetId[];
  results: ImageAnimBatchClipResult[];
  message: string;
}

export interface ImageAnimBatchRemoveResponse {
  track_index: number;
  total_clips: number;
  removed_clips: number;
  removed_nodes: number;
  removed_sfx_clips: number;
  message: string;
}

async function reqJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const body = await res.json();
      if (body && typeof body.detail === "string") detail = body.detail;
    } catch {
      // ignore parse error
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export function fetchImageAnimPresets(): Promise<ImageAnimPresetInfo[]> {
  return reqJson<ImageAnimPresetInfo[]>("/api/image-anim/presets");
}

export function fetchImageAnimSfxCatalog(): Promise<ImageAnimSfxCatalogResponse> {
  return reqJson<ImageAnimSfxCatalogResponse>("/api/image-anim/sfx-catalog");
}

export function fetchImageAnimContext(range?: {
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}): Promise<ImageAnimContextResponse> {
  const params = new URLSearchParams();
  if (range?.use_mark_in_out) {
    params.set("use_mark_in_out", "true");
    if (range.mark_in_sec != null) params.set("mark_in_sec", String(range.mark_in_sec));
    if (range.mark_out_sec != null) params.set("mark_out_sec", String(range.mark_out_sec));
  }
  const qs = params.toString();
  return reqJson<ImageAnimContextResponse>(`/api/image-anim/context${qs ? `?${qs}` : ""}`);
}

export function fetchImageAnimPreviewFrame(payload: {
  track_index: number;
  clip_index: number;
  job_id?: string | null;
}): Promise<ImageAnimPreviewFrameResponse> {
  return reqJson<ImageAnimPreviewFrameResponse>("/api/image-anim/preview-frame", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function applyImageAnim(payload: {
  track_index: number;
  clip_index: number;
  params: ImageAnimParams;
}): Promise<ImageAnimApplyResponse> {
  return reqJson<ImageAnimApplyResponse>("/api/image-anim/apply", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function removeImageAnim(payload: {
  track_index: number;
  clip_index: number;
  audio_track_index?: number | null;
}): Promise<ImageAnimRemoveResponse> {
  return reqJson<ImageAnimRemoveResponse>("/api/image-anim/remove", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function undoImageAnim(payload: {
  track_index: number;
  clip_index: number;
}): Promise<ImageAnimUndoResponse> {
  return reqJson<ImageAnimUndoResponse>("/api/image-anim/undo", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function applyImageAnimBatch(payload: {
  track_index: number;
  preset_ids: ImageAnimPresetId[];
  direction: ImageAnimDirection;
  motion_blur: boolean;
  exit_animation: ImageAnimExit;
  exit_duration_sec: number;
  sfx_enabled: boolean;
  sfx_gain_offset_db: number;
  audio_track_index: number;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}): Promise<ImageAnimBatchApplyResponse> {
  return reqJson<ImageAnimBatchApplyResponse>("/api/image-anim/apply-batch", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function removeImageAnimBatch(payload: {
  track_index: number;
  audio_track_index?: number | null;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}): Promise<ImageAnimBatchRemoveResponse> {
  return reqJson<ImageAnimBatchRemoveResponse>("/api/image-anim/remove-batch", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}
