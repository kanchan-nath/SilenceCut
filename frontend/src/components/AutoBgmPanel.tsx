import { useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AudioLines,
  Music,
  Pin,
  Play,
  RefreshCw,
  Send,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Upload,
} from "lucide-react";
import {
  generateBgmPlan,
  getBgmAudioUrl,
  renderAndApplyBgm,
  uploadBgmTrack,
  type BgmAnchorInput,
  type BgmMixSettings,
  type BgmPlanResponse,
  type BgmPreset,
  type BgmRenderResponse,
  type BgmUploadResponse,
} from "../bgmApi";
import {
  DEFAULT_MARK_IN_OUT,
  MarkInOutRangeBar,
  toRangePayload,
  type MarkInOutState,
} from "./MarkInOutRangeBar";
import { fetchResolveSfxContext } from "../sfxApi";
import type { SilenceAnalyzeResponse } from "../types";
import { BgmSceneDirectorPanel } from "./BgmSceneDirectorPanel";
import { useWorkflowStepBinding } from "../workflowContext";

interface AutoBgmPanelProps {
  fps: number;
  bridgeConnected: boolean;
  analysis: SilenceAnalyzeResponse | null;
  busyLabel: string | null;
  onBusyChange: (label: string | null) => void;
  onError: (msg: string | null) => void;
  onSuccess: (msg: string | null) => void;
  onRefreshHealth: () => void;
}

const PRESET_CONFIGS: Record<
  BgmPreset,
  { label: string; desc: string; settings: BgmMixSettings }
> = {
  clean_commentary: {
    label: "Clean Commentary",
    desc: "Steady bed · Gentle -5.5 dB swing",
    settings: {
      preset: "clean_commentary",
      base_level_db: -17.0,
      duck_depth_db: 5.5,
      duck_attack_ms: 65,
      duck_release_ms: 550,
      duck_lookahead_ms: 80,
      chunk_leveling_enabled: true,
      chunk_sec: 2.0,
      vocal_pocket_eq: true,
      vocal_pocket_db: -4.5,
      sfx_duck_enabled: true,
      sfx_duck_db: 3.0,
      peak_sync_enabled: true,
      intro_fade_sec: 0.25,
      outro_fade_sec: 2.0,
    },
  },
  dynamic_youtube: {
    label: "Dynamic YouTube",
    desc: "Chunk-leveled · Musical voice swing",
    settings: {
      preset: "dynamic_youtube",
      base_level_db: -16.0,
      duck_depth_db: 6.0,
      duck_attack_ms: 60,
      duck_release_ms: 500,
      duck_lookahead_ms: 80,
      chunk_leveling_enabled: true,
      chunk_sec: 2.0,
      vocal_pocket_eq: true,
      vocal_pocket_db: -4.5,
      sfx_duck_enabled: true,
      sfx_duck_db: 3.0,
      peak_sync_enabled: true,
      intro_fade_sec: 0.25,
      outro_fade_sec: 1.8,
    },
  },
  high_energy_shorts: {
    label: "High-Energy Shorts",
    desc: "Even punchy bed · Fast swing",
    settings: {
      preset: "high_energy_shorts",
      base_level_db: -14.0,
      duck_depth_db: 5.5,
      duck_attack_ms: 45,
      duck_release_ms: 360,
      duck_lookahead_ms: 70,
      chunk_leveling_enabled: true,
      chunk_sec: 1.5,
      vocal_pocket_eq: true,
      vocal_pocket_db: -4.0,
      sfx_duck_enabled: true,
      sfx_duck_db: 2.5,
      peak_sync_enabled: true,
      intro_fade_sec: 0.15,
      outro_fade_sec: 1.2,
    },
  },
  flat_lofi: {
    label: "Flat Lo-Fi / Ambient",
    desc: "Continuous leveled groove · Subtle",
    settings: {
      preset: "flat_lofi",
      base_level_db: -17.5,
      duck_depth_db: 4.5,
      duck_attack_ms: 90,
      duck_release_ms: 650,
      duck_lookahead_ms: 90,
      chunk_leveling_enabled: true,
      chunk_sec: 2.5,
      vocal_pocket_eq: true,
      vocal_pocket_db: -3.5,
      sfx_duck_enabled: true,
      sfx_duck_db: 2.0,
      peak_sync_enabled: false,
      intro_fade_sec: 0.4,
      outro_fade_sec: 2.0,
    },
  },
};

function fmtSec(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(1).padStart(4, "0");
  return `${m}:${s}`;
}

