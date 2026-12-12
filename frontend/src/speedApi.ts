export type SpeedFactor = 1.0 | 1.25 | 1.5;
export type SpeedScope = "entire_timeline" | "marked_range";

export interface SpeedClipInfo {
  clip_index: number;
  name: string;
  tl_start: number;
  tl_end: number;
  duration_sec: number;
  in_marked_range: boolean;
}

export interface SpeedContextResponse {
  connected: boolean;
  project_name: string;
  timeline_name: string;
  timeline_fps: number;
  video_track_index: number;
  audio_track_index: number;
  video_track_count: number;
  audio_track_count: number;
  total_duration_sec: number;
  has_mark_in_out: boolean;
  mark_in_sec: number | null;
  mark_out_sec: number | null;
  video_clips: SpeedClipInfo[];
  audio_clip_count: number;
}

export interface SpeedPreviewResponse {
  speed_factor: number;
  scope: SpeedScope;
  original_duration_sec: number;
  new_duration_sec: number;
  time_saved_sec: number;
  percent_saved: number;
  affected_clips: number;
  split_clips: number;
  unchanged_clips: number;
  summary: string;
}

export interface SpeedApplyResponse {
  source_timeline: string;
  new_timeline_name: string;
  speed_factor: number;
  scope: SpeedScope;
  video_track_index: number;
  audio_track_index: number;
  original_duration_sec: number;
  new_duration_sec: number;
  time_saved_sec: number;
  retimed_video_clips: number;
  retimed_audio_clips: number;
  split_clips: number;
  scoped_to_mark_in_out: boolean;
  mark_in_sec: number | null;
  mark_out_sec: number | null;
  otio_path: string;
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

export async function fetchSpeedContext(
  videoTrackIndex = 1,
  audioTrackIndex = 1
): Promise<SpeedContextResponse> {
  const res = await fetch(
    `/api/speed/context?video_track_index=${videoTrackIndex}&audio_track_index=${audioTrackIndex}`
  );
  return handleJson<SpeedContextResponse>(res);
}

export async function previewSpeedChange(payload: {
  speed_factor: SpeedFactor;
  scope: SpeedScope;
  video_track_index: number;
  audio_track_index: number;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
  clips: SpeedClipInfo[];
}): Promise<SpeedPreviewResponse> {
  const res = await fetch("/api/speed/preview", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleJson<SpeedPreviewResponse>(res);
}

export async function applySpeedChange(payload: {
  speed_factor: SpeedFactor;
  scope: SpeedScope;
  video_track_index: number;
  audio_track_index: number;
  use_mark_in_out: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
  new_timeline_name?: string | null;
}): Promise<SpeedApplyResponse> {
  const res = await fetch("/api/speed/apply", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return handleJson<SpeedApplyResponse>(res);
}
