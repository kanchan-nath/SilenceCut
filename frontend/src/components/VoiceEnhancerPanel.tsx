import { useEffect, useRef, useState } from "react";
import {
  Activity,
  AudioLines,
  Download,
  Gauge,
  Mic,
  Play,
  Plus,
  Send,
  ShieldCheck,
  Sliders,
  Sparkles,
  Square,
  Trash2,
  Upload,
  Volume2,
  Wand2,
} from "lucide-react";
import {
  autoProfileVoice,
  extractVoiceSource,
  fetchVoicePresets,
  getVoiceAudioUrl,
  processVoiceMastering,
  uploadVoiceFile,
  type EqBand,
  type VoiceDiagnosticProfile,
  type VoiceEnhanceSettings,
  type VoicePresetId,
  type VoicePresetInfo,
  type VoiceProcessResponse,
  type VoiceSourceResponse,
} from "../voiceApi";
import { GraphicEq10Band } from "./GraphicEq10Band";
import {
  DEFAULT_MARK_IN_OUT,
  MarkInOutRangeBar,
  toRangePayload,
  type MarkInOutState,
} from "./MarkInOutRangeBar";
import { useWorkflowStepBinding } from "../workflowContext";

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

type StudioRackTab = "repair" | "eq" | "dynamics" | "mastering";

