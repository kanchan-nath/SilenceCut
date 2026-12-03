import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  Captions,
  CheckCircle2,
  Cpu,
  HardDrive,
  RefreshCw,
  Scissors,
  Sparkles,
  Wand2,
  AlertTriangle,
} from "lucide-react";
import {
  analyzeSilence,
  applyCaptions,
  applySilenceCuts,
  fetchHealth,
  rechunkCaptions,
  transcribeCaptions,
} from "./api";
import { CaptionPreview } from "./components/CaptionPreview";
import { WaveformViewer } from "./components/WaveformViewer";
import type {
  CaptionCue,
  CaptionPreset,
  CaptionStyle,
  ChunkingParams,
  HealthResponse,
  SilenceAnalyzeResponse,
  SilenceParams,
  WordTiming,
} from "./types";

const DEFAULT_SILENCE_PARAMS: SilenceParams = {
  noise_floor_db: -36,
  auto_noise_floor: false,
  vad_threshold: 0.45,
  min_silence_ms: 300,
  min_speech_ms: 180,
  margin_before_ms: 100,
  margin_after_ms: 150,
  crossfade_frames: 0,
};

const DEFAULT_CHUNKING: ChunkingParams = {
  max_words_per_cue: 3,
  max_chars_per_cue: 26,
  max_pause_gap_ms: 350,
  break_on_punctuation: true,
};

const DEFAULT_STYLE: CaptionStyle = {
  preset: "hormozi_pop",
  font_size: 76,
  base_color: "#ffffff",
  highlight_color: "#ffe600",
  stroke_color: "#000000",
  stroke_width: 5,
  box_enabled: false,
  box_color: "#111827",
  y_percent: 76,
  pop_intensity: 1.12,
  uppercase: true,
};

function fmtSec(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(1).padStart(4, "0");
  return `${m}:${s}`;
}

