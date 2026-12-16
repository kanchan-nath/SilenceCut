/** API client for Tab 8 (Audio Effects — Clip & Region Creative Fairlight-Style FX). */

export type AudioFxId =
  | "telephone"
  | "vintage_radio"
  | "muffled_underwater"
  | "echo_slapback"
  | "cinematic_reverb"
  | "pitch_shift"
  | "megaphone"
  | "digital_glitch"
  | "lofi_tape";

export type AudioFxSourceMode = "resolve_clips" | "resolve_range" | "file";

export interface AudioFxStep {
  effect_id: AudioFxId;
  enabled: boolean;
  intensity: number;
  mix: number;
  delay_ms: number;
  decay: number;
  semitones: number;
  cutoff_hz: number;
}

export interface AudioFxPresetInfo {
  id: AudioFxId;
  label: string;
  category: string;
  description: string;
  use_case: string;
  default_step: AudioFxStep;
}

export interface AudioFxChainSettings {
  preset_id: string;
  steps: AudioFxStep[];
  fade_in_ms: number;
  fade_out_ms: number;
  output_gain_db: number;
}

export interface TimelineAudioClipInfo {
  clip_index: number;
  name: string;
  file_path: string;
  tl_start: number;
  tl_end: number;
  duration_sec: number;
  src_start_frame: number;
  src_end_frame: number;
  clip_fps: number;
}

export interface AudioFxClipsResponse {
  connected: boolean;
  timeline_name: string;
  timeline_fps: number;
  track_index: number;
  audio_track_count: number;
  clips: TimelineAudioClipInfo[];
}

export interface AudioFxProcessRequest {
  job_id?: string | null;
  source_mode: AudioFxSourceMode;
  file_path?: string | null;
  source_audio_track: number;
  selected_clip_indices: number[];
  range_start_sec: number;
  range_end_sec: number;
  settings: AudioFxChainSettings;
  target_audio_track: number;
  bin_name: string;
  mute_original_clips: boolean;
  replace_existing: boolean;
  dispatch_to_resolve: boolean;
  timeline_fps: number;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}

export interface AudioFxRenderedClipResult {
  clip_index?: number | null;
  label: string;
  offset_sec: number;
  duration_sec: number;
  output_wav_path: string;
  preview_url: string;
  raw_preview_url: string;
  filter_chain: string;
  rms_before_db: number;
  rms_after_db: number;
}

export interface AudioFxProcessResponse {
  job_id: string;
  clips: AudioFxRenderedClipResult[];
  dispatched: boolean;
  resolve_payload?: Record<string, unknown> | null;
  bridge_result?: Record<string, unknown> | null;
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

export function fetchAudioFxPresets(): Promise<AudioFxPresetInfo[]> {
  return requestJson<AudioFxPresetInfo[]>("/api/audio-fx/presets");
}

export function fetchResolveAudioClips(
  trackIndex = 1,
  range?: { use_mark_in_out?: boolean; mark_in_sec?: number | null; mark_out_sec?: number | null }
): Promise<AudioFxClipsResponse> {
  const params = new URLSearchParams({ track_index: String(trackIndex) });
  if (range?.use_mark_in_out) {
    params.set("use_mark_in_out", "true");
    if (range.mark_in_sec != null) params.set("mark_in_sec", String(range.mark_in_sec));
    if (range.mark_out_sec != null) params.set("mark_out_sec", String(range.mark_out_sec));
  }
  return requestJson<AudioFxClipsResponse>(`/api/audio-fx/clips?${params.toString()}`);
}

export function processAudioFx(payload: AudioFxProcessRequest): Promise<AudioFxProcessResponse> {
  return requestJson<AudioFxProcessResponse>("/api/audio-fx/process", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}
