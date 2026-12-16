export type EmphasisMode = "zoom_only" | "spotlight_dim" | "highlight_box";
export type FocusBoxShape = "rect" | "square" | "circle";
export type TimingMode = "auto_paced" | "timestamp_pinned";
export type ScreenFocusSourceMode = "timeline_clip" | "attached_image";
export type SfxPresetId =
  | "soft_whoosh"
  | "crisp_ui_whoosh"
  | "cinematic_glide"
  | "subtle_click_glide"
  | "none";
export type EasingStyle = "ease_in_out" | "cinematic" | "snappy";

export interface FocusWaypoint {
  x: number;
  y: number;
  zoom: number;
  hold_sec: number;
  time_sec?: number | null;
  box_width?: number | null;
  box_height?: number | null;
  box_shape?: FocusBoxShape | null;
  box_corner_radius?: number | null;
  emphasis_mode?: EmphasisMode | null;
}

export interface ScreenFocusParams {
  preset_id: string;
  timing_mode: TimingMode;
  waypoints: FocusWaypoint[];
  zoom_in_sec: number;
  pan_sec: number;
  zoom_out_sec: number;
  easing: EasingStyle;
  emphasis_mode: EmphasisMode;
  dim_opacity: number;
  focus_box_width: number;
  focus_box_height: number;
  focus_box_corner_radius: number;
  highlight_color: string;
  highlight_border_px: number;
  highlight_opacity: number;
  sfx_preset: SfxPresetId;
  sfx_volume_db: number;
  sfx_muted: boolean;
}

export interface ScreenFocusPresetInfo {
  id: string;
  name: string;
  tagline: string;
  description: string;
  params: ScreenFocusParams;
}

export interface ScreenFocusSfxPresetInfo {
  id: SfxPresetId;
  name: string;
  tagline: string;
  preview_url: string | null;
}

export interface ScreenFocusPresetsResponse {
  focus_presets: ScreenFocusPresetInfo[];
  sfx_presets: ScreenFocusSfxPresetInfo[];
}

export interface ScreenFocusClipInfo {
  clip_index: number;
  name: string;
  file_path: string;
  tl_start: number;
  tl_end: number;
  source_start_sec: number;
  duration_sec: number;
  in_marked_range: boolean;
  has_screen_focus: boolean;
}

export interface ScreenFocusContextResponse {
  connected: boolean;
  project_name: string;
  timeline_name: string;
  timeline_fps: number;
  timeline_width: number;
  timeline_height: number;
  track_index: number;
  audio_track_index: number;
  video_track_count: number;
  audio_track_count: number;
  playhead_sec: number;
  has_mark_in_out: boolean;
  mark_in_sec: number | null;
  mark_out_sec: number | null;
  clips: ScreenFocusClipInfo[];
}

export interface ScreenFocusUploadResponse {
  file_name: string;
  file_path: string;
  preview_url: string;
  width: number | null;
  height: number | null;
}

export interface ScreenFocusPreviewResponse {
  job_id: string;
  timeline_width: number;
  timeline_height: number;
  sample_time_sec: number;
  clip_name: string;
  preview_url: string;
}

export interface ScreenFocusVideoPreviewResponse {
  job_id: string;
  timeline_width: number;
  timeline_height: number;
  fps: number;
  duration_sec: number;
  segment_start_sec: number;
  segment_end_sec: number;
  clip_name: string;
  video_url: string;
}

export interface ScreenFocusApplyResponse {
  track_index: number;
  audio_track_index: number;
  applied_clips: number;
  sfx_clips_added: number;
  project_saved?: boolean | null;
  bridge_result: Record<string, unknown>;
  message: string;
}

export interface ScreenFocusRemoveResponse {
  track_index: number;
  removed_clips: number;
  removed_sfx_clips: number;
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
      // ignore
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export async function fetchScreenFocusPresets(): Promise<ScreenFocusPresetsResponse> {
  const res = await fetch("/api/screen-focus/presets");
  return handleJson<ScreenFocusPresetsResponse>(res);
}

export async function fetchScreenFocusContext(
  trackIndex: number,
  audioTrackIndex: number
): Promise<ScreenFocusContextResponse> {
  const res = await fetch(
    `/api/screen-focus/context?track_index=${encodeURIComponent(trackIndex)}&audio_track_index=${encodeURIComponent(audioTrackIndex)}`
  );
  return handleJson<ScreenFocusContextResponse>(res);
}

export async function uploadScreenFocusImage(file: File): Promise<ScreenFocusUploadResponse> {
  const fd = new FormData();
  fd.append("file", file);
  const res = await fetch("/api/screen-focus/upload-image", {
    method: "POST",
    body: fd,
  });
  return handleJson<ScreenFocusUploadResponse>(res);
}

export async function fetchScreenFocusPreview(payload: {
  track_index: number;
  clip_index?: number | null;
  use_mark_in_out: boolean;
}): Promise<ScreenFocusPreviewResponse> {
  const res = await fetch("/api/screen-focus/preview-frame", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleJson<ScreenFocusPreviewResponse>(res);
}

export async function fetchScreenFocusVideoPreview(payload: {
  track_index: number;
  clip_index?: number | null;
  use_mark_in_out: boolean;
}): Promise<ScreenFocusVideoPreviewResponse> {
  const res = await fetch("/api/screen-focus/preview-video", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleJson<ScreenFocusVideoPreviewResponse>(res);
}

export async function applyScreenFocus(payload: {
  source_mode: ScreenFocusSourceMode;
  attached_image_path: string | null;
  track_index: number;
  audio_track_index: number;
  clip_indices: number[];
  use_mark_in_out: boolean;
  mark_in_sec: number | null;
  mark_out_sec: number | null;
  duration_sec: number;
  timeline_fps: number;
  timeline_width: number;
  timeline_height: number;
  params: ScreenFocusParams;
}): Promise<ScreenFocusApplyResponse> {
  const res = await fetch("/api/screen-focus/apply", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleJson<ScreenFocusApplyResponse>(res);
}

export async function removeScreenFocus(payload: {
  track_index: number;
  audio_track_index: number;
  clip_indices: number[];
  use_mark_in_out: boolean;
  mark_in_sec: number | null;
  mark_out_sec: number | null;
  remove_attached_image?: boolean;
}): Promise<ScreenFocusRemoveResponse> {
  const res = await fetch("/api/screen-focus/remove", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleJson<ScreenFocusRemoveResponse>(res);
}
