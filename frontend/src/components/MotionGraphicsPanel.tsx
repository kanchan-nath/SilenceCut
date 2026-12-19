import { useMemo, useState } from "react";
import {
  Clapperboard,
  Film,
  Layers,
  Play,
  Sparkles,
  Type,
  Wand2,
} from "lucide-react";
import {
  planMotionBroll,
  renderAndApplyMotionBroll,
  type AspectRatio,
  type MotionDensity,
  type MotionPlanResponse,
  type MotionRenderApplyResponse,
  type MotionStyle,
  type MotionTheme,
} from "../motionApi";
import type { WordTiming } from "../types";
import {
  DEFAULT_MARK_IN_OUT,
  MarkInOutRangeBar,
  toRangePayload,
  type MarkInOutState,
} from "./MarkInOutRangeBar";
import { useWorkflowStepBinding } from "../workflowContext";

interface MotionGraphicsPanelProps {
  style: MotionStyle;
  fps: number;
  bridgeConnected: boolean;
  words: WordTiming[];
  busyLabel: string | null;
  onBusyChange: (label: string | null) => void;
  onError: (msg: string | null) => void;
  onSuccess: (msg: string | null) => void;
  onRefreshHealth: () => void;
  onApplied?: () => void;
}

const STYLE_META: Record<
  MotionStyle,
  {
    badge: string;
    title: string;
    subtitle: string;
    accentClass: string;
    defaultAccent: string;
  }
> = {
  kinetic: {
    badge: "Feature 13 · Zero AI Matting",
    title: "Kinetic Motion Graphics",
    subtitle:
      "Pure word-onset kinetic typography on a crisp Swiss grid. Renders fastest (~10–15s) directly to 30 fps H.264 clips for Resolve Track V2.",
    accentClass: "border-sky-500/35 bg-sky-500/10 text-sky-300",
    defaultAccent: "#d30d0f",
  },
  motion_graphics: {
    badge: "Feature 14 · HUD + 3D Solids",
    title: "Normal Motion Graphics",
    subtitle:
      "Animated HUD callout cards, progress bars, 3D flat-shaded geometric solids (ico/cube/octa), and CC0 cut-out accents synced to your spoken beats.",
    accentClass: "border-purple-500/35 bg-purple-500/10 text-purple-300",
    defaultAccent: "#f59e0b",
  },
  eclipse: {
    badge: "Feature 15 · Swiss/Japanese Posters",
    title: "Eclipse Videographics",
    subtitle:
      "Alternating light/dark editorial posters with signature red disc/dot/roundel/barcode accents, CC0 art cut-outs, and a red-to-black eclipse finale.",
    accentClass: "border-red-500/35 bg-red-500/10 text-red-300",
    defaultAccent: "#d30d0f",
  },
};

