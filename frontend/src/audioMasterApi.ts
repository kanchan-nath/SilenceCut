export type AudioRole =
  | "voiceover"
  | "script_sfx"
  | "broll_sfx"
  | "icon_sfx"
  | "bgm"
  | "ambience"
  | "ignore";

export type AudioMasterPresetId =
  | "youtube_punchy"
  | "shorts_energetic"
  | "cinematic_story"
  | "podcast_clean"
  | "custom";

export type AudioMasterOutputMode =
  | "in_place_duplicated_timeline"
  | "per_role_stems"
  | "single_master";

export interface AudioMasterPresetInfo {
  id: AudioMasterPresetId;
  name: string;
  description: string;
  voiceover_target_lufs: number;
  script_sfx_rel_db: number;
  icon_sfx_rel_db: number;
  broll_sfx_rel_db: number;
  ambience_rel_db: number;
  bgm_rel_db: number;
  broll_sfx_duck_under_vo_db: number;
  ambience_duck_under_vo_db: number;
  bgm_duck_under_vo_db: number;
  bgm_duck_under_sfx_db: number;
  bgm_vocal_pocket_db: number;
  ceiling_dbfs: number;
}

export interface AudioMasterMixSettings {
  preset: AudioMasterPresetId;
  use_measured_vo_anchor: boolean;
  keep_vo_untouched: boolean;
  voiceover_target_lufs: number;
  script_sfx_rel_db: number;
  icon_sfx_rel_db: number;
  broll_sfx_rel_db: number;
  ambience_rel_db: number;
  bgm_rel_db: number;
  broll_sfx_duck_under_vo_db: number;
  ambience_duck_under_vo_db: number;
  bgm_duck_under_vo_db: number;
  bgm_duck_under_sfx_db: number;
  bgm_vocal_pocket_db: number;
  duck_attack_ms: number;
  duck_release_ms: number;
  max_clip_boost_db: number;
  max_clip_cut_db: number;
  ceiling_dbfs: number;
}

export interface AudioMasterClipInfo {
  clip_id: string;
  track_index: number;
  clip_index: number;
  name: string;
  file_path: string;
  tl_start: number;
  tl_end: number;
  tl_start_frame: number;
  tl_end_frame: number;
  duration_sec: number;
  src_start_frame: number;
  src_end_frame: number;
  clip_fps: number;
  enabled: boolean;
  measured: boolean;
  is_transient: boolean;
  raw_lufs: number;
  raw_peak_dbfs: number;
  role: AudioRole;
  target_lufs: number;
  auto_gain_db: number;
  user_trim_db: number;
  final_gain_db: number;
  predicted_lufs: number;
  predicted_peak_dbfs: number;
  peak_limited: boolean;
  keep_untouched: boolean;
  skip: boolean;
  note: string;
}

export interface AudioMasterTrackInfo {
  track_index: number;
  track_name: string;
  enabled: boolean;
  role: AudioRole;
  detected_role: AudioRole;
  detection_reason: string;
  clip_count: number;
  avg_raw_lufs: number;
  min_raw_lufs: number;
  max_raw_lufs: number;
  clips: AudioMasterClipInfo[];
}

export interface AudioMasterScanResponse {
  project_name: string;
  timeline_name: string;
  timeline_fps: number;
  timeline_duration_sec: number;
  audio_track_count: number;
  total_clips: number;
  measured_clips: number;
  vo_anchor_lufs: number | null;
  tracks: AudioMasterTrackInfo[];
  settings: AudioMasterMixSettings;
}

export interface AudioMasterClipArtifact {
  clip_id: string;
  track_index: number;
  clip_index: number;
  role: AudioRole;
  name: string;
  filename: string;
  file_path: string;
  tl_start: number;
  tl_end: number;
  tl_start_frame: number;
  tl_end_frame: number;
  duration_sec: number;
  final_gain_db: number;
  ducking_applied: boolean;
  max_duck_db: number;
}

export interface AudioMasterStemArtifact {
  role: AudioRole;
  label: string;
  filename: string;
  file_path: string;
  audio_url: string;
  clip_count: number;
  target_lufs: number;
  measured_lufs: number;
  peak_dbfs: number;
  ducking_applied: boolean;
  max_duck_db: number;
}

export interface AudioMasterRenderResponse {
  job_id: string;
  project_name: string;
  timeline_name: string;
  timeline_duration_sec: number;
  vo_anchor_lufs: number;
  total_clips_leveled: number;
  rendered_clips: AudioMasterClipArtifact[];
  stems: AudioMasterStemArtifact[];
  final_mix: AudioMasterStemArtifact;
  tracks: AudioMasterTrackInfo[];
  settings: AudioMasterMixSettings;
}

export interface AudioMasterApplyResponse {
  ok: boolean;
  output_mode: AudioMasterOutputMode;
  source_timeline_name: string;
  timeline_name: string;
  duplicated_timeline: boolean;
  replaced_clips: number;
  failed_clips: number;
  untouched_tracks: number[];
  placed_tracks: Array<{
    role: string;
    label: string;
    track_index: number;
    file_path?: string;
    replaced_clips?: number;
  }>;
  muted_source_tracks: number[];
  removed_previous: number;
}

async function parseResponse<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (body?.detail) detail = String(body.detail);
    } catch {
      // ignore non-JSON body
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export async function fetchAudioMasterPresets(): Promise<AudioMasterPresetInfo[]> {
  const res = await fetch("/api/audio-master/presets");
  return parseResponse<AudioMasterPresetInfo[]>(res);
}

export async function scanAudioMasterTimeline(
  settings: AudioMasterMixSettings,
  includeDisabledTracks = true,
  range?: { use_mark_in_out?: boolean; mark_in_sec?: number | null; mark_out_sec?: number | null }
): Promise<AudioMasterScanResponse> {
  const res = await fetch("/api/audio-master/scan", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      settings,
      include_disabled_tracks: includeDisabledTracks,
      ...(range ?? {}),
    }),
  });
  return parseResponse<AudioMasterScanResponse>(res);
}

export async function renderAudioMasterMix(payload: {
  project_name: string;
  timeline_name: string;
  timeline_fps: number;
  timeline_duration_sec: number;
  vo_anchor_lufs: number | null;
  tracks: AudioMasterTrackInfo[];
  settings: AudioMasterMixSettings;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}): Promise<AudioMasterRenderResponse> {
  const res = await fetch("/api/audio-master/render", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseResponse<AudioMasterRenderResponse>(res);
}

export async function applyAudioMasterMix(payload: {
  job_id: string;
  output_mode: AudioMasterOutputMode;
  duplicate_timeline: boolean;
  new_timeline_suffix: string;
  mute_source_tracks: boolean;
  replace_existing: boolean;
  source_track_indices: number[];
  rendered_clips: AudioMasterClipArtifact[];
  stems: AudioMasterStemArtifact[];
  final_mix: AudioMasterStemArtifact | null;
  timeline_fps: number;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}): Promise<AudioMasterApplyResponse> {
  const res = await fetch("/api/audio-master/apply", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return parseResponse<AudioMasterApplyResponse>(res);
}
