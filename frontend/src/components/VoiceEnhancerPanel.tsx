import { useEffect, useRef, useState } from "react";
import {
  AudioLines,
  Download,
  Mic,
  Play,
  Plus,
  Send,
  Sliders,
  Sparkles,
  Square,
  Trash2,
  Upload,
  Volume2,
  Wand2,
} from "lucide-react";
import {
  extractVoiceSource,
  fetchVoicePresets,
  getVoiceAudioUrl,
  processVoiceMastering,
  uploadVoiceFile,
  type EqBand,
  type VoiceEnhanceSettings,
  type VoicePresetId,
  type VoicePresetInfo,
  type VoiceProcessResponse,
  type VoiceSourceResponse,
} from "../voiceApi";

interface VoiceEnhancerPanelProps {
  sourceMode: "resolve_timeline" | "file";
  filePath: string;
  fps: number;
  bridgeConnected: boolean;
  busyLabel: string | null;
  onBusyChange: (label: string | null) => void;
  onError: (msg: string | null) => void;
  onSuccess: (msg: string | null) => void;
  onRefreshHealth: () => void;
}

const DEFAULT_VOICE_SETTINGS: VoiceEnhanceSettings = {
  preset: "studio_5k_mic",
  denoise_enabled: true,
  denoise_strength_db: 12.0,
  denoise_floor_db: -35.0,
  noise_gate_enabled: true,
  noise_gate_threshold_db: -44.0,
  highpass_hz: 85.0,
  bass_gain_db: 3.5,
  mud_cut_db: -3.5,
  mid_gain_db: 0.5,
  presence_gain_db: 3.5,
  treble_gain_db: 2.5,
  custom_bands: [],
  deesser_enabled: true,
  deesser_amount: 0.35,
  compressor_enabled: true,
  compressor_threshold_db: -20.0,
  compressor_ratio: 3.0,
  normalize_enabled: true,
  target_lufs: -14.0,
  true_peak_db: -1.0,
};

function fmtDb(val: number): string {
  return `${val > 0 ? "+" : ""}${val.toFixed(1)} dB`;
}

