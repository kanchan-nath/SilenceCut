import { useEffect, useState } from "react";
import {
  Cpu,
  FileJson,
  FileText,
  Play,
  Plus,
  RefreshCw,
  Send,
  Sparkles,
  Trash2,
  VolumeX,
} from "lucide-react";
import {
  directBgmCueSheet,
  fetchBgmEngines,
  generateBgmSceneAudio,
  getBgmAudioUrl,
  renderMulticueBgm,
  type BgmBackendId,
  type BgmCueSheet,
  type BgmEngineInfo,
  type BgmMixSettings,
  type BgmMood,
  type BgmMultiCueRenderResponse,
  type BgmSceneCue,
} from "../bgmApi";
import {
  DEFAULT_MARK_IN_OUT,
  MarkInOutRangeBar,
  toRangePayload,
  type MarkInOutState,
} from "./MarkInOutRangeBar";

interface BgmSceneDirectorPanelProps {
  fps: number;
  bridgeConnected: boolean;
  timelineDurationSec: number;
  timelineStartFrame: number;
  speechIntervals: Array<{ start_sec: number; end_sec: number }>;
  sfxTimestamps: number[];
  settings: BgmMixSettings;
  onSettingsChange: (next: BgmMixSettings) => void;
  trackIndex: number;
  replaceExisting: boolean;
  addMarkers: boolean;
  busyLabel: string | null;
  onBusyChange: (label: string | null) => void;
  onError: (msg: string | null) => void;
  onSuccess: (msg: string | null) => void;
  onRefreshHealth: () => void;
}

const MOOD_META: Record<BgmMood, { label: string; color: string; bar: string }> = {
  hook_tension: { label: "Hook Tension", color: "text-rose-300 bg-rose-500/20", bar: "bg-rose-500/80" },
  curious_pluck: { label: "Curious Pluck", color: "text-sky-300 bg-sky-500/20", bar: "bg-sky-500/80" },
  tech_explain_minimal: { label: "Tech Minimal", color: "text-indigo-300 bg-indigo-500/20", bar: "bg-indigo-500/80" },
  build_momentum: { label: "Build Momentum", color: "text-amber-300 bg-amber-500/20", bar: "bg-amber-500/80" },
  reveal_lift: { label: "Reveal Lift", color: "text-emerald-300 bg-emerald-500/20", bar: "bg-emerald-500/80" },
  dramatic_pause: { label: "Dramatic Pause", color: "text-purple-300 bg-purple-500/20", bar: "bg-purple-500/80" },
  warm_outro: { label: "Warm Outro", color: "text-teal-300 bg-teal-500/20", bar: "bg-teal-500/80" },
};

const ALL_MOODS = Object.keys(MOOD_META) as BgmMood[];

function fmtSec(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(1).padStart(4, "0");
  return `${m}:${s}`;
}

