/** API client for Tab 6 (Hand-Drawn Markings — 60 fps Muxed ProRes 4444 + Scratch SFX). */

export type MarkingStyleId =
  | "double_ellipse"
  | "single_ellipse"
  | "highlighter_box"
  | "underline_swoosh";

export type ScratchSoundId =
  | "felt_marker"
  | "ballpoint_pen"
  | "chalk_pencil"
  | "none";

export type ResolutionPreset = "1080p" | "720p";

export interface MarkingStylePresetInfo {
  id: MarkingStyleId;
  label: string;
  description: string;
  default_draw_ratio: number;
  default_hold_ratio: number;
  default_fade_ratio: number;
}

export interface ScratchSoundPresetInfo {
  id: ScratchSoundId;
  label: string;
  description: string;
}

export interface ColorPresetInfo {
  name: string;
  hex: string;
  hint: string;
}

export interface MarkingsPresetsResponse {
  styles: MarkingStylePresetInfo[];
  scratch_sounds: ScratchSoundPresetInfo[];
  colors: ColorPresetInfo[];
}

export interface MarkingRenderSettings {
  style: MarkingStyleId;
  color_hex: string;
  stroke_width: number;
  total_duration_sec: number;
  proportional_speed: boolean;
  draw_duration_sec: number;
  hold_duration_sec: number;
  fade_out_sec: number;
  fps: number;
  resolution: ResolutionPreset;
  scratch_sound: ScratchSoundId;
  scratch_volume_db: number;
  seed: number;
}

export interface MarkingPlacementItem {
  offset_sec: number;
  label: string;
}

export interface MarkingRenderRequest {
  job_id?: string | null;
  settings: MarkingRenderSettings;
  placements: MarkingPlacementItem[];
  use_playhead: boolean;
  dispatch_to_resolve: boolean;
  video_track_index: number;
  audio_track_index: number;
  bin_name: string;
  timeline_fps: number;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}

export interface MarkingRenderResponse {
  job_id: string;
  mov_path: string;
  mov_filename: string;
  file_size_mb: number;
  cached: boolean;
  width: number;
  height: number;
  fps: number;
  duration_sec: number;
  draw_duration_sec: number;
  hold_duration_sec: number;
  fade_out_sec: number;
  has_audio: boolean;
  has_alpha: boolean;
  codec_name: string;
  download_url: string;
  audio_preview_url?: string | null;
  resolve_payload?: Record<string, unknown> | null;
  dispatched: boolean;
  bridge_result?: Record<string, unknown> | null;
}

export interface ScratchPreviewResponse {
  audio_url: string;
  duration_sec: number;
  draw_duration_sec: number;
  scratch_sound: ScratchSoundId;
}

export interface PlayheadInfoResponse {
  connected: boolean;
  timeline_name: string;
  timeline_fps: number;
  playhead_sec: number;
  timecode: string;
  video_track_count: number;
  audio_track_count: number;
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

export function fetchMarkingsPresets(): Promise<MarkingsPresetsResponse> {
  return requestJson<MarkingsPresetsResponse>("/api/markings/presets");
}

export function fetchResolvePlayhead(): Promise<PlayheadInfoResponse> {
  return requestJson<PlayheadInfoResponse>("/api/markings/playhead");
}

export function requestScratchPreview(payload: {
  scratch_sound: ScratchSoundId;
  draw_duration_sec: number;
  total_duration_sec: number;
  scratch_volume_db: number;
  style: MarkingStyleId;
  seed: number;
}): Promise<ScratchPreviewResponse> {
  return requestJson<ScratchPreviewResponse>("/api/markings/preview-audio", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function renderMarking(payload: MarkingRenderRequest): Promise<MarkingRenderResponse> {
  return requestJson<MarkingRenderResponse>("/api/markings/render", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