export function AutoBgmPanel({
  fps,
  bridgeConnected,
  analysis,
  busyLabel,
  onBusyChange,
  onError,
  onSuccess,
  onRefreshHealth,
}: AutoBgmPanelProps) {
  const [bgmMode, setBgmMode] = useState<"director" | "single">("director");
  const [range, setRange] = useState<MarkInOutState>(DEFAULT_MARK_IN_OUT);
  const [uploaded, setUploaded] = useState<BgmUploadResponse | null>(null);
  const [plan, setPlan] = useState<BgmPlanResponse | null>(null);
  const [renderRes, setRenderRes] = useState<BgmRenderResponse | null>(null);
  const [settings, setSettings] = useState<BgmMixSettings>(
    PRESET_CONFIGS.dynamic_youtube.settings
  );

  // Timeline voiceover & SFX context
  const [timelineDurationSec, setTimelineDurationSec] = useState<number>(
    analysis?.kept_duration_sec || analysis?.duration_sec || 60
  );
  const [timelineStartFrame, setTimelineStartFrame] = useState<number>(86400);
  const [speechIntervals, setSpeechIntervals] = useState<
    Array<{ start_sec: number; end_sec: number }>
  >([]);
  const [sfxTimestamps, setSfxTimestamps] = useState<number[]>([]);
  const [manualAnchors, setManualAnchors] = useState<BgmAnchorInput[]>([]);

  // Resolve export options
  const [trackIndex, setTrackIndex] = useState<number>(4);
  const [replaceExisting, setReplaceExisting] = useState<boolean>(true);
  const [addMarkers, setAddMarkers] = useState<boolean>(true);
  const [previewKind, setPreviewKind] = useState<"arranged_bgm" | "preview_mix">("arranged_bgm");
  const [audioBust, setAudioBust] = useState<number>(Date.now());

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  const autoPulledRef = useRef(false);

  useWorkflowStepBinding("bgm", {
    getConfig: () => ({
      bgm_mode: bgmMode,
      range: { ...range },
      settings: { ...settings },
      track_index: trackIndex,
      replace_existing: replaceExisting,
      add_markers: addMarkers,
      manual_anchors: manualAnchors,
    }),
    loadConfig: (cfg) => {
      if (cfg.bgm_mode === "director" || cfg.bgm_mode === "single") setBgmMode(cfg.bgm_mode);
      if (cfg.range && typeof cfg.range === "object") {
        setRange((prev) => ({ ...prev, ...(cfg.range as Partial<MarkInOutState>) }));
      }
      if (cfg.settings && typeof cfg.settings === "object") {
        setSettings((prev) => ({ ...prev, ...(cfg.settings as Partial<BgmMixSettings>) }));
      }
      if (typeof cfg.track_index === "number") setTrackIndex(cfg.track_index);
      if (typeof cfg.replace_existing === "boolean") setReplaceExisting(cfg.replace_existing);
      if (typeof cfg.add_markers === "boolean") setAddMarkers(cfg.add_markers);
      if (Array.isArray(cfg.manual_anchors)) {
        setManualAnchors(cfg.manual_anchors as BgmAnchorInput[]);
      }
    },
    getSummary: () =>
      `A${trackIndex} · ${bgmMode === "director" ? "Scene Director" : "Single Track"} · ${settings.preset} (${settings.base_level_db.toFixed(1)} dB)`,
    getTrackIndex: () => trackIndex,
  });

  // Auto-pull real Resolve timeline length & speech intervals when Tab 4 opens
  useEffect(() => {
    if (!bridgeConnected || autoPulledRef.current) return;
    autoPulledRef.current = true;
    fetchResolveSfxContext()
      .then((ctx) => {
        const intervals = ctx.speech_intervals || [];
        const cuts = ctx.cut_boundaries_sec || [];
        if (intervals.length > 0) setSpeechIntervals(intervals);
        if (cuts.length > 0) setSfxTimestamps(cuts);
        if (ctx.timeline_start_frame) setTimelineStartFrame(ctx.timeline_start_frame);
        const maxEnd = intervals.reduce((acc, iv) => Math.max(acc, iv.end_sec), 0);
        if (maxEnd > 0.5) setTimelineDurationSec(Number(maxEnd.toFixed(2)));
      })
      .catch(() => {
        autoPulledRef.current = false;
      });
  }, [bridgeConnected]);

  // Fallback seed from Tab 1 analysis if Resolve hasn't populated intervals
  useEffect(() => {
    if (!analysis || speechIntervals.length > 0) return;
    if (analysis.kept_segments && analysis.kept_segments.length > 0) {
      let cursor = 0;
      const mapped = analysis.kept_segments.map((seg) => {
        const dur = Math.max(0.05, seg.end_sec - seg.start_sec);
        const out = { start_sec: Number(cursor.toFixed(3)), end_sec: Number((cursor + dur).toFixed(3)) };
        cursor += dur;
        return out;
      });
      setSpeechIntervals(mapped);
      if (cursor > 1) setTimelineDurationSec(Number(cursor.toFixed(2)));
    }
  }, [analysis, speechIntervals.length]);

  // Draw Dual-Lane Sync Visualizer Canvas
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const width = canvas.width;
    const height = canvas.height;
    ctx.clearRect(0, 0, width, height);

    // Background
    ctx.fillStyle = "#09090b";
    ctx.fillRect(0, 0, width, height);

    const dur = Math.max(1, plan?.timeline_duration_sec || timelineDurationSec);
    const laneMid = Math.floor(height * 0.42);

    // Lane divider
    ctx.strokeStyle = "#27272a";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, laneMid);
    ctx.lineTo(width, laneMid);
    ctx.stroke();

    // Top Lane: Speech intervals (emerald)
    ctx.fillStyle = "rgba(16, 185, 129, 0.28)";
    for (const iv of speechIntervals) {
      const x0 = (iv.start_sec / dur) * width;
      const x1 = (iv.end_sec / dur) * width;
      ctx.fillRect(x0, 14, Math.max(2, x1 - x0), laneMid - 24);
    }

    // Top Lane: SFX timestamps (cyan pins)
    ctx.strokeStyle = "#38bdf8";
    ctx.lineWidth = 1.5;
    for (const ts of sfxTimestamps) {
      const x = (ts / dur) * width;
      ctx.beginPath();
      ctx.moveTo(x, 8);
      ctx.lineTo(x, laneMid - 6);
      ctx.stroke();
    }

    // Bottom Lane: BGM Energy Curve (amber for peak segments, slate for non-peak)
    const energy = plan?.energy_curve_timeline ?? uploaded?.energy_curve ?? [];
    if (energy.length > 0) {
      const hop = plan?.curve_hop_sec ?? uploaded?.energy_hop_sec ?? 0.25;
      const barW = Math.max(2, (hop / dur) * width);
      const bottomBase = height - 10;
      const maxBarH = height - laneMid - 22;

      for (let i = 0; i < energy.length; i++) {
        const tSec = i * hop;
        const x = (tSec / dur) * width;
        const val = Math.max(0.04, Math.min(1, energy[i]));
        const barH = val * maxBarH;

        const seg = plan?.segments.find(
          (s) => tSec >= s.timeline_start_sec && tSec <= s.timeline_end_sec
        );
        ctx.fillStyle =
          seg?.section_kind === "peak"
            ? "rgba(245, 158, 11, 0.78)"
            : seg?.section_kind === "build"
              ? "rgba(168, 85, 247, 0.65)"
              : "rgba(113, 113, 122, 0.55)";
        ctx.fillRect(x, bottomBase - barH, Math.max(1.5, barW - 0.5), barH);
      }
    }

    // Ducking gain curve overlay
    const duckCurve = plan?.duck_gain_db_curve ?? [];
    if (duckCurve.length > 1) {
      const hop = plan?.curve_hop_sec ?? 0.25;
      ctx.strokeStyle = "#34d399";
      ctx.lineWidth = 1.75;
      ctx.beginPath();
      for (let i = 0; i < duckCurve.length; i++) {
        const x = ((i * hop) / dur) * width;
        // Map -36 dB .. -4 dB to bottom..top of bottom lane
        const norm = Math.max(0, Math.min(1, (duckCurve[i] + 36) / 32));
        const y = height - 10 - norm * (height - laneMid - 22);
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();
    }

    // Manual Peak Anchors (purple vertical markers)
    for (const anchor of manualAnchors) {
      const x = (anchor.timestamp_sec / dur) * width;
      ctx.strokeStyle = "#c084fc";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, height);
      ctx.stroke();
    }

    // Labels
    ctx.fillStyle = "#a1a1aa";
    ctx.font = "11px ui-monospace, SFMono-Regular, Menlo, monospace";
    ctx.fillText("VOICEOVER + SFX", 8, 12);
    ctx.fillText("BGM ENERGY (AMBER = PEAK) + DUCKING CURVE (GREEN)", 8, laneMid + 13);
  }, [plan, uploaded, timelineDurationSec, speechIntervals, sfxTimestamps, manualAnchors]);

  const handleCanvasClick = (e: React.MouseEvent<HTMLCanvasElement>) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const ratio = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    const dur = Math.max(1, plan?.timeline_duration_sec || timelineDurationSec);
    const clickedSec = Number((ratio * dur).toFixed(2));

    // Toggle off if clicking near an existing manual anchor
    const existingIdx = manualAnchors.findIndex(
      (a) => Math.abs(a.timestamp_sec - clickedSec) <= Math.max(1.0, dur * 0.02)
    );
    if (existingIdx >= 0) {
      setManualAnchors((prev) => prev.filter((_, idx) => idx !== existingIdx));
    } else {
      setManualAnchors((prev) =>
        [
          ...prev,
          {
            timestamp_sec: clickedSec,
            kind: "manual_peak" as const,
            label: `Pinned Drop @ ${fmtSec(clickedSec)}`,
            priority: 5,
          },
        ].sort((a, b) => a.timestamp_sec - b.timestamp_sec)
      );
    }
  };

  const handleSyncResolveContext = async () => {
    onError(null);
    onSuccess(null);
    onBusyChange("Pulling active timeline speech intervals from DaVinci Resolve...");
    try {
      const ctx = await fetchResolveSfxContext();
      setSpeechIntervals(ctx.speech_intervals || []);
      setSfxTimestamps(ctx.cut_boundaries_sec || []);
      if (ctx.timeline_start_frame) setTimelineStartFrame(ctx.timeline_start_frame);
      const maxEnd = (ctx.speech_intervals || []).reduce(
        (acc, iv) => Math.max(acc, iv.end_sec),
        0
      );
      if (maxEnd > 1) setTimelineDurationSec(Number(maxEnd.toFixed(2)));
      onSuccess(
        `Synced "${ctx.timeline_name}" (${ctx.clip_count} clips, ${fmtSec(maxEnd)}) from Resolve.`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleFileSelected = async (file: File) => {
    onError(null);
    onSuccess(null);
    onBusyChange(`Analyzing BGM "${file.name}" (BPM, beat grid, peak/non-peak sections)...`);
    try {
      const res = await uploadBgmTrack(file, uploaded?.job_id);
      setUploaded(res);
      setPlan(null);
      setRenderRes(null);
      onSuccess(
        `Analyzed "${res.filename}" · ${res.bpm} BPM · ${fmtSec(res.duration_sec)} · ${res.sections.length} musical sections.`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handlePlanBgm = async () => {
    if (!uploaded) return;
    onError(null);
    onSuccess(null);
    onBusyChange("Planning peak-synced BGM arrangement & ducking curve...");
    try {
      const res = await generateBgmPlan({
        job_id: uploaded.job_id,
        bgm_id: uploaded.bgm_id,
        raw_wav_path: uploaded.raw_wav_path,
        timeline_duration_sec: timelineDurationSec,
        speech_intervals: speechIntervals,
        sfx_timestamps_sec: sfxTimestamps,
        manual_anchors: manualAnchors,
        settings,
        timeline_fps: fps,
        timeline_start_frame: timelineStartFrame,
        ...toRangePayload(range),
      });
      setPlan(res);
      setRenderRes(null);
      onSuccess(
        `Planned ${res.segments.length} beat-matched segments with ${res.sync_anchors.length} aligned peak anchor(s).`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleRenderOrApply = async (dispatchToResolve: boolean) => {
    if (!uploaded || !plan) return;
    onError(null);
    onSuccess(null);
    onBusyChange(
      dispatchToResolve
        ? `Rendering synced BGM & placing onto DaVinci Resolve Track A${trackIndex}...`
        : "Rendering ducked & vocal-EQ'd BGM preview WAV..."
    );
    try {
      const res = await renderAndApplyBgm({
        job_id: uploaded.job_id,
        bgm_id: uploaded.bgm_id,
        raw_wav_path: uploaded.raw_wav_path,
        timeline_duration_sec: plan.timeline_duration_sec,
        segments: plan.segments,
        speech_intervals: speechIntervals,
        sfx_timestamps_sec: sfxTimestamps,
        settings,
        timeline_fps: fps,
        timeline_start_frame: timelineStartFrame,
        track_index: trackIndex,
        bin_name: "SilenceCut_BGM",
        replace_existing: replaceExisting,
        add_markers: addMarkers,
        ...toRangePayload(range),
        markers: plan.markers,
        build_preview_mix: true,
        dispatch_to_resolve: dispatchToResolve,
      });
      setRenderRes(res);
      setAudioBust(Date.now());
      setPreviewKind(res.preview_mix_path ? "preview_mix" : "arranged_bgm");
      if (dispatchToResolve) {
        onSuccess(
          `Placed synced BGM (${res.bgm_lufs} LUFS) onto Resolve Track A${trackIndex} (${fmtSec(res.duration_sec)}).`
        );
      } else {
        onSuccess(
          `Rendered 48 kHz 24-bit BGM preview (${res.bgm_lufs} LUFS vs ${res.dialogue_lufs} LUFS dialogue).`
        );
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
      onRefreshHealth();
    }
  };

  const previewUrl = useMemo(() => {
    if (!uploaded || !renderRes) return null;
    if (previewKind === "preview_mix" && !renderRes.preview_mix_path) {
      return getBgmAudioUrl(uploaded.job_id, "arranged_bgm", audioBust);
    }
    return getBgmAudioUrl(uploaded.job_id, previewKind, audioBust);
  }, [uploaded, renderRes, previewKind, audioBust]);

  return (
    <div className="space-y-4">
      <MarkInOutRangeBar
        value={range}
        onChange={setRange}
        label="BGM Timeline Range Scope"
        hint="Full Track scores the entire timeline; toggle Mark In / Out to score & place BGM only inside your selected range."
      />
      {/* Mode Switcher: AI Scene Director vs Single Track Upload */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-zinc-800 bg-zinc-900/50 px-4 py-2.5">
        <div className="inline-flex rounded-lg border border-zinc-800 bg-zinc-950 p-0.5 text-xs">
          <button
            type="button"
            onClick={() => setBgmMode("director")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 font-semibold transition ${
              bgmMode === "director"
                ? "bg-emerald-500 text-zinc-950"
                : "text-zinc-400 hover:text-zinc-200"
            }`}
          >
            <Sparkles className="h-3.5 w-3.5" />
            AI Scene Director (Free Local)
          </button>
          <button
            type="button"
            onClick={() => setBgmMode("single")}
            className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 font-semibold transition ${
              bgmMode === "single"
                ? "bg-amber-500 text-zinc-950"
                : "text-zinc-400 hover:text-zinc-200"
            }`}
          >
            <Music className="h-3.5 w-3.5" />
            Single Track (Upload)
          </button>
        </div>
        <div className="flex items-center gap-2 text-[11px] text-zinc-400">
          <span>
            Timeline: {fmtSec(timelineDurationSec)} · {speechIntervals.length} speech regions
          </span>
          <button
            type="button"
            disabled={!bridgeConnected || Boolean(busyLabel)}
            onClick={handleSyncResolveContext}
            className="inline-flex items-center gap-1 rounded-md border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-200 hover:bg-zinc-800 disabled:opacity-40"
          >
            <RefreshCw className="h-3 w-3" />
            Pull Resolve Timeline
          </button>
        </div>
      </div>

      {bgmMode === "director" ? (
        <BgmSceneDirectorPanel
          fps={fps}
          bridgeConnected={bridgeConnected}
          timelineDurationSec={timelineDurationSec}
          timelineStartFrame={timelineStartFrame}
          speechIntervals={speechIntervals}
          sfxTimestamps={sfxTimestamps}
          settings={settings}
          onSettingsChange={setSettings}
          trackIndex={trackIndex}
          replaceExisting={replaceExisting}
          addMarkers={addMarkers}
          busyLabel={busyLabel}
          onBusyChange={onBusyChange}
          onError={onError}
          onSuccess={onSuccess}
          onRefreshHealth={onRefreshHealth}
        />
      ) : (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      {/* Left Controls Column */}
      <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-4">
        <div className="flex items-center justify-between">
          <h2 className="inline-flex items-center gap-2 text-sm font-semibold text-white">
            <Music className="h-4 w-4 text-amber-400" />
            Auto-BGM Sync &amp; Mix
          </h2>
          <span className="rounded-full border border-emerald-400/30 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
            100% Free Local DSP
          </span>
        </div>

        {/* Upload Dropzone */}
        <div
          onClick={() => fileInputRef.current?.click()}
          className="cursor-pointer rounded-xl border border-dashed border-zinc-700 bg-zinc-950/70 p-4 text-center transition hover:border-amber-400/70 hover:bg-zinc-900/80"
        >
          <input
            ref={fileInputRef}
            type="file"
            accept=".mp3,.wav,.m4a,.flac,.ogg,.aac"
            className="hidden"
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) handleFileSelected(f);
              e.target.value = "";
            }}
          />
          <Upload className="mx-auto mb-1.5 h-5 w-5 text-amber-400" />
          <div className="text-xs font-medium text-zinc-200">
            {uploaded ? uploaded.filename : "Attach Background Music (.mp3, .wav, .m4a, .flac)"}
          </div>
          <div className="mt-1 text-[11px] text-zinc-400">
            {uploaded
              ? `${uploaded.bpm} BPM · ${fmtSec(uploaded.duration_sec)} · ${Math.round(uploaded.peak_ratio * 100)}% Peak`
              : "Click to upload — analyzed locally in ~2–4s"}
          </div>
        </div>

        {/* Timeline Sync Context */}
        <div className="space-y-2 rounded-xl border border-zinc-800 bg-zinc-950/60 p-3 text-xs">
          <div className="flex items-center justify-between">
            <span className="font-medium text-zinc-300">Voiceover Timeline Context</span>
            <button
              type="button"
              disabled={!bridgeConnected || Boolean(busyLabel)}
              onClick={handleSyncResolveContext}
              className="inline-flex items-center gap-1 rounded-md border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-200 hover:bg-zinc-800 disabled:opacity-40"
            >
              <RefreshCw className="h-3 w-3" />
              Pull from Resolve
            </button>
          </div>
          <label className="flex items-center justify-between gap-2 text-zinc-400">
            <span>Target Video Length (sec)</span>
            <input
              type="number"
              min={5}
              max={3600}
              step={1}
              value={timelineDurationSec}
              onChange={(e) => setTimelineDurationSec(Math.max(5, Number(e.target.value) || 30))}
              className="w-24 rounded border border-zinc-700 bg-zinc-950 px-2 py-1 text-right font-mono text-zinc-200"
            />
          </label>
          <div className="text-[11px] text-zinc-500">
            {speechIntervals.length} speech regions · {sfxTimestamps.length} SFX/cut anchors ·{" "}
            {manualAnchors.length} pinned drops
          </div>
        </div>

        {/* Presets */}
        <div className="space-y-1.5">
          <div className="text-xs font-medium text-zinc-400">Mix &amp; Sync Preset</div>
          <div className="grid grid-cols-2 gap-2">
            {(Object.keys(PRESET_CONFIGS) as BgmPreset[]).map((key) => {
              const item = PRESET_CONFIGS[key];
              const active = settings.preset === key;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => setSettings({ ...item.settings })}
                  className={`flex flex-col items-start rounded-xl border p-2 text-left transition ${
                    active
                      ? "border-amber-400/70 bg-amber-500/15 text-amber-100"
                      : "border-zinc-800 bg-zinc-950/70 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                  }`}
                >
                  <span className="text-xs font-semibold">{item.label}</span>
                  <span className="text-[10px] opacity-80">{item.desc}</span>
                </button>
              );
            })}
          </div>
        </div>

        {/* Fine-Tune Sliders */}
        <div className="space-y-2.5 border-t border-zinc-800/80 pt-3 text-xs">
          <div className="flex items-center gap-1.5 font-medium text-zinc-300">
            <SlidersHorizontal className="h-3.5 w-3.5 text-amber-400" />
            Ducking &amp; Vocal Pocket
          </div>

          <label className="block space-y-1">
            <div className="flex justify-between text-zinc-300">
              <span>Pause / B-Roll Level (vs Voice)</span>
              <span className="font-mono text-amber-400">{settings.base_level_db.toFixed(1)} dB</span>
            </div>
            <input
              type="range"
              min={-28}
              max={-6}
              step={0.5}
              value={settings.base_level_db}
              onChange={(e) =>
                setSettings((s) => ({ ...s, base_level_db: Number(e.target.value) }))
              }
              className="w-full"
            />
          </label>

          <label className="block space-y-1">
            <div className="flex justify-between text-zinc-300">
              <span>Speech Ducking Depth</span>
              <span className="font-mono text-emerald-400">-{settings.duck_depth_db.toFixed(1)} dB</span>
            </div>
            <input
              type="range"
              min={0}
              max={20}
              step={0.5}
              value={settings.duck_depth_db}
              onChange={(e) =>
                setSettings((s) => ({ ...s, duck_depth_db: Number(e.target.value) }))
              }
              className="w-full"
            />
          </label>

          <div className="grid grid-cols-2 gap-3">
            <label className="block space-y-1">
              <div className="flex justify-between text-zinc-300">
                <span>Release</span>
                <span className="font-mono text-zinc-200">{settings.duck_release_ms}ms</span>
              </div>
              <input
                type="range"
                min={100}
                max={1200}
                step={25}
                value={settings.duck_release_ms}
                onChange={(e) =>
                  setSettings((s) => ({ ...s, duck_release_ms: Number(e.target.value) }))
                }
                className="w-full"
              />
            </label>
            <label className="block space-y-1">
              <div className="flex justify-between text-zinc-300">
                <span>Outro Fade</span>
                <span className="font-mono text-zinc-200">{settings.outro_fade_sec.toFixed(1)}s</span>
              </div>
              <input
                type="range"
                min={0.5}
                max={6.0}
                step={0.5}
                value={settings.outro_fade_sec}
                onChange={(e) =>
                  setSettings((s) => ({ ...s, outro_fade_sec: Number(e.target.value) }))
                }
                className="w-full"
              />
            </label>
          </div>

          <div className="space-y-1.5 pt-1 text-zinc-300">
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={settings.chunk_leveling_enabled}
                onChange={(e) =>
                  setSettings((s) => ({ ...s, chunk_leveling_enabled: e.target.checked }))
                }
              />
              Consistent chunk volume leveling (no loud/quiet jumps)
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={settings.peak_sync_enabled}
                onChange={(e) =>
                  setSettings((s) => ({ ...s, peak_sync_enabled: e.target.checked }))
                }
              />
              Auto peak-to-voiceover alignment (bars)
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={settings.vocal_pocket_eq}
                onChange={(e) =>
                  setSettings((s) => ({ ...s, vocal_pocket_eq: e.target.checked }))
                }
              />
              Speech-gated Vocal-Pocket EQ (-4.5 dB @ 1.8 kHz)
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={settings.sfx_duck_enabled}
                onChange={(e) =>
                  setSettings((s) => ({ ...s, sfx_duck_enabled: e.target.checked }))
                }
              />
              Extra -3.5 dB breathing room under A2/A3 SFX
            </label>
          </div>
        </div>

        <button
          type="button"
          disabled={!uploaded || Boolean(busyLabel)}
          onClick={handlePlanBgm}
          className="flex w-full items-center justify-center gap-2 rounded-lg bg-amber-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 hover:bg-amber-400 disabled:opacity-40"
        >
          <Sparkles className="h-4 w-4" />
          Plan Peak-Synced Arrangement
        </button>
      </section>

      {/* Right Visualizer, Preview & Resolve Apply Column */}
      <section className="space-y-4 lg:col-span-8">
        {/* Dual-Lane Visualizer */}
        <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
            <div className="inline-flex items-center gap-2 text-sm font-semibold text-white">
              <AudioLines className="h-4 w-4 text-amber-400" />
              Dual-Lane Peak &amp; Ducking Timeline
            </div>
            <div className="flex items-center gap-2 text-[11px] text-zinc-400">
              <span className="inline-flex items-center gap-1">
                <Pin className="h-3 w-3 text-purple-400" />
                Click timeline to pin/unpin a music drop
              </span>
              {manualAnchors.length > 0 && (
                <button
                  type="button"
                  onClick={() => setManualAnchors([])}
                  className="inline-flex items-center gap-1 rounded border border-zinc-700 px-1.5 py-0.5 text-zinc-300 hover:bg-zinc-800"
                >
                  <Trash2 className="h-3 w-3" /> Clear Pins
                </button>
              )}
            </div>
          </div>

          <canvas
            ref={canvasRef}
            width={880}
            height={176}
            onClick={handleCanvasClick}
            className="h-44 w-full cursor-crosshair rounded-lg border border-zinc-800"
          />

          {/* Arrangement Summary Stats */}
          <div className="mt-3 grid grid-cols-2 gap-3 sm:grid-cols-4">
            <div className="rounded-lg border border-zinc-800 bg-zinc-950/70 p-2.5">
              <div className="text-[11px] text-zinc-400">Detected BPM</div>
              <div className="mt-0.5 font-mono text-base font-semibold text-amber-400">
                {uploaded ? `${uploaded.bpm}` : "--"}
              </div>
            </div>
            <div className="rounded-lg border border-zinc-800 bg-zinc-950/70 p-2.5">
              <div className="text-[11px] text-zinc-400">Arranged Slices</div>
              <div className="mt-0.5 font-mono text-base font-semibold text-white">
                {plan ? plan.segments.length : 0}
              </div>
            </div>
            <div className="rounded-lg border border-zinc-800 bg-zinc-950/70 p-2.5">
              <div className="text-[11px] text-zinc-400">Synced Peaks</div>
              <div className="mt-0.5 font-mono text-base font-semibold text-purple-300">
                {plan ? plan.sync_anchors.length : 0}
              </div>
            </div>
            <div className="rounded-lg border border-zinc-800 bg-zinc-950/70 p-2.5">
              <div className="text-[11px] text-zinc-400">Rendered Loudness</div>
              <div className="mt-0.5 font-mono text-base font-semibold text-emerald-400">
                {renderRes ? `${renderRes.bgm_lufs} LUFS` : "--"}
              </div>
            </div>
          </div>
        </div>

        {/* Planned Segments & Sync Anchors */}
        {plan && (
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
            <h3 className="mb-2.5 text-xs font-semibold uppercase tracking-wider text-zinc-400">
              Bar-Aligned Arrangement ({plan.segments.length} segments)
            </h3>
            <div className="max-h-44 space-y-1.5 overflow-y-auto pr-1 text-xs">
              {plan.segments.map((seg) => (
                <div
                  key={seg.index}
                  className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-zinc-800 bg-zinc-950/70 px-3 py-1.5"
                >
                  <div className="flex items-center gap-2">
                    <span
                      className={`rounded-full px-2 py-0.5 text-[10px] font-semibold uppercase ${
                        seg.section_kind === "peak"
                          ? "bg-amber-500/20 text-amber-300"
                          : seg.section_kind === "build"
                            ? "bg-purple-500/20 text-purple-300"
                            : "bg-zinc-800 text-zinc-300"
                      }`}
                    >
                      {seg.section_kind.replace("_", " ")}
                    </span>
                    <span className="font-mono text-zinc-200">
                      {fmtSec(seg.timeline_start_sec)} – {fmtSec(seg.timeline_end_sec)}
                    </span>
                    <span className="text-zinc-500">
                      (src {fmtSec(seg.source_start_sec)}–{fmtSec(seg.source_end_sec)})
                    </span>
                  </div>
                  <span className="text-[11px] text-zinc-400">{seg.reason}</span>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* Audio Preview & Resolve Track A4 Export */}
        <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-3 text-xs text-zinc-300">
              <label className="flex items-center gap-1.5">
                Track:
                <select
                  value={trackIndex}
                  onChange={(e) => setTrackIndex(Number(e.target.value))}
                  className="rounded border border-zinc-700 bg-zinc-950 px-2 py-1 text-zinc-200"
                >
                  <option value={4}>A4 (Default BGM)</option>
                  <option value={5}>A5</option>
                  <option value={6}>A6</option>
                </select>
              </label>
              <label className="flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={replaceExisting}
                  onChange={(e) => setReplaceExisting(e.target.checked)}
                />
                Replace previous BGM on A{trackIndex}
              </label>
              <label className="flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={addMarkers}
                  onChange={(e) => setAddMarkers(e.target.checked)}
                />
                Add section markers
              </label>
            </div>

            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={!plan || Boolean(busyLabel)}
                onClick={() => handleRenderOrApply(false)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-900 px-3.5 py-2 text-xs font-semibold text-zinc-100 hover:bg-zinc-800 disabled:opacity-40"
              >
                <Play className="h-3.5 w-3.5 text-amber-400" />
                Render Preview
              </button>
              <button
                type="button"
                disabled={!plan || !bridgeConnected || Boolean(busyLabel)}
                onClick={() => handleRenderOrApply(true)}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-emerald-400 disabled:opacity-40"
              >
                <Send className="h-3.5 w-3.5" />
                Apply to Resolve (Track A{trackIndex})
              </button>
            </div>
          </div>

          {previewUrl && (
            <div className="flex flex-wrap items-center gap-3 rounded-lg border border-zinc-800 bg-zinc-950/70 p-2.5">
              <div className="flex items-center gap-1 text-xs">
                <Activity className="h-3.5 w-3.5 text-emerald-400" />
                <button
                  type="button"
                  onClick={() => setPreviewKind("arranged_bgm")}
                  className={`rounded px-2 py-1 text-[11px] font-medium ${
                    previewKind === "arranged_bgm"
                      ? "bg-amber-500 text-zinc-950"
                      : "text-zinc-400 hover:text-zinc-200"
                  }`}
                >
                  BGM Stem
                </button>
                {renderRes?.preview_mix_path && (
                  <button
                    type="button"
                    onClick={() => setPreviewKind("preview_mix")}
                    className={`rounded px-2 py-1 text-[11px] font-medium ${
                      previewKind === "preview_mix"
                        ? "bg-emerald-500 text-zinc-950"
                        : "text-zinc-400 hover:text-zinc-200"
                    }`}
                  >
                    Full Mix
                  </button>
                )}
              </div>
              <audio controls src={previewUrl} className="h-8 flex-1" />
            </div>
          )}
        </div>
      </section>
    </div>
      )}
    </div>
  );
}
