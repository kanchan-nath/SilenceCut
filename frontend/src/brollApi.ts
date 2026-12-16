export type BrollMatchMethod =
  | "exact_filename"
  | "slug"
  | "index_prefix"
  | "order_fallback"
  | "manual"
  | "unmatched";

export type BrollAudioMode = "include_sfx" | "video_only";

export interface BrollClipEntry {
  id: number;
  title: string;
  filename: string;
  start_sec: number;
  end_sec: number | null;
  duration_sec: number | null;
  start_srt: string;
  end_srt: string;
  style: string;
  spoken_cue: string;
  prompt: string;
  sfx_enabled: boolean;
  music_allowed: boolean;
}

export interface BrollManifestParseResponse {
  detected_format: string;
  project_format: string | null;
  audio_policy: string | null;
  total_clips: number;
  clips: BrollClipEntry[];
  warnings: string[];
}

export interface BrollUploadManifestResponse {
  filename: string;
  raw_json: string;
  manifest: BrollManifestParseResponse;
}

export interface BrollVideoAsset {
  filename: string;
  stem: string;
  file_path: string;
  file_size_mb: number;
  duration_sec: number;
  fps: number;
  width: number;
  height: number;
  has_audio: boolean;
}

export interface BrollFolderScanResponse {
  folder_path: string;
  source_type: "local_folder" | "uploaded_batch";
  total_videos: number;
  videos: BrollVideoAsset[];
  warnings: string[];
}

export interface BrollPickFolderResponse {
  cancelled: boolean;
  scan: BrollFolderScanResponse | null;
}

export interface BrollMatchedItem {
  clip: BrollClipEntry;
  video: BrollVideoAsset | null;
  match_method: BrollMatchMethod;
  effective_duration_sec: number | null;
  trimmed_to_window: boolean;
  clamped_for_overlap: boolean;
  warning: string | null;
}

export interface BrollMatchResponse {
  total_clips: number;
  matched_count: number;
  unmatched_count: number;
  items: BrollMatchedItem[];
  warnings: string[];
}

export interface BrollApplyClip {
  id: number;
  title: string;
  file_path: string;
  start_sec: number;
  target_duration_sec: number | null;
  source_duration_sec: number;
  source_fps: number;
  has_audio: boolean;
  style: string;
  spoken_cue: string;
}

export interface BrollApplyRequest {
  clips: BrollApplyClip[];
  bin_name: string;
  video_track_index: number;
  audio_track_index: number;
  audio_mode: BrollAudioMode;
  timeline_fps: number;
  add_markers: boolean;
  replace_existing: boolean;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}

export interface BrollApplyResponse {
  dispatched: boolean;
  requested_clips: number;
  resolve_payload: Record<string, unknown>;
  bridge_result: Record<string, unknown> | null;
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init);
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const data = (await res.json()) as { detail?: string };
      if (data.detail) detail = data.detail;
    } catch {
      // ignore non-json error body
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export function parseBrollManifest(rawJson: string): Promise<BrollManifestParseResponse> {
  return requestJson<BrollManifestParseResponse>("/api/broll/parse-manifest", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ raw_json: rawJson }),
  });
}

export async function uploadBrollManifestFile(file: File): Promise<BrollUploadManifestResponse> {
  const form = new FormData();
  form.append("file", file);
  return requestJson<BrollUploadManifestResponse>("/api/broll/upload-manifest", {
    method: "POST",
    body: form,
  });
}

export function scanBrollFolder(folderPath: string): Promise<BrollFolderScanResponse> {
  return requestJson<BrollFolderScanResponse>("/api/broll/scan-folder", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ folder_path: folderPath }),
  });
}

export function pickBrollFolder(): Promise<BrollPickFolderResponse> {
  return requestJson<BrollPickFolderResponse>("/api/broll/pick-folder", {
    method: "POST",
  });
}

export async function uploadBrollVideos(files: File[]): Promise<BrollFolderScanResponse> {
  const form = new FormData();
  for (const file of files) {
    form.append("files", file);
  }
  return requestJson<BrollFolderScanResponse>("/api/broll/upload-videos", {
    method: "POST",
    body: form,
  });
}

export function matchBrollPlan(payload: {
  clips: BrollClipEntry[];
  videos: BrollVideoAsset[];
  allow_order_fallback: boolean;
  trim_to_end: boolean;
  prevent_overlap: boolean;
  manual_overrides: Record<string, string>;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}): Promise<BrollMatchResponse> {
  return requestJson<BrollMatchResponse>("/api/broll/match", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function applyBrollToResolve(payload: BrollApplyRequest): Promise<BrollApplyResponse> {
  return requestJson<BrollApplyResponse>("/api/broll/apply", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function buildBrollPreviewUrl(filePath: string): string {
  return `/api/broll/video-preview?path=${encodeURIComponent(filePath)}`;
}
