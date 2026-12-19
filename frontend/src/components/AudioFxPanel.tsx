import { useCallback, useEffect, useRef, useState } from "react";
import {
  CheckSquare,
  Headphones,
  Layers,
  Plus,
  RefreshCw,
  Send,
  Sliders,
  Square,
  Trash2,
  Volume2,
  Wand2,
} from "lucide-react";
import {
  fetchAudioFxPresets,
  fetchResolveAudioClips,
  processAudioFx,
  type AudioFxId,
  type AudioFxPresetInfo,
  type AudioFxProcessResponse,
  type AudioFxSourceMode,
  type AudioFxStep,
  type TimelineAudioClipInfo,
} from "../audioFxApi";
import {
  DEFAULT_MARK_IN_OUT,
  MarkInOutRangeBar,
  toRangePayload,
  type MarkInOutState,
} from "./MarkInOutRangeBar";
import { useWorkflowStepBinding } from "../workflowContext";

interface AudioFxPanelProps {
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

function fmtSec(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(1).padStart(4, "0");
  return `${m}:${s}`;
}

export function AudioFxPanel({
  sourceMode,
  filePath,
  fps,
  bridgeConnected,
  busyLabel,
  onBusyChange,
  onError,
  onSuccess,
  onRefreshHealth,
}: AudioFxPanelProps) {
  const [presets, setPresets] = useState<AudioFxPresetInfo[]>([]);
  const [fxMode, setFxMode] = useState<AudioFxSourceMode>(
    sourceMode === "file" ? "file" : "resolve_clips"
  );
  const [sourceTrack, setSourceTrack] = useState(1);
  const [range, setRange] = useState<MarkInOutState>(DEFAULT_MARK_IN_OUT);
  const [targetTrack, setTargetTrack] = useState(6);
  const [audioTrackCount, setAudioTrackCount] = useState(1);
  const [clips, setClips] = useState<TimelineAudioClipInfo[]>([]);
  const [selectedIndices, setSelectedIndices] = useState<number[]>([]);
  const [rangeStart, setRangeStart] = useState(0);
  const [rangeEnd, setRangeEnd] = useState(5);

  const [presetId, setPresetId] = useState<AudioFxId>("telephone");
  const [steps, setSteps] = useState<AudioFxStep[]>([
    {
      effect_id: "telephone",
      enabled: true,
      intensity: 0.75,
      mix: 1.0,
      delay_ms: 220,
      decay: 0.45,
      semitones: -3,
      cutoff_hz: 520,
    },
  ]);
  const [fadeInMs, setFadeInMs] = useState(15);
  const [fadeOutMs, setFadeOutMs] = useState(15);
  const [outputGainDb, setOutputGainDb] = useState(0);
  const [muteOriginalClips, setMuteOriginalClips] = useState(false);
  const [replaceExisting, setReplaceExisting] = useState(true);

  const [result, setResult] = useState<AudioFxProcessResponse | null>(null);
  const [abMode, setAbMode] = useState<"fx" | "raw">("fx");
  const workflowHydratedRef = useRef(false);

  useWorkflowStepBinding("audio_fx", {
    getConfig: () => ({
      fx_mode: fxMode,
      source_track: sourceTrack,
      target_track: targetTrack,
      range,
      range_start: rangeStart,
      range_end: rangeEnd,
      preset_id: presetId,
      steps,
      fade_in_ms: fadeInMs,
      fade_out_ms: fadeOutMs,
      output_gain_db: outputGainDb,
      mute_original_clips: muteOriginalClips,
      replace_existing: replaceExisting,
      selected_indices: selectedIndices,
    }),
    loadConfig: (cfg) => {
      workflowHydratedRef.current = true;
      if (cfg.fx_mode === "resolve_clips" || cfg.fx_mode === "resolve_range" || cfg.fx_mode === "file") {
        setFxMode(cfg.fx_mode);
      }
      if (typeof cfg.source_track === "number") setSourceTrack(cfg.source_track);
      if (typeof cfg.target_track === "number") setTargetTrack(cfg.target_track);
      if (cfg.range && typeof cfg.range === "object") {
        setRange({ ...DEFAULT_MARK_IN_OUT, ...(cfg.range as Partial<MarkInOutState>) });
      }
      if (typeof cfg.range_start === "number") setRangeStart(cfg.range_start);
      if (typeof cfg.range_end === "number") setRangeEnd(cfg.range_end);
      if (typeof cfg.preset_id === "string") setPresetId(cfg.preset_id as AudioFxId);
      if (Array.isArray(cfg.steps)) {
        setSteps((cfg.steps as AudioFxStep[]).map((s) => ({ ...s })));
      }
      if (typeof cfg.fade_in_ms === "number") setFadeInMs(cfg.fade_in_ms);
      if (typeof cfg.fade_out_ms === "number") setFadeOutMs(cfg.fade_out_ms);
      if (typeof cfg.output_gain_db === "number") setOutputGainDb(cfg.output_gain_db);
      if (typeof cfg.mute_original_clips === "boolean") setMuteOriginalClips(cfg.mute_original_clips);
      if (typeof cfg.replace_existing === "boolean") setReplaceExisting(cfg.replace_existing);
      if (Array.isArray(cfg.selected_indices)) {
        setSelectedIndices(cfg.selected_indices.filter((n): n is number => typeof n === "number"));
      }
    },
    getSummary: () => `Audio FX · ${presetId} · A${sourceTrack}→A${targetTrack}`,
    getTrackIndex: () => targetTrack,
  });

  useEffect(() => {
    if (sourceMode === "file") {
      setFxMode("file");
    } else if (fxMode === "file") {
      setFxMode("resolve_clips");
    }
  }, [sourceMode, fxMode]);

  useEffect(() => {
    fetchAudioFxPresets()
      .then((list) => {
        setPresets(list);
        if (list.length > 0 && !workflowHydratedRef.current) {
          setPresetId(list[0].id);
          setSteps([{ ...list[0].default_step }]);
        }
      })
      .catch((err) => onError(err instanceof Error ? err.message : String(err)));
  }, [onError]);

  const loadClips = useCallback(async () => {
    if (!bridgeConnected) return;
    onError(null);
    try {
      const data = await fetchResolveAudioClips(sourceTrack, toRangePayload(range));
      setClips(data.clips);
      setAudioTrackCount(data.audio_track_count);
      if (!workflowHydratedRef.current) {
        setSelectedIndices(data.clips.length > 0 ? [data.clips[0].clip_index] : []);
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    }
  }, [bridgeConnected, sourceTrack, range, onError]);

  useEffect(() => {
    if (bridgeConnected && fxMode !== "file") {
      loadClips();
    }
  }, [bridgeConnected, fxMode, loadClips]);

  const selectPreset = (preset: AudioFxPresetInfo) => {
    setPresetId(preset.id);
    setSteps([{ ...preset.default_step }]);
  };

  const addStackSlot = () => {
    if (steps.length >= 3 || presets.length === 0) return;
    const fallback = presets.find((p) => p.id === "cinematic_reverb") ?? presets[0];
    setSteps((prev) => [...prev, { ...fallback.default_step }]);
  };

  const updateStep = (idx: number, patch: Partial<AudioFxStep>) => {
    setSteps((prev) => prev.map((s, i) => (i === idx ? { ...s, ...patch } : s)));
  };

  const removeStep = (idx: number) => {
    if (steps.length <= 1) return;
    setSteps((prev) => prev.filter((_, i) => i !== idx));
  };

  const toggleClip = (clipIndex: number) => {
    setSelectedIndices((prev) =>
      prev.includes(clipIndex) ? prev.filter((i) => i !== clipIndex) : [...prev, clipIndex]
    );
  };

  const runProcess = async (dispatchToResolve: boolean) => {
    onError(null);
    onSuccess(null);
    onBusyChange(
      dispatchToResolve
        ? `Rendering Audio FX & placing on Track A${targetTrack}...`
        : "Rendering lightweight FFmpeg Audio FX preview..."
    );
    try {
      const res = await processAudioFx({
        source_mode: fxMode,
        file_path: fxMode === "file" ? filePath.trim() : null,
        source_audio_track: sourceTrack,
        selected_clip_indices: selectedIndices,
        range_start_sec: rangeStart,
        range_end_sec: rangeEnd,
        ...toRangePayload(range),
        settings: {
          preset_id: presetId,
          steps,
          fade_in_ms: fadeInMs,
          fade_out_ms: fadeOutMs,
          output_gain_db: outputGainDb,
        },
        target_audio_track: targetTrack,
        bin_name: "SilenceCut_AudioFX",
        mute_original_clips: muteOriginalClips,
        replace_existing: replaceExisting,
        dispatch_to_resolve: dispatchToResolve,
        timeline_fps: fps,
      });
      setResult(res);
      setAbMode("fx");
      onSuccess(
        dispatchToResolve
          ? `Placed ${res.clips.length} Audio FX clip(s) on Track A${targetTrack} (0% live Fairlight CPU load).`
          : `Rendered ${res.clips.length} Audio FX preview clip(s). Audition Original vs FX below.`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
      onRefreshHealth();
    }
  };

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      {/* Left: Presets & Stackable Chain */}
      <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-5">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
              <Sliders className="h-4 w-4 text-amber-400" />
              Fairlight-Style Audio Effects
            </h2>
            <p className="text-[11px] text-zinc-400">
              Lightweight FFmpeg CPU DSP · 0% live Resolve playback load
            </p>
          </div>
          <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
            Tab 8
          </span>
        </div>

        <MarkInOutRangeBar
          value={range}
          onChange={setRange}
          compact
          hint="Full Track lists & processes all clips on the selected audio track; toggle Mark In / Out to scope to a range."
        />

        {/* 1-Click Presets Grid */}
        <div className="grid grid-cols-3 gap-1.5">
          {presets.map((p) => (
            <button
              key={p.id}
              type="button"
              onClick={() => selectPreset(p)}
              title={`${p.description} — ${p.use_case}`}
              className={`rounded-lg border px-2 py-2 text-left transition ${
                presetId === p.id
                  ? "border-amber-400 bg-amber-500/15 text-amber-200"
                  : "border-zinc-800 bg-zinc-950/70 text-zinc-300 hover:border-zinc-700"
              }`}
            >
              <div className="truncate text-xs font-semibold">{p.label}</div>
              <div className="truncate text-[10px] text-zinc-400">{p.category}</div>
            </button>
          ))}
        </div>

        {/* Stackable FX Rack (up to 3 slots) */}
        <div className="space-y-2.5 border-t border-zinc-800 pt-3">
          <div className="flex items-center justify-between">
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-zinc-200">
              <Layers className="h-3.5 w-3.5 text-amber-400" />
              Effect Rack ({steps.length}/3)
            </span>
            {steps.length < 3 && (
              <button
                type="button"
                onClick={addStackSlot}
                className="inline-flex items-center gap-1 rounded-md border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-200 hover:bg-zinc-800"
              >
                <Plus className="h-3 w-3" /> Stack FX
              </button>
            )}
          </div>

          {steps.map((step, idx) => (
            <div
              key={idx}
              className="space-y-2 rounded-lg border border-zinc-800 bg-zinc-950/70 p-3 text-xs"
            >
              <div className="flex items-center justify-between gap-2">
                <select
                  value={step.effect_id}
                  onChange={(e) => {
                    const nextId = e.target.value as AudioFxId;
                    const found = presets.find((p) => p.id === nextId);
                    updateStep(idx, found ? { ...found.default_step } : { effect_id: nextId });
                  }}
                  className="flex-1 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-xs text-white"
                >
                  {presets.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.label} ({p.category})
                    </option>
                  ))}
                </select>
                {steps.length > 1 && (
                  <button
                    type="button"
                    onClick={() => removeStep(idx)}
                    className="rounded p-1 text-zinc-400 hover:bg-zinc-800 hover:text-red-400"
                    title="Remove effect slot"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                )}
              </div>

              <label className="block space-y-1">
                <div className="flex justify-between text-[11px] text-zinc-400">
                  <span>Intensity</span>
                  <span className="font-mono text-amber-300">{Math.round(step.intensity * 100)}%</span>
                </div>
                <input
                  type="range"
                  min={0.1}
                  max={1}
                  step={0.05}
                  value={step.intensity}
                  onChange={(e) => updateStep(idx, { intensity: Number(e.target.value) })}
                  className="w-full"
                />
              </label>

              {step.effect_id === "muffled_underwater" && (
                <label className="block space-y-1">
                  <div className="flex justify-between text-[11px] text-zinc-400">
                    <span>Low-Pass Cutoff</span>
                    <span className="font-mono text-sky-300">{Math.round(step.cutoff_hz)} Hz</span>
                  </div>
                  <input
                    type="range"
                    min={220}
                    max={1800}
                    step={20}
                    value={step.cutoff_hz}
                    onChange={(e) => updateStep(idx, { cutoff_hz: Number(e.target.value) })}
                    className="w-full"
                  />
                </label>
              )}

              {(step.effect_id === "echo_slapback" || step.effect_id === "cinematic_reverb") && (
                <div className="grid grid-cols-2 gap-2">
                  <label className="block space-y-1">
                    <div className="flex justify-between text-[11px] text-zinc-400">
                      <span>Delay</span>
                      <span className="font-mono text-amber-300">{Math.round(step.delay_ms)}ms</span>
                    </div>
                    <input
                      type="range"
                      min={40}
                      max={step.effect_id === "cinematic_reverb" ? 260 : 800}
                      step={10}
                      value={step.delay_ms}
                      onChange={(e) => updateStep(idx, { delay_ms: Number(e.target.value) })}
                      className="w-full"
                    />
                  </label>
                  <label className="block space-y-1">
                    <div className="flex justify-between text-[11px] text-zinc-400">
                      <span>Decay / Tail</span>
                      <span className="font-mono text-amber-300">{Math.round(step.decay * 100)}%</span>
                    </div>
                    <input
                      type="range"
                      min={0.1}
                      max={0.85}
                      step={0.05}
                      value={step.decay}
                      onChange={(e) => updateStep(idx, { decay: Number(e.target.value) })}
                      className="w-full"
                    />
                  </label>
                </div>
              )}

              {step.effect_id === "pitch_shift" && (
                <label className="block space-y-1">
                  <div className="flex justify-between text-[11px] text-zinc-400">
                    <span>Semitones</span>
                    <span className="font-mono text-purple-300">
                      {step.semitones > 0 ? `+${step.semitones}` : step.semitones} st
                    </span>
                  </div>
                  <input
                    type="range"
                    min={-12}
                    max={12}
                    step={0.5}
                    value={step.semitones}
                    onChange={(e) => updateStep(idx, { semitones: Number(e.target.value) })}
                    className="w-full"
                  />
                </label>
              )}
            </div>
          ))}
        </div>