export function BgmSceneDirectorPanel({
  fps,
  bridgeConnected,
  timelineDurationSec,
  timelineStartFrame,
  speechIntervals,
  sfxTimestamps,
  settings,
  onSettingsChange,
  trackIndex,
  replaceExisting,
  addMarkers,
  busyLabel,
  onBusyChange,
  onError,
  onSuccess,
  onRefreshHealth,
}: BgmSceneDirectorPanelProps) {
  const [engines, setEngines] = useState<BgmEngineInfo[]>([]);
  const [backend, setBackend] = useState<BgmBackendId>("procedural_bed");
  const [inputMode, setInputMode] = useState<"srt" | "json">("srt");
  const [range, setRange] = useState<MarkInOutState>(DEFAULT_MARK_IN_OUT);
  const [srtText, setSrtText] = useState("");
  const [scriptText, setScriptText] = useState("");
  const [cueJsonText, setCueJsonText] = useState("");
  const [useLocalLlm, setUseLocalLlm] = useState(false);

  const [jobId, setJobId] = useState<string>("");
  const [cueSheet, setCueSheet] = useState<BgmCueSheet | null>(null);
  const [sceneAudioUrls, setSceneAudioUrls] = useState<Record<string, string>>({});
  const [renderRes, setRenderRes] = useState<BgmMultiCueRenderResponse | null>(null);
  const [audioBust, setAudioBust] = useState<number>(Date.now());

  useEffect(() => {
    fetchBgmEngines()
      .then((res) => {
        setEngines(res.engines);
        setBackend(res.recommended_default);
      })
      .catch(() => {
        // Backend may not be restarted yet; default stays procedural_bed
      });
  }, []);

  const handleBuildCueSheet = async () => {
    onError(null);
    onSuccess(null);
    onBusyChange(
      inputMode === "json"
        ? "Validating bgm_cue_sheet.json against timeline..."
        : "Directing multi-scene YouTube BGM cue sheet from SRT & script..."
    );
    try {
      const res = await directBgmCueSheet({
        job_id: jobId || undefined,
        srt_text: inputMode === "srt" ? srtText : "",
        script_text: inputMode === "srt" ? scriptText : "",
        cue_sheet_json: inputMode === "json" ? cueJsonText : null,
        timeline_duration_sec: timelineDurationSec,
        preset: settings.preset,
        use_local_llm: useLocalLlm,
        clamp_to_timeline: bridgeConnected,
        ...toRangePayload(range),
      });
      setJobId(res.job_id);
      setCueSheet(res.cue_sheet);
      setSceneAudioUrls({});
      setRenderRes(null);
      onSuccess(
        `Built ${res.cue_sheet.scenes.length} scenes (${res.cue_sheet.global_bpm} BPM, ${res.cue_sheet.global_key}) + ${res.cue_sheet.silence_drops.length} silence drop(s).`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleUpdateScene = (idx: number, patch: Partial<BgmSceneCue>) => {
    if (!cueSheet) return;
    const nextScenes = cueSheet.scenes.map((sc, i) =>
      i === idx ? { ...sc, ...patch, audio_path: null } : sc
    );
    setCueSheet({ ...cueSheet, scenes: nextScenes });
  };

  const handleGenerateScene = async (idx: number, rerollSeed: boolean) => {
    if (!cueSheet || !jobId) return;
    const target = cueSheet.scenes[idx];
    const nextSeed = rerollSeed ? Math.floor(Math.random() * 9999999) + 1 : target.seed;
    const updatedScene = { ...target, seed: nextSeed, audio_path: null };

    onError(null);
    onSuccess(null);
    onBusyChange(`Generating scene "${updatedScene.label}" via ${backend}...`);
    try {
      const res = await generateBgmSceneAudio({
        job_id: jobId,
        scene: updatedScene,
        backend,
        allow_fallback: true,
      });
      const nextScenes = cueSheet.scenes.map((sc, i) =>
        i === idx ? { ...updatedScene, audio_path: res.audio_path } : sc
      );
      setCueSheet({ ...cueSheet, scenes: nextScenes });
      setSceneAudioUrls((prev) => ({
        ...prev,
        [updatedScene.id]: `${res.audio_url}?t=${Date.now()}`,
      }));
      onSuccess(
        `Generated "${updatedScene.label}" (${res.duration_sec.toFixed(1)}s via ${res.backend_used}${res.cached ? ", cached" : ""}).`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleAddSilenceDrop = () => {
    if (!cueSheet) return;
    const mid = Number((cueSheet.timeline_duration_sec * 0.5).toFixed(2));
    setCueSheet({
      ...cueSheet,
      silence_drops: [
        ...cueSheet.silence_drops,
        {
          start_sec: Math.max(1, mid - 0.45),
          end_sec: Math.min(cueSheet.timeline_duration_sec - 0.5, mid + 0.45),
          fade_out_ms: 140,
          fade_in_ms: 200,
          reason: "Pre-reveal silence drop",
        },
      ],
    });
  };

  const handleRemoveSilenceDrop = (idx: number) => {
    if (!cueSheet) return;
    setCueSheet({
      ...cueSheet,
      silence_drops: cueSheet.silence_drops.filter((_, i) => i !== idx),
    });
  };

  const handleRenderMultiCue = async (dispatchToResolve: boolean) => {
    if (!cueSheet || !jobId) return;
    onError(null);
    onSuccess(null);
    onBusyChange(
      dispatchToResolve
        ? `Rendering ${cueSheet.scenes.length} scenes + silence drops & applying to Resolve Track A${trackIndex}...`
        : `Rendering ${cueSheet.scenes.length} local BGM scenes + voice ducking preview...`
    );
    try {
      const res = await renderMulticueBgm({
        job_id: jobId,
        cue_sheet: cueSheet,
        backend,
        allow_fallback: true,
        speech_intervals: speechIntervals,
        sfx_timestamps_sec: sfxTimestamps,
        settings,
        timeline_fps: fps,
        timeline_start_frame: timelineStartFrame,
        track_index: trackIndex,
        bin_name: "SilenceCut_BGM",
        replace_existing: replaceExisting,
        add_markers: addMarkers,
        clamp_to_timeline: bridgeConnected,
        ...toRangePayload(range),
        build_preview_mix: true,
        dispatch_to_resolve: dispatchToResolve,
      });
      setRenderRes(res);
      setAudioBust(Date.now());
      onSuccess(
        dispatchToResolve
          ? `Placed ${res.scenes_rendered}-scene score (${res.silence_drops_applied} silence drops, ${res.bgm_lufs} LUFS) onto Resolve Track A${trackIndex}!`
          : `Rendered ${res.scenes_rendered}-scene preview (${res.bgm_lufs} LUFS, ${fmtSec(res.duration_sec)}).`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
      onRefreshHealth();
    }
  };

  return (
    <div className="space-y-4">
      <MarkInOutRangeBar
        value={range}
        onChange={setRange}
        compact
        label="Scene Director Range Scope"
        hint="Full Track directs BGM across the entire timeline; toggle Mark In / Out to restrict scenes to your range."
      />
      {/* Free Local Engine Selector */}
      <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
        <div className="mb-2.5 flex items-center justify-between">
          <div className="inline-flex items-center gap-2 text-xs font-semibold text-white">
            <Cpu className="h-4 w-4 text-emerald-400" />
            100% Free Local Music Engines (MacBook M2 Ready)
          </div>
          <span className="text-[11px] text-zinc-400">Zero cloud fees · Auto-fallback enabled</span>
        </div>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
          {engines.map((eng) => {
            const active = backend === eng.id;
            return (
              <button
                key={eng.id}
                type="button"
                title={eng.setup_hint}
                onClick={() => setBackend(eng.id)}
                className={`flex flex-col items-start rounded-xl border p-2.5 text-left transition ${
                  active
                    ? "border-emerald-400/80 bg-emerald-500/15 text-emerald-100"
                    : "border-zinc-800 bg-zinc-950/70 text-zinc-300 hover:border-zinc-700"
                }`}
              >
                <div className="flex w-full items-center justify-between gap-1">
                  <span className="text-xs font-semibold">{eng.name.split(" (")[0]}</span>
                  <span
                    className={`h-2 w-2 rounded-full ${
                      eng.available ? "bg-emerald-400" : "bg-zinc-600"
                    }`}
                  />
                </div>
                <span className="mt-0.5 text-[10px] text-zinc-400">
                  {eng.speed_hint} · ~{eng.ram_gb} GB RAM
                </span>
                <span className="mt-1 text-[10px] text-emerald-300/90">{eng.cost}</span>
              </button>
            );
          })}
        </div>
      </div>

      {/* Input Panel: SRT/Script OR Paste bgm_cue_sheet.json */}
      <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="inline-flex rounded-lg border border-zinc-800 bg-zinc-950 p-0.5 text-xs">
            <button
              type="button"
              onClick={() => setInputMode("srt")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 font-medium ${
                inputMode === "srt" ? "bg-amber-500 text-zinc-950" : "text-zinc-400 hover:text-zinc-200"
              }`}
            >
              <FileText className="h-3.5 w-3.5" />
              From Script / .SRT
            </button>
            <button
              type="button"
              onClick={() => setInputMode("json")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 font-medium ${
                inputMode === "json" ? "bg-amber-500 text-zinc-950" : "text-zinc-400 hover:text-zinc-200"
              }`}
            >
              <FileJson className="h-3.5 w-3.5" />
              Paste Gemini bgm_cue_sheet.json
            </button>
          </div>

          <div className="flex items-center gap-3 text-xs text-zinc-300">
            {inputMode === "srt" && (
              <label className="flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={useLocalLlm}
                  onChange={(e) => setUseLocalLlm(e.target.checked)}
                />
                Use local Qwen2.5-3B LLM
              </label>
            )}
            <label className="flex items-center gap-1.5">
              <span>Anti-pump gap:</span>
              <input
                type="number"
                min={0}
                max={2000}
                step={50}
                value={settings.min_swell_gap_ms ?? 550}
                onChange={(e) =>
                  onSettingsChange({
                    ...settings,
                    min_swell_gap_ms: Math.max(0, Number(e.target.value) || 550),
                  })
                }
                className="w-16 rounded border border-zinc-700 bg-zinc-950 px-1.5 py-0.5 text-right font-mono text-zinc-200"
              />
              <span className="text-zinc-500">ms</span>
            </label>
          </div>
        </div>

        {inputMode === "srt" ? (
          <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
            <textarea
              rows={5}
              value={srtText}
              onChange={(e) => setSrtText(e.target.value)}
              placeholder="Paste your .srt captions here (from Tab 2 Auto-Captions)..."
              className="w-full rounded-lg border border-zinc-800 bg-zinc-950 p-2.5 font-mono text-xs text-zinc-200 placeholder:text-zinc-600"
            />
            <textarea
              rows={5}
              value={scriptText}
              onChange={(e) => setScriptText(e.target.value)}
              placeholder="Optional: Paste your video script for richer mood detection..."
              className="w-full rounded-lg border border-zinc-800 bg-zinc-950 p-2.5 text-xs text-zinc-200 placeholder:text-zinc-600"
            />
          </div>
        ) : (
          <textarea
            rows={6}
            value={cueJsonText}
            onChange={(e) => setCueJsonText(e.target.value)}
            placeholder='Paste the JSON block generated by your Gemini `/bgm-director` skill here...'
            className="w-full rounded-lg border border-zinc-800 bg-zinc-950 p-2.5 font-mono text-xs text-zinc-200 placeholder:text-zinc-600"
          />
        )}

        <button
          type="button"
          disabled={Boolean(busyLabel)}
          onClick={handleBuildCueSheet}
          className="inline-flex items-center gap-2 rounded-lg bg-amber-500 px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-amber-400 disabled:opacity-40"
        >
          <Sparkles className="h-3.5 w-3.5" />
          Build Multi-Scene Cue Sheet
        </button>
      </div>

      {/* Interactive Scene Timeline & Editable Cue Cards */}
      {cueSheet && (
        <div className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs font-semibold text-white">
              Scene Score Timeline · {cueSheet.scenes.length} Scenes · {cueSheet.global_bpm} BPM ·{" "}
              {cueSheet.global_key} · {fmtSec(cueSheet.timeline_duration_sec)}
            </div>
            <button
              type="button"
              onClick={handleAddSilenceDrop}
              className="inline-flex items-center gap-1 rounded-md border border-rose-500/40 bg-rose-500/10 px-2.5 py-1 text-[11px] font-medium text-rose-200 hover:bg-rose-500/20"
            >
              <Plus className="h-3 w-3" />
              Add Silence Drop
            </button>
          </div>

          {/* Proportional Visual Bar */}
          <div className="relative flex h-9 w-full overflow-hidden rounded-lg border border-zinc-800 bg-zinc-950">
            {cueSheet.scenes.map((sc) => {
              const pct = Math.max(
                3,
                ((sc.end_sec - sc.start_sec) / Math.max(1, cueSheet.timeline_duration_sec)) * 100
              );
              const meta = MOOD_META[sc.mood];
              return (
                <div
                  key={sc.id}
                  style={{ width: `${pct}%` }}
                  title={`${sc.label} (${fmtSec(sc.start_sec)}–${fmtSec(sc.end_sec)})`}
                  className={`flex items-center justify-center border-r border-zinc-950/60 px-1 text-[10px] font-semibold text-zinc-950 truncate ${meta.bar}`}
                >
                  {meta.label}
                </div>
              );
            })}
            {cueSheet.silence_drops.map((d, i) => {
              const leftPct = (d.start_sec / Math.max(1, cueSheet.timeline_duration_sec)) * 100;
              const widthPct = Math.max(
                0.8,
                ((d.end_sec - d.start_sec) / Math.max(1, cueSheet.timeline_duration_sec)) * 100
              );
              return (
                <div
                  key={`drop-${i}`}
                  style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
                  title={`Silence Drop: ${d.reason}`}
                  className="pointer-events-none absolute top-0 bottom-0 bg-zinc-950/90 border-x border-rose-400"
                />
              );
            })}
          </div>

          {/* Scene Cards */}
          <div className="space-y-2.5">
            {cueSheet.scenes.map((sc, idx) => {
              const meta = MOOD_META[sc.mood];
              const previewSrc = sceneAudioUrls[sc.id];
              return (
                <div
                  key={sc.id}
                  className="space-y-2 rounded-xl border border-zinc-800 bg-zinc-950/70 p-3 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${meta.color}`}>
                        {fmtSec(sc.start_sec)} – {fmtSec(sc.end_sec)}
                      </span>
                      <select
                        value={sc.mood}
                        onChange={(e) => handleUpdateScene(idx, { mood: e.target.value as BgmMood })}
                        className="rounded border border-zinc-700 bg-zinc-900 px-2 py-0.5 text-xs text-zinc-200"
                      >
                        {ALL_MOODS.map((m) => (
                          <option key={m} value={m}>
                            {MOOD_META[m].label}
                          </option>
                        ))}
                      </select>
                      <span className="font-mono text-[11px] text-zinc-400">
                        {sc.bpm} BPM · {sc.musical_key} · Seed {sc.seed}
                      </span>
                    </div>

                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        disabled={Boolean(busyLabel)}
                        onClick={() => handleGenerateScene(idx, false)}
                        className="inline-flex items-center gap-1 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-200 hover:bg-zinc-800 disabled:opacity-40"
                      >
                        <Play className="h-3 w-3 text-emerald-400" />
                        Preview
                      </button>
                      <button
                        type="button"
                        disabled={Boolean(busyLabel)}
                        onClick={() => handleGenerateScene(idx, true)}
                        className="inline-flex items-center gap-1 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] text-amber-300 hover:bg-zinc-800 disabled:opacity-40"
                      >
                        <RefreshCw className="h-3 w-3" />
                        Re-roll Seed
                      </button>
                    </div>
                  </div>

                  <input
                    type="text"
                    value={sc.prompt}
                    onChange={(e) => handleUpdateScene(idx, { prompt: e.target.value })}
                    className="w-full rounded border border-zinc-800 bg-zinc-900/70 px-2.5 py-1 text-[11px] text-zinc-300"
                  />

                  {previewSrc && <audio controls src={previewSrc} className="h-7 w-full" />}
                </div>
              );
            })}
          </div>

          {/* Silence Drops List */}
          {cueSheet.silence_drops.length > 0 && (
            <div className="space-y-1.5 rounded-lg border border-rose-500/25 bg-rose-950/20 p-3 text-xs">
              <div className="inline-flex items-center gap-1.5 font-semibold text-rose-200">
                <VolumeX className="h-3.5 w-3.5" />
                Deliberate Pre-Reveal Silence Drops ({cueSheet.silence_drops.length})
              </div>
              {cueSheet.silence_drops.map((d, idx) => (
                <div key={idx} className="flex items-center justify-between gap-2 text-[11px] text-zinc-300">
                  <span className="font-mono text-rose-300">
                    {fmtSec(d.start_sec)} – {fmtSec(d.end_sec)}
                  </span>
                  <span className="flex-1 truncate text-zinc-400">{d.reason}</span>
                  <button
                    type="button"
                    onClick={() => handleRemoveSilenceDrop(idx)}
                    className="text-zinc-500 hover:text-rose-300"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))}
            </div>
          )}

          {/* Render & Apply Bar */}
          <div className="flex flex-wrap items-center justify-end gap-2 border-t border-zinc-800 pt-3">
            <button
              type="button"
              disabled={Boolean(busyLabel)}
              onClick={() => handleRenderMultiCue(false)}
              className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-900 px-3.5 py-2 text-xs font-semibold text-zinc-100 hover:bg-zinc-800 disabled:opacity-40"
            >
              <Play className="h-3.5 w-3.5 text-amber-400" />
              Render Full Multi-Cue Preview
            </button>
            <button
              type="button"
              disabled={!bridgeConnected || Boolean(busyLabel)}
              onClick={() => handleRenderMultiCue(true)}
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-emerald-400 disabled:opacity-40"
            >
              <Send className="h-3.5 w-3.5" />
              Apply Multi-Cue Score to Resolve (Track A{trackIndex})
            </button>
          </div>

          {renderRes && jobId && (
            <div className="flex flex-wrap items-center gap-3 rounded-lg border border-zinc-800 bg-zinc-950/70 p-2.5 text-xs">
              <span className="font-mono text-emerald-300">
                {renderRes.bgm_lufs} LUFS · {renderRes.scenes_rendered} scenes ·{" "}
                {renderRes.silence_drops_applied} drops
              </span>
              <audio
                controls
                src={getBgmAudioUrl(jobId, "arranged_bgm", audioBust)}
                className="h-8 flex-1"
              />
            </div>
          )}
        </div>
      )}
    </div>
  );
}
