export interface SystemHealth {
  available_ram_mb: number;
  total_ram_mb: number;
  min_required_ram_mb: number;
  memory_ok: boolean;
  temp_free_gb: number;
  temp_root: string;
}

export interface BridgeStatus {
  connected: boolean;
  product?: string;
  version?: string;
  project_name?: string | null;
  timeline_name?: string | null;
  timeline_fps?: number | null;
  last_seen_sec_ago?: number | null;
}

export interface HealthResponse {
  status: string;
  service: string;
  version: string;
  busy: boolean;
  system: SystemHealth;
  bridge: BridgeStatus;
  whisper_models: Record<string, string>;
}

export interface SilenceParams {
  noise_floor_db: number;
  auto_noise_floor: boolean;
  vad_threshold: number;
  min_silence_ms: number;
  min_speech_ms: number;
  margin_before_ms: number;
  margin_after_ms: number;
  crossfade_frames: number;
}

export interface KeptSegment {
  index: number;
  clip_index: number;
  media_pool_item_id: string;
  name: string;
  file_path: string;
  start_sec: number;
  end_sec: number;
  start_frame: number;
  end_frame: number;
  clip_fps: number;
}

export interface SilenceAnalyzeResponse {
  job_id: string;
  timeline_name: string;
  duration_sec: number;
  kept_duration_sec: number;
  removed_silence_sec: number;
  fps: number;
  kept_segments: KeptSegment[];
  waveform_peaks: number[];
}

export interface WordTiming {
  text: string;
  start_ms: number;
  end_ms: number;
  confidence: number;
}

export interface CaptionCue {
  index: number;
  start_ms: number;
  end_ms: number;
  text: string;
  words: WordTiming[];
}

export interface ChunkingParams {
  max_words_per_cue: number;
  max_chars_per_cue: number;
  max_pause_gap_ms: number;
  break_on_punctuation: boolean;
}

export type CaptionPreset = "hormozi_pop" | "clean_box" | "minimal_glow";

export interface CaptionStyle {
  preset: CaptionPreset;
  font_size: number;
  base_color: string;
  highlight_color: string;
  stroke_color: string;
  stroke_width: number;
  box_enabled: boolean;
  box_color: string;
  y_percent: number;
  pop_intensity: number;
  uppercase: boolean;
}

export interface CaptionTranscribeResponse {
  job_id: string;
  timeline_name: string;
  model_key: string;
  model_repo: string;
  language: string;
  duration_sec: number;
  fps: number;
  words: WordTiming[];
  cues: CaptionCue[];
  warning?: string | null;
}