export function MotionGraphicsPanel({
  style,
  fps,
  bridgeConnected,
  words,
  busyLabel,
  onBusyChange,
  onError,
  onSuccess,
  onRefreshHealth,
  onApplied,
}: MotionGraphicsPanelProps) {
  const meta = STYLE_META[style];
  const [aspectRatio, setAspectRatio] = useState<AspectRatio>("9:16");
  const [theme, setTheme] = useState<MotionTheme>("auto");
  const [density, setDensity] = useState<MotionDensity>("balanced");
  const [accentColor, setAccentColor] = useState(meta.defaultAccent);
  const [videoTrackIndex, setVideoTrackIndex] = useState(2);
  const [addMarkers, setAddMarkers] = useState(true);
  const [replaceExisting, setReplaceExisting] = useState(false);
  const [scriptText, setScriptText] = useState("");
  const [plan, setPlan] = useState<MotionPlanResponse | null>(null);
  const [rendered, setRendered] = useState<MotionRenderApplyResponse | null>(null);
  const [selectedClipIdx, setSelectedClipIdx] = useState(0);
  const [range, setRange] = useState<MarkInOutState>(DEFAULT_MARK_IN_OUT);

  useWorkflowStepBinding(style, {
    getConfig: () => ({
      aspect_ratio: aspectRatio,
      theme,
      density,
      accent_color: accentColor,
      video_track_index: videoTrackIndex,
      add_markers: addMarkers,
      replace_existing: replaceExisting,
      script_text: scriptText,
      range,
    }),
    loadConfig: (cfg) => {
      if (typeof cfg.aspect_ratio === "string") setAspectRatio(cfg.aspect_ratio as AspectRatio);
      if (typeof cfg.theme === "string") setTheme(cfg.theme as MotionTheme);
      if (typeof cfg.density === "string") setDensity(cfg.density as MotionDensity);
      if (typeof cfg.accent_color === "string") setAccentColor(cfg.accent_color);
      if (typeof cfg.video_track_index === "number") setVideoTrackIndex(cfg.video_track_index);
      if (typeof cfg.add_markers === "boolean") setAddMarkers(cfg.add_markers);
      if (typeof cfg.replace_existing === "boolean") setReplaceExisting(cfg.replace_existing);
      if (typeof cfg.script_text === "string") setScriptText(cfg.script_text);
      if (cfg.range && typeof cfg.range === "object") {
        setRange({ ...DEFAULT_MARK_IN_OUT, ...(cfg.range as Partial<MarkInOutState>) });
      }
    },
    getSummary: () => `${meta.title} · ${aspectRatio} · ${theme} · ${density} · V${videoTrackIndex}`,
    getTrackIndex: () => videoTrackIndex,
  });

  const captionWords = useMemo(
    () =>
      words.map((w) => ({
        word: w.text,
        start: Number((w.start_ms / 1000).toFixed(3)),
        end: Number((Math.max(w.end_ms, w.start_ms + 80) / 1000).toFixed(3)),
      })),
    [words]
  );

  const resolveInputSource = () => {
    if (scriptText.trim()) {
      return { source_mode: "script" as const, script_text: scriptText.trim(), words: [] };
    }
    if (captionWords.length > 0) {
      return { source_mode: "words" as const, words: captionWords, script_text: null };
    }
    return { source_mode: "resolve_timeline" as const, words: [], script_text: null };
  };

  const handlePlan = async () => {
    onError(null);
    onSuccess(null);
    onBusyChange(`Planning ${meta.title} slots & compiling plan.js...`);
    try {
      const src = resolveInputSource();
      const res = await planMotionBroll({
        style,
        theme,
        density,
        aspect_ratio: aspectRatio,
        accent_color: accentColor,
        ...src,
        ...toRangePayload(range),
      });
      setPlan(res);
      setRendered(null);
      setSelectedClipIdx(0);
      onSuccess(
        `Planned ${res.slots.length} ${style.replace("_", " ")} beat(s) (${res.width}×${res.height} @ ${res.fps}fps).`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleRender = async (applyToResolve: boolean) => {
    onError(null);
    onSuccess(null);
    onBusyChange(
      applyToResolve
        ? `Rendering ${meta.title} via HyperFrames + FFmpeg & placing on Resolve V${videoTrackIndex}...`
        : `Rendering ${meta.title} preview clips (30 fps H.264)...`
    );
    try {
      const src = resolveInputSource();
      const res = await renderAndApplyMotionBroll({
        style,
        theme,
        density,
        aspect_ratio: aspectRatio,
        accent_color: accentColor,
        ...src,
        slots: plan?.style === style ? plan.slots : undefined,
        plan_js: plan?.style === style ? plan.plan_js : undefined,
        apply_to_resolve: applyToResolve,
        video_track_index: videoTrackIndex,
        add_markers: addMarkers,
        replace_existing: replaceExisting,
        timeline_fps: plan?.timeline_fps || fps,
        ...toRangePayload(range),
      });
      setRendered(res);
      setSelectedClipIdx(0);
      if (applyToResolve && res.dispatched) {
        onApplied?.();
        onSuccess(
          `Rendered ${res.clips.length} clip(s) (${res.renderer_used}) and placed onto Resolve Track V${videoTrackIndex}${addMarkers ? " with markers" : ""}.`
        );
      } else {
        onSuccess(
          `Rendered ${res.clips.length} preview clip(s) via ${res.renderer_used}. Ready to inspect or apply to Resolve V${videoTrackIndex}.`
        );
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
      onRefreshHealth();
    }
  };

  const activeClip = rendered?.clips[selectedClipIdx] ?? null;
  const StyleIcon = style === "kinetic" ? Type : style === "motion_graphics" ? Layers : Sparkles;

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      {/* Left Controls */}
      <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-4">
        <div className="space-y-1.5">
          <div className="flex items-center justify-between gap-2">
            <h2 className="inline-flex items-center gap-2 text-sm font-semibold text-white">
              <StyleIcon className="h-4 w-4 text-amber-400" />
              {meta.title}
            </h2>
            <span className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${meta.accentClass}`}>
              {meta.badge}
            </span>
          </div>
          <p className="text-xs text-zinc-400">{meta.subtitle}</p>
        </div>

        <MarkInOutRangeBar
          value={range}
          onChange={setRange}
          compact
          hint="Full Track plans beats across the whole timeline; switch to Mark In / Out to target a single clip range."
        />

        {/* Aspect Ratio */}
        <div className="space-y-1.5 text-xs">
          <div className="text-zinc-300">Aspect Ratio (30 fps H.264 · Keyframe @ 0)</div>
          <div className="grid grid-cols-3 gap-1.5">
            {(["9:16", "16:9", "1:1"] as AspectRatio[]).map((ar) => (
              <button
                key={ar}
                type="button"
                onClick={() => setAspectRatio(ar)}
                className={`rounded-lg border px-2 py-1.5 font-mono text-xs font-semibold transition ${
                  aspectRatio === ar
                    ? "border-amber-400 bg-amber-500/15 text-amber-300"
                    : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200"
                }`}
              >
                {ar}
              </button>
            ))}
          </div>
        </div>

        {/* Theme */}
        <div className="space-y-1.5 text-xs">
          <div className="text-zinc-300">Theme</div>
          <div className="grid grid-cols-3 gap-1.5">
            {(["auto", "light", "dark"] as MotionTheme[]).map((th) => (
              <button
                key={th}
                type="button"
                onClick={() => setTheme(th)}
                className={`rounded-lg border px-2 py-1.5 capitalize font-medium transition ${
                  theme === th
                    ? "border-amber-400 bg-amber-500/15 text-amber-300"
                    : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200"
                }`}
              >
                {th}
              </button>
            ))}
          </div>
        </div>

        {/* Density */}
        <div className="space-y-1.5 text-xs">
          <div className="text-zinc-300">Pacing Density</div>
          <div className="grid grid-cols-3 gap-1.5">
            {(["subtle", "balanced", "dense"] as MotionDensity[]).map((d) => (
              <button
                key={d}
                type="button"
                onClick={() => setDensity(d)}
                className={`rounded-lg border px-2 py-1.5 capitalize font-medium transition ${
                  density === d
                    ? "border-amber-400 bg-amber-500/15 text-amber-300"
                    : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200"
                }`}
              >
                {d}
              </button>
            ))}
          </div>
        </div>

        {/* Accent & Resolve Track */}
        <div className="grid grid-cols-2 gap-3 text-xs">
          <label className="space-y-1">
            <span className="text-zinc-300">Accent Color</span>
            <input
              type="color"
              value={accentColor}
              onChange={(e) => setAccentColor(e.target.value)}
              className="h-9 w-full cursor-pointer rounded-lg border border-zinc-700 bg-zinc-950"
            />
          </label>
          <label className="space-y-1">
            <span className="text-zinc-300">Resolve Track</span>
            <select
              value={videoTrackIndex}
              onChange={(e) => setVideoTrackIndex(Number(e.target.value))}
              className="h-9 w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 text-zinc-200"
            >
              <option value={2}>Track V2 (Default)</option>
              <option value={3}>Track V3</option>
              <option value={4}>Track V4</option>
            </select>
          </label>
        </div>

        {/* Optional Custom Script Override */}
        <label className="block space-y-1 text-xs">
          <div className="flex items-center justify-between text-zinc-300">
            <span>Custom Script (optional)</span>
            <span className="text-[10px] text-zinc-500">
              {scriptText.trim()
                ? "Using custom script"
                : captionWords.length > 0
                  ? `Using ${captionWords.length} caption words`
                  : "Auto-pulls Resolve transcript"}
            </span>
          </div>
          <textarea
            rows={3}
            value={scriptText}
            onChange={(e) => setScriptText(e.target.value)}
            placeholder="Leave blank to pull word onsets from your Captions tab or active Resolve timeline..."
            className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-2 text-xs text-zinc-200 placeholder:text-zinc-600"
          />
        </label>

        {/* Toggles */}
        <div className="space-y-1.5 border-t border-zinc-800/80 pt-3 text-xs text-zinc-300">
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={addMarkers}
              onChange={(e) => setAddMarkers(e.target.checked)}
              className="rounded border-zinc-700 bg-zinc-950"
            />
            Add Resolve timeline markers for every beat
          </label>
          <label className="flex items-center gap-2">
            <input
              type="checkbox"
              checked={replaceExisting}
              onChange={(e) => setReplaceExisting(e.target.checked)}
              className="rounded border-zinc-700 bg-zinc-950"
            />
            Replace existing clips on Track V{videoTrackIndex}
          </label>
        </div>

        {/* Action Buttons */}
        <div className="space-y-2 pt-1">
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              disabled={Boolean(busyLabel)}
              onClick={handlePlan}
              className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-xs font-semibold text-zinc-100 transition hover:bg-zinc-800 disabled:opacity-40"
            >
              <Wand2 className="h-3.5 w-3.5 text-amber-400" />
              Plan Beats
            </button>
            <button
              type="button"
              disabled={Boolean(busyLabel)}
              onClick={() => handleRender(false)}
              className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-amber-400/50 bg-amber-500/15 px-3 py-2 text-xs font-semibold text-amber-200 transition hover:bg-amber-500/25 disabled:opacity-40"
            >
              <Play className="h-3.5 w-3.5" />
              Preview
            </button>
          </div>
          <button
            type="button"
            disabled={!bridgeConnected || Boolean(busyLabel)}
            onClick={() => handleRender(true)}
            className="flex w-full items-center justify-center gap-2 rounded-lg bg-emerald-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 transition hover:bg-emerald-400 disabled:opacity-40"
          >
            <Clapperboard className="h-4 w-4" />
            Apply to Resolve V{videoTrackIndex}
          </button>
        </div>
      </section>

      {/* Right Preview & Beat List */}
      <section className="space-y-4 lg:col-span-8">
        {/* Video Preview Card */}
        <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="inline-flex items-center gap-2 text-sm font-semibold text-white">
              <Film className="h-4 w-4 text-amber-400" />
              Motion B-Roll Preview
            </div>
            {rendered && (
              <span className="rounded-full border border-emerald-500/35 bg-emerald-500/10 px-2.5 py-0.5 font-mono text-[11px] text-emerald-300">
                {rendered.renderer_used} · {rendered.clips.length} clip(s)
              </span>
            )}
          </div>

          {rendered && activeClip ? (
            <div className="grid grid-cols-1 gap-4 md:grid-cols-12">
              <div className="flex justify-center rounded-xl border border-zinc-800 bg-black p-2 md:col-span-5">
                <video
                  key={activeClip.preview_url}
                  src={activeClip.preview_url}
                  controls
                  autoPlay
                  loop
                  muted
                  className="max-h-96 rounded-lg object-contain"
                />
              </div>
              <div className="space-y-2 md:col-span-7">
                <div className="text-xs font-semibold text-zinc-300">
                  Rendered Clips (30 fps · H.264 · Keyframe @ 0)
                </div>
                <div className="max-h-80 space-y-1.5 overflow-y-auto pr-1">
                  {rendered.clips.map((clip, idx) => (
                    <button
                      key={clip.id}
                      type="button"
                      onClick={() => setSelectedClipIdx(idx)}
                      className={`flex w-full items-center justify-between rounded-lg border px-3 py-2 text-left text-xs transition ${
                        selectedClipIdx === idx
                          ? "border-amber-400/70 bg-amber-500/15 text-amber-100"
                          : "border-zinc-800 bg-zinc-950/70 text-zinc-300 hover:border-zinc-700"
                      }`}
                    >
                      <div className="min-w-0 flex-1 pr-2">
                        <div className="truncate font-semibold">{clip.title}</div>
                        <div className="truncate text-[11px] text-zinc-400">{clip.spoken_cue}</div>
                      </div>
                      <span className="shrink-0 font-mono text-[11px] text-zinc-400">
                        {clip.start_sec.toFixed(2)}s–{clip.end_sec.toFixed(2)}s
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            </div>
          ) : (
            <div className="flex flex-col items-center justify-center rounded-xl border border-dashed border-zinc-800 bg-zinc-950/60 py-14 text-center">
              <StyleIcon className="mb-2 h-8 w-8 text-zinc-600" />
              <p className="text-xs text-zinc-400">
                Click <strong>Preview</strong> to render and watch your {meta.title} clips here, or click{" "}
                <strong>Apply to Resolve V{videoTrackIndex}</strong> to render and stack them directly onto DaVinci Resolve.
              </p>
            </div>
          )}
        </div>

        {/* Planned Slots Table */}
        {plan && plan.style === style && (
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
            <div className="mb-2.5 flex items-center justify-between">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
                Planned Visual Beats ({plan.slots.length})
              </h3>
              <span className="font-mono text-[11px] text-zinc-400">
                {plan.width}×{plan.height} · {plan.total_duration_sec.toFixed(1)}s
              </span>
            </div>
            <div className="max-h-64 space-y-1.5 overflow-y-auto pr-1">
              {plan.slots.map((slot) => (
                <div
                  key={slot.id}
                  className="flex items-center justify-between gap-3 rounded-lg border border-zinc-800 bg-zinc-950/70 px-3 py-2 text-xs"
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-[10px] text-amber-300">{slot.kicker}</span>
                      <span className="rounded bg-zinc-800 px-1.5 py-0.5 text-[10px] capitalize text-zinc-300">
                        {slot.world}
                      </span>
                      {slot.art_asset && (
                        <span className="font-mono text-[10px] text-zinc-500">{slot.art_asset}</span>
                      )}
                    </div>
                    <div className="mt-0.5 truncate font-semibold text-zinc-100">{slot.headline}</div>
                  </div>
                  <span className="shrink-0 font-mono text-[11px] text-zinc-400">
                    {slot.start_sec.toFixed(2)}s → {slot.end_sec.toFixed(2)}s
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}
      </section>
    </div>
  );
}
