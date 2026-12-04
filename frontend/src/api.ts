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

export function fetchHealth(): Promise<HealthResponse> {
  return requestJson<HealthResponse>("/api/health");
}

export function analyzeSilence(body: {
  source_mode: "resolve_timeline" | "file";
  file_path: string | null;
  fps: number;
  params: SilenceParams;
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

export function transcribeCaptions(body: {
  source_mode: "resolve_timeline" | "file";
  file_path: string | null;
  model_key: WhisperModelKey;
  language: string | null;
  fps: number;
  low_power_mode?: boolean;
  chunking: ChunkingParams;
  accuracy?: AccuracyPipelineParams;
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

export function applyCaptions(body: {
  cues: CaptionCue[];
  style: CaptionStyle;
  track_index: number;
  timeline_fps: number;
}): Promise<Record<string, unknown>> {
  return requestJson<Record<string, unknown>>("/api/captions/apply", {
    method: "POST",
    body: JSON.stringify(body),
  });
}
