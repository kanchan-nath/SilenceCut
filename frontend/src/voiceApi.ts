/** Standalone API client & types for Tab 5 (Voice Enhancer / Audacity Studio Suite). */

export type VoicePresetId =
  | "studio_5k_mic"
  | "crisp_youtube"
  | "warm_podcast"
  | "phone_rescue"
  | "eq_only_manual_noise"
  | "custom";

export interface EqBand {
  freq_hz: number;
  gain_db: number;
  q: number;
}

export interface VoiceEnhanceSettings {
  preset: VoicePresetId;

  // Repair & Cleanup (Audacity Clip Fix, Click Removal, Hum Notch)
  declip_enabled: boolean;
  declick_enabled: boolean;
  declick_threshold: number;
  hum_notch_hz: 0 | 50 | 60;

  // Noise reduction (toggle off for manual noise workflow)
  denoise_enabled: boolean;
  denoise_strength_db: number;
  denoise_floor_db: number;
  noise_gate_enabled: boolean;
  noise_gate_threshold_db: number;
  noise_gate_attack_ms: number;
  noise_gate_release_ms: number;
  noise_gate_range_db: number;

  // Multi-band Equalizer & 10-Band Graphic EQ
  highpass_hz: number;
  lowpass_hz: number;
  bass_gain_db: number;
  mud_cut_db: number;
  mid_gain_db: number;
  presence_gain_db: number;
  treble_gain_db: number;
  graphic_eq_10: Record<string, number>;
  custom_bands: EqBand[];

  // Sibilance & Dynamics
  speech_leveler_enabled: boolean;
  speech_leveler_expansion: number;
  deesser_enabled: boolean;
  deesser_amount: number;
  compressor_enabled: boolean;
  compressor_threshold_db: number;
  compressor_ratio: number;
  compressor_attack_ms: number;
  compressor_release_ms: number;
  compressor_knee_db: number;
  compressor_makeup_db: number;
  multiband_enabled: boolean;

  // Polish & Ambience
  studio_reverb_amount: number;
  fade_in_sec: number;
  fade_out_sec: number;

  // Loudness Normalization & Limiter
  normalize_enabled: boolean;
  limiter_enabled: boolean;
  target_lufs: number;
  true_peak_db: number;
}

export interface AudioMetrics {
  duration_sec: number;
  integrated_lufs: number;
  rms_dbfs: number;
  peak_dbfs: number;
  noise_floor_dbfs: number;
  sample_rate: number;
  bit_depth: number;
}

export interface VoiceDiagnosticProfile {
  duration_sec: number;
  sample_rate: number;
  fundamental_hz: number;
  rms_dbfs: number;
  peak_dbfs: number;
  noise_floor_dbfs: number;
  snr_db: number;
  crest_factor_db: number;
  clipped_sample_count: number;
  click_spike_count: number;
  detected_hum_hz: number;
  hum_prominence_db: number;
  mud_ratio_db: number;
  nasal_ratio_db: number;
  presence_ratio_db: number;
  sibilance_ratio_db: number;
  air_ratio_db: number;
  summary: string;
}

export interface VoiceAutoProfileResponse {
  profile: VoiceDiagnosticProfile;
  recommended_settings: VoiceEnhanceSettings;
  applied_fixes: string[];
}

export interface VoicePresetInfo {
  id: VoicePresetId;
  label: string;
  description: string;
  settings: VoiceEnhanceSettings;
}

export interface VoiceSourceResponse {
  job_id: string;
  filename: string;
  raw_wav_path: string;
  metrics: AudioMetrics;
  waveform_peaks: number[];
  clip_count?: number;
  source_audio_track?: number | null;
  audio_track_count?: number | null;
}

export interface VoiceProcessRequest {
  job_id: string;
  raw_wav_path: string;
  settings: VoiceEnhanceSettings;
  auto_master?: boolean;
  timeline_fps: number;
  timeline_start_frame: number;
  source_audio_track: number;
  track_index: number;
  bin_name?: string;
  replace_existing: boolean;
  mute_original_track: boolean;
  dispatch_to_resolve: boolean;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}

export interface VoiceProcessResponse {
  job_id: string;
  output_wav_path: string;
  duration_sec: number;
  sample_rate: number;
  bit_depth: number;
  filter_chain: string;
  before_metrics: AudioMetrics;
  after_metrics: AudioMetrics;
  before_peaks: number[];
  after_peaks: number[];
  resolve_payload: Record<string, unknown>;
  dispatched: boolean;
  bridge_result?: Record<string, unknown> | null;
  auto_profile?: VoiceDiagnosticProfile | null;
  applied_fixes?: string[];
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

export async function fetchVoicePresets(): Promise<VoicePresetInfo[]> {
  const res = await fetch("/api/voice/presets");
  return parseResponse<VoicePresetInfo[]>(res);
}

export async function uploadVoiceFile(file: File, jobId?: string): Promise<VoiceSourceResponse> {
  const form = new FormData();
  form.append("file", file);
  if (jobId) form.append("job_id", jobId);
  const res = await fetch("/api/voice/upload", {
    method: "POST",
    body: form,
  });
  return parseResponse<VoiceSourceResponse>(res);
}

export async function extractVoiceSource(body: {
  source_mode: "resolve_timeline" | "file";
  file_path?: string | null;
  job_id?: string | null;
  source_audio_track?: number;
  use_mark_in_out?: boolean;
  mark_in_sec?: number | null;
  mark_out_sec?: number | null;
}): Promise<VoiceSourceResponse> {
  const res = await fetch("/api/voice/extract-source", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return parseResponse<VoiceSourceResponse>(res);
}

export async function autoProfileVoice(body: {
  raw_wav_path: string;
  base_preset?: VoicePresetId;
}): Promise<VoiceAutoProfileResponse> {
  const res = await fetch("/api/voice/auto-profile", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return parseResponse<VoiceAutoProfileResponse>(res);
}

export async function processVoiceMastering(
  body: VoiceProcessRequest
): Promise<VoiceProcessResponse> {
  const res = await fetch("/api/voice/process", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return parseResponse<VoiceProcessResponse>(res);
}

export function getVoiceAudioUrl(
  jobId: string,
  kind: "raw" | "enhanced",
  cacheBust?: number
): string {
  const suffix = cacheBust ? `?t=${cacheBust}` : "";
  return `/api/voice/audio/${encodeURIComponent(jobId)}/${kind}${suffix}`;
}