const DEFAULT_VOICE_SETTINGS: VoiceEnhanceSettings = {
  preset: "studio_5k_mic",
  declip_enabled: false,
  declick_enabled: false,
  declick_threshold: 2.0,
  hum_notch_hz: 0,
  denoise_enabled: true,
  denoise_strength_db: 12.0,
  denoise_floor_db: -35.0,
  noise_gate_enabled: true,
  noise_gate_threshold_db: -44.0,
  noise_gate_attack_ms: 10.0,
  noise_gate_release_ms: 180.0,
  noise_gate_range_db: -18.4,
  highpass_hz: 85.0,
  lowpass_hz: 0.0,
  bass_gain_db: 3.5,
  mud_cut_db: -3.5,
  mid_gain_db: 0.5,
  presence_gain_db: 3.5,
  treble_gain_db: 2.5,
  graphic_eq_10: {},
  custom_bands: [],
  speech_leveler_enabled: false,
  speech_leveler_expansion: 4.0,
  deesser_enabled: true,
  deesser_amount: 0.35,
  compressor_enabled: true,
  compressor_threshold_db: -20.0,
  compressor_ratio: 3.0,
  compressor_attack_ms: 12.0,
  compressor_release_ms: 140.0,
  compressor_knee_db: 4.0,
  compressor_makeup_db: 2.0,
  multiband_enabled: false,
  studio_reverb_amount: 0.0,
  fade_in_sec: 0.0,
  fade_out_sec: 0.0,
  normalize_enabled: true,
  limiter_enabled: true,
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
  const [profile, setProfile] = useState<VoiceDiagnosticProfile | null>(null);
  const [appliedFixes, setAppliedFixes] = useState<string[]>([]);
  const [rackTab, setRackTab] = useState<StudioRackTab>("repair");
  const [cacheBust, setCacheBust] = useState<number>(Date.now());

  // Source track & Resolve export controls
  const [sourceAudioTrack, setSourceAudioTrack] = useState<number>(1);
  const [range, setRange] = useState<MarkInOutState>(DEFAULT_MARK_IN_OUT);
  const [detectedAudioTracks, setDetectedAudioTracks] = useState<number>(6);
  const [trackIndex, setTrackIndex] = useState<number>(1);
  const [muteOriginalTrack, setMuteOriginalTrack] = useState<boolean>(false);
  const [replaceExisting, setReplaceExisting] = useState<boolean>(true);

  // A/B Audio Player
  const [auditionMode, setAuditionMode] = useState<"enhanced" | "raw">("enhanced");
  const [isPlaying, setIsPlaying] = useState(false);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useWorkflowStepBinding("voice", {
    getConfig: () => ({
      settings,
      source_audio_track: sourceAudioTrack,
      track_index: trackIndex,
      mute_original_track: muteOriginalTrack,
      replace_existing: replaceExisting,
      range,
    }),
    loadConfig: (cfg) => {
      if (cfg.settings && typeof cfg.settings === "object") {
        const incoming = cfg.settings as Partial<VoiceEnhanceSettings>;
        setSettings({
          ...DEFAULT_VOICE_SETTINGS,
          ...incoming,
          graphic_eq_10:
            incoming.graphic_eq_10 && typeof incoming.graphic_eq_10 === "object"
              ? { ...DEFAULT_VOICE_SETTINGS.graphic_eq_10, ...incoming.graphic_eq_10 }
              : { ...DEFAULT_VOICE_SETTINGS.graphic_eq_10 },
          custom_bands: Array.isArray(incoming.custom_bands)
            ? incoming.custom_bands.map((b) => ({ ...b }))
            : DEFAULT_VOICE_SETTINGS.custom_bands.map((b) => ({ ...b })),
        });
      }
      if (typeof cfg.source_audio_track === "number") setSourceAudioTrack(cfg.source_audio_track);
      if (typeof cfg.track_index === "number") setTrackIndex(cfg.track_index);
      if (typeof cfg.mute_original_track === "boolean") setMuteOriginalTrack(cfg.mute_original_track);
      if (typeof cfg.replace_existing === "boolean") setReplaceExisting(cfg.replace_existing);
      if (cfg.range && typeof cfg.range === "object") {
        setRange({ ...DEFAULT_MARK_IN_OUT, ...(cfg.range as Partial<MarkInOutState>) });
      }
    },
    getSummary: () => `Voice Clean · A${sourceAudioTrack}→A${trackIndex} · ${settings.preset}`,
    getTrackIndex: () => trackIndex,
  });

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
      setSettings({
        ...DEFAULT_VOICE_SETTINGS,
        ...found.settings,
        graphic_eq_10: { ...(found.settings.graphic_eq_10 || {}) },
        custom_bands: [...(found.settings.custom_bands || [])],
      });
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
      setProfile(null);
      setAppliedFixes([]);
      setCacheBust(Date.now());
      onSuccess(
        `Loaded "${res.filename}" (${res.metrics.duration_sec.toFixed(1)}s · ${res.metrics.integrated_lufs.toFixed(1)} LUFS). Click Auto-Analyze My Voice or tweak the Studio Rack below.`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleSourceTrackChange = (nextTrack: number) => {
    setSourceAudioTrack(nextTrack);
    setTrackIndex(nextTrack);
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
        ...toRangePayload(range),
      });
      setSource(res);
      setResult(null);
      setProfile(null);
      setAppliedFixes([]);
      setCacheBust(Date.now());
      if (res.audio_track_count && res.audio_track_count > detectedAudioTracks) {
        setDetectedAudioTracks(Math.min(12, res.audio_track_count));
      }
      const clipNote =
        res.clip_count && res.clip_count > 1 ? ` · ${res.clip_count} clips stitched` : "";
      onSuccess(
        `Loaded "${res.filename}" (${res.metrics.duration_sec.toFixed(1)}s${clipNote} · ${res.metrics.integrated_lufs.toFixed(1)} LUFS). Click Auto-Analyze My Voice to auto-tune all Audacity DSP tools.`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
      onRefreshHealth();
    }
  };

  const handleAutoProfile = async (alsoRender: boolean) => {
    if (!source) return;
    onError(null);
    onSuccess(null);
    onBusyChange(
      "Profiling vocal pitch, 50/60 Hz hum, clipping, mouth clicks, mud & sibilance..."
    );
    try {
      const res = await autoProfileVoice({
        raw_wav_path: source.raw_wav_path,
        base_preset: settings.preset === "custom" ? "studio_5k_mic" : settings.preset,
      });
      setProfile(res.profile);
      setAppliedFixes(res.applied_fixes);
      const merged: VoiceEnhanceSettings = {
        ...DEFAULT_VOICE_SETTINGS,
        ...res.recommended_settings,
        graphic_eq_10: { ...(res.recommended_settings.graphic_eq_10 || {}) },
        custom_bands: [...(res.recommended_settings.custom_bands || [])],
      };
      setSettings(merged);

      if (alsoRender) {
        onBusyChange("Applying auto-tuned Audacity Studio chain & EBU R128 mastering...");
        const activeSourceTrack = source.source_audio_track ?? sourceAudioTrack;
        const proc = await processVoiceMastering({
          job_id: source.job_id,
          raw_wav_path: source.raw_wav_path,
          settings: merged,
          auto_master: false,
          timeline_fps: fps,
          timeline_start_frame: 0,
          source_audio_track: activeSourceTrack,
          track_index: trackIndex,
          bin_name: "SilenceCut_Voice",
          replace_existing: replaceExisting,
          mute_original_track: muteOriginalTrack,
          dispatch_to_resolve: false,
          ...toRangePayload(range),
        });
        setResult(proc);
        setCacheBust(Date.now());
        setAuditionMode("enhanced");
        onSuccess(
          `Auto-Mastered (${res.applied_fixes.length} fixes applied): ${proc.before_metrics.integrated_lufs.toFixed(1)} LUFS → ${proc.after_metrics.integrated_lufs.toFixed(1)} LUFS. Audition Original vs Enhanced on the right!`
        );
      } else {
        onSuccess(
          `Voice Profiled (F0 ~${res.profile.fundamental_hz.toFixed(0)} Hz · ${res.applied_fixes.length} auto-fixes tuned). Review any rack tab or click Enhance & Audition.`
        );
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleProcess = async (dispatchToResolve: boolean) => {
    if (!source) return;
    onError(null);
    onSuccess(null);
    const activeSourceTrack = source.source_audio_track ?? sourceAudioTrack;
    const replacingOriginal = trackIndex === activeSourceTrack;
    onBusyChange(
      dispatchToResolve
        ? replacingOriginal
          ? `Mastering studio voice & replacing original Track A${trackIndex} in-place...`
          : `Mastering studio voice & placing onto Resolve Track A${trackIndex}...`
        : "Running Audacity Studio DSP chain (Repair, EQ, Dynamics & -14 LUFS mastering)..."
    );
    try {
      const res = await processVoiceMastering({
        job_id: source.job_id,
        raw_wav_path: source.raw_wav_path,
        settings,
        auto_master: false,
        timeline_fps: fps,
        timeline_start_frame: 0,
        source_audio_track: activeSourceTrack,
        track_index: trackIndex,
        bin_name: "SilenceCut_Voice",
        replace_existing: replaceExisting,
        mute_original_track: replacingOriginal ? false : muteOriginalTrack,
        dispatch_to_resolve: dispatchToResolve,
        ...toRangePayload(range),
      });
      setResult(res);
      setCacheBust(Date.now());
      setAuditionMode("enhanced");
      if (dispatchToResolve) {
        onSuccess(
          replacingOriginal
            ? `Enhanced voice (${res.after_metrics.integrated_lufs.toFixed(1)} LUFS, 48 kHz/24-bit) replaced original Track A${trackIndex} in-place (video tracks untouched).`
            : `Enhanced voice (${res.after_metrics.integrated_lufs.toFixed(1)} LUFS, 48 kHz/24-bit) placed on Resolve Track A${trackIndex}${muteOriginalTrack ? ` (Track A${activeSourceTrack} muted non-destructively)` : ""}.`
        );
      } else {
        onSuccess(
          `Mastered voice ready: ${res.before_metrics.integrated_lufs.toFixed(1)} LUFS → ${res.after_metrics.integrated_lufs.toFixed(1)} LUFS · Peak ${res.after_metrics.peak_dbfs.toFixed(1)} dBFS.`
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
            <h2 className="text-sm font-semibold text-white">Voice Clean · Audacity Studio Suite</h2>
          </div>
          <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
            48 kHz · 24-bit
          </span>
        </div>

        <MarkInOutRangeBar
          value={range}
          onChange={setRange}
          compact
          hint="Full Track enhances the entire voice track; switch to Mark In / Out for a single clip range."
        />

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

        {/* One-Click Automatic Voice Profiler */}
        <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/5 p-3 space-y-2">
          <div className="flex items-center justify-between">
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-emerald-300">
              <Sparkles className="h-3.5 w-3.5" />
              Automatic Voice AI Profiler
            </span>
            <span className="text-[10px] text-zinc-400">F0 · Hum · Clips · Mud · Sibilance</span>
          </div>
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              disabled={!source || Boolean(busyLabel)}
              onClick={() => handleAutoProfile(true)}
              className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-emerald-500 px-3 py-2 text-xs font-semibold text-zinc-950 hover:bg-emerald-400 disabled:opacity-40"
            >
              <Wand2 className="h-3.5 w-3.5" />
              Auto-Master My Voice
            </button>
            <button
              type="button"
              disabled={!source || Boolean(busyLabel)}
              onClick={() => handleAutoProfile(false)}
              className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-emerald-500/40 bg-zinc-950 px-3 py-2 text-xs font-medium text-emerald-200 hover:bg-emerald-500/15 disabled:opacity-40"
            >
              <Activity className="h-3.5 w-3.5" />
              Analyze &amp; Tune Only
            </button>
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

        {/* 4-Tab Audacity Studio Rack */}
        <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-950/60 p-3 text-xs">
          <div className="grid grid-cols-4 gap-1 rounded-lg bg-zinc-900 p-1">
            {(
              [
                { id: "repair", label: "Repair" },
                { id: "eq", label: "10-Band EQ" },
                { id: "dynamics", label: "Dynamics" },
                { id: "mastering", label: "Master" },
              ] as { id: StudioRackTab; label: string }[]
            ).map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => setRackTab(t.id)}
                className={`rounded-md px-2 py-1.5 text-[11px] font-semibold transition ${
                  rackTab === t.id
                    ? "bg-amber-500 text-zinc-950"
                    : "text-zinc-400 hover:text-zinc-200"
                }`}
              >
                {t.label}
              </button>
            ))}
          </div>

          {/* TAB 1: Repair & Noise */}
          {rackTab === "repair" && (
            <div className="space-y-2.5">
              <div className="flex items-center justify-between">
                <span className="inline-flex items-center gap-1.5 font-semibold text-zinc-200">
                  <ShieldCheck className="h-3.5 w-3.5 text-emerald-400" />
                  Audacity Audio Repair
                </span>
              </div>

              <label className="flex items-center gap-2 text-zinc-300">
                <input
                  type="checkbox"
                  checked={settings.declip_enabled}
                  onChange={(e) => updateSetting("declip_enabled", e.target.checked)}
                  className="rounded border-zinc-700 bg-zinc-950"
                />
                Clip Fix (reconstruct clipped/distorted peaks)
              </label>

              <label className="flex items-center gap-2 text-zinc-300">
                <input
                  type="checkbox"
                  checked={settings.declick_enabled}
                  onChange={(e) => updateSetting("declick_enabled", e.target.checked)}
                  className="rounded border-zinc-700 bg-zinc-950"
                />
                Mouth Click &amp; Pop Removal (adeclick)
              </label>
              {settings.declick_enabled && (
                <label className="block space-y-1 pl-5">
                  <div className="flex justify-between text-zinc-400">
                    <span>Click Sensitivity (lower = stronger)</span>
                    <span className="font-mono text-amber-400">
                      {settings.declick_threshold.toFixed(1)}
                    </span>
                  </div>
                  <input
                    type="range"
                    min={1.2}
                    max={6.0}
                    step={0.2}
                    value={settings.declick_threshold}
                    onChange={(e) => updateSetting("declick_threshold", Number(e.target.value))}
                    className="w-full"
                  />
                </label>
              )}

              <label className="flex items-center justify-between gap-2 text-zinc-300">
                <span>Electrical Hum Notch (+harmonics)</span>
                <select
                  value={settings.hum_notch_hz}
                  onChange={(e) =>
                    updateSetting("hum_notch_hz", Number(e.target.value) as 0 | 50 | 60)
                  }
                  className="rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] text-amber-300"
                >
                  <option value={0}>Off</option>
                  <option value={50}>50 Hz (India / EU)</option>
                  <option value={60}>60 Hz (US / NTSC)</option>
                </select>
              </label>

              <div className="border-t border-zinc-800/80 pt-2 space-y-2">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-zinc-200">Noise Reduction &amp; Gate</span>
                  <span className="text-[10px] text-zinc-400">
                    {settings.denoise_enabled ? "Active" : "Manual Bypass"}
                  </span>
                </div>
                <label className="flex items-center gap-2 text-zinc-300">
                  <input
                    type="checkbox"
                    checked={settings.denoise_enabled}
                    onChange={(e) => updateSetting("denoise_enabled", e.target.checked)}
                    className="rounded border-zinc-700 bg-zinc-950"
                  />
                  Spectral FFT Noise Reduction (afftdn)
                </label>
                {settings.denoise_enabled && (
                  <div className="space-y-1.5 pl-5">
                    <label className="block space-y-0.5">
                      <div className="flex justify-between text-zinc-400">
                        <span>Noise Reduction Strength</span>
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
                    <label className="block space-y-0.5">
                      <div className="flex justify-between text-zinc-400">
                        <span>Noise Floor Estimate</span>
                        <span className="font-mono text-sky-400">
                          {settings.denoise_floor_db.toFixed(0)} dBFS
                        </span>
                      </div>
                      <input
                        type="range"
                        min={-70}
                        max={-20}
                        step={1}
                        value={settings.denoise_floor_db}
                        onChange={(e) => updateSetting("denoise_floor_db", Number(e.target.value))}
                        className="w-full"
                      />
                    </label>
                  </div>
                )}

                <label className="flex items-center gap-2 text-zinc-300">
                  <input
                    type="checkbox"
                    checked={settings.noise_gate_enabled}
                    onChange={(e) => updateSetting("noise_gate_enabled", e.target.checked)}
                    className="rounded border-zinc-700 bg-zinc-950"
                  />
                  Noise Gate ({settings.noise_gate_threshold_db.toFixed(0)} dB)
                </label>
                {settings.noise_gate_enabled && (
                  <div className="grid grid-cols-2 gap-2 pl-5">
                    <label className="block space-y-0.5">
                      <div className="flex justify-between text-zinc-400">
                        <span>Threshold</span>
                        <span className="font-mono text-amber-400">
                          {settings.noise_gate_threshold_db.toFixed(0)} dB
                        </span>
                      </div>
                      <input
                        type="range"
                        min={-65}
                        max={-20}
                        step={1}
                        value={settings.noise_gate_threshold_db}
                        onChange={(e) =>
                          updateSetting("noise_gate_threshold_db", Number(e.target.value))
                        }
                        className="w-full"
                      />
                    </label>
                    <label className="block space-y-0.5">
                      <div className="flex justify-between text-zinc-400">
                        <span>Release</span>
                        <span className="font-mono text-zinc-300">
                          {settings.noise_gate_release_ms.toFixed(0)} ms
                        </span>
                      </div>
                      <input
                        type="range"
                        min={40}
                        max={500}
                        step={10}
                        value={settings.noise_gate_release_ms}
                        onChange={(e) =>
                          updateSetting("noise_gate_release_ms", Number(e.target.value))
                        }
                        className="w-full"
                      />
                    </label>
                  </div>
                )}
              </div>
            </div>
          )}

          {/* TAB 2: 10-Band Graphic + Parametric EQ */}
          {rackTab === "eq" && (
            <div className="space-y-2.5">
              <GraphicEq10Band
                values={settings.graphic_eq_10}
                onChange={(next) => updateSetting("graphic_eq_10", next)}
              />

              <div className="grid grid-cols-2 gap-2">
                <label className="block space-y-0.5">
                  <div className="flex justify-between text-zinc-300">
                    <span>High-Pass</span>
                    <span className="font-mono text-amber-400">
                      {settings.highpass_hz.toFixed(0)} Hz
                    </span>
                  </div>
                  <input
                    type="range"
                    min={0}
                    max={180}
                    step={5}
                    value={settings.highpass_hz}
                    onChange={(e) => updateSetting("highpass_hz", Number(e.target.value))}
                    className="w-full"
                  />
                </label>
                <label className="block space-y-0.5">
                  <div className="flex justify-between text-zinc-300">
                    <span>Low-Pass Hiss</span>
                    <span className="font-mono text-sky-400">
                      {settings.lowpass_hz >= 6000
                        ? `${(settings.lowpass_hz / 1000).toFixed(1)}k`
                        : "Off"}
                    </span>
                  </div>
                  <input
                    type="range"
                    min={0}
                    max={20000}
                    step={500}
                    value={settings.lowpass_hz}
                    onChange={(e) => {
                      const v = Number(e.target.value);
                      updateSetting("lowpass_hz", v < 6000 ? 0 : v);
                    }}
                    className="w-full"
                  />
                </label>
              </div>

              <div className="space-y-1.5 border-t border-zinc-800/80 pt-2">
                <div className="inline-flex items-center gap-1.5 font-semibold text-zinc-200">
                  <Sliders className="h-3.5 w-3.5 text-amber-400" />
                  5-Band Vocal Shaper
                </div>
                {(
                  [
                    ["bass_gain_db", "Bass Warmth (130 Hz)", -12, 12],
                    ["mud_cut_db", "Boxy Mud Cut (320 Hz)", -12, 6],
                    ["mid_gain_db", "Mid Body (1.2 kHz)", -12, 12],
                    ["presence_gain_db", "Voice Sharpen (3.5 kHz)", -12, 12],
                    ["treble_gain_db", "Treble Air (9 kHz)", -12, 12],
                  ] as const
                ).map(([key, label, min, max]) => (
                  <label key={key} className="block space-y-0.5">
                    <div className="flex justify-between text-zinc-300">
                      <span>{label}</span>
                      <span className="font-mono text-amber-400">
                        {fmtDb(settings[key])}
                      </span>
                    </div>
                    <input
                      type="range"
                      min={min}
                      max={max}
                      step={0.5}
                      value={settings[key]}
                      onChange={(e) => updateSetting(key, Number(e.target.value))}
                      className="w-full"
                    />
                  </label>
                ))}
              </div>

              {/* Custom Parametric Point Boosts */}
              <div className="space-y-1.5 border-t border-zinc-800/80 pt-2">
                <div className="flex items-center justify-between">
                  <span className="text-[11px] font-medium text-zinc-300">
                    Custom Parametric Points ({settings.custom_bands.length})
                  </span>
                  <button
                    type="button"
                    onClick={addCustomBand}
                    className="inline-flex items-center gap-1 rounded border border-zinc-700 bg-zinc-900 px-2 py-0.5 text-[10px] font-medium text-zinc-200 hover:bg-zinc-800"
                  >
                    <Plus className="h-3 w-3" /> Add Point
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
          )}

          {/* TAB 3: Dynamics & Multiband */}
          {rackTab === "dynamics" && (
            <div className="space-y-2.5">
              <div className="inline-flex items-center gap-1.5 font-semibold text-zinc-200">
                <Gauge className="h-3.5 w-3.5 text-amber-400" />
                Broadcast Vocal Dynamics
              </div>

              <label className="flex items-center gap-2 text-zinc-300">
                <input
                  type="checkbox"
                  checked={settings.speech_leveler_enabled}
                  onChange={(e) => updateSetting("speech_leveler_enabled", e.target.checked)}
                  className="rounded border-zinc-700 bg-zinc-950"
                />
                Speech Auto-Leveler (evens quiet vs. loud sentences)
              </label>
              {settings.speech_leveler_enabled && (
                <label className="block space-y-0.5 pl-5">
                  <div className="flex justify-between text-zinc-400">
                    <span>Leveling Strength</span>
                    <span className="font-mono text-amber-400">
                      {settings.speech_leveler_expansion.toFixed(1)}×
                    </span>
                  </div>
                  <input
                    type="range"
                    min={1.5}
                    max={10.0}
                    step={0.5}
                    value={settings.speech_leveler_expansion}
                    onChange={(e) =>
                      updateSetting("speech_leveler_expansion", Number(e.target.value))
                    }
                    className="w-full"
                  />
                </label>
              )}

              <label className="flex items-center gap-2 text-zinc-300">
                <input
                  type="checkbox"
                  checked={settings.deesser_enabled}
                  onChange={(e) => updateSetting("deesser_enabled", e.target.checked)}
                  className="rounded border-zinc-700 bg-zinc-950"
                />
                De-Esser (smooth harsh &ldquo;s&rdquo;/&ldquo;sh&rdquo; sibilance)
              </label>
              {settings.deesser_enabled && (
                <label className="block space-y-0.5 pl-5">
                  <div className="flex justify-between text-zinc-400">
                    <span>De-Esser Intensity</span>
                    <span className="font-mono text-amber-400">
                      {Math.round(settings.deesser_amount * 100)}%
                    </span>
                  </div>
                  <input
                    type="range"
                    min={0.1}
                    max={0.95}
                    step={0.05}
                    value={settings.deesser_amount}
                    onChange={(e) => updateSetting("deesser_amount", Number(e.target.value))}
                    className="w-full"
                  />
                </label>
              )}

              <div className="border-t border-zinc-800/80 pt-2 space-y-2">
                <label className="flex items-center gap-2 text-zinc-300">
                  <input
                    type="checkbox"
                    checked={settings.compressor_enabled}
                    onChange={(e) => updateSetting("compressor_enabled", e.target.checked)}
                    className="rounded border-zinc-700 bg-zinc-950"
                  />
                  Broadcast Vocal Compressor
                </label>
                {settings.compressor_enabled && (
                  <div className="grid grid-cols-2 gap-2 pl-5">
                    <label className="block space-y-0.5">
                      <div className="flex justify-between text-zinc-400">
                        <span>Threshold</span>
                        <span className="font-mono text-amber-400">
                          {settings.compressor_threshold_db.toFixed(0)} dB
                        </span>
                      </div>
                      <input
                        type="range"
                        min={-40}
                        max={-6}
                        step={1}
                        value={settings.compressor_threshold_db}
                        onChange={(e) =>
                          updateSetting("compressor_threshold_db", Number(e.target.value))
                        }
                        className="w-full"
                      />
                    </label>
                    <label className="block space-y-0.5">
                      <div className="flex justify-between text-zinc-400">
                        <span>Ratio</span>
                        <span className="font-mono text-amber-400">
                          {settings.compressor_ratio.toFixed(1)}:1
                        </span>
                      </div>
                      <input
                        type="range"
                        min={1.5}
                        max={8.0}
                        step={0.5}
                        value={settings.compressor_ratio}
                        onChange={(e) => updateSetting("compressor_ratio", Number(e.target.value))}
                        className="w-full"
                      />
                    </label>
                    <label className="block space-y-0.5">
                      <div className="flex justify-between text-zinc-400">
                        <span>Attack</span>
                        <span className="font-mono text-zinc-300">
                          {settings.compressor_attack_ms.toFixed(0)} ms
                        </span>
                      </div>
                      <input
                        type="range"
                        min={2}
                        max={60}
                        step={2}
                        value={settings.compressor_attack_ms}
                        onChange={(e) =>
                          updateSetting("compressor_attack_ms", Number(e.target.value))
                        }
                        className="w-full"
                      />
                    </label>
                    <label className="block space-y-0.5">
                      <div className="flex justify-between text-zinc-400">
                        <span>Makeup</span>
                        <span className="font-mono text-emerald-400">
                          +{settings.compressor_makeup_db.toFixed(1)} dB
                        </span>
                      </div>
                      <input
                        type="range"
                        min={0}
                        max={8}
                        step={0.5}
                        value={settings.compressor_makeup_db}
                        onChange={(e) =>
                          updateSetting("compressor_makeup_db", Number(e.target.value))
                        }
                        className="w-full"
                      />
                    </label>
                  </div>
                )}

                <label className="flex items-center gap-2 text-zinc-300 pt-1">
                  <input
                    type="checkbox"
                    checked={settings.multiband_enabled}
                    onChange={(e) => updateSetting("multiband_enabled", e.target.checked)}
                    className="rounded border-zinc-700 bg-zinc-950"
                  />
                  3-Band Broadcast Multiband Compressor (radio polish)
                </label>
              </div>
            </div>
          )}

          {/* TAB 4: Mastering & Polish */}
          {rackTab === "mastering" && (
            <div className="space-y-2.5">
              <div className="font-semibold text-zinc-200">Loudness, Limiter &amp; Studio Polish</div>
              <label className="flex items-center gap-2 text-zinc-300">
                <input
                  type="checkbox"
                  checked={settings.normalize_enabled}
                  onChange={(e) => updateSetting("normalize_enabled", e.target.checked)}
                  className="rounded border-zinc-700 bg-zinc-950"
                />
                Two-Pass EBU R128 Loudness Normalization
              </label>
              {settings.normalize_enabled && (
                <label className="block space-y-1 pl-5">
                  <div className="flex justify-between text-zinc-300">
                    <span>Target (YouTube -14 · Podcast -16 · Reels -13)</span>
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

              <label className="flex items-center gap-2 text-zinc-300">
                <input
                  type="checkbox"
                  checked={settings.limiter_enabled}
                  onChange={(e) => updateSetting("limiter_enabled", e.target.checked)}
                  className="rounded border-zinc-700 bg-zinc-950"
                />
                Brickwall Lookahead Limiter ({settings.true_peak_db.toFixed(1)} dBTP ceiling)
              </label>

              <label className="block space-y-0.5 pt-1">
                <div className="flex justify-between text-zinc-300">
                  <span>Subtle Studio Room Warmth (Ambience)</span>
                  <span className="font-mono text-amber-400">
                    {Math.round(settings.studio_reverb_amount * 100)}%
                  </span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={0.35}
                  step={0.02}
                  value={settings.studio_reverb_amount}
                  onChange={(e) => updateSetting("studio_reverb_amount", Number(e.target.value))}
                  className="w-full"
                />
              </label>

              <div className="grid grid-cols-2 gap-2 pt-1">
                <label className="block space-y-0.5">
                  <div className="flex justify-between text-zinc-400">
                    <span>Fade-In</span>
                    <span className="font-mono text-zinc-300">
                      {settings.fade_in_sec.toFixed(2)}s
                    </span>
                  </div>
                  <input
                    type="range"
                    min={0}
                    max={2.0}
                    step={0.05}
                    value={settings.fade_in_sec}
                    onChange={(e) => updateSetting("fade_in_sec", Number(e.target.value))}
                    className="w-full"
                  />
                </label>
                <label className="block space-y-0.5">
                  <div className="flex justify-between text-zinc-400">
                    <span>Fade-Out</span>
                    <span className="font-mono text-zinc-300">
                      {settings.fade_out_sec.toFixed(2)}s
                    </span>
                  </div>
                  <input
                    type="range"
                    min={0}
                    max={2.0}
                    step={0.05}
                    value={settings.fade_out_sec}
                    onChange={(e) => updateSetting("fade_out_sec", Number(e.target.value))}
                    className="w-full"
                  />
                </label>
              </div>
            </div>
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

      {/* Right Preview, Diagnostics, Before/After Telemetry & Resolve Export Column */}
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

        {/* Auto-Profiler Acoustic Diagnosis Card */}
        {profile && (
          <div className="space-y-2.5 rounded-xl border border-emerald-500/30 bg-emerald-500/5 p-4 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 font-semibold text-emerald-300">
                <Activity className="h-3.5 w-3.5" />
                Voice Acoustic Diagnosis
              </span>
              <div className="flex flex-wrap gap-1.5 font-mono text-[10px]">
                <span className="rounded bg-zinc-900 px-2 py-0.5 text-amber-300">
                  Pitch F0: {profile.fundamental_hz.toFixed(0)} Hz
                </span>
                <span className="rounded bg-zinc-900 px-2 py-0.5 text-emerald-300">
                  SNR: {profile.snr_db.toFixed(1)} dB
                </span>
                {profile.detected_hum_hz > 0 && (
                  <span className="rounded bg-red-500/20 px-2 py-0.5 text-red-300">
                    Hum: {profile.detected_hum_hz} Hz
                  </span>
                )}
                {profile.clipped_sample_count >= 12 && (
                  <span className="rounded bg-red-500/20 px-2 py-0.5 text-red-300">
                    Clips: {profile.clipped_sample_count}
                  </span>
                )}
                {profile.click_spike_count >= 4 && (
                  <span className="rounded bg-amber-500/20 px-2 py-0.5 text-amber-200">
                    Clicks: {profile.click_spike_count}
                  </span>
                )}
              </div>
            </div>
            <p className="text-[11px] text-zinc-300">{profile.summary}</p>
            {appliedFixes.length > 0 && (
              <ul className="list-disc space-y-0.5 pl-4 text-[11px] text-zinc-400">
                {appliedFixes.map((fix, idx) => (
                  <li key={idx}>{fix}</li>
                ))}
              </ul>
            )}
          </div>
        )}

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
        {(() => {
          const activeSourceTrack = source?.source_audio_track ?? sourceAudioTrack;
          const replacingOriginal = trackIndex === activeSourceTrack;
          return (
            <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
              <div className="flex items-center justify-between">
                <span className="inline-flex items-center gap-2 text-sm font-semibold text-white">
                  <Volume2 className="h-4 w-4 text-emerald-400" />
                  Send Mastered Voice to DaVinci Resolve
                </span>
                <span className="text-xs text-emerald-300/90">
                  {replacingOriginal
                    ? "Replaces original track in-place (video untouched)"
                    : "Separate track placement"}
                </span>
              </div>

              <div className="flex flex-wrap items-center gap-4 text-xs text-zinc-300">
                <label className="flex items-center gap-1.5">
                  Target Track:
                  <select
                    value={trackIndex}
                    onChange={(e) => setTrackIndex(Number(e.target.value))}
                    className="rounded border border-zinc-700 bg-zinc-950 px-2 py-1 font-mono text-amber-300"
                  >
                    {Array.from(
                      { length: Math.max(6, detectedAudioTracks) },
                      (_, i) => i + 1
                    ).map((tr) => (
                      <option key={tr} value={tr}>
                        {tr === activeSourceTrack ? `A${tr} (Original)` : `A${tr}`}
                      </option>
                    ))}
                  </select>
                </label>
                {!replacingOriginal && (
                  <label className="flex items-center gap-1.5">
                    <input
                      type="checkbox"
                      checked={muteOriginalTrack}
                      onChange={(e) => setMuteOriginalTrack(e.target.checked)}
                      className="rounded border-zinc-700 bg-zinc-950"
                    />
                    Mute original Track A{activeSourceTrack}
                  </label>
                )}
                <label className="flex items-center gap-1.5">
                  <input
                    type="checkbox"
                    checked={replaceExisting}
                    onChange={(e) => setReplaceExisting(e.target.checked)}
                    className="rounded border-zinc-700 bg-zinc-950"
                  />
                  {replacingOriginal
                    ? `Replace original clips on Track A${trackIndex}`
                    : "Replace previous enhanced clip"}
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
                  ? replacingOriginal
                    ? `Apply & Replace Original Track A${trackIndex}`
                    : `Apply Studio Voice to Resolve Track A${trackIndex}`
                  : "Connect Resolve Bridge (Workspace → Scripts → SilenceCut) to Apply"}
              </button>
            </div>
          );
        })()}

        {/* Active DSP Filter Chain Debug View */}
        {result && (
          <div className="rounded-xl border border-zinc-800/80 bg-zinc-950/60 p-3 text-[11px] text-zinc-400">
            <div className="mb-1 font-semibold text-zinc-300">Active Audacity DSP Mastering Chain</div>
            <code className="block break-all font-mono text-[10px] text-zinc-400">
              {result.filter_chain}
            </code>
          </div>
        )}
      </section>
    </div>
  );
}