        {/* Edge Fades & Output Trim */}
        <div className="grid grid-cols-3 gap-2 border-t border-zinc-800 pt-3 text-xs">
          <label className="space-y-1">
            <span className="text-[11px] text-zinc-400">Fade In (ms)</span>
            <input
              type="number"
              min={0}
              max={1500}
              value={fadeInMs}
              onChange={(e) => setFadeInMs(Number(e.target.value) || 0)}
              className="w-full rounded border border-zinc-700 bg-zinc-950 px-2 py-1 text-zinc-200"
            />
          </label>
          <label className="space-y-1">
            <span className="text-[11px] text-zinc-400">Fade Out (ms)</span>
            <input
              type="number"
              min={0}
              max={1500}
              value={fadeOutMs}
              onChange={(e) => setFadeOutMs(Number(e.target.value) || 0)}
              className="w-full rounded border border-zinc-700 bg-zinc-950 px-2 py-1 text-zinc-200"
            />
          </label>
          <label className="space-y-1">
            <span className="text-[11px] text-zinc-400">Trim (dB)</span>
            <input
              type="number"
              min={-12}
              max={12}
              step={0.5}
              value={outputGainDb}
              onChange={(e) => setOutputGainDb(Number(e.target.value) || 0)}
              className="w-full rounded border border-zinc-700 bg-zinc-950 px-2 py-1 text-zinc-200"
            />
          </label>
        </div>
      </section>

