export type AutoImageMatchMethod =
  | "exact_filename"
  | "slug"
  | "index_prefix"
  | "order_fallback"
  | "manual"
  | "unmatched";

export type GreenScreenMode = "prekey_png" | "resolve_deltakeyer" | "off";

export interface AutoImageClipEntry {
  id: number;
  title: string;
  filename: string;
  start_sec: number;
  end_sec: number | null;
  duration_sec: number | null;
  start_srt: string;
  end_srt: string;
  mode: string;
  style: string;
  anim_preset: string;
  spoken_cue: string;
  prompt: string;
}

export interface AutoImageManifestParseResponse {
  detected_format: string;
  project_format: string | null;
  chroma_key_hex: string | null;
  total_clips: number;
  clips: AutoImageClipEntry[];
  warnings: string[];
}

export interface AutoImageUploadManifestResponse {
  filename: string;
  raw_json: string;
  manifest: AutoImageManifestParseResponse;
}

export interface AutoImageAsset {
  filename: string;
  stem: string;
  file_path: string;
  file_size_kb: number;
  width: number;
  height: number;
}

export interface AutoImageFolderScanResponse {
  folder_path: string;
  source_type: "local_folder" | "uploaded_batch";
  total_images: number;
  images: AutoImageAsset[];
  warnings: string[];
}

export interface AutoImagePickFolderResponse {
  cancelled: boolean;
  scan: AutoImageFolderScanResponse | null;
}

export interface AutoImageMatchedItem {
  clip: AutoImageClipEntry;
  image: AutoImageAsset | null;
  match_method: AutoImageMatchMethod;
  effective_duration_sec: number;
  capped_at_max: boolean;
  clamped_for_overlap: boolean;
  warning: string | null;
}

export interface AutoImageMatchResponse {
  total_clips: number;
  matched_count: number;
  unmatched_count: number;
  items: AutoImageMatchedItem[];
  warnings: string[];
}

export interface AutoImageApplyClip {
  id: number;
  title: string;
  file_path: string;
  start_sec: number;
  duration_sec: number;
  mode: string;
  style: string;
  anim_preset: string;
  spoken_cue: string;
}

export interface AutoImageApplyRequest {
  clips: AutoImageApplyClip[];
  bin_name: string;
  video_track_index: number;
  timeline_fps: number;
  add_markers: boolean;
  replace_existing: boolean;
  green_screen_mode: GreenScreenMode;
  chroma_key_hex: string;
  key_similarity: number;
  key_blend: number;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}

export interface AutoImageApplyResponse {
  dispatched: boolean;
  requested_clips: number;
  green_screen_mode: GreenScreenMode;
  prekeyed_count: number;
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

export function parseAutoImagesManifest(rawJson: string): Promise<AutoImageManifestParseResponse> {
  return requestJson<AutoImageManifestParseResponse>("/api/auto-images/parse-manifest", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ raw_json: rawJson }),
  });
}

export async function uploadAutoImagesManifestFile(
  file: File
): Promise<AutoImageUploadManifestResponse> {
  const form = new FormData();
  form.append("file", file);
  return requestJson<AutoImageUploadManifestResponse>("/api/auto-images/upload-manifest", {
    method: "POST",
    body: form,
  });
}

export function scanAutoImagesFolder(folderPath: string): Promise<AutoImageFolderScanResponse> {
  return requestJson<AutoImageFolderScanResponse>("/api/auto-images/scan-folder", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ folder_path: folderPath }),
  });
}

export function pickAutoImagesFolder(): Promise<AutoImagePickFolderResponse> {
  return requestJson<AutoImagePickFolderResponse>("/api/auto-images/pick-folder", {
    method: "POST",
  });
}

export async function uploadAutoImagesFiles(files: File[]): Promise<AutoImageFolderScanResponse> {
  const form = new FormData();
  for (const file of files) {
    form.append("files", file);
  }
  return requestJson<AutoImageFolderScanResponse>("/api/auto-images/upload-images", {
    method: "POST",
    body: form,
  });
}

export function matchAutoImagesPlan(payload: {
  clips: AutoImageClipEntry[];
  images: AutoImageAsset[];
  allow_order_fallback: boolean;
  max_duration_sec: number;
  prevent_overlap: boolean;
  manual_overrides: Record<string, string>;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}): Promise<AutoImageMatchResponse> {
  return requestJson<AutoImageMatchResponse>("/api/auto-images/match", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function applyAutoImagesToResolve(
  payload: AutoImageApplyRequest
): Promise<AutoImageApplyResponse> {
  return requestJson<AutoImageApplyResponse>("/api/auto-images/apply", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
}

export function buildAutoImagePreviewUrl(
  filePath: string,
  opts?: {
    keyed?: boolean;
    chromaKeyHex?: string;
    similarity?: number;
    blend?: number;
  }
): string {
  const params = new URLSearchParams({ path: filePath });
  if (opts?.keyed) {
    params.set("keyed", "true");
    if (opts.chromaKeyHex) params.set("chroma_key_hex", opts.chromaKeyHex);
    if (opts.similarity !== undefined) params.set("similarity", String(opts.similarity));
    if (opts.blend !== undefined) params.set("blend", String(opts.blend));
  }
  return `/api/auto-images/image-preview?${params.toString()}`;
}