export function VoiceEnhancerPanel({
  sourceMode,
  filePath,
  fps,
  bridgeConnected,
  busyLabel,
  onBusyChange,
  onError,
  onSuccess,
  onRefreshHealth,
}: VoiceEnhancerPanelProps) {
  const [presets, setPresets] = useState<VoicePresetInfo[]>([]);
  const [settings, setSettings] = useState<VoiceEnhanceSettings>(DEFAULT_VOICE_SETTINGS);
  const [source, setSource] = useState<VoiceSourceResponse | null>(null);
  const [result, setResult] = useState<VoiceProcessResponse | null>(null);
  const [cacheBust, setCacheBust] = useState<number>(Date.now());

  // Source track & Resolve export controls
  const [sourceAudioTrack, setSourceAudioTrack] = useState<number>(1);
  const [detectedAudioTracks, setDetectedAudioTracks] = useState<number>(6);
  const [trackIndex, setTrackIndex] = useState<number>(2);
  const [muteOriginalTrack, setMuteOriginalTrack] = useState<boolean>(true);
  const [replaceExisting, setReplaceExisting] = useState<boolean>(true);

  // A/B Audio Player
  const [auditionMode, setAuditionMode] = useState<"enhanced" | "raw">("enhanced");
  const [isPlaying, setIsPlaying] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    fetchVoicePresets()
      .then((list) => setPresets(list))
      .catch(() => {
        // Fallback silently to default settings if offline
      });
  }, []);

  const updateSetting = <K extends keyof VoiceEnhanceSettings>(
    key: K,
    val: VoiceEnhanceSettings[K]
  ) => {
    setSettings((prev) => ({ ...prev, preset: "custom", [key]: val }));
  };

  const applyPreset = (presetId: VoicePresetId) => {
    const found = presets.find((p) => p.id === presetId);
    if (found) {
      setSettings({ ...found.settings, custom_bands: [...found.settings.custom_bands] });
    } else if (presetId === "eq_only_manual_noise") {
      setSettings((prev) => ({
        ...prev,
        preset: "eq_only_manual_noise",
        denoise_enabled: false,
        noise_gate_enabled: false,
      }));
    }
  };

  const addCustomBand = () => {
    setSettings((prev) => ({
      ...prev,
      preset: "custom",
      custom_bands: [...prev.custom_bands, { freq_hz: 2400, gain_db: 2.0, q: 1.5 }],
    }));
  };

  const updateCustomBand = (idx: number, patch: Partial<EqBand>) => {
    setSettings((prev) => ({
      ...prev,
      preset: "custom",
      custom_bands: prev.custom_bands.map((b, i) => (i === idx ? { ...b, ...patch } : b)),
    }));
  };

  const removeCustomBand = (idx: number) => {
    setSettings((prev) => ({
      ...prev,
      preset: "custom",
      custom_bands: prev.custom_bands.filter((_, i) => i !== idx),
    }));
  };

  const handleUploadFile = async (file: File) => {
    onError(null);
    onSuccess(null);
    onBusyChange(`Decoding "${file.name}" to 48 kHz WAV & measuring loudness...`);
    try {
      const res = await uploadVoiceFile(file);
      setSource(res);
      setResult(null);
      setCacheBust(Date.now());
      onSuccess(
        `Loaded "${res.filename}" (${res.metrics.duration_sec.toFixed(1)}s · ${res.metrics.integrated_lufs.toFixed(1)} LUFS). Pick a preset or tweak EQ, then click Enhance Voice.`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleSourceTrackChange = (nextTrack: number) => {
    setSourceAudioTrack(nextTrack);
    if (trackIndex === nextTrack) {
      setTrackIndex(Math.min(12, nextTrack + 1));
    }
  };

  const handleLoadFromSource = async () => {
    onError(null);
    onSuccess(null);
    onBusyChange(
      sourceMode === "resolve_timeline"
        ? `Pulling ALL clips from Resolve Audio Track A${sourceAudioTrack} and syncing timeline...`
        : "Extracting 48 kHz dialogue WAV from local file..."
    );
    try {
      const res = await extractVoiceSource({
        source_mode: sourceMode,
        file_path: sourceMode === "file" ? filePath.trim() : null,
        source_audio_track: sourceAudioTrack,
      });
      setSource(res);
      setResult(null);
      setCacheBust(Date.now());
      if (res.audio_track_count && res.audio_track_count > detectedAudioTracks) {
        setDetectedAudioTracks(Math.min(12, res.audio_track_count));
      }
      const clipNote =
        res.clip_count && res.clip_count > 1 ? ` · ${res.clip_count} clips stitched` : "";
      onSuccess(
        `Loaded "${res.filename}" (${res.metrics.duration_sec.toFixed(1)}s${clipNote} · ${res.metrics.integrated_lufs.toFixed(1)} LUFS).`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
      onRefreshHealth();
    }
  };

  const handleProcess = async (dispatchToResolve: boolean) => {
    if (!source) return;
    onError(null);
    onSuccess(null);
    onBusyChange(
      dispatchToResolve
        ? `Mastering studio voice & placing onto Resolve Track A${trackIndex}...`
        : "Running studio EQ, sharpening, compression & EBU R128 loudness normalization..."
    );
    try {
      const activeSourceTrack = source.source_audio_track ?? sourceAudioTrack;
      const res = await processVoiceMastering({
        job_id: source.job_id,
        raw_wav_path: source.raw_wav_path,
        settings,
        timeline_fps: fps,
        timeline_start_frame: 0,
        source_audio_track: activeSourceTrack,
        track_index: trackIndex,
        bin_name: "SilenceCut_Voice",
        replace_existing: replaceExisting,
        mute_original_track: muteOriginalTrack,
        dispatch_to_resolve: dispatchToResolve,
      });
      setResult(res);
      setCacheBust(Date.now());
      setAuditionMode("enhanced");
      if (dispatchToResolve) {
        onSuccess(
          `Enhanced voice (${res.after_metrics.integrated_lufs.toFixed(1)} LUFS, 48 kHz/24-bit) placed on Resolve Track A${trackIndex}${muteOriginalTrack ? ` (Track A${activeSourceTrack} muted non-destructively)` : ""}.`
        );
      } else {
        onSuccess(
          `Mastered voice ready: ${res.before_metrics.integrated_lufs.toFixed(1)} LUFS → ${res.after_metrics.integrated_lufs.toFixed(1)} LUFS · Peak ${res.after_metrics.peak_dbfs.toFixed(1)} dBFS. Toggle Original vs Enhanced below to audition!`
        );
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
      onRefreshHealth();
    }
  };

  const togglePlay = () => {
    const el = audioRef.current;
    if (!el) return;
    if (isPlaying) {
      el.pause();
      setIsPlaying(false);
    } else {
      el.play().then(() => setIsPlaying(true)).catch(() => setIsPlaying(false));
    }
  };

  const activeAudioUrl = source
    ? getVoiceAudioUrl(
        source.job_id,
        auditionMode === "enhanced" && result ? "enhanced" : "raw",
        cacheBust
      )
    : null;

  const activePeaks =
    auditionMode === "enhanced" && result
      ? result.after_peaks
      : source?.waveform_peaks ?? [];

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      {/* Left Controls Column */}
      <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-5">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <Mic className="h-4 w-4 text-amber-400" />
            <h2 className="text-sm font-semibold text-white">Studio Voice Mastering</h2>
          </div>
          <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
            48 kHz · 24-bit WAV
          </span>
        </div>

        {/* Source Track Selector & Loader */}
        <div className="space-y-2">
          {sourceMode === "resolve_timeline" && (
            <label className="flex items-center justify-between gap-2 rounded-lg border border-zinc-800 bg-zinc-950/70 px-3 py-2 text-xs">
              <span className="text-zinc-300">Voiceover Source Track (pulls all clips)</span>
              <select
                value={sourceAudioTrack}
                onChange={(e) => handleSourceTrackChange(Number(e.target.value))}
                className="rounded border border-zinc-700 bg-zinc-900 px-2 py-1 font-mono text-amber-300"
              >
                {Array.from({ length: Math.max(6, detectedAudioTracks) }, (_, i) => i + 1).map(
                  (tr) => (
                    <option key={tr} value={tr}>
                      Track A{tr}
                    </option>
                  )
                )}
              </select>
            </label>
          )}
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              disabled={Boolean(busyLabel)}
              onClick={handleLoadFromSource}
              className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-amber-500/40 bg-amber-500/15 px-3 py-2 text-xs font-semibold text-amber-200 hover:bg-amber-500/25 disabled:opacity-50"
            >
              <AudioLines className="h-3.5 w-3.5" />
              {sourceMode === "resolve_timeline"
                ? `Pull All Clips (A${sourceAudioTrack})`
                : "Load Local File"}
            </button>
            <button
              type="button"
              disabled={Boolean(busyLabel)}
              onClick={() => fileInputRef.current?.click()}
              className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-xs font-medium text-zinc-200 hover:bg-zinc-800 disabled:opacity-50"
            >
              <Upload className="h-3.5 w-3.5" />
              Upload Voice / Video
            </button>
            <input
              ref={fileInputRef}
              type="file"
              accept=".wav,.mp3,.m4a,.flac,.ogg,.aac,.mp4,.mov,.mkv"
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) handleUploadFile(f);
                e.target.value = "";
              }}
            />
          </div>
        </div>

        {/* Studio Mic Presets */}
        <div className="space-y-1.5 border-t border-zinc-800/80 pt-3">
          <div className="text-xs font-medium text-zinc-400">One-Click Mic Presets</div>
          <div className="grid grid-cols-2 gap-1.5 text-xs">
            {(presets.length > 0
              ? presets
              : [
                  { id: "studio_5k_mic" as VoicePresetId, label: "₹5,000 Studio Mic", description: "" },
                  { id: "crisp_youtube" as VoicePresetId, label: "Crisp YouTube", description: "" },
                  { id: "warm_podcast" as VoicePresetId, label: "Warm Podcast", description: "" },
                  { id: "phone_rescue" as VoicePresetId, label: "Phone / Laptop Rescue", description: "" },
                  {
                    id: "eq_only_manual_noise" as VoicePresetId,
                    label: "Manual Noise (EQ + Norm)",
                    description: "",
                  },
                ]
            ).map((p) => (
              <button
                key={p.id}
                type="button"
                title={p.description}
                onClick={() => applyPreset(p.id)}
                className={`rounded-lg border px-2.5 py-2 text-left text-[11px] font-medium transition ${
                  settings.preset === p.id
                    ? "border-amber-400 bg-amber-500/15 text-amber-200"
                    : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                }`}
              >
                {p.label}
              </button>
            ))}
          </div>
        </div>

        {/* Noise Removal Section (with Manual Noise Bypass) */}
        <div className="space-y-2.5 rounded-xl border border-zinc-800 bg-zinc-950/60 p-3 text-xs">
          <div className="flex items-center justify-between">
            <span className="font-semibold text-zinc-200">Noise Removal</span>
            <span className="text-[10px] text-zinc-400">
              {settings.denoise_enabled ? "Automatic AI/FFT" : "Manual (Bypassed)"}
            </span>
          </div>
          <label className="flex items-center gap-2 text-zinc-300">
            <input
              type="checkbox"
              checked={settings.denoise_enabled}
              onChange={(e) => updateSetting("denoise_enabled", e.target.checked)}
              className="rounded border-zinc-700 bg-zinc-950"
            />
            Auto Spectral Noise Reduction (turn off to do noise manually)
          </label>
          {settings.denoise_enabled && (
            <label className="block space-y-1">
              <div className="flex justify-between text-zinc-300">
                <span>Denoise Strength</span>
                <span className="font-mono text-amber-400">
                  {settings.denoise_strength_db.toFixed(0)} dB
                </span>
              </div>
              <input
                type="range"
                min={2}
                max={24}
                step={1}
                value={settings.denoise_strength_db}
                onChange={(e) => updateSetting("denoise_strength_db", Number(e.target.value))}
                className="w-full"
              />
            </label>
          )}
          <label className="flex items-center gap-2 text-zinc-300">
            <input
              type="checkbox"
              checked={settings.noise_gate_enabled}
              onChange={(e) => updateSetting("noise_gate_enabled", e.target.checked)}
              className="rounded border-zinc-700 bg-zinc-950"
            />
            Gentle Noise Gate between sentences ({settings.noise_gate_threshold_db} dB)
          </label>
        </div>

        {/* Multi-Band Parametric Equalizer */}
        <div className="space-y-2.5 rounded-xl border border-zinc-800 bg-zinc-950/60 p-3 text-xs">
          <div className="flex items-center justify-between">
            <span className="inline-flex items-center gap-1.5 font-semibold text-zinc-200">
              <Sliders className="h-3.5 w-3.5 text-amber-400" />
              Equalizer &amp; Voice Sharpening
            </span>
          </div>

          <label className="block space-y-1">
            <div className="flex justify-between text-zinc-300">
              <span>Rumble Cut (High-Pass)</span>
              <span className="font-mono text-amber-400">{settings.highpass_hz.toFixed(0)} Hz</span>
            </div>
            <input
              type="range"
              min={0}
              max={160}
              step={5}
              value={settings.highpass_hz}
              onChange={(e) => updateSetting("highpass_hz", Number(e.target.value))}
              className="w-full"
            />
          </label>

          <label className="block space-y-1">
            <div className="flex justify-between text-zinc-300">
              <span>Bass Boost / Cut (130 Hz Warmth)</span>
              <span className="font-mono text-amber-400">{fmtDb(settings.bass_gain_db)}</span>
            </div>
            <input
              type="range"
              min={-12}
              max={12}
              step={0.5}
              value={settings.bass_gain_db}
              onChange={(e) => updateSetting("bass_gain_db", Number(e.target.value))}
              className="w-full"
            />
          </label>

          <label className="block space-y-1">
            <div className="flex justify-between text-zinc-300">
              <span>Boxy Mud Cut (320 Hz Laptop Fix)</span>
              <span className="font-mono text-sky-400">{fmtDb(settings.mud_cut_db)}</span>
            </div>
            <input
              type="range"
              min={-12}
              max={6}
              step={0.5}
              value={settings.mud_cut_db}
              onChange={(e) => updateSetting("mud_cut_db", Number(e.target.value))}
              className="w-full"
            />
          </label>

          <label className="block space-y-1">
            <div className="flex justify-between text-zinc-300">
              <span>Mid Body (1.2 kHz)</span>
              <span className="font-mono text-amber-400">{fmtDb(settings.mid_gain_db)}</span>
            </div>
            <input
              type="range"
              min={-12}
              max={12}
              step={0.5}
              value={settings.mid_gain_db}
              onChange={(e) => updateSetting("mid_gain_db", Number(e.target.value))}
              className="w-full"
            />
          </label>

          <label className="block space-y-1">
            <div className="flex justify-between text-zinc-300">
              <span>Voice Sharpen / Presence (3.5 kHz)</span>
              <span className="font-mono text-emerald-400">
                {fmtDb(settings.presence_gain_db)}
              </span>
            </div>
            <input
              type="range"
              min={-12}
              max={12}
              step={0.5}
              value={settings.presence_gain_db}
              onChange={(e) => updateSetting("presence_gain_db", Number(e.target.value))}
              className="w-full"
            />
          </label>

          <label className="block space-y-1">
            <div className="flex justify-between text-zinc-300">
              <span>Treble Boost / Treble Cut (9 kHz Air)</span>
              <span className="font-mono text-amber-400">{fmtDb(settings.treble_gain_db)}</span>
            </div>
            <input
              type="range"
              min={-12}
              max={12}
              step={0.5}
              value={settings.treble_gain_db}
              onChange={(e) => updateSetting("treble_gain_db", Number(e.target.value))}
              className="w-full"
            />
          </label>

          {/* Custom Parametric Point Boosts */}
          <div className="space-y-2 border-t border-zinc-800/80 pt-2">
            <div className="flex items-center justify-between">
              <span className="text-[11px] font-medium text-zinc-300">
                Custom Point Boosts ({settings.custom_bands.length})
              </span>
              <button
                type="button"
                onClick={addCustomBand}
                className="inline-flex items-center gap-1 rounded border border-zinc-700 bg-zinc-900 px-2 py-0.5 text-[10px] font-medium text-zinc-200 hover:bg-zinc-800"
              >
                <Plus className="h-3 w-3" /> Add EQ Point
              </button>
            </div>
            {settings.custom_bands.map((band, idx) => (
              <div
                key={idx}
                className="grid grid-cols-12 items-center gap-1.5 rounded-lg border border-zinc-800 bg-zinc-900/70 p-2"
              >
                <label className="col-span-4 space-y-0.5">
                  <span className="text-[10px] text-zinc-400">Freq (Hz)</span>
                  <input
                    type="number"
                    min={40}
                    max={16000}
                    step={50}
                    value={band.freq_hz}
                    onChange={(e) =>
                      updateCustomBand(idx, { freq_hz: Number(e.target.value) || 1000 })
                    }
                    className="w-full rounded border border-zinc-700 bg-zinc-950 px-1.5 py-1 text-[11px] text-white"
                  />
                </label>
                <label className="col-span-4 space-y-0.5">
                  <span className="text-[10px] text-zinc-400">Gain (dB)</span>
                  <input
                    type="number"
                    min={-12}
                    max={12}
                    step={0.5}
                    value={band.gain_db}
                    onChange={(e) => updateCustomBand(idx, { gain_db: Number(e.target.value) })}
                    className="w-full rounded border border-zinc-700 bg-zinc-950 px-1.5 py-1 text-[11px] text-white"
                  />
                </label>
                <label className="col-span-3 space-y-0.5">
                  <span className="text-[10px] text-zinc-400">Q</span>
                  <input
                    type="number"
                    min={0.5}
                    max={8}
                    step={0.1}
                    value={band.q}
                    onChange={(e) => updateCustomBand(idx, { q: Number(e.target.value) || 1.4 })}
                    className="w-full rounded border border-zinc-700 bg-zinc-950 px-1.5 py-1 text-[11px] text-white"
                  />
                </label>
                <button
                  type="button"
                  onClick={() => removeCustomBand(idx)}
                  className="col-span-1 mt-3 flex justify-center text-zinc-500 hover:text-red-400"
                  title="Remove EQ point"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
              </div>
            ))}
          </div>
        </div>

        {/* Dynamics & Loudness Normalization */}
        <div className="space-y-2 rounded-xl border border-zinc-800 bg-zinc-950/60 p-3 text-xs">
          <div className="font-semibold text-zinc-200">Dynamics &amp; Normalization</div>
          <label className="flex items-center gap-2 text-zinc-300">
            <input
              type="checkbox"
              checked={settings.deesser_enabled}
              onChange={(e) => updateSetting("deesser_enabled", e.target.checked)}
              className="rounded border-zinc-700 bg-zinc-950"
            />
            De-Esser (tame harsh &ldquo;s&rdquo;/&ldquo;sh&rdquo; sibilance)
          </label>
          <label className="flex items-center gap-2 text-zinc-300">
            <input
              type="checkbox"
              checked={settings.compressor_enabled}
              onChange={(e) => updateSetting("compressor_enabled", e.target.checked)}
              className="rounded border-zinc-700 bg-zinc-950"
            />
            Vocal Compressor ({settings.compressor_ratio.toFixed(1)}:1 @{" "}
            {settings.compressor_threshold_db} dB)
          </label>
          <label className="flex items-center gap-2 text-zinc-300">
            <input
              type="checkbox"
              checked={settings.normalize_enabled}
              onChange={(e) => updateSetting("normalize_enabled", e.target.checked)}
              className="rounded border-zinc-700 bg-zinc-950"
            />
            EBU R128 Loudness Normalization
          </label>
          {settings.normalize_enabled && (
            <label className="block space-y-1 pt-1">
              <div className="flex justify-between text-zinc-300">
                <span>Target Loudness (YouTube = -14 LUFS)</span>
                <span className="font-mono text-emerald-400">
                  {settings.target_lufs.toFixed(1)} LUFS
                </span>
              </div>
              <input
                type="range"
                min={-20}
                max={-10}
                step={0.5}
                value={settings.target_lufs}
                onChange={(e) => updateSetting("target_lufs", Number(e.target.value))}
                className="w-full"
              />
            </label>
          )}
        </div>

        <button
          type="button"
          disabled={!source || Boolean(busyLabel)}
          onClick={() => handleProcess(false)}
          className="flex w-full items-center justify-center gap-2 rounded-lg bg-amber-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 transition hover:bg-amber-400 disabled:opacity-40"
        >
          <Wand2 className="h-4 w-4" />
          Enhance &amp; Audition Voice
        </button>
      </section>

      {/* Right Preview, Before/After Telemetry & Resolve Export Column */}
      <section className="space-y-4 lg:col-span-7">
        {/* A/B Waveform & Audition Card */}
        <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-white">
                {source ? source.filename : "No voiceover loaded yet"}
              </h3>
              <p className="text-xs text-zinc-400">
                {source
                  ? `${source.metrics.duration_sec.toFixed(1)}s · Instant A/B comparison`
                  : "Pull from your active Resolve timeline or upload a voiceover recording."}
              </p>
            </div>
            {source && (
              <div className="flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => {
                    setAuditionMode("raw");
                    setIsPlaying(false);
                  }}
                  className={`rounded-lg border px-3 py-1.5 text-xs font-medium transition ${
                    auditionMode === "raw"
                      ? "border-zinc-500 bg-zinc-800 text-white"
                      : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200"
                  }`}
                >
                  Original Mic
                </button>
                <button
                  type="button"
                  disabled={!result}
                  onClick={() => {
                    setAuditionMode("enhanced");
                    setIsPlaying(false);
                  }}
                  className={`inline-flex items-center gap-1 rounded-lg border px-3 py-1.5 text-xs font-semibold transition disabled:opacity-40 ${
                    auditionMode === "enhanced" && result
                      ? "border-emerald-400 bg-emerald-500/20 text-emerald-200"
                      : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200"
                  }`}
                >
                  <Sparkles className="h-3 w-3" /> Studio Enhanced
                </button>
              </div>
            )}
          </div>

          {/* Lightweight Peak Waveform Bar Display */}
          <div className="flex h-28 items-center gap-[2px] overflow-hidden rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2">
            {activePeaks.length === 0 ? (
              <div className="flex w-full items-center justify-center text-xs text-zinc-600">
                Waveform preview will appear here after loading audio
              </div>
            ) : (
              activePeaks.slice(0, 120).map((pk, idx) => (
                <div
                  key={idx}
                  className={`flex-1 rounded-full transition-all ${
                    auditionMode === "enhanced" && result
                      ? "bg-emerald-400/80"
                      : "bg-amber-400/70"
                  }`}
                  style={{ height: `${Math.max(6, Math.min(100, Math.round(pk * 100)))}%` }}
                />
              ))
            )}
          </div>

          {/* Browser Audio Controls */}
          {activeAudioUrl && (
            <div className="flex items-center gap-3">
              <button
                type="button"
                onClick={togglePlay}
                className="inline-flex items-center gap-1.5 rounded-lg bg-zinc-800 px-3 py-1.5 text-xs font-medium text-white hover:bg-zinc-700"
              >
                {isPlaying ? <Square className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
                {isPlaying ? "Stop" : `Play ${auditionMode === "enhanced" && result ? "Enhanced" : "Original"}`}
              </button>
              <audio
                ref={audioRef}
                key={activeAudioUrl}
                src={activeAudioUrl}
                controls
                onEnded={() => setIsPlaying(false)}
                onPlay={() => setIsPlaying(true)}
                onPause={() => setIsPlaying(false)}
                className="h-8 flex-1"
              />
              {result && (
                <a
                  href={getVoiceAudioUrl(result.job_id, "enhanced", cacheBust)}
                  download="SilenceCut_Voice_Enhanced.wav"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-1.5 text-xs font-medium text-zinc-200 hover:bg-zinc-800"
                >
                  <Download className="h-3.5 w-3.5" />
                  WAV
                </a>
              )}
            </div>
          )}
        </div>

        {/* Before / After Audio Telemetry */}
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
            <div className="text-[11px] text-zinc-400">Loudness (LUFS)</div>
            <div className="mt-1 font-mono text-sm font-semibold text-white">
              {source ? `${source.metrics.integrated_lufs.toFixed(1)}` : "--"}
              {result && (
                <span className="text-emerald-400">
                  {" "}
                  → {result.after_metrics.integrated_lufs.toFixed(1)}
                </span>
              )}
            </div>
          </div>
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
            <div className="text-[11px] text-zinc-400">RMS Level</div>
            <div className="mt-1 font-mono text-sm font-semibold text-white">
              {source ? `${source.metrics.rms_dbfs.toFixed(1)} dB` : "--"}
              {result && (
                <span className="text-emerald-400">
                  {" "}
                  → {result.after_metrics.rms_dbfs.toFixed(1)}
                </span>
              )}
            </div>
          </div>
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
            <div className="text-[11px] text-zinc-400">True Peak</div>
            <div className="mt-1 font-mono text-sm font-semibold text-white">
              {source ? `${source.metrics.peak_dbfs.toFixed(1)} dB` : "--"}
              {result && (
                <span className="text-amber-300">
                  {" "}
                  → {result.after_metrics.peak_dbfs.toFixed(1)}
                </span>
              )}
            </div>
          </div>
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
            <div className="text-[11px] text-zinc-400">Room Noise Floor</div>
            <div className="mt-1 font-mono text-sm font-semibold text-white">
              {source ? `${source.metrics.noise_floor_dbfs.toFixed(1)} dB` : "--"}
              {result && (
                <span className="text-sky-300">
                  {" "}
                  → {result.after_metrics.noise_floor_dbfs.toFixed(1)}
                </span>
              )}
            </div>
          </div>
        </div>

        {/* DaVinci Resolve Export Card */}
        <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="flex items-center justify-between">
            <span className="inline-flex items-center gap-2 text-sm font-semibold text-white">
              <Volume2 className="h-4 w-4 text-emerald-400" />
              Send Mastered Voice to DaVinci Resolve
            </span>
            <span className="text-xs text-zinc-400">Non-destructive track placement</span>
          </div>

          <div className="flex flex-wrap items-center gap-4 text-xs text-zinc-300">
            <label className="flex items-center gap-1.5">
              Target Track:
              <select
                value={trackIndex}
                onChange={(e) => setTrackIndex(Number(e.target.value))}
                className="rounded border border-zinc-700 bg-zinc-950 px-2 py-1 text-zinc-200"
              >
                <option value={2}>A2</option>
                <option value={3}>A3</option>
                <option value={4}>A4</option>
                <option value={5}>A5</option>
                <option value={6}>A6</option>
              </select>
            </label>
            <label className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={muteOriginalTrack}
                onChange={(e) => setMuteOriginalTrack(e.target.checked)}
                className="rounded border-zinc-700 bg-zinc-950"
              />
              Mute original Track A{source?.source_audio_track ?? sourceAudioTrack}
            </label>
            <label className="flex items-center gap-1.5">
              <input
                type="checkbox"
                checked={replaceExisting}
                onChange={(e) => setReplaceExisting(e.target.checked)}
                className="rounded border-zinc-700 bg-zinc-950"
              />
              Replace previous enhanced clip
            </label>
          </div>

          <button
            type="button"
            disabled={!source || !bridgeConnected || Boolean(busyLabel)}
            onClick={() => handleProcess(true)}
            className="inline-flex w-full items-center justify-center gap-2 rounded-lg bg-emerald-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 hover:bg-emerald-400 disabled:opacity-40"
          >
            <Send className="h-4 w-4" />
            {bridgeConnected
              ? `Apply Studio Voice to Resolve Track A${trackIndex}`
              : "Connect Resolve Bridge (Workspace → Scripts → SilenceCut) to Apply"}
          </button>
        </div>

        {/* Active DSP Filter Chain Debug View */}
        {result && (
          <div className="rounded-xl border border-zinc-800/80 bg-zinc-950/60 p-3 text-[11px] text-zinc-400">
            <div className="mb-1 font-semibold text-zinc-300">Active Mastering Chain</div>
            <code className="block break-all font-mono text-[10px] text-zinc-400">
              {result.filter_chain}
            </code>
          </div>
        )}
      </section>
    </div>
  );
}
