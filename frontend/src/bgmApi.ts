/** Standalone API client & types for Phase 6 (Tab 4) Auto-BGM & AI Scene Director. */

export type BgmPreset =
  | "clean_commentary"
  | "dynamic_youtube"
  | "high_energy_shorts"
  | "flat_lofi";

export type BgmSectionKind = "non_peak" | "build" | "peak" | "outro";
export type BgmAnchorKind = "hook" | "sfx_hit" | "broll_gap" | "manual_peak";

export type BgmMood =
  | "hook_tension"
  | "curious_pluck"
  | "tech_explain_minimal"
  | "build_momentum"
  | "reveal_lift"
  | "dramatic_pause"
  | "warm_outro";

export type BgmBackendId =
  | "procedural_bed"
  | "stem_library"
  | "stable_audio_3_small"
  | "acestep_mlx";

export type BgmTransitionKind =
  | "fade_in"
  | "crossfade"
  | "fade_out"
  | "hard_cut"
  | "silence_cut"
  | "swell";

export interface BgmSection {
  index: number;
  kind: BgmSectionKind;
  start_sec: number;
  end_sec: number;
  avg_energy: number;
  bar_start: number;
  bar_end: number;
}

export interface BgmUploadResponse {
  job_id: string;
  bgm_id: string;
  filename: string;
  raw_wav_path: string;
  duration_sec: number;
  sample_rate: number;
  bpm: number;
  beats_sec: number[];
  bars_sec: number[];
  energy_curve: number[];
  energy_hop_sec: number;
  sections: BgmSection[];
  peak_ratio: number;
}

export interface BgmMixSettings {
  preset: BgmPreset;
  base_level_db: number;
  duck_depth_db: number;
  duck_attack_ms: number;
  duck_release_ms: number;
  duck_lookahead_ms: number;
  min_swell_gap_ms?: number;
  chunk_leveling_enabled: boolean;
  chunk_sec: number;
  vocal_pocket_eq: boolean;
  vocal_pocket_db: number;
  sfx_duck_enabled: boolean;
  sfx_duck_db: number;
  peak_sync_enabled: boolean;
  intro_fade_sec: number;
  outro_fade_sec: number;
}

export interface BgmAnchorInput {
  timestamp_sec: number;
  kind: BgmAnchorKind;
  label?: string;
  priority?: number;
}

export interface BgmArrangementSegment {
  index: number;
  source_start_sec: number;
  source_end_sec: number;
  timeline_start_sec: number;
  timeline_end_sec: number;
  section_kind: BgmSectionKind;
  crossfade_ms: number;
  reason: string;
}

export interface BgmSyncAnchor {
  timeline_sec: number;
  bgm_source_sec: number;
  anchor_kind: BgmAnchorKind;
  label: string;
  error_ms: number;
}

export interface BgmTimelineMarker {
  timestamp_sec: number;
  frame_offset: number;
  color: string;
  name: string;
  note: string;
}

export interface BgmPlanRequest {
  job_id: string;
  bgm_id: string;
  raw_wav_path: string;
  timeline_duration_sec: number;
  speech_intervals: Array<{ start_sec: number; end_sec: number }>;
  sfx_timestamps_sec: number[];
  manual_anchors: BgmAnchorInput[];
  settings: BgmMixSettings;
  timeline_fps: number;
  timeline_start_frame: number;
  clamp_to_timeline?: boolean;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}

export interface BgmPlanResponse {
  job_id: string;
  bgm_id: string;
  bpm: number;
  timeline_duration_sec: number;
  segments: BgmArrangementSegment[];
  sync_anchors: BgmSyncAnchor[];
  energy_curve_timeline: number[];
  duck_gain_db_curve: number[];
  curve_hop_sec: number;
  markers: BgmTimelineMarker[];
}

export interface BgmRenderRequest {
  job_id: string;
  bgm_id: string;
  raw_wav_path: string;
  timeline_duration_sec: number;
  segments: BgmArrangementSegment[];
  speech_intervals: Array<{ start_sec: number; end_sec: number }>;
  sfx_timestamps_sec: number[];
  dialogue_wav_path?: string | null;
  dialogue_lufs?: number | null;
  settings: BgmMixSettings;
  timeline_fps: number;
  timeline_start_frame: number;
  track_index: number;
  bin_name?: string;
  replace_existing: boolean;
  add_markers: boolean;
  markers: BgmTimelineMarker[];
  clamp_to_timeline?: boolean;
  build_preview_mix: boolean;
  dispatch_to_resolve: boolean;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}

export interface BgmRenderResponse {
  job_id: string;
  bgm_id: string;
  dialogue_lufs: number;
  bgm_lufs: number;
  rendered_bgm_path: string;
  preview_mix_path?: string | null;
  duration_sec: number;
  resolve_payload: Record<string, unknown>;
  dispatched: boolean;
  bridge_result?: Record<string, unknown> | null;
}

export interface BgmSceneCue {
  id: string;
  index: number;
  label: string;
  mood: BgmMood;
  start_sec: number;
  end_sec: number;
  energy: number;
  bpm: number;
  musical_key: string;
  prompt: string;
  transition_in: BgmTransitionKind;
  transition_out: BgmTransitionKind;
  crossfade_ms: number;
  seed: number;
  audio_path?: string | null;
}