      {/* Right: Target Clips / Range + A/B Audition + Dispatch */}
      <section className="space-y-4 lg:col-span-7">
        <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1.5 text-xs">
              {(
                [
                  ["resolve_clips", "Select Timeline Clips"],
                  ["resolve_range", "Time Range"],
                  ["file", "Local File"],
                ] as Array<[AudioFxSourceMode, string]>
              ).map(([m, lbl]) => (
                <button
                  key={m}
                  type="button"
                  onClick={() => setFxMode(m)}
                  className={`rounded-lg border px-2.5 py-1.5 font-medium ${
                    fxMode === m
                      ? "border-amber-400 bg-amber-500/15 text-amber-200"
                      : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200"
                  }`}
                >
                  {lbl}
                </button>
              ))}
            </div>

            {fxMode !== "file" && (
              <div className="flex items-center gap-2 text-xs">
                <span className="text-zinc-400">Source:</span>
                <select
                  value={sourceTrack}
                  onChange={(e) => setSourceTrack(Number(e.target.value))}
                  className="rounded border border-zinc-700 bg-zinc-950 px-2 py-1 text-zinc-200"
                >
                  {Array.from({ length: Math.max(audioTrackCount, 6) }, (_, i) => i + 1).map((n) => (
                    <option key={n} value={n}>
                      Track A{n}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  onClick={loadClips}
                  disabled={!bridgeConnected}
                  className="rounded border border-zinc-700 bg-zinc-900 p-1.5 text-zinc-300 hover:bg-zinc-800 disabled:opacity-40"
                  title="Refresh clips from Resolve"
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                </button>
              </div>
            )}
          </div>

          {fxMode === "resolve_clips" && (
            <div className="max-h-56 space-y-1.5 overflow-y-auto pr-1">
              {clips.length === 0 ? (
                <p className="py-6 text-center text-xs text-zinc-500">
                  {bridgeConnected
                    ? `No clips found on Track A${sourceTrack}. Click refresh or switch track.`
                    : "Connect DaVinci Resolve bridge (Workspace → Scripts → SilenceCut) or switch to Local File mode."}
                </p>
              ) : (
                clips.map((c) => {
                  const checked = selectedIndices.includes(c.clip_index);
                  return (
                    <button
                      key={c.clip_index}
                      type="button"
                      onClick={() => toggleClip(c.clip_index)}
                      className={`flex w-full items-center justify-between rounded-lg border px-3 py-2 text-left text-xs transition ${
                        checked
                          ? "border-amber-400/70 bg-amber-500/10 text-white"
                          : "border-zinc-800 bg-zinc-950/60 text-zinc-300 hover:border-zinc-700"
                      }`}
                    >
                      <span className="inline-flex items-center gap-2 truncate">
                        {checked ? (
                          <CheckSquare className="h-3.5 w-3.5 text-amber-400" />
                        ) : (
                          <Square className="h-3.5 w-3.5 text-zinc-500" />
                        )}
                        <span className="truncate font-medium">{c.name}</span>
                      </span>
                      <span className="shrink-0 font-mono text-[11px] text-zinc-400">
                        {fmtSec(c.tl_start)}–{fmtSec(c.tl_end)} ({c.duration_sec.toFixed(1)}s)
                      </span>
                    </button>
                  );
                })
              )}
            </div>
          )}

          {fxMode === "resolve_range" && (
            <div className="grid grid-cols-2 gap-3 text-xs">
              <label className="space-y-1">
                <span className="text-zinc-400">Start Time (sec)</span>
                <input
                  type="number"
                  min={0}
                  step={0.5}
                  value={rangeStart}
                  onChange={(e) => setRangeStart(Number(e.target.value) || 0)}
                  className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-white"
                />
              </label>
              <label className="space-y-1">
                <span className="text-zinc-400">End Time (sec)</span>
                <input
                  type="number"
                  min={0.5}
                  step={0.5}
                  value={rangeEnd}
                  onChange={(e) => setRangeEnd(Number(e.target.value) || 1)}
                  className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-white"
                />
              </label>
            </div>
          )}

          {fxMode === "file" && (
            <p className="rounded-lg border border-zinc-800 bg-zinc-950/60 px-3 py-2 text-xs text-zinc-300">
              Using local file from top Source bar:{" "}
              <span className="font-mono text-amber-300">{filePath || "(enter a file path above)"}</span>
            </p>
          )}

          {/* Placement options & Action Buttons */}
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-zinc-800 pt-3 text-xs">
            <div className="flex flex-wrap items-center gap-3">
              <label className="flex items-center gap-1.5 text-zinc-300">
                Target Track:
                <select
                  value={targetTrack}
                  onChange={(e) => setTargetTrack(Number(e.target.value))}
                  className="rounded border border-zinc-700 bg-zinc-950 px-2 py-1 text-zinc-200"
                >
                  {[2, 3, 4, 5, 6, 7, 8].map((n) => (
                    <option key={n} value={n}>
                      A{n}
                    </option>
                  ))}
                </select>
              </label>
              <label className="flex items-center gap-1.5 text-zinc-300">
                <input
                  type="checkbox"
                  checked={muteOriginalClips}
                  onChange={(e) => setMuteOriginalClips(e.target.checked)}
                />
                Disable original clip(s)
              </label>
              <label className="flex items-center gap-1.5 text-zinc-300">
                <input
                  type="checkbox"
                  checked={replaceExisting}
                  onChange={(e) => setReplaceExisting(e.target.checked)}
                />
                Replace prior FX
              </label>
            </div>

            <div className="flex items-center gap-2">
              <button
                type="button"
                disabled={Boolean(busyLabel)}
                onClick={() => runProcess(false)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-amber-400/50 bg-amber-500/15 px-3.5 py-2 text-xs font-semibold text-amber-200 hover:bg-amber-500/25 disabled:opacity-40"
              >
                <Wand2 className="h-3.5 w-3.5" />
                Preview FX
              </button>
              <button
                type="button"
                disabled={Boolean(busyLabel) || !bridgeConnected}
                onClick={() => runProcess(true)}
                className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-emerald-400 disabled:opacity-40"
              >
                <Send className="h-3.5 w-3.5" />
                Place on Track A{targetTrack}
              </button>
            </div>
          </div>
        </div>

        {/* Instant Browser A/B Audition Player */}
        {result && result.clips.length > 0 && (
          <div className="space-y-3 rounded-xl border border-emerald-500/25 bg-zinc-900/40 p-4">
            <div className="flex items-center justify-between">
              <h3 className="flex items-center gap-2 text-sm font-semibold text-white">
                <Headphones className="h-4 w-4 text-emerald-400" />
                Instant A/B Audition ({result.clips.length} clip{result.clips.length > 1 ? "s" : ""})
              </h3>
              <div className="inline-flex rounded-lg border border-zinc-700 bg-zinc-950 p-0.5 text-xs">
                <button
                  type="button"
                  onClick={() => setAbMode("fx")}
                  className={`rounded-md px-2.5 py-1 font-medium ${
                    abMode === "fx" ? "bg-amber-500 text-zinc-950" : "text-zinc-400"
                  }`}
                >
                  Processed FX
                </button>
                <button
                  type="button"
                  onClick={() => setAbMode("raw")}
                  className={`rounded-md px-2.5 py-1 font-medium ${
                    abMode === "raw" ? "bg-zinc-700 text-white" : "text-zinc-400"
                  }`}
                >
                  Original
                </button>
              </div>
            </div>

            <div className="space-y-2.5">
              {result.clips.map((c, idx) => (
                <div
                  key={`${c.label}-${idx}`}
                  className="space-y-1.5 rounded-lg border border-zinc-800 bg-zinc-950/70 p-3 text-xs"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="inline-flex items-center gap-1.5 font-medium text-zinc-100">
                      <Volume2 className="h-3.5 w-3.5 text-amber-400" />
                      {c.label}
                    </span>
                    <span className="font-mono text-[11px] text-zinc-400">
                      @ {fmtSec(c.offset_sec)} · {c.duration_sec.toFixed(2)}s · RMS {c.rms_before_db}→
                      {c.rms_after_db} dBFS
                    </span>
                  </div>
                  <audio
                    key={`${c.output_wav_path}-${abMode}`}
                    controls
                    src={abMode === "fx" ? c.preview_url : c.raw_preview_url}
                    className="h-8 w-full"
                  />
                </div>
              ))}
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
