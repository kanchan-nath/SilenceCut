/**
 * Typed API client for Background Wallpaper (V1 Auto-Loop + Smart Track Shift).
 */

export interface WallpaperSettings {
  default_clip_name: string;
  lock_v1: boolean;
  smart_shift: boolean;
  recent_clip_names: string[];
}

export interface WallpaperClipInfo {
  media_id: string;
  name: string;
  bin_path: string;
  file_path: string;
  duration_sec: number;
  fps: number;
  width: number;
  height: number;
  is_compound: boolean;
  preview_url: string | null;
}

export interface WallpaperTrackSummary {
  track_index: number;
  clip_count: number;
  clip_names: string[];
  is_locked: boolean;
}

export interface WallpaperTrackMove {
  from_track: number;
  to_track: number;
  clip_count: number;
}

export interface WallpaperShiftPlan {
  should_shift: boolean;
  v1_already_has_wallpaper: boolean;
  replace_existing_v1: boolean;
  moves: WallpaperTrackMove[];
  summary: string;
}

export interface WallpaperContextResponse {
  connected: boolean;
  project_name: string;
  timeline_name: string;
  timeline_fps: number;
  timeline_start_frame: number;
  timeline_end_frame: number;
  timeline_duration_sec: number;
  video_track_count: number;
  tracks: WallpaperTrackSummary[];
  clips: WallpaperClipInfo[];
  settings: WallpaperSettings;
  matched_clip: WallpaperClipInfo | null;
  shift_plan: WallpaperShiftPlan;
}

export interface WallpaperApplyResponse {
  clip_name: string;
  tiles_placed: number;
  shifted_tracks: boolean;
  shifted_clips: number;
  replaced_existing_v1: boolean;
  v1_locked: boolean;
  timeline_duration_sec: number;
  message: string;
}

export interface WallpaperRemoveResponse {
  removed_clips: number;
  unshifted_tracks: boolean;
  v1_unlocked: boolean;
  message: string;
}

export interface WallpaperRenderPreviewResponse {
  clip_name: string;
  preview_url: string;
  preview_path: string;
  duration_sec: number;
  cached: boolean;
  message: string;
}

export interface WallpaperImportLocalResponse {
  clip: WallpaperClipInfo | null;
  message: string;
}

async function handleJson<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const data = await res.json();
      if (data?.detail) detail = String(data.detail);
    } catch {
      // ignore non-JSON body
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export async function fetchWallpaperContext(
  search = "",
  clipName = ""
): Promise<WallpaperContextResponse> {
  const qs = new URLSearchParams();
  if (search.trim()) qs.set("search", search.trim());
  if (clipName.trim()) qs.set("clip_name", clipName.trim());
  const suffix = qs.toString() ? `?${qs.toString()}` : "";
  const res = await fetch(`/api/wallpaper-bg/context${suffix}`);
  return handleJson<WallpaperContextResponse>(res);
}

export async function updateWallpaperSettings(
  payload: Partial<WallpaperSettings>
): Promise<WallpaperSettings> {
  const res = await fetch("/api/wallpaper-bg/settings", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleJson<WallpaperSettings>(res);
}

export async function importLocalWallpaper(payload: {
  file_path: string;
  bin_name?: string;
  set_as_default?: boolean;
}): Promise<WallpaperImportLocalResponse> {
  const res = await fetch("/api/wallpaper-bg/import-local", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleJson<WallpaperImportLocalResponse>(res);
}

export async function renderWallpaperPreview(payload: {
  clip_name: string;
  clip_media_id?: string;
  max_duration_sec?: number;
}): Promise<WallpaperRenderPreviewResponse> {
  const res = await fetch("/api/wallpaper-bg/render-preview", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleJson<WallpaperRenderPreviewResponse>(res);
}

export async function applyWallpaperBg(payload: {
  clip_name: string;
  clip_media_id?: string;
  smart_shift: boolean;
  lock_v1: boolean;
  save_as_default?: boolean;
}): Promise<WallpaperApplyResponse> {
  const res = await fetch("/api/wallpaper-bg/apply", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleJson<WallpaperApplyResponse>(res);
}

export async function removeWallpaperBg(payload: {
  unshift_tracks: boolean;
  unlock_v1?: boolean;
  clip_name?: string;
}): Promise<WallpaperRemoveResponse> {
  const res = await fetch("/api/wallpaper-bg/remove", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleJson<WallpaperRemoveResponse>(res);
}
