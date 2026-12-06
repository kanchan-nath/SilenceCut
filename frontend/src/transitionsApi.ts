/** API client for Tab 9 (Video Transitions — Tech & Documentary Hybrid Engine). */

export type TransitionTier = "native" | "overlay";

export type TransitionPresetId =
  | "cross_dissolve"
  | "dip_to_black"
  | "blur_dissolve"
  | "smooth_cut"
  | "push_left"
  | "slide_left"
  | "edge_wipe"
  | "whip_pan_left"
  | "whip_pan_right"
  | "film_burn"
  | "paper_rip"
  | "rgb_glitch"
  | "shutter_flash"
  | "ink_wipe";

export type TransitionSfxId = "auto" | "whoosh" | "paper_rip" | "glitch" | "shutter" | "none";
export type TransitionAutoMode = "all_spaced" | "every_2nd" | "every_3rd" | "broll_edges";
export type TransitionResolution = "720p" | "1080p";

export interface TransitionPresetInfo {
  id: TransitionPresetId;
  label: string;
  tier: TransitionTier;
  category: string;
  creator_style: string;
  description: string;
  default_duration_frames: number;
  default_duration_sec: number;
  resolve_type?: string | null;
  resolve_category?: string | null;
  paired_sfx: TransitionSfxId;
  accent_hex: string;
}

export interface TimelineCutPoint {
  cut_index: number;
  time_sec: number;
  frame_offset: number;
  left_clip_index: number;
  right_clip_index: number;
  left_clip_name: string;
  right_clip_name: string;
  has_handles: boolean;
  track_index: number;
}

export interface TransitionsCutsResponse {
  connected: boolean;
  timeline_name: string;
  timeline_fps: number;
  track_index: number;
  video_track_count: number;
  cuts: TimelineCutPoint[];
}

export interface OverlayTransitionSettings {
  preset_id: TransitionPresetId;
  duration_sec: number;
  fps: number;
  resolution: TransitionResolution;
  sfx_style: TransitionSfxId;
  sfx_volume_db: number;
  accent_hex: string;
  seed: number;
}

export interface TransitionApplyRequest {
  job_id?: string | null;
  preset_id: TransitionPresetId;
  duration_frames: number;
  alignment: "left" | "center" | "right";
  source_video_track: number;
  overlay_settings: OverlayTransitionSettings;
  overlay_video_track: number;
  overlay_audio_track: number;
  bin_name: string;
  cuts: TimelineCutPoint[];
  use_playhead: boolean;
  timeline_fps: number;
  dispatch_to_resolve: boolean;
}

export interface TransitionApplyResponse {
  job_id: string;
  preset_id: TransitionPresetId;
  tier: TransitionTier;
  requested_cuts: number;
  dispatched: boolean;
  mov_path?: string | null;
  mov_filename?: string | null;
  file_size_mb?: number | null;
  cached?: boolean | null;
  has_audio?: boolean | null;
  has_alpha?: boolean | null;
  download_url?: string | null;
  sfx_preview_url?: string | null;
  resolve_payload?: Record<string, unknown> | null;
  bridge_result?: Record<string, unknown> | null;
}

export interface TransitionAutoPickResponse {
  selected_cut_indices: number[];
  total_cuts: number;
  selected_count: number;
  min_spacing_sec: number;
}

export interface TransitionSfxPreviewResponse {
  audio_url: string;
  sfx_style: string;
  duration_sec: number;
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    ...init,
  });
  const text = await res.text();
  let data: unknown = {};
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { detail: text };
    }
  }
  if (!res.ok) {
    const detail =
      typeof data === "object" && data !== null && "detail" in data
        ? String((data as { detail: unknown }).detail)
        : `HTTP ${res.status}`;
    throw new Error(detail);
  }
  return data as T;
}

export function fetchTransitionPresets(): Promise<TransitionPresetInfo[]> {
  return requestJson<TransitionPresetInfo[]>("/api/transitions/presets");
}

export function fetchTimelineCuts(trackIndex = 1): Promise<TransitionsCutsResponse> {
  return requestJson<TransitionsCutsResponse>(`/api/transitions/cuts?track_index=${trackIndex}`);
}

export function autoPickTransitionCuts(payload: {
  cuts: TimelineCutPoint[];
  mode: TransitionAutoMode;
  min_spacing_sec: number;
  max_count: number;
}): Promise<TransitionAutoPickResponse> {
  return requestJson<TransitionAutoPickResponse>("/api/transitions/auto-pick", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function previewTransitionSfx(payload: {
  preset_id: TransitionPresetId;
  sfx_style: TransitionSfxId;
  duration_sec: number;
  sfx_volume_db: number;
  seed: number;
}): Promise<TransitionSfxPreviewResponse> {
  return requestJson<TransitionSfxPreviewResponse>("/api/transitions/preview-sfx", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function applyTransitions(payload: TransitionApplyRequest): Promise<TransitionApplyResponse> {
  return requestJson<TransitionApplyResponse>("/api/transitions/apply", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
