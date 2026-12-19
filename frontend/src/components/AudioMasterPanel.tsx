import { useEffect, useMemo, useState } from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Copy,
  Layers,
  Lock,
  Mic,
  Music,
  Radio,
  RefreshCw,
  Sliders,
  Sparkles,
  Volume2,
  Wand2,
  Zap,
} from "lucide-react";
import {
  applyAudioMasterMix,
  fetchAudioMasterPresets,
  renderAudioMasterMix,
  scanAudioMasterTimeline,
  type AudioMasterClipInfo,
  type AudioMasterMixSettings,
  type AudioMasterOutputMode,
  type AudioMasterPresetInfo,
  type AudioMasterRenderResponse,
  type AudioMasterScanResponse,
  type AudioMasterTrackInfo,
  type AudioRole,
} from "../audioMasterApi";
import {
  DEFAULT_MARK_IN_OUT,
  MarkInOutRangeBar,
  toRangePayload,
  type MarkInOutState,
} from "./MarkInOutRangeBar";
import { useWorkflowStepBinding } from "../workflowContext";

interface AudioMasterPanelProps {
  fps: number;
  bridgeConnected: boolean;
  busyLabel: string | null;
  onBusyChange: (label: string | null) => void;
  onError: (msg: string | null) => void;
  onSuccess: (msg: string | null) => void;
  onRefreshHealth: () => void;
  onApplied?: () => void;
}

const DEFAULT_SETTINGS: AudioMasterMixSettings = {
  preset: "youtube_punchy",
  use_measured_vo_anchor: true,
  keep_vo_untouched: true,
  voiceover_target_lufs: -14.0,
  script_sfx_rel_db: -6.0,
  icon_sfx_rel_db: -8.0,
  broll_sfx_rel_db: -7.5,
  ambience_rel_db: -15.0,
  bgm_rel_db: -8.5,
  broll_sfx_duck_under_vo_db: 3.0,
  ambience_duck_under_vo_db: 3.5,
  bgm_duck_under_vo_db: 3.0,
  bgm_duck_under_sfx_db: 1.5,
  bgm_vocal_pocket_db: 2.5,
  duck_attack_ms: 45.0,
  duck_release_ms: 320.0,
  max_clip_boost_db: 18.0,
  max_clip_cut_db: 24.0,
  ceiling_dbfs: -1.0,
};

const ROLE_OPTIONS: Array<{ value: AudioRole; label: string; badgeClass: string }> = [
  {
    value: "voiceover",
    label: "Voiceover (A1 Anchor)",
    badgeClass: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
  },
  {
    value: "script_sfx",
    label: "Script / VO SFX",
    badgeClass: "border-amber-500/40 bg-amber-500/15 text-amber-300",
  },
  {
    value: "icon_sfx",
    label: "Icon / Pop-up SFX",
    badgeClass: "border-pink-500/40 bg-pink-500/15 text-pink-300",
  },
  {
    value: "broll_sfx",
    label: "B-Roll Linked SFX",
    badgeClass: "border-sky-500/40 bg-sky-500/15 text-sky-300",
  },
  {
    value: "bgm",
    label: "BGM (Music)",
    badgeClass: "border-purple-500/40 bg-purple-500/15 text-purple-300",
  },
  {
    value: "ambience",
    label: "Ambience / Room",
    badgeClass: "border-teal-500/40 bg-teal-500/15 text-teal-300",
  },
  {
    value: "ignore",
    label: "Ignore Track",
    badgeClass: "border-zinc-700 bg-zinc-900 text-zinc-400",
  },
];

function getEffectiveAnchor(settings: AudioMasterMixSettings, voAnchorLufs: number | null): number {
  if (settings.use_measured_vo_anchor && voAnchorLufs !== null && voAnchorLufs > -60) {
    return voAnchorLufs;
  }
  return settings.voiceover_target_lufs;
}

function getRoleTargetLufs(
  role: AudioRole,
  s: AudioMasterMixSettings,
  voAnchorLufs: number | null
): number {
  const anchor = getEffectiveAnchor(s, voAnchorLufs);
  if (role === "voiceover") return anchor;
  if (role === "script_sfx") return anchor + s.script_sfx_rel_db;
  if (role === "icon_sfx") return anchor + s.icon_sfx_rel_db;
  if (role === "broll_sfx") return anchor + s.broll_sfx_rel_db;
  if (role === "ambience") return anchor + s.ambience_rel_db;
  if (role === "bgm") return anchor + s.bgm_rel_db;
  return -70.0;
}

function previewClipGain(
  clip: AudioMasterClipInfo,
  role: AudioRole,
  settings: AudioMasterMixSettings,
  voAnchorLufs: number | null
): { target: number; autoGain: number; finalGain: number; predicted: number; untouched: boolean } {
  const target = getRoleTargetLufs(role, settings, voAnchorLufs);
  if (role === "voiceover" && settings.keep_vo_untouched) {
    return {
      target: Number(target.toFixed(1)),
      autoGain: 0,
      finalGain: 0,
      predicted: clip.raw_lufs,
      untouched: true,
    };
  }
  if (role === "ignore" || clip.skip || !clip.enabled || !clip.measured || clip.raw_lufs <= -65) {
    return { target, autoGain: 0, finalGain: 0, predicted: clip.raw_lufs, untouched: false };
  }
  const rawDelta = target - clip.raw_lufs;
  const autoGain = Math.max(-settings.max_clip_cut_db, Math.min(settings.max_clip_boost_db, rawDelta));
  let finalGain = autoGain + clip.user_trim_db;
  const maxSafe = settings.ceiling_dbfs - clip.raw_peak_dbfs;
  const allowance =
    role === "voiceover" || role === "script_sfx" || role === "icon_sfx"
      ? 2.5
      : role === "broll_sfx"
        ? 2.0
        : 1.0;
  if (finalGain > maxSafe + allowance) {
    finalGain = maxSafe + allowance;
  }
  return {
    target: Number(target.toFixed(1)),
    autoGain: Number(autoGain.toFixed(1)),
    finalGain: Number(finalGain.toFixed(1)),
    predicted: Number((clip.raw_lufs + finalGain).toFixed(1)),
    untouched: false,
  };
}

