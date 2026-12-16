export interface SystemHealth {
  available_ram_mb: number;
  total_ram_mb: number;
  min_required_ram_mb: number;
  memory_ok: boolean;
  temp_free_gb: number;
  temp_root: string;
  media_root?: string;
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
  version_updated_at?: string;
  version_summary?: string;
  busy: boolean;
  system: SystemHealth;
  bridge: BridgeStatus;
  whisper_models: Record<string, string>;
  proofread_model?: string;
  mlx_lm_available?: boolean;
  default_glossary?: string[];
}

export type SilenceMode = "vad_fast" | "shorts_ai";
export type SilencePreset = "custom" | "shorts_tight" | "balanced" | "podcast";
export type WhisperModelKey = "tiny" | "base" | "small" | "large-v3-turbo-q4";

export interface SilenceParams {
  mode: SilenceMode;
  preset: SilencePreset;
  noise_floor_db: number;
  auto_noise_floor: boolean;
  vad_threshold: number;
  min_silence_ms: number;
  min_speech_ms: number;
  margin_before_ms: number;
  margin_after_ms: number;
  crossfade_frames: number;
  suppress_breaths: boolean;
  prevent_margin_merge: boolean;
  preserve_emotional_beats: boolean;
  emotional_beat_ms: number;
  remove_fillers: boolean;
  asr_model_key: WhisperModelKey;
  language: string | null;
}

export interface PauseDecision {
  index: number;
  start_sec: number;
  end_sec: number;
  duration_sec: number;
  action: "cut" | "emotional_beat" | "breath_cut" | "filler_cut";
  kept_beat_ms: number;
  reason: string;
  before_text: string;
  after_text: string;
  emotion_score: number;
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
  mode_used: string;
  fallback_reason?: string | null;
  effective_noise_floor_db: number;
  pause_decisions: PauseDecision[];
  emotional_beats_count: number;
  breaths_removed_count: number;
  fillers_removed_count: number;
  words: WordTiming[];
}

export type CorrectionSource = "none" | "glossary" | "script_snap" | "ai_proofread" | "user";

export interface WordTiming {
  text: string;
  start_ms: number;
  end_ms: number;
  confidence: number;
  original_text?: string | null;
  corrected_by?: CorrectionSource;
  suggestions?: string[];
}

export interface WordCorrection {
  word_index: number;
  start_ms: number;
  end_ms: number;
  original_text: string;
  corrected_text: string;
  source: "glossary" | "script_snap" | "ai_proofread";
  confidence_before: number;
  reason: string;
}

export interface AccuracyPipelineParams {
  speech_clarity_filter: boolean;
  topic: string | null;
  glossary: string[];
  reference_script: string | null;
  enable_ai_proofread: boolean;
  low_confidence_threshold: number;
}

export interface AccuracyPipelineReport {
  clarity_filter_applied: boolean;
  initial_prompt_used?: string | null;
  glossary_fixes: number;
  script_snap_fixes: number;
  ai_proofread_fixes: number;
  ai_proofread_used: boolean;
  ai_proofread_model?: string | null;
  ai_proofread_note?: string | null;
  low_confidence_count: number;
  corrections: WordCorrection[];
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
  voice_sync_smoothing: boolean;
  sync_offset_ms: number;
}

export interface CaptionSyncStats {
  avg_wpm: number;
  min_word_ms: number;
  max_word_ms: number;
  repaired_words_count: number;
  sync_score: number;
}

export type CaptionPreset =
  | "hormozi_pop"
  | "clean_box"
  | "minimal_glow"
  | "word_reveal"
  | "center_punch";

export type CaptionSfxStyle = "soft_pop" | "bubble_pop" | "crisp_tick" | "whoosh_pop";

export interface SelectiveSrtParseResponse {
  cues: CaptionCue[];
  words: WordTiming[];
  total_cues: number;
  total_words: number;
  span_start_ms: number;
  span_end_ms: number;
  warnings: string[];
}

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
  sync_stats?: CaptionSyncStats;
  accuracy_report?: AccuracyPipelineReport;
  warning?: string | null;
  single_pass_stitched?: boolean;
  clips_stitched?: number;
  low_power_mode?: boolean;
}

export interface CaptionProofreadResponse {
  words: WordTiming[];
  cues: CaptionCue[];
  sync_stats?: CaptionSyncStats;
  accuracy_report: AccuracyPipelineReport;
}

export interface CaptionRechunkResponse {
  cues: CaptionCue[];
  sync_stats?: CaptionSyncStats;
}