export interface BgmSilenceDrop {
  start_sec: number;
  end_sec: number;
  fade_out_ms: number;
  fade_in_ms: number;
  reason: string;
}

export interface BgmCueSheet {
  version: string;
  video_title: string;
  timeline_duration_sec: number;
  global_bpm: number;
  global_key: string;
  preset: BgmPreset;
  scenes: BgmSceneCue[];
  silence_drops: BgmSilenceDrop[];
}

export interface BgmEngineInfo {
  id: BgmBackendId;
  name: string;
  available: boolean;
  cost: string;
  license: string;
  ram_gb: number;
  speed_hint: string;
  setup_hint: string;
  track_count?: number | null;
  library_dir?: string | null;
  server_running?: boolean | null;
  server_url?: string | null;
}

export interface BgmEnginesResponse {
  engines: BgmEngineInfo[];
  recommended_default: BgmBackendId;
}

export interface BgmDirectRequest {
  job_id?: string | null;
  srt_text?: string;
  script_text?: string;
  cue_sheet_json?: string | null;
  timeline_duration_sec?: number | null;
  video_title?: string;
  preset?: BgmPreset;
  use_local_llm?: boolean;
  clamp_to_timeline?: boolean;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}

export interface BgmDirectResponse {
  job_id: string;
  cue_sheet: BgmCueSheet;
  source: "imported_json" | "srt_director" | "local_llm";
}

export interface BgmGenerateSceneRequest {
  job_id: string;
  scene: BgmSceneCue;
  backend: BgmBackendId;
  allow_fallback?: boolean;
}

export interface BgmGenerateSceneResponse {
  job_id: string;
  scene_id: string;
  backend_used: string;
  requested_backend: string;
  fallback_used: boolean;
  audio_path: string;
  audio_url: string;
  duration_sec: number;
  cached: boolean;
}

export interface BgmMultiCueRenderRequest {
  job_id: string;
  cue_sheet: BgmCueSheet;
  backend: BgmBackendId;
  allow_fallback?: boolean;
  speech_intervals: Array<{ start_sec: number; end_sec: number }>;
  sfx_timestamps_sec: number[];
  dialogue_wav_path?: string | null;
  dialogue_lufs?: number | null;
  settings: BgmMixSettings;
  timeline_fps: number;
  timeline_start_frame: number;
  track_index: number;
  bin_name?: string;
  replace_existing: boolean;
  add_markers: boolean;
  clamp_to_timeline?: boolean;
  build_preview_mix: boolean;
  dispatch_to_resolve: boolean;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}

export interface BgmMultiCueRenderResponse {
  job_id: string;
  backend_used: string;
  dialogue_lufs: number;
  bgm_lufs: number;
  rendered_bgm_path: string;
  preview_mix_path?: string | null;
  duration_sec: number;
  scenes_rendered: number;
  silence_drops_applied: number;
  markers: BgmTimelineMarker[];
  resolve_payload: Record<string, unknown>;
  dispatched: boolean;
  bridge_result?: Record<string, unknown> | null;
}

async function parseResponse<T>(res: Response): Promise<T> {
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

export async function uploadBgmTrack(file: File, jobId?: string): Promise<BgmUploadResponse> {
  const form = new FormData();
  form.append("file", file);
  if (jobId) form.append("job_id", jobId);
  const res = await fetch("/api/bgm/upload", {
    method: "POST",
    body: form,
  });
  return parseResponse<BgmUploadResponse>(res);
}

export async function generateBgmPlan(body: BgmPlanRequest): Promise<BgmPlanResponse> {
  const res = await fetch("/api/bgm/plan", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return parseResponse<BgmPlanResponse>(res);
}

export async function renderAndApplyBgm(body: BgmRenderRequest): Promise<BgmRenderResponse> {
  const res = await fetch("/api/bgm/render", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return parseResponse<BgmRenderResponse>(res);
}

export async function fetchBgmEngines(): Promise<BgmEnginesResponse> {
  const res = await fetch("/api/bgm/engines");
  return parseResponse<BgmEnginesResponse>(res);
}

export async function directBgmCueSheet(body: BgmDirectRequest): Promise<BgmDirectResponse> {
  const res = await fetch("/api/bgm/direct", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return parseResponse<BgmDirectResponse>(res);
}

export async function generateBgmSceneAudio(
  body: BgmGenerateSceneRequest
): Promise<BgmGenerateSceneResponse> {
  const res = await fetch("/api/bgm/generate-scene", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return parseResponse<BgmGenerateSceneResponse>(res);
}

export async function renderMulticueBgm(
  body: BgmMultiCueRenderRequest
): Promise<BgmMultiCueRenderResponse> {
  const res = await fetch("/api/bgm/render-multicue", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return parseResponse<BgmMultiCueRenderResponse>(res);
}

export function getBgmAudioUrl(
  jobId: string,
  kind: "raw" | "arranged_bgm" | "preview_mix",
  cacheBust?: number
): string {
  const suffix = cacheBust ? `?t=${cacheBust}` : "";
  return `/api/bgm/audio/${encodeURIComponent(jobId)}/${kind}${suffix}`;
}
