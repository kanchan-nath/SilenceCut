import type {
  AccuracyPipelineParams,
  CaptionCue,
  CaptionProofreadResponse,
  CaptionRechunkResponse,
  CaptionStyle,
  CaptionTranscribeResponse,
  ChunkingParams,
  HealthResponse,
  KeptSegment,
  SilenceAnalyzeResponse,
  SilenceParams,
  WhisperModelKey,
  WordTiming,
} from "./types";

async function requestJson<T>(url: string, options?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const text = await res.text();
  let data: unknown = {};
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = { detail: text };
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

export async function fetchHealth(timeoutMs = 4000): Promise<HealthResponse> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => {
    controller.abort(new DOMException("Health check timed out", "TimeoutError"));
  }, timeoutMs);
  try {
    return await requestJson<HealthResponse>("/api/health", {
      signal: controller.signal,
    });
  } finally {
    window.clearTimeout(timer);
  }
}

export interface ResolveMarkInOutResponse {
  connected: boolean;
  timeline_name: string;
  timeline_fps: number;
  has_mark_in_out: boolean;
  mark_in_sec: number | null;
  mark_out_sec: number | null;
  video_track_count: number;
  audio_track_count: number;
}

export function fetchResolveMarkInOut(): Promise<ResolveMarkInOutResponse> {
  return requestJson<ResolveMarkInOutResponse>("/api/resolve/mark-in-out");
}

export function analyzeSilence(body: {
  source_mode: "resolve_timeline" | "file";
  file_path: string | null;
  fps: number;
  params: SilenceParams;
  track_index?: number;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
  preserve_outside_range?: boolean;
}): Promise<SilenceAnalyzeResponse> {
  return requestJson<SilenceAnalyzeResponse>("/api/silence/analyze", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function applySilenceCuts(body: {
  new_timeline_name: string | null;
  timeline_fps: number;
  kept_segments: KeptSegment[];
  crossfade_frames: number;
}): Promise<Record<string, unknown>> {
  return requestJson<Record<string, unknown>>("/api/silence/apply", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export interface CloseGapsResponse {
  status: string;
  project_name: string;
  timeline_name: string;
  timeline_fps: number;
  clips_total: number;
  stacked_clips: number;
  gaps_found: number;
  removed_gap_frames: number;
  removed_gap_sec: number;
  already_clean: boolean;
  project_saved?: boolean;
}

export function closeTimelineGaps(body?: {
  video_track_index?: number;
  audio_track_index?: number;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}): Promise<CloseGapsResponse> {
  return requestJson<CloseGapsResponse>("/api/silence/close-gaps", {
    method: "POST",
    body: JSON.stringify(body ?? {}),
  });
}

export function transcribeCaptions(body: {
  source_mode: "resolve_timeline" | "file";
  file_path: string | null;
  model_key: WhisperModelKey;
  language: string | null;
  fps: number;
  low_power_mode?: boolean;
  chunking: ChunkingParams;
  accuracy?: AccuracyPipelineParams;
  audio_track_index?: number;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}): Promise<CaptionTranscribeResponse> {
  return requestJson<CaptionTranscribeResponse>("/api/captions/transcribe", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function proofreadCaptions(body: {
  words: WordTiming[];
  chunking: ChunkingParams;
  accuracy: AccuracyPipelineParams;
}): Promise<CaptionProofreadResponse> {
  return requestJson<CaptionProofreadResponse>("/api/captions/proofread", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function rechunkCaptions(body: {
  words: WordTiming[];
  chunking: ChunkingParams;
}): Promise<CaptionRechunkResponse> {
  return requestJson<CaptionRechunkResponse>("/api/captions/rechunk", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function parseSelectiveSrt(body: {
  srt_text: string;
  sync_offset_ms?: number;
  min_cue_ms?: number;
}): Promise<import("./types").SelectiveSrtParseResponse> {
  return requestJson<import("./types").SelectiveSrtParseResponse>(
    "/api/captions/parse-selective-srt",
    {
      method: "POST",
      body: JSON.stringify(body),
    }
  );
}

export function applyCaptions(body: {
  cues: CaptionCue[];
  style: CaptionStyle;
  track_index: number;
  timeline_fps: number;
  enable_pop_sfx?: boolean;
  sfx_track_index?: number;
  sfx_style?: import("./types").CaptionSfxStyle;
  sfx_volume_db?: number;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}): Promise<Record<string, unknown>> {
  return requestJson<Record<string, unknown>>("/api/captions/apply", {
    method: "POST",
    body: JSON.stringify(body),
  });
}