export default function App() {
  const [tab, setTab] = useState<"silence" | "captions">("silence");
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [sourceMode, setSourceMode] = useState<"resolve_timeline" | "file">("resolve_timeline");
  const [filePath, setFilePath] = useState("");
  const [fps, setFps] = useState(24);

  // Silence state
  const [silenceParams, setSilenceParams] = useState<SilenceParams>(DEFAULT_SILENCE_PARAMS);
  const [analysis, setAnalysis] = useState<SilenceAnalyzeResponse | null>(null);
  const [newTimelineName, setNewTimelineName] = useState("");

  // Captions state
  const [modelKey, setModelKey] = useState<"small" | "large-v3-turbo-q4">("small");
  const [language, setLanguage] = useState("");
  const [chunking, setChunking] = useState<ChunkingParams>(DEFAULT_CHUNKING);
  const [style, setStyle] = useState<CaptionStyle>(DEFAULT_STYLE);
  const [words, setWords] = useState<WordTiming[]>([]);
  const [cues, setCues] = useState<CaptionCue[]>([]);
  const [selectedCueIdx, setSelectedCueIdx] = useState(0);
  const [trackIndex, setTrackIndex] = useState(2);

  // UX feedback
  const [busyLabel, setBusyLabel] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const pollHealth = useCallback(async () => {
    try {
      const h = await fetchHealth();
      setHealth(h);
      if (h.bridge.timeline_fps && h.bridge.timeline_fps > 0) {
        setFps(h.bridge.timeline_fps);
      }
    } catch {
      // Backend temporarily unreachable
    }
  }, []);

  useEffect(() => {
    pollHealth();
    const timer = window.setInterval(pollHealth, 3500);
    return () => window.clearInterval(timer);
  }, [pollHealth]);

  const savedPercent = useMemo(() => {
    if (!analysis || analysis.duration_sec <= 0) return 0;
    return Math.round((analysis.removed_silence_sec / analysis.duration_sec) * 100);
  }, [analysis]);

  const handleAnalyzeSilence = async () => {
    setErrorMsg(null);
    setSuccessMsg(null);
    setBusyLabel("Analyzing audio with Silero VAD + RMS gate...");
    try {
      const res = await analyzeSilence({
        source_mode: sourceMode,
        file_path: sourceMode === "file" ? filePath.trim() : null,
        fps,
        params: silenceParams,
      });
      setAnalysis(res);
      setNewTimelineName(`${res.timeline_name}_SilenceCut`);
      setSuccessMsg(
        `Found ${res.kept_segments.length} speech segments (saved ${res.removed_silence_sec.toFixed(1)}s).`
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusyLabel(null);
      pollHealth();
    }
  };

  const handleApplySilence = async () => {
    if (!analysis || analysis.kept_segments.length === 0) return;
    setErrorMsg(null);
    setSuccessMsg(null);
    setBusyLabel("Building cut & stacked timeline in DaVinci Resolve...");
    try {
      const res = await applySilenceCuts({
        new_timeline_name: newTimelineName.trim() || null,
        timeline_fps: analysis.fps,
        kept_segments: analysis.kept_segments,
        crossfade_frames: silenceParams.crossfade_frames,
      });
      setSuccessMsg(
        `Created timeline "${String(res.timeline_name ?? newTimelineName)}" with ${String(res.appended_clips ?? analysis.kept_segments.length)} stacked clips.`
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusyLabel(null);
      pollHealth();
    }
  };

  const handleTranscribe = async () => {
    setErrorMsg(null);
    setSuccessMsg(null);
    setBusyLabel(`Transcribing locally via mlx-whisper (${modelKey})...`);
    try {
      const res = await transcribeCaptions({
        source_mode: sourceMode,
        file_path: sourceMode === "file" ? filePath.trim() : null,
        model_key: modelKey,
        language: language.trim() || null,
        fps,
        chunking,
      });
      setWords(res.words);
      setCues(res.cues);
      setSelectedCueIdx(0);
      setSuccessMsg(
        `Transcribed ${res.words.length} words into ${res.cues.length} pop-up cues (${res.model_key}, ${res.language}).${res.warning ? ` Note: ${res.warning}` : ""}`
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusyLabel(null);
      pollHealth();
    }
  };

  const handleRechunk = async () => {
    if (!words.length) return;
    setErrorMsg(null);
    try {
      const res = await rechunkCaptions({ words, chunking });
      setCues(res.cues);
      setSelectedCueIdx(0);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  };

  const handleCueTextEdit = (cueIdx: number, nextText: string) => {
    setCues((prev) =>
      prev.map((c, idx) => {
        if (idx !== cueIdx) return c;
        const tokens = nextText.trim().split(/\s+/).filter(Boolean);
        const span = Math.max(120, c.end_ms - c.start_ms);
        const step = tokens.length ? Math.floor(span / tokens.length) : span;
        const nextWords: WordTiming[] = tokens.map((tok, i) => ({
          text: tok,
          start_ms: c.start_ms + i * step,
          end_ms: i === tokens.length - 1 ? c.end_ms : c.start_ms + (i + 1) * step,
          confidence: c.words[i]?.confidence ?? 1.0,
        }));
        return { ...c, text: nextText, words: nextWords };
      })
    );
  };

  const handleApplyCaptions = async () => {
    if (!cues.length) return;
    setErrorMsg(null);
    setSuccessMsg(null);
    setBusyLabel(`Placing ${cues.length} OGraf pop-up captions onto Track V${trackIndex}...`);
    try {
      const res = await applyCaptions({
        cues,
        style,
        track_index: trackIndex,
        timeline_fps: fps,
      });
      setSuccessMsg(
        `Placed ${String(res.placed_cues ?? cues.length)} OGraf captions on V${String(res.track_index ?? trackIndex)} (${String(res.timeline_name ?? "active timeline")}).`
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusyLabel(null);
      pollHealth();
    }
  };

  const applyPreset = (preset: CaptionPreset) => {
    if (preset === "hormozi_pop") {
      setStyle((s) => ({
        ...s,
        preset,
        base_color: "#ffffff",
        highlight_color: "#ffe600",
        stroke_color: "#000000",
        stroke_width: 5,
        box_enabled: false,
        uppercase: true,
      }));
    } else if (preset === "clean_box") {
      setStyle((s) => ({
        ...s,
        preset,
        base_color: "#f8fafc",
        highlight_color: "#38bdf8",
        stroke_width: 0,
        box_enabled: true,
        box_color: "#0f172a",
        uppercase: false,
      }));
    } else {
      setStyle((s) => ({
        ...s,
        preset,
        base_color: "#ffffff",
        highlight_color: "#34d399",
        stroke_width: 2,
        box_enabled: false,
        uppercase: true,
      }));
    }
  };

  const bridgeConnected = Boolean(health?.bridge.connected);
  const activeCue = cues[selectedCueIdx] ?? null;

  return (
    <div className="flex min-h-screen flex-col bg-zinc-950 text-zinc-100">
      {/* Header */}
      <header className="sticky top-0 z-20 border-b border-zinc-800/80 bg-zinc-950/90 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-5 py-3.5">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-amber-500/15 text-amber-400 ring-1 ring-amber-400/30">
              <Scissors className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-base font-semibold tracking-tight text-white">SilenceCut</h1>
              <p className="text-xs text-zinc-400">
                Local Apple Silicon Studio for DaVinci Resolve Free
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <div
              className={`flex items-center gap-2 rounded-full border px-3 py-1 text-xs font-medium ${
                bridgeConnected
                  ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                  : "border-amber-500/30 bg-amber-500/10 text-amber-300"
              }`}
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  bridgeConnected ? "bg-emerald-400" : "animate-pulse bg-amber-400"
                }`}
              />
              {bridgeConnected
                ? `Resolve ${health?.bridge.version || "21.2"} · ${health?.bridge.timeline_name || "Connected"}`
                : "Waiting for Workspace → Scripts → SilenceCut"}
            </div>
            <button
              type="button"
              onClick={pollHealth}
              title="Refresh Resolve bridge status"
              className="rounded-lg border border-zinc-800 bg-zinc-900 p-2 text-zinc-400 hover:bg-zinc-800 hover:text-zinc-200"
            >
              <RefreshCw className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="mx-auto w-full max-w-7xl flex-1 space-y-5 px-5 py-5">
        {/* Source Bar + Mode Tabs */}
        <div className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-zinc-800 bg-zinc-900/50 p-3">
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setTab("silence")}
              className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-2 text-sm font-medium transition ${
                tab === "silence"
                  ? "bg-amber-500 text-zinc-950 shadow-sm"
                  : "text-zinc-300 hover:bg-zinc-800"
              }`}
            >
              <Scissors className="h-4 w-4" />
              1. Silence Removal
            </button>
            <button
              type="button"
              onClick={() => setTab("captions")}
              className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-2 text-sm font-medium transition ${
                tab === "captions"
                  ? "bg-amber-500 text-zinc-950 shadow-sm"
                  : "text-zinc-300 hover:bg-zinc-800"
              }`}
            >
              <Captions className="h-4 w-4" />
              2. Pop-Up Captions (OGraf)
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-2.5 text-xs">
            <span className="text-zinc-400">Source:</span>
            <select
              value={sourceMode}
              onChange={(e) => setSourceMode(e.target.value as "resolve_timeline" | "file")}
              className="rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200"
            >
              <option value="resolve_timeline">Active Resolve Timeline</option>
              <option value="file">Standalone Local File</option>
            </select>
            {sourceMode === "file" && (
              <input
                type="text"
                placeholder="/Users/kanchannath/Downloads/video.mp4"
                value={filePath}
                onChange={(e) => setFilePath(e.target.value)}
                className="w-72 rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200 placeholder:text-zinc-600"
              />
            )}
          </div>
        </div>

        {/* Alerts */}
        {busyLabel && (
          <div className="flex items-center gap-2.5 rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-200">
            <Activity className="h-4 w-4 animate-spin" />
            {busyLabel}
          </div>
        )}
        {errorMsg && (
          <div className="flex items-center gap-2.5 rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-200">
            <AlertTriangle className="h-4 w-4 shrink-0" />
            {errorMsg}
          </div>
        )}
        {successMsg && (
          <div className="flex items-center gap-2.5 rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-200">
            <CheckCircle2 className="h-4 w-4 shrink-0" />
            {successMsg}
          </div>
        )}

        {/* TAB 1: SILENCE REMOVAL */}
        {tab === "silence" && (
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            {/* Controls Column */}
            <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-4">
              <h2 className="text-sm font-semibold text-white">Hybrid VAD + Noise Gate</h2>

              <label className="block space-y-1 text-xs">
                <div className="flex justify-between text-zinc-300">
                  <span>Noise Floor</span>
                  <span className="font-mono text-amber-400">
                    {silenceParams.noise_floor_db} dBFS
                  </span>
                </div>
                <input
                  type="range"
                  min={-60}
                  max={-15}
                  step={1}
                  value={silenceParams.noise_floor_db}
                  onChange={(e) =>
                    setSilenceParams((p) => ({ ...p, noise_floor_db: Number(e.target.value) }))
                  }
                  className="w-full"
                />
              </label>

              <label className="block space-y-1 text-xs">
                <div className="flex justify-between text-zinc-300">
                  <span>Silero VAD Threshold</span>
                  <span className="font-mono text-amber-400">
                    {silenceParams.vad_threshold.toFixed(2)}
                  </span>
                </div>
                <input
                  type="range"
                  min={0.15}
                  max={0.85}
                  step={0.05}
                  value={silenceParams.vad_threshold}
                  onChange={(e) =>
                    setSilenceParams((p) => ({ ...p, vad_threshold: Number(e.target.value) }))
                  }
                  className="w-full"
                />
              </label>

              <label className="block space-y-1 text-xs">
                <div className="flex justify-between text-zinc-300">
                  <span>Min Silence Gap</span>
                  <span className="font-mono text-amber-400">{silenceParams.min_silence_ms} ms</span>
                </div>
                <input
                  type="range"
                  min={120}
                  max={1500}
                  step={20}
                  value={silenceParams.min_silence_ms}
                  onChange={(e) =>
                    setSilenceParams((p) => ({ ...p, min_silence_ms: Number(e.target.value) }))
                  }
                  className="w-full"
                />
              </label>

              <div className="grid grid-cols-2 gap-3">
                <label className="block space-y-1 text-xs">
                  <div className="flex justify-between text-zinc-300">
                    <span>Pad Before</span>
                    <span className="font-mono text-amber-400">
                      {silenceParams.margin_before_ms}ms
                    </span>
                  </div>
                  <input
                    type="range"
                    min={0}
                    max={400}
                    step={10}
                    value={silenceParams.margin_before_ms}
                    onChange={(e) =>
                      setSilenceParams((p) => ({
                        ...p,
                        margin_before_ms: Number(e.target.value),
                      }))
                    }
                    className="w-full"
                  />
                </label>

                <label className="block space-y-1 text-xs">
                  <div className="flex justify-between text-zinc-300">
                    <span>Pad After</span>
                    <span className="font-mono text-amber-400">
                      {silenceParams.margin_after_ms}ms
                    </span>
                  </div>
                  <input
                    type="range"
                    min={0}
                    max={400}
                    step={10}
                    value={silenceParams.margin_after_ms}
                    onChange={(e) =>
                      setSilenceParams((p) => ({
                        ...p,
                        margin_after_ms: Number(e.target.value),
                      }))
                    }
                    className="w-full"
                  />
                </label>
              </div>

              <label className="flex items-center gap-2 text-xs text-zinc-300">
                <input
                  type="checkbox"
                  checked={silenceParams.auto_noise_floor}
                  onChange={(e) =>
                    setSilenceParams((p) => ({ ...p, auto_noise_floor: e.target.checked }))
                  }
                  className="rounded border-zinc-700 bg-zinc-950"
                />
                Auto-detect room noise floor (10th percentile + 6 dB)
              </label>

              <button
                type="button"
                disabled={Boolean(busyLabel)}
                onClick={handleAnalyzeSilence}
                className="flex w-full items-center justify-center gap-2 rounded-lg bg-amber-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 hover:bg-amber-400 disabled:opacity-50"
              >
                <Wand2 className="h-4 w-4" />
                Analyze Silence
              </button>
            </section>

            {/* Visualization & Apply Column */}
            <section className="space-y-4 lg:col-span-8">
              <WaveformViewer
                peaks={analysis?.waveform_peaks ?? []}
                durationSec={analysis?.duration_sec ?? 0}
                keptSegments={analysis?.kept_segments ?? []}
              />

              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
                  <div className="text-xs text-zinc-400">Original</div>
                  <div className="mt-1 font-mono text-lg font-semibold text-white">
                    {analysis ? fmtSec(analysis.duration_sec) : "--:--"}
                  </div>
                </div>
                <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
                  <div className="text-xs text-zinc-400">Kept Speech</div>
                  <div className="mt-1 font-mono text-lg font-semibold text-emerald-400">
                    {analysis ? fmtSec(analysis.kept_duration_sec) : "--:--"}
                  </div>
                </div>
                <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
                  <div className="text-xs text-zinc-400">Cut Silence</div>
                  <div className="mt-1 font-mono text-lg font-semibold text-red-400">
                    {analysis ? `${analysis.removed_silence_sec.toFixed(1)}s (${savedPercent}%)` : "--"}
                  </div>
                </div>
                <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
                  <div className="text-xs text-zinc-400">Segments</div>
                  <div className="mt-1 font-mono text-lg font-semibold text-amber-400">
                    {analysis ? analysis.kept_segments.length : 0}
                  </div>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
                <div className="min-w-52 flex-1">
                  <label className="mb-1 block text-xs text-zinc-400">
                    New Non-Destructive Timeline Name
                  </label>
                  <input
                    type="text"
                    value={newTimelineName}
                    onChange={(e) => setNewTimelineName(e.target.value)}
                    placeholder="Timeline 1_SilenceCut"
                    className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm text-white"
                  />
                </div>
                <button
                  type="button"
                  disabled={!analysis || !analysis.kept_segments.length || Boolean(busyLabel)}
                  onClick={handleApplySilence}
                  className="mt-5 inline-flex items-center gap-2 rounded-lg bg-emerald-500 px-5 py-2.5 text-sm font-semibold text-zinc-950 hover:bg-emerald-400 disabled:opacity-40"
                >
                  <Scissors className="h-4 w-4" />
                  Apply Cut &amp; Stack to Resolve
                </button>
              </div>
            </section>
          </div>
        )}

        {/* TAB 2: POP-UP CAPTIONS */}
        {tab === "captions" && (
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            {/* ASR & Style Controls */}
            <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-4">
              <h2 className="text-sm font-semibold text-white">Local mlx-whisper ASR</h2>

              <div className="space-y-2 text-xs">
                <label className="block text-zinc-300">Whisper Model (Apple Silicon Metal)</label>
                <select
                  value={modelKey}
                  onChange={(e) => setModelKey(e.target.value as "small" | "large-v3-turbo-q4")}
                  className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-2 text-zinc-200"
                >
                  <option value="small">whisper-small-mlx (~500 MB RAM · Default)</option>
                  <option value="large-v3-turbo-q4">
                    whisper-large-v3-turbo-q4 (~1.0 GB RAM · Hinglish)
                  </option>
                </select>
              </div>

              <div className="grid grid-cols-2 gap-2.5 text-xs">
                <label className="block space-y-1">
                  <span className="text-zinc-300">Language (optional)</span>
                  <input
                    type="text"
                    placeholder="auto / en / hi"
                    value={language}
                    onChange={(e) => setLanguage(e.target.value)}
                    className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200"
                  />
                </label>
                <label className="block space-y-1">
                  <span className="text-zinc-300">Max Words / Cue</span>
                  <input
                    type="number"
                    min={1}
                    max={8}
                    value={chunking.max_words_per_cue}
                    onChange={(e) =>
                      setChunking((c) => ({ ...c, max_words_per_cue: Number(e.target.value) || 3 }))
                    }
                    className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200"
                  />
                </label>
              </div>

              <div className="flex gap-2">
                <button
                  type="button"
                  disabled={Boolean(busyLabel)}
                  onClick={handleTranscribe}
                  className="flex flex-1 items-center justify-center gap-2 rounded-lg bg-amber-500 px-3 py-2 text-sm font-semibold text-zinc-950 hover:bg-amber-400 disabled:opacity-50"
                >
                  <Sparkles className="h-4 w-4" />
                  Transcribe
                </button>
                <button
                  type="button"
                  disabled={!words.length || Boolean(busyLabel)}
                  onClick={handleRechunk}
                  className="rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-xs font-medium text-zinc-200 hover:bg-zinc-800 disabled:opacity-40"
                >
                  Re-Chunk
                </button>
              </div>

              <div className="border-t border-zinc-800 pt-3">
                <h3 className="mb-2.5 text-xs font-semibold uppercase tracking-wider text-zinc-400">
                  OGraf Style Presets
                </h3>
                <div className="grid grid-cols-3 gap-1.5 text-xs">
                  {(["hormozi_pop", "clean_box", "minimal_glow"] as CaptionPreset[]).map((p) => (
                    <button
                      key={p}
                      type="button"
                      onClick={() => applyPreset(p)}
                      className={`rounded-lg border px-2 py-1.5 font-medium capitalize ${
                        style.preset === p
                          ? "border-amber-400 bg-amber-500/15 text-amber-300"
                          : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200"
                      }`}
                    >
                      {p.replace("_", " ")}
                    </button>
                  ))}
                </div>

                <div className="mt-3 grid grid-cols-3 gap-2 text-xs">
                  <label className="space-y-1">
                    <span className="text-zinc-400">Base</span>
                    <input
                      type="color"
                      value={style.base_color}
                      onChange={(e) => setStyle((s) => ({ ...s, base_color: e.target.value }))}
                      className="h-8 w-full cursor-pointer rounded border border-zinc-700 bg-zinc-950"
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="text-zinc-400">Highlight</span>
                    <input
                      type="color"
                      value={style.highlight_color}
                      onChange={(e) => setStyle((s) => ({ ...s, highlight_color: e.target.value }))}
                      className="h-8 w-full cursor-pointer rounded border border-zinc-700 bg-zinc-950"
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="text-zinc-400">Box</span>
                    <input
                      type="color"
                      value={style.box_color}
                      onChange={(e) => setStyle((s) => ({ ...s, box_color: e.target.value }))}
                      className="h-8 w-full cursor-pointer rounded border border-zinc-700 bg-zinc-950"
                    />
                  </label>
                </div>

                <div className="mt-3 space-y-2 text-xs">
                  <label className="block">
                    <div className="flex justify-between text-zinc-300">
                      <span>Font Size</span>
                      <span className="font-mono text-amber-400">{style.font_size}px</span>
                    </div>
                    <input
                      type="range"
                      min={36}
                      max={130}
                      value={style.font_size}
                      onChange={(e) => setStyle((s) => ({ ...s, font_size: Number(e.target.value) }))}
                      className="w-full"
                    />
                  </label>
                  <label className="block">
                    <div className="flex justify-between text-zinc-300">
                      <span>Vertical Position (Y%)</span>
                      <span className="font-mono text-amber-400">{style.y_percent}%</span>
                    </div>
                    <input
                      type="range"
                      min={15}
                      max={88}
                      value={style.y_percent}
                      onChange={(e) => setStyle((s) => ({ ...s, y_percent: Number(e.target.value) }))}
                      className="w-full"
                    />
                  </label>
                  <div className="flex items-center justify-between pt-1">
                    <label className="flex items-center gap-1.5 text-zinc-300">
                      <input
                        type="checkbox"
                        checked={style.uppercase}
                        onChange={(e) => setStyle((s) => ({ ...s, uppercase: e.target.checked }))}
                      />
                      Uppercase
                    </label>
                    <label className="flex items-center gap-1.5 text-zinc-300">
                      <input
                        type="checkbox"
                        checked={style.box_enabled}
                        onChange={(e) => setStyle((s) => ({ ...s, box_enabled: e.target.checked }))}
                      />
                      Pill Box
                    </label>
                  </div>
                </div>
              </div>
            </section>

            {/* Preview + Editable Cues + Apply */}
            <section className="space-y-4 lg:col-span-8">
              <CaptionPreview cue={activeCue} style={style} />

              <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
                <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
                  <h3 className="text-sm font-semibold text-white">
                    Editable Pop-Up Cues ({cues.length})
                  </h3>
                  <div className="flex items-center gap-2.5 text-xs">
                    <label className="flex items-center gap-1.5 text-zinc-400">
                      Track:
                      <select
                        value={trackIndex}
                        onChange={(e) => setTrackIndex(Number(e.target.value))}
                        className="rounded border border-zinc-700 bg-zinc-950 px-2 py-1 text-zinc-200"
                      >
                        <option value={2}>V2</option>
                        <option value={3}>V3</option>
                        <option value={4}>V4</option>
                      </select>
                    </label>
                    <button
                      type="button"
                      disabled={!cues.length || Boolean(busyLabel)}
                      onClick={handleApplyCaptions}
                      className="inline-flex items-center gap-2 rounded-lg bg-emerald-500 px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-emerald-400 disabled:opacity-40"
                    >
                      <Captions className="h-3.5 w-3.5" />
                      Place OGraf Captions on V{trackIndex}
                    </button>
                  </div>
                </div>

                {cues.length === 0 ? (
                  <p className="py-6 text-center text-xs text-zinc-500">
                    Click <strong>Transcribe</strong> to generate editable word-timed pop-up cues.
                  </p>
                ) : (
                  <div className="max-h-72 space-y-2 overflow-y-auto pr-1">
                    {cues.map((cue, idx) => (
                      <div
                        key={cue.index}
                        onClick={() => setSelectedCueIdx(idx)}
                        className={`flex items-center gap-3 rounded-lg border px-3 py-2 text-xs transition ${
                          selectedCueIdx === idx
                            ? "border-amber-400/60 bg-amber-500/10"
                            : "border-zinc-800 bg-zinc-950/70 hover:border-zinc-700"
                        }`}
                      >
                        <span className="w-24 shrink-0 font-mono text-[11px] text-zinc-400">
                          {fmtSec(cue.start_ms / 1000)}–{fmtSec(cue.end_ms / 1000)}
                        </span>
                        <input
                          type="text"
                          value={cue.text}
                          onChange={(e) => handleCueTextEdit(idx, e.target.value)}
                          className="w-full bg-transparent text-sm text-zinc-100 focus:outline-none"
                        />
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </section>
          </div>
        )}
      </main>

      {/* MacBook M2 Health Footer */}
      <footer className="border-t border-zinc-800/80 bg-zinc-950 px-5 py-2.5 text-xs text-zinc-400">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-4">
            <span className="inline-flex items-center gap-1.5">
              <Cpu className="h-3.5 w-3.5 text-zinc-500" />
              RAM Free:{" "}
              <strong className={health?.system.memory_ok ? "text-emerald-400" : "text-red-400"}>
                {health ? `${(health.system.available_ram_mb / 1024).toFixed(1)} GB` : "--"}
              </strong>{" "}
              / {health ? `${(health.system.total_ram_mb / 1024).toFixed(0)} GB` : "16 GB"}
            </span>
            <span className="inline-flex items-center gap-1.5">
              <HardDrive className="h-3.5 w-3.5 text-zinc-500" />
              /tmp Free:{" "}
              <strong className="text-zinc-200">
                {health ? `${health.system.temp_free_gb} GB` : "--"}
              </strong>
            </span>
          </div>
          <span className="text-zinc-500">100% Local · Zero Cloud Cost · Resolve 21.2+ Free</span>
        </div>
      </footer>
    </div>
  );
}