function fmtTime(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(1).padStart(4, "0");
  return `${m}:${s}`;
}

function fmtDb(val: number): string {
  const sign = val > 0.05 ? "+" : "";
  return `${sign}${val.toFixed(1)} dB`;
}

export function AudioMasterPanel({
  fps,
  bridgeConnected,
  busyLabel,
  onBusyChange,
  onError,
  onSuccess,
  onRefreshHealth,
  onApplied,
}: AudioMasterPanelProps) {
  const [presets, setPresets] = useState<AudioMasterPresetInfo[]>([]);
  const [settings, setSettings] = useState<AudioMasterMixSettings>(DEFAULT_SETTINGS);
  const [scanData, setScanData] = useState<AudioMasterScanResponse | null>(null);
  const [range, setRange] = useState<MarkInOutState>(DEFAULT_MARK_IN_OUT);
  const [tracks, setTracks] = useState<AudioMasterTrackInfo[]>([]);
  const [expandedTracks, setExpandedTracks] = useState<Record<number, boolean>>({});
  const [renderData, setRenderData] = useState<AudioMasterRenderResponse | null>(null);

  // Default: Non-destructive Duplicated Timeline with In-Place Same-Track Clip Replacement
  const [outputMode, setOutputMode] = useState<AudioMasterOutputMode>("in_place_duplicated_timeline");
  const [duplicateTimeline, setDuplicateTimeline] = useState(true);
  const [muteSourceTracks, setMuteSourceTracks] = useState(true);
  const [replaceExisting, setReplaceExisting] = useState(true);

  useWorkflowStepBinding("audio_master", {
    getConfig: () => ({
      settings: { ...settings },
      range: { ...range },
      output_mode: outputMode,
      duplicate_timeline: duplicateTimeline,
      mute_source_tracks: muteSourceTracks,
      replace_existing: replaceExisting,
    }),
    loadConfig: (cfg) => {
      if (cfg.settings && typeof cfg.settings === "object") {
        setSettings((prev) => ({ ...prev, ...(cfg.settings as Partial<AudioMasterMixSettings>) }));
      }
      if (cfg.range && typeof cfg.range === "object") {
        setRange((prev) => ({ ...prev, ...(cfg.range as Partial<MarkInOutState>) }));
      }
      if (
        cfg.output_mode === "in_place_duplicated_timeline" ||
        cfg.output_mode === "per_role_stems" ||
        cfg.output_mode === "single_master"
      ) {
        setOutputMode(cfg.output_mode);
      }
      if (typeof cfg.duplicate_timeline === "boolean") setDuplicateTimeline(cfg.duplicate_timeline);
      if (typeof cfg.mute_source_tracks === "boolean") setMuteSourceTracks(cfg.mute_source_tracks);
      if (typeof cfg.replace_existing === "boolean") setReplaceExisting(cfg.replace_existing);
    },
    getSummary: () =>
      `${settings.preset} · ${outputMode === "in_place_duplicated_timeline" ? "In-Place Dup" : outputMode} (BGM ${settings.bgm_rel_db} dB)`,
    getTrackIndex: () => 1,
  });

  useEffect(() => {
    fetchAudioMasterPresets()
      .then(setPresets)
      .catch(() => {
        // Fallback silently to default settings
      });
  }, []);

  const voAnchorLufs = scanData?.vo_anchor_lufs ?? null;
  const effectiveAnchor = getEffectiveAnchor(settings, voAnchorLufs);

  const applyPreset = (p: AudioMasterPresetInfo) => {
    setSettings((prev) => ({
      ...prev,
      preset: p.id,
      voiceover_target_lufs: p.voiceover_target_lufs,
      script_sfx_rel_db: p.script_sfx_rel_db,
      icon_sfx_rel_db: p.icon_sfx_rel_db,
      broll_sfx_rel_db: p.broll_sfx_rel_db,
      ambience_rel_db: p.ambience_rel_db,
      bgm_rel_db: p.bgm_rel_db,
      broll_sfx_duck_under_vo_db: p.broll_sfx_duck_under_vo_db,
      ambience_duck_under_vo_db: p.ambience_duck_under_vo_db,
      bgm_duck_under_vo_db: p.bgm_duck_under_vo_db,
      bgm_duck_under_sfx_db: p.bgm_duck_under_sfx_db,
      bgm_vocal_pocket_db: p.bgm_vocal_pocket_db ?? 2.5,
      ceiling_dbfs: p.ceiling_dbfs,
    }));
  };

  const activeTrackSummary = useMemo(() => {
    const activeTracks = tracks.filter((t) => t.role !== "ignore");
    const activeClips = activeTracks.reduce(
      (acc, t) => acc + t.clips.filter((c) => !c.skip && c.enabled).length,
      0
    );
    const a2PlusClips = activeTracks
      .filter((t) => t.track_index >= 2)
      .reduce((acc, t) => acc + t.clips.filter((c) => !c.skip && c.enabled).length, 0);
    const roles = new Set(activeTracks.map((t) => t.role));
    return {
      activeTracksCount: activeTracks.length,
      activeClips,
      a2PlusClips,
      activeRolesCount: roles.size,
    };
  }, [tracks]);

  const handleScan = async () => {
    onError(null);
    onSuccess(null);
    onBusyChange("Scanning Track A1 voiceover anchor & classifying all SFX/BGM tracks...");
    try {
      const res = await scanAudioMasterTimeline(settings, true, toRangePayload(range));
      setScanData(res);
      setTracks(res.tracks);
      setRenderData(null);
      const firstSecondary = res.tracks.find(
        (t) => t.track_index >= 2 && t.role !== "ignore" && t.clips.length > 0
      );
      const expandTarget = firstSecondary ?? res.tracks.find((t) => t.clips.length > 0);
      if (expandTarget) {
        setExpandedTracks({ [expandTarget.track_index]: true });
      }
      const anchorStr =
        res.vo_anchor_lufs !== null ? ` · A1 Anchor: ${res.vo_anchor_lufs.toFixed(1)} LUFS` : "";
      onSuccess(
        `Scanned ${res.tracks.length} audio tracks (${res.measured_clips}/${res.total_clips} clips measured${anchorStr}). Review track roles below.`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
      onRefreshHealth();
    }
  };

  const handleTrackRoleChange = (trackIndex: number, nextRole: AudioRole) => {
    if (trackIndex === 1) return; // Track A1 is locked as Voiceover anchor
    setTracks((prev) =>
      prev.map((t) =>
        t.track_index === trackIndex
          ? {
              ...t,
              role: nextRole,
              clips: t.clips.map((c) => ({ ...c, role: nextRole })),
            }
          : t
      )
    );
  };

  const handleClipTrimChange = (trackIndex: number, clipId: string, trimDb: number) => {
    setTracks((prev) =>
      prev.map((t) =>
        t.track_index === trackIndex
          ? {
              ...t,
              clips: t.clips.map((c) => (c.clip_id === clipId ? { ...c, user_trim_db: trimDb } : c)),
            }
          : t
      )
    );
  };

  const handleClipSkipToggle = (trackIndex: number, clipId: string, skip: boolean) => {
    setTracks((prev) =>
      prev.map((t) =>
        t.track_index === trackIndex
          ? {
              ...t,
              clips: t.clips.map((c) => (c.clip_id === clipId ? { ...c, skip } : c)),
            }
          : t
      )
    );
  };

  const handleRender = async () => {
    if (!scanData || tracks.length === 0) return;
    onError(null);
    onSuccess(null);
    onBusyChange(
      `Leveling ${activeTrackSummary.activeClips} clips relative to A1 (${effectiveAnchor.toFixed(1)} LUFS) with smooth VO-following ducking...`
    );
    try {
      const res = await renderAudioMasterMix({
        project_name: scanData.project_name,
        timeline_name: scanData.timeline_name,
        timeline_fps: scanData.timeline_fps || fps,
        timeline_duration_sec: scanData.timeline_duration_sec,
        vo_anchor_lufs: scanData.vo_anchor_lufs,
        tracks,
        settings,
        ...toRangePayload(range),
      });
      setRenderData(res);
      setTracks(res.tracks);
      onSuccess(
        `Rendered ${res.rendered_clips.length} individual A2+ clips + ${res.stems.length} preview stems relative to A1 (${res.vo_anchor_lufs.toFixed(1)} LUFS). Preview below, then apply to a duplicated timeline.`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleApply = async () => {
    if (!renderData) return;
    onError(null);
    onSuccess(null);
    const sourceTrackIndices = tracks
      .filter((t) => t.role !== "ignore")
      .map((t) => t.track_index);

    const isDuplicating = outputMode === "in_place_duplicated_timeline" || duplicateTimeline;
    onBusyChange(
      outputMode === "in_place_duplicated_timeline"
        ? `Duplicating timeline & replacing ${renderData.rendered_clips.length} A2+ clips in-place (A1 untouched)...`
        : outputMode === "single_master"
          ? `${isDuplicating ? "Duplicating timeline & placing" : "Placing"} Single Final Master Mix...`
          : `${isDuplicating ? "Duplicating timeline & placing" : "Placing"} ${renderData.stems.length} Per-Role Stems...`
    );
    try {
      const res = await applyAudioMasterMix({
        job_id: renderData.job_id,
        output_mode: outputMode,
        duplicate_timeline: outputMode === "in_place_duplicated_timeline" ? true : duplicateTimeline,
        new_timeline_suffix: "AudioMaster",
        mute_source_tracks: muteSourceTracks,
        replace_existing: replaceExisting,
        source_track_indices: sourceTrackIndices,
        rendered_clips: renderData.rendered_clips,
        stems: renderData.stems,
        final_mix: renderData.final_mix,
        timeline_fps: scanData?.timeline_fps || fps,
        ...toRangePayload(range),
      });
      onApplied?.();
      if (res.output_mode === "in_place_duplicated_timeline") {
        const failNote = res.failed_clips > 0 ? ` (${res.failed_clips} failed)` : "";
        onSuccess(
          `Created new timeline "${res.timeline_name}" (original "${res.source_timeline_name}" untouched). Replaced ${res.replaced_clips} clips on A2+ in-place${failNote}; Track A1 Voiceover kept 100% untouched.`
        );
      } else {
        const placedNames = res.placed_tracks.map((t) => `A${t.track_index} (${t.label})`).join(", ");
        const dupNote = res.duplicated_timeline ? `New timeline "${res.timeline_name}"` : `"${res.timeline_name}"`;
        onSuccess(`Applied Audio Master to ${dupNote}: ${placedNames}.`);
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
      onRefreshHealth();
    }
  };

  const getRoleBadge = (role: AudioRole) =>
    ROLE_OPTIONS.find((r) => r.value === role)?.badgeClass ??
    "border-zinc-700 bg-zinc-900 text-zinc-400";

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      {/* LEFT COLUMN: Mix Hierarchy & Continuous VO-Following Ducking Controls */}
      <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-4">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="flex items-center gap-2 text-sm font-semibold text-white">
              <Sliders className="h-4 w-4 text-amber-400" />
              Final Audio Master
            </h2>
            <p className="text-[11px] text-zinc-400">
              Non-destructive duplicated timeline · A1 Voiceover anchor
            </p>
          </div>
          <span className="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
            CPU Only
          </span>
        </div>

        <MarkInOutRangeBar
          value={range}
          onChange={setRange}
          compact
          hint="Full Track masters all audio tracks; toggle Mark In / Out to scan, render, and apply only clips in your range."
        />

        {/* Scan Button */}
        <button
          type="button"
          disabled={!bridgeConnected || Boolean(busyLabel)}
          onClick={handleScan}
          className="flex w-full items-center justify-center gap-2 rounded-lg bg-amber-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 transition hover:bg-amber-400 disabled:opacity-45"
        >
          <RefreshCw className="h-4 w-4" />
          {scanData ? "Re-Scan All Audio Tracks" : "1. Scan All Audio Tracks"}
        </button>

        {/* A1 Voiceover Anchor Banner */}
        <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-2.5 text-xs">
          <div className="flex items-center justify-between text-emerald-300">
            <span className="inline-flex items-center gap-1.5 font-semibold">
              <Mic className="h-3.5 w-3.5" /> Track A1 Anchor (Untouched)
            </span>
            <span className="font-mono font-bold">
              {voAnchorLufs !== null ? `${voAnchorLufs.toFixed(1)} LUFS` : `${settings.voiceover_target_lufs.toFixed(1)} LUFS`}
            </span>
          </div>
          <p className="mt-1 text-[11px] text-emerald-200/80">
            Track A1 stays 100% untouched. All Script SFX, Icon SFX, B-Roll SFX, and BGM tracks are leveled and dynamically ducked relative to A1.
          </p>
        </div>

        {/* Mix Presets */}
        {presets.length > 0 && (
          <div className="space-y-1.5 border-t border-zinc-800/80 pt-3">
            <div className="text-xs font-medium text-zinc-300">Mix Hierarchy Preset</div>
            <div className="grid grid-cols-2 gap-1.5">
              {presets.map((p) => (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => applyPreset(p)}
                  title={p.description}
                  className={`rounded-lg border px-2.5 py-2 text-left text-xs transition ${
                    settings.preset === p.id
                      ? "border-amber-400 bg-amber-500/15 text-amber-200"
                      : "border-zinc-800 bg-zinc-950/70 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                  }`}
                >
                  <div className="font-semibold">{p.name}</div>
                  <div className="mt-0.5 font-mono text-[10px] opacity-80">
                    SFX {p.script_sfx_rel_db} · BGM {p.bgm_rel_db - p.bgm_duck_under_vo_db} dB under VO
                  </div>
                </button>
              ))}
            </div>
          </div>
        )}

        {/* 4-Layer Relative Hierarchy Sliders */}
        <div className="space-y-3 border-t border-zinc-800/80 pt-3 text-xs">
          <div className="font-medium text-zinc-300">4-Layer Levels (Relative to A1 Voiceover)</div>

          <label className="block space-y-1">
            <div className="flex justify-between text-amber-300">
              <span className="inline-flex items-center gap-1">
                <Volume2 className="h-3.5 w-3.5" /> Script / VO SFX
              </span>
              <span className="font-mono">
                {fmtDb(settings.script_sfx_rel_db)} ({getRoleTargetLufs("script_sfx", settings, voAnchorLufs).toFixed(1)} LUFS)
              </span>
            </div>
            <input
              type="range"
              min={-18}
              max={0}
              step={0.5}
              value={settings.script_sfx_rel_db}
              onChange={(e) =>
                setSettings((s) => ({
                  ...s,
                  preset: "custom",
                  script_sfx_rel_db: Number(e.target.value),
                }))
              }
              className="w-full"
            />
          </label>

          <label className="block space-y-1">
            <div className="flex justify-between text-pink-300">
              <span className="inline-flex items-center gap-1">
                <Zap className="h-3.5 w-3.5" /> Icon / Pop-up SFX
              </span>
              <span className="font-mono">
                {fmtDb(settings.icon_sfx_rel_db)} ({getRoleTargetLufs("icon_sfx", settings, voAnchorLufs).toFixed(1)} LUFS)
              </span>
            </div>
            <input
              type="range"
              min={-20}
              max={0}
              step={0.5}
              value={settings.icon_sfx_rel_db}
              onChange={(e) =>
                setSettings((s) => ({
                  ...s,
                  preset: "custom",
                  icon_sfx_rel_db: Number(e.target.value),
                }))
              }
              className="w-full"
            />
          </label>

          <label className="block space-y-1">
            <div className="flex justify-between text-sky-300">
              <span className="inline-flex items-center gap-1">
                <Radio className="h-3.5 w-3.5" /> B-Roll Linked SFX
              </span>
              <span className="font-mono">
                {fmtDb(settings.broll_sfx_rel_db)} ({getRoleTargetLufs("broll_sfx", settings, voAnchorLufs).toFixed(1)} LUFS)
              </span>
            </div>
            <input
              type="range"
              min={-24}
              max={-2}
              step={0.5}
              value={settings.broll_sfx_rel_db}
              onChange={(e) =>
                setSettings((s) => ({
                  ...s,
                  preset: "custom",
                  broll_sfx_rel_db: Number(e.target.value),
                }))
              }
              className="w-full"
            />
          </label>

          <label className="block space-y-1">
            <div className="flex justify-between text-purple-300">
              <span className="inline-flex items-center gap-1">
                <Music className="h-3.5 w-3.5" /> BGM (Pause Swell)
              </span>
              <span className="font-mono">
                {fmtDb(settings.bgm_rel_db)} ({getRoleTargetLufs("bgm", settings, voAnchorLufs).toFixed(1)} LUFS)
              </span>
            </div>
            <input
              type="range"
              min={-26}
              max={-6}
              step={0.5}
              value={settings.bgm_rel_db}
              onChange={(e) =>
                setSettings((s) => ({ ...s, preset: "custom", bgm_rel_db: Number(e.target.value) }))
              }
              className="w-full"
            />
            <div className="flex justify-between text-[10px] text-purple-200/75">
              <span>While speaking (under VO):</span>
              <span className="font-mono font-semibold text-purple-300">
                {fmtDb(settings.bgm_rel_db - settings.bgm_duck_under_vo_db)} ({(getRoleTargetLufs("bgm", settings, voAnchorLufs) - settings.bgm_duck_under_vo_db).toFixed(1)} LUFS)
              </span>
            </div>
          </label>
        </div>

        {/* Continuous VO-Following Ducking Sliders */}
        <div className="space-y-2.5 border-t border-zinc-800/80 pt-3 text-xs">
          <div className="font-medium text-zinc-300">Smooth VO-Following Ducking &amp; Clarity</div>

          <label className="block space-y-1">
            <div className="flex justify-between text-zinc-300">
              <span>BGM Duck under VO</span>
              <span className="font-mono text-purple-300">-{settings.bgm_duck_under_vo_db.toFixed(1)} dB</span>
            </div>
            <input
              type="range"
              min={0}
              max={15}
              step={0.5}
              value={settings.bgm_duck_under_vo_db}
              onChange={(e) =>
                setSettings((s) => ({ ...s, preset: "custom", bgm_duck_under_vo_db: Number(e.target.value) }))
              }
              className="w-full"
            />
          </label>

          <label className="block space-y-1" title="Carves 1.8 kHz speech frequencies out of BGM so music stays clearly audible at any device volume without masking your voice.">
            <div className="flex justify-between text-zinc-300">
              <span>BGM Vocal Pocket EQ (1.8 kHz)</span>
              <span className="font-mono text-emerald-300">-{settings.bgm_vocal_pocket_db.toFixed(1)} dB</span>
            </div>
            <input
              type="range"
              min={0}
              max={8}
              step={0.5}
              value={settings.bgm_vocal_pocket_db}
              onChange={(e) =>
                setSettings((s) => ({ ...s, preset: "custom", bgm_vocal_pocket_db: Number(e.target.value) }))
              }
              className="w-full"
            />
          </label>

          <label className="block space-y-1">
            <div className="flex justify-between text-zinc-300">
              <span>BGM Duck under SFX</span>
              <span className="font-mono text-amber-300">-{settings.bgm_duck_under_sfx_db.toFixed(1)} dB</span>
            </div>
            <input
              type="range"
              min={0}
              max={12}
              step={0.5}
              value={settings.bgm_duck_under_sfx_db}
              onChange={(e) =>
                setSettings((s) => ({ ...s, preset: "custom", bgm_duck_under_sfx_db: Number(e.target.value) }))
              }
              className="w-full"
            />
          </label>

          <label className="block space-y-1">
            <div className="flex justify-between text-zinc-300">
              <span>B-Roll SFX Duck under VO</span>
              <span className="font-mono text-sky-300">-{settings.broll_sfx_duck_under_vo_db.toFixed(1)} dB</span>
            </div>
            <input
              type="range"
              min={0}
              max={15}
              step={0.5}
              value={settings.broll_sfx_duck_under_vo_db}
              onChange={(e) =>
                setSettings((s) => ({
                  ...s,
                  preset: "custom",
                  broll_sfx_duck_under_vo_db: Number(e.target.value),
                }))
              }
              className="w-full"
            />
          </label>
        </div>

        {/* Render Button */}
        <button
          type="button"
          disabled={!scanData || activeTrackSummary.activeClips === 0 || Boolean(busyLabel)}
          onClick={handleRender}
          className="flex w-full items-center justify-center gap-2 rounded-lg bg-gradient-to-r from-amber-500 to-emerald-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 transition hover:brightness-110 disabled:opacity-40"
        >
          <Wand2 className="h-4 w-4" />
          2. Render Balanced Clips ({activeTrackSummary.a2PlusClips} A2+ clips)
        </button>
      </section>

      {/* RIGHT COLUMN: Track Roles, Expandable Per-Clip Table & Apply Controls */}
      <section className="space-y-4 lg:col-span-8">
        {/* Top Metrics */}
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
            <div className="text-xs text-zinc-400">Audio Tracks</div>
            <div className="mt-1 font-mono text-lg font-semibold text-white">
              {scanData ? scanData.audio_track_count : "--"}
            </div>
          </div>
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
            <div className="text-xs text-zinc-400">A1 VO Anchor</div>
            <div className="mt-1 font-mono text-lg font-semibold text-emerald-400">
              {voAnchorLufs !== null ? `${voAnchorLufs.toFixed(1)} LUFS` : "--"}
            </div>
          </div>
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
            <div className="text-xs text-zinc-400">A2+ Clips to Level</div>
            <div className="mt-1 font-mono text-lg font-semibold text-amber-400">
              {scanData ? activeTrackSummary.a2PlusClips : "--"}
            </div>
          </div>
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
            <div className="text-xs text-zinc-400">Timeline Length</div>
            <div className="mt-1 font-mono text-lg font-semibold text-zinc-200">
              {scanData ? fmtTime(scanData.timeline_duration_sec) : "--:--"}
            </div>
          </div>
        </div>

        {/* Track Role Assignment + Expandable Per-Clip Inspector */}
        <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="text-sm font-semibold text-white">
                Track Roles &amp; Per-Clip Loudness Map
              </h3>
              <p className="text-xs text-zinc-400">
                Track A1 is locked as your untouched Voiceover reference. Confirm or override A2+ roles (Script SFX, Icon SFX, B-Roll SFX, BGM).
              </p>
            </div>
          </div>

          {tracks.length === 0 ? (
            <div className="rounded-lg border border-dashed border-zinc-800 bg-zinc-950/60 px-4 py-8 text-center text-xs text-zinc-400">
              Click <strong className="text-amber-300">1. Scan All Audio Tracks</strong> to measure
              Track A1&apos;s voiceover loudness and auto-classify every SFX &amp; BGM track on your active DaVinci Resolve timeline.
            </div>
          ) : (
            <div className="space-y-2.5">
              {tracks.map((track) => {
                const isExpanded = Boolean(expandedTracks[track.track_index]);
                const targetLufs = getRoleTargetLufs(track.role, settings, voAnchorLufs);
                const isA1Locked = track.track_index === 1;

                return (
                  <div
                    key={track.track_index}
                    className={`rounded-xl border transition ${
                      track.role === "ignore"
                        ? "border-zinc-800/80 bg-zinc-950/40 opacity-75"
                        : isA1Locked
                          ? "border-emerald-500/40 bg-emerald-950/20"
                          : "border-zinc-700/80 bg-zinc-950/80"
                    }`}
                  >
                    {/* Track Header Row */}
                    <div className="flex flex-wrap items-center justify-between gap-3 p-3">
                      <div className="flex min-w-0 flex-1 items-center gap-3">
                        <span
                          className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg border font-mono text-xs font-bold ${
                            isA1Locked
                              ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                              : "border-zinc-700 bg-zinc-900 text-amber-300"
                          }`}
                        >
                          A{track.track_index}
                        </span>
                        <div className="min-w-0">
                          <div className="flex flex-wrap items-center gap-2">
                            <span className="truncate text-sm font-semibold text-white">
                              {track.track_name}
                            </span>
                            <span className="rounded bg-zinc-800 px-1.5 py-0.5 font-mono text-[10px] text-zinc-300">
                              {track.clip_count} {track.clip_count === 1 ? "clip" : "clips"}
                            </span>
                            {isA1Locked && (
                              <span className="inline-flex items-center gap-1 rounded bg-emerald-500/15 px-1.5 py-0.5 text-[10px] font-medium text-emerald-300">
                                <Lock className="h-2.5 w-2.5" /> Untouched Anchor
                              </span>
                            )}
                            {!track.enabled && (
                              <span className="rounded bg-red-500/15 px-1.5 py-0.5 text-[10px] text-red-300">
                                Muted in Resolve
                              </span>
                            )}
                          </div>
                          <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-zinc-400">
                            <span>{track.detection_reason}</span>
                            {track.avg_raw_lufs > -65 && (
                              <span className="font-mono text-zinc-300">
                                · Raw: {track.min_raw_lufs.toFixed(1)} to {track.max_raw_lufs.toFixed(1)} LUFS
                              </span>
                            )}
                            {track.role !== "ignore" && !isA1Locked && (
                              <span className="font-mono text-emerald-300">
                                → Target: {targetLufs.toFixed(1)} LUFS
                              </span>
                            )}
                          </div>
                        </div>
                      </div>

                      <div className="flex items-center gap-2">
                        {isA1Locked ? (
                          <span
                            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium ${getRoleBadge(
                              "voiceover"
                            )}`}
                          >
                            <Lock className="h-3 w-3" /> Voiceover (A1 Anchor)
                          </span>
                        ) : (
                          <select
                            value={track.role}
                            onChange={(e) =>
                              handleTrackRoleChange(track.track_index, e.target.value as AudioRole)
                            }
                            className={`rounded-lg border px-2.5 py-1.5 text-xs font-medium ${getRoleBadge(
                              track.role
                            )}`}
                          >
                            {ROLE_OPTIONS.filter((opt) => opt.value !== "voiceover").map((opt) => (
                              <option
                                key={opt.value}
                                value={opt.value}
                                className="bg-zinc-950 text-zinc-100"
                              >
                                {opt.label}
                              </option>
                            ))}
                          </select>
                        )}

                        {track.clips.length > 0 && (
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedTracks((prev) => ({
                                ...prev,
                                [track.track_index]: !prev[track.track_index],
                              }))
                            }
                            className="inline-flex items-center gap-1 rounded-lg border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-xs text-zinc-300 hover:bg-zinc-800 hover:text-white"
                          >
                            Clips
                            {isExpanded ? (
                              <ChevronUp className="h-3.5 w-3.5" />
                            ) : (
                              <ChevronDown className="h-3.5 w-3.5" />
                            )}
                          </button>
                        )}
                      </div>
                    </div>

                    {/* Expandable Per-Clip Leveling Table */}
                    {isExpanded && track.clips.length > 0 && (
                      <div className="border-t border-zinc-800/80 px-3 py-2.5">
                        <div className="max-h-72 overflow-y-auto">
                          <table className="w-full text-left text-xs">
                            <thead className="sticky top-0 bg-zinc-950 text-[10px] uppercase tracking-wider text-zinc-500">
                              <tr>
                                <th className="py-1.5 pr-2">#</th>
                                <th className="py-1.5 pr-2">Clip &amp; Time</th>
                                <th className="py-1.5 pr-2">Raw LUFS</th>
                                <th className="py-1.5 pr-2">Clip Gain</th>
                                <th className="py-1.5 pr-2">Trim</th>
                                <th className="py-1.5 pr-2">Result</th>
                                <th className="py-1.5 text-right">Skip</th>
                              </tr>
                            </thead>
                            <tbody className="divide-y divide-zinc-800/60">
                              {track.clips.map((clip) => {
                                const calc = previewClipGain(clip, track.role, settings, voAnchorLufs);
                                return (
                                  <tr
                                    key={clip.clip_id}
                                    className={clip.skip || !clip.enabled ? "opacity-45" : ""}
                                  >
                                    <td className="py-1.5 pr-2 font-mono text-[11px] text-zinc-500">
                                      {clip.clip_index + 1}
                                    </td>
                                    <td className="max-w-[180px] py-1.5 pr-2">
                                      <div className="truncate font-medium text-zinc-200">
                                        {clip.name}
                                      </div>
                                      <div className="font-mono text-[10px] text-zinc-500">
                                        {fmtTime(clip.tl_start)}–{fmtTime(clip.tl_end)} ({clip.duration_sec.toFixed(1)}s)
                                      </div>
                                    </td>
                                    <td className="py-1.5 pr-2 font-mono text-[11px] text-zinc-300">
                                      {clip.measured ? `${clip.raw_lufs.toFixed(1)}` : "N/A"}
                                    </td>
                                    <td className="py-1.5 pr-2 font-mono text-[11px]">
                                      {calc.untouched ? (
                                        <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-emerald-300">
                                          Untouched
                                        </span>
                                      ) : track.role === "ignore" || clip.skip || !clip.measured ? (
                                        <span className="text-zinc-500">--</span>
                                      ) : (
                                        <span
                                          className={`rounded px-1.5 py-0.5 font-semibold ${
                                            calc.finalGain > 0.4
                                              ? "bg-emerald-500/15 text-emerald-300"
                                              : calc.finalGain < -0.4
                                                ? "bg-amber-500/15 text-amber-300"
                                                : "bg-zinc-800 text-zinc-300"
                                          }`}
                                        >
                                          {fmtDb(calc.finalGain)}
                                        </span>
                                      )}
                                    </td>
                                    <td className="py-1.5 pr-2">
                                      <div className="flex items-center gap-1.5">
                                        <input
                                          type="range"
                                          min={-12}
                                          max={12}
                                          step={0.5}
                                          disabled={isA1Locked || track.role === "ignore" || clip.skip}
                                          value={clip.user_trim_db}
                                          onChange={(e) =>
                                            handleClipTrimChange(
                                              track.track_index,
                                              clip.clip_id,
                                              Number(e.target.value)
                                            )
                                          }
                                          className="w-16"
                                        />
                                        <span className="w-10 font-mono text-[10px] text-zinc-400">
                                          {clip.user_trim_db === 0
                                            ? "0dB"
                                            : `${clip.user_trim_db > 0 ? "+" : ""}${clip.user_trim_db}`}
                                        </span>
                                      </div>
                                    </td>
                                    <td className="py-1.5 pr-2 font-mono text-[11px] text-emerald-300">
                                      {track.role === "ignore" || clip.skip || !clip.measured
                                        ? "--"
                                        : `${calc.predicted.toFixed(1)} LUFS`}
                                    </td>
                                    <td className="py-1.5 text-right">
                                      <input
                                        type="checkbox"
                                        disabled={isA1Locked}
                                        checked={clip.skip}
                                        onChange={(e) =>
                                          handleClipSkipToggle(
                                            track.track_index,
                                            clip.clip_id,
                                            e.target.checked
                                          )
                                        }
                                        className="rounded border-zinc-700 bg-zinc-900"
                                      />
                                    </td>
                                  </tr>
                                );
                              })}
                            </tbody>
                          </table>
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>

        {/* Rendered Audition & Duplicated Timeline Apply Card */}
        {renderData && (
          <div className="space-y-4 rounded-xl border border-emerald-500/35 bg-emerald-500/5 p-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div>
                <h3 className="flex items-center gap-2 text-sm font-semibold text-white">
                  <Sparkles className="h-4 w-4 text-emerald-400" />
                  Mastered Audio Preview &amp; Apply to New Duplicated Timeline
                </h3>
                <p className="text-xs text-zinc-400">
                  Audition the full mix or individual stems, then apply non-destructively to a ditto copy of your timeline.
                </p>
              </div>
              <span className="rounded-full border border-emerald-500/30 bg-emerald-500/15 px-2.5 py-0.5 font-mono text-xs text-emerald-300">
                {renderData.rendered_clips.length} A2+ clips ready
              </span>
            </div>

            {/* Final Master Mix Player */}
            <div className="rounded-lg border border-emerald-500/30 bg-zinc-950/90 p-3">
              <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs">
                <span className="font-semibold text-emerald-300">
                  Full Mix Preview (Untouched A1 + Leveled &amp; Ducked A2+)
                </span>
                <span className="font-mono text-zinc-300">
                  {renderData.final_mix.measured_lufs.toFixed(1)} LUFS · Peak{" "}
                  {renderData.final_mix.peak_dbfs.toFixed(1)} dBFS
                </span>
              </div>
              <audio controls src={renderData.final_mix.audio_url} className="h-9 w-full" />
            </div>

            {/* Per-Role Stems Audition Grid */}
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              {renderData.stems.map((stem) => (
                <div
                  key={stem.filename}
                  className="rounded-lg border border-zinc-800 bg-zinc-950/80 p-2.5 text-xs"
                >
                  <div className="mb-1.5 flex items-center justify-between gap-2">
                    <span className="font-semibold text-zinc-200">
                      {stem.label}{" "}
                      <span className="font-normal text-zinc-500">({stem.clip_count} clips)</span>
                    </span>
                    <span className="font-mono text-[11px] text-zinc-300">
                      {stem.measured_lufs.toFixed(1)} LUFS
                    </span>
                  </div>
                  {stem.ducking_applied && (
                    <div className="mb-1.5 text-[10px] text-purple-300">
                      Smooth VO-following ducking (up to -{stem.max_duck_db.toFixed(1)} dB)
                    </div>
                  )}
                  <audio controls src={stem.audio_url} className="h-8 w-full" />
                </div>
              ))}
            </div>

            {/* Output Mode Selector */}
            <div className="space-y-3 border-t border-zinc-800 pt-3">
              <div className="text-xs font-medium text-zinc-300">
                Choose DaVinci Resolve Output Mode
              </div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                <button
                  type="button"
                  onClick={() => setOutputMode("in_place_duplicated_timeline")}
                  className={`flex items-start gap-2.5 rounded-xl border p-3 text-left transition ${
                    outputMode === "in_place_duplicated_timeline"
                      ? "border-emerald-400 bg-emerald-500/15 text-emerald-100"
                      : "border-zinc-800 bg-zinc-950/70 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                  }`}
                >
                  <Copy className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
                  <div>
                    <div className="text-xs font-semibold">Same Tracks In-Place (Recommended)</div>
                    <div className="mt-0.5 text-[11px] opacity-80">
                      Duplicates timeline (&quot;{scanData?.timeline_name}_AudioMaster&quot;), keeps A1 untouched, replaces A2+ clips at exact same tracks &amp; timestamps.
                    </div>
                  </div>
                </button>

                <button
                  type="button"
                  onClick={() => setOutputMode("per_role_stems")}
                  className={`flex items-start gap-2.5 rounded-xl border p-3 text-left transition ${
                    outputMode === "per_role_stems"
                      ? "border-amber-400 bg-amber-500/15 text-amber-100"
                      : "border-zinc-800 bg-zinc-950/70 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                  }`}
                >
                  <Layers className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                  <div>
                    <div className="text-xs font-semibold">Per-Role Balanced Stems</div>
                    <div className="mt-0.5 text-[11px] opacity-80">
                      Adds {renderData.stems.length} clean stem tracks below your source tracks for Fairlight fader tweaks.
                    </div>
                  </div>
                </button>

                <button
                  type="button"
                  onClick={() => setOutputMode("single_master")}
                  className={`flex items-start gap-2.5 rounded-xl border p-3 text-left transition ${
                    outputMode === "single_master"
                      ? "border-sky-400 bg-sky-500/15 text-sky-100"
                      : "border-zinc-800 bg-zinc-950/70 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                  }`}
                >
                  <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-sky-400" />
                  <div>
                    <div className="text-xs font-semibold">Single Final Master Mix</div>
                    <div className="mt-0.5 text-[11px] opacity-80">
                      Places 1 broadcast-limited (-1.0 dBTP) export-ready audio track.
                    </div>
                  </div>
                </button>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-3">
                <div className="flex flex-wrap items-center gap-4 text-xs text-zinc-300">
                  {outputMode === "in_place_duplicated_timeline" ? (
                    <span className="inline-flex items-center gap-1.5 text-emerald-300">
                      <Copy className="h-3.5 w-3.5" /> Always creates a new ditto timeline &amp; leaves your original timeline 100% untouched.
                    </span>
                  ) : (
                    <>
                      <label className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={duplicateTimeline}
                          onChange={(e) => setDuplicateTimeline(e.target.checked)}
                          className="rounded border-zinc-700 bg-zinc-950"
                        />
                        Create new duplicated timeline first
                      </label>
                      <label className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={muteSourceTracks}
                          onChange={(e) => setMuteSourceTracks(e.target.checked)}
                          className="rounded border-zinc-700 bg-zinc-950"
                        />
                        Mute original source tracks
                      </label>
                      <label className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={replaceExisting}
                          onChange={(e) => setReplaceExisting(e.target.checked)}
                          className="rounded border-zinc-700 bg-zinc-950"
                        />
                        Replace previous Audio Master clips
                      </label>
                    </>
                  )}
                </div>

                <button
                  type="button"
                  disabled={
                    !bridgeConnected ||
                    Boolean(busyLabel) ||
                    (outputMode === "in_place_duplicated_timeline" &&
                      renderData.rendered_clips.length === 0)
                  }
                  onClick={handleApply}
                  className="inline-flex items-center gap-2 rounded-lg bg-emerald-500 px-5 py-2.5 text-sm font-semibold text-zinc-950 transition hover:bg-emerald-400 disabled:opacity-45"
                >
                  <CheckCircle2 className="h-4 w-4" />
                  3. Apply to New Timeline in Resolve
                </button>
              </div>
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
