/** Standalone API client & types for Phase 5 Auto-SFX (isolated from Tab 1 & Tab 2). */

export type SfxCategory = "whoosh" | "pop" | "click" | "riser" | "hit" | "ui" | "ambient";
export type SfxSyncMode = "start" | "peak";
export type SfxDensity = "subtle" | "balanced" | "energetic";
export type SfxPlannerProvider = "heuristic" | "gemini" | "ollama";

export interface SfxAsset {
  id: string;
  name: string;
  category: SfxCategory;
  source_path: string;
  cached_wav_path: string;
  sync_mode: SfxSyncMode;
  duration_ms: number;
  trimmed_start_ms: number;
  trimmed_end_ms: number;
  peak_offset_ms: number;
  integrated_lufs: number;
  peak_dbfs: number;
  tags: string[];
}

export interface SfxCatalogResponse {
  library_dir: string;
  cache_dir: string;
  total_assets: number;
  by_category: Record<string, number>;
  assets: SfxAsset[];
}

export type VisualCueKind =
  | "scene_cut"
  | "motion_peak"
  | "ui_popup"
  | "impact_flash"
  | "zoom_motion";

export interface VisualCue {
  timestamp_sec: number;
  score: number;
  kind: VisualCueKind;
  suggested_category?: SfxCategory;
  reason?: string;
  source_timestamp_sec?: number | null;
}

export interface VisualCuesResponse {
  file_path: string;
  total_cues: number;
  remapped_to_timeline?: boolean;
  by_kind?: Record<string, number>;
  cues: VisualCue[];
}

export interface SfxCue {
  id: string;
  timestamp_sec: number;
  category: SfxCategory;
  asset_id: string;
  asset_name: string;
  cached_wav_path: string;
  reason: string;
  sync_mode: SfxSyncMode;
  peak_offset_ms: number;
  duration_ms: number;
  overlap_speech: boolean;
  target_gain_db: number;
  track_index: number;
  record_frame: number;
  rendered_wav_path?: string | null;
}

export interface SfxPlanRequest {
  words: Array<{ word: string; start_sec: number; end_sec: number }>;
  visual_cues: VisualCue[];
  speech_intervals: Array<{ start_sec: number; end_sec: number }>;
  cut_boundaries_sec: number[];
  script_text: string | null;
  timeline_fps: number;
  timeline_start_frame: number;
  dialogue_lufs: number;
  density: SfxDensity;
  global_gain_offset_db: number;
  provider: SfxPlannerProvider;
  model: string | null;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}

export interface SfxPlanResponse {
  provider_used: string;
  dialogue_lufs: number;
  catalog_count: number;
  total_cues: number;
  cues: SfxCue[];
}

export interface SfxRenderResponse {
  job_id: string;
  dialogue_lufs: number;
  output_dir: string;
  rendered_count: number;
  cues: SfxCue[];
  resolve_payload: Record<string, unknown>;
  dispatched: boolean;
  bridge_result?: Record<string, unknown> | null;
}

async function sfxRequest<T>(url: string, options?: RequestInit): Promise<T> {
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

export function fetchSfxCatalog(): Promise<SfxCatalogResponse> {
  return sfxRequest<SfxCatalogResponse>("/api/sfx/catalog");
}

export function reindexSfxCatalog(force = false): Promise<SfxCatalogResponse> {
  return sfxRequest<SfxCatalogResponse>(`/api/sfx/reindex?force=${force ? "true" : "false"}`, {
    method: "POST",
  });
}

export function detectVisualCues(body: {
  file_path: string;
  scene_threshold?: number;
  min_gap_sec?: number;
  sample_fps?: number;
  kept_segments?: Array<{ start_sec: number; end_sec: number }>;
}): Promise<VisualCuesResponse> {
  return sfxRequest<VisualCuesResponse>("/api/sfx/visual-cues", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function generateSfxPlan(body: SfxPlanRequest): Promise<SfxPlanResponse> {
  return sfxRequest<SfxPlanResponse>("/api/sfx/plan", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function renderAndApplySfx(body: {
  job_id: string;
  cues: SfxCue[];
  dialogue_wav_path?: string | null;
  dialogue_lufs?: number | null;
  timeline_fps: number;
  global_gain_offset_db: number;
  bin_name?: string;
  dispatch_to_resolve: boolean;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}): Promise<SfxRenderResponse> {
  return sfxRequest<SfxRenderResponse>("/api/sfx/render", {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export interface ResolveSfxContextResponse {
  timeline_name: string;
  timeline_fps: number;
  timeline_start_frame?: number;
  clip_count: number;
  cut_boundaries_sec: number[];
  speech_intervals: Array<{ start_sec: number; end_sec: number }>;
  file_paths: string[];
  has_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}

export function fetchResolveSfxContext(
  trackIndex = 1,
  range?: { use_mark_in_out?: boolean; mark_in_sec?: number | null; mark_out_sec?: number | null }
): Promise<ResolveSfxContextResponse> {
  const params = new URLSearchParams({ track_index: String(trackIndex) });
  if (range?.use_mark_in_out) {
    params.set("use_mark_in_out", "true");
    if (range.mark_in_sec != null) params.set("mark_in_sec", String(range.mark_in_sec));
    if (range.mark_out_sec != null) params.set("mark_out_sec", String(range.mark_out_sec));
  }
  return sfxRequest<ResolveSfxContextResponse>(`/api/sfx/resolve-context?${params.toString()}`, {
    method: "POST",
  });
}
