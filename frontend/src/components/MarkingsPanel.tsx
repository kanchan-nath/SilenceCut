import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CheckCircle2,
  Clock,
  Cpu,
  Download,
  Film,
  PenTool,
  Play,
  Plus,
  RefreshCw,
  Send,
  Shuffle,
  Sliders,
  Trash2,
  Volume2,
} from "lucide-react";
import {
  fetchMarkingsPresets,
  fetchResolvePlayhead,
  renderMarking,
  requestScratchPreview,
  type ColorPresetInfo,
  type MarkingPlacementItem,
  type MarkingRenderResponse,
  type MarkingRenderSettings,
  type MarkingStyleId,
  type MarkingStylePresetInfo,
  type PlayheadInfoResponse,
  type ResolutionPreset,
  type ScratchSoundId,
  type ScratchSoundPresetInfo,
} from "../markingsApi";
import {
  DEFAULT_MARK_IN_OUT,
  MarkInOutRangeBar,
  toRangePayload,
  type MarkInOutState,
} from "./MarkInOutRangeBar";
import { useWorkflowStepBinding } from "../workflowContext";

interface MarkingsPanelProps {
  fps: number;
  bridgeConnected: boolean;
  busyLabel: string | null;
  onBusyChange: (label: string | null) => void;
  onError: (msg: string | null) => void;
  onSuccess: (msg: string | null) => void;
  onRefreshHealth: () => void;
}

const DEFAULT_SETTINGS: MarkingRenderSettings = {
  style: "double_ellipse",
  color_hex: "#FF1E1E",
  stroke_width: 14,
  total_duration_sec: 3.0,
  proportional_speed: true,
  draw_duration_sec: 0.96,
  hold_duration_sec: 1.62,
  fade_out_sec: 0.42,
  fps: 60,
  resolution: "1080p",
  scratch_sound: "felt_marker",
  scratch_volume_db: -8,
  seed: 42,
};

const FALLBACK_STYLES: MarkingStylePresetInfo[] = [
  {
    id: "double_ellipse",
    label: "Hand-Drawn Double Ellipse",
    description: "Reference style: organic marker ellipse wrapping ~1.25 loops with natural overlap.",
    default_draw_ratio: 0.32,
    default_hold_ratio: 0.54,
    default_fade_ratio: 0.14,
  },
  {
    id: "single_ellipse",
    label: "Clean Single Ellipse",
    description: "Snappy 1.06-loop hand-drawn circle for fast highlights.",
    default_draw_ratio: 0.28,
    default_hold_ratio: 0.58,
    default_fade_ratio: 0.14,
  },
  {
    id: "highlighter_box",
    label: "Hand-Drawn Box",
    description: "Organic 4-sided rounded marker frame with corner overshoot.",
    default_draw_ratio: 0.34,
    default_hold_ratio: 0.52,
    default_fade_ratio: 0.14,
  },
  {
    id: "underline_swoosh",
    label: "Double Underline Swoosh",
    description: "Dynamic two-pass hand-drawn underline for text emphasis.",
    default_draw_ratio: 0.26,
    default_hold_ratio: 0.6,
    default_fade_ratio: 0.14,
  },
];

const FALLBACK_COLORS: ColorPresetInfo[] = [
  { name: "Classic Red", hex: "#FF1E1E", hint: "Matches your reference marker" },
  { name: "Pure White", hex: "#FFFFFF", hint: "Best for 1-drag recoloring inside Resolve" },
  { name: "Highlighter Yellow", hex: "#FFE600", hint: "High contrast on dark screens" },
  { name: "Electric Cyan", hex: "#00E5FF", hint: "Clean tech / code highlight" },
  { name: "Neon Green", hex: "#22C55E", hint: "Positive / verified emphasis" },
  { name: "Hot Orange", hex: "#FF6B00", hint: "Warm energetic callout" },
];

const FALLBACK_SCRATCH: ScratchSoundPresetInfo[] = [
  { id: "felt_marker", label: "Felt Marker on Paper", description: "Warm fibrous marker sweep." },
  { id: "ballpoint_pen", label: "Ballpoint Pen Scratch", description: "Crisp pen-nib scratch." },
  { id: "chalk_pencil", label: "Graphite Pencil / Chalk", description: "Dry gritty sketch scrape." },
  { id: "none", label: "Silent (Video Only)", description: "Transparent ProRes 4444 only." },
];

function seededRandom(seed: number): () => number {
  let s = seed % 2147483647;
  if (s <= 0) s += 2147483646;
  return () => {
    s = (s * 16807) % 2147483647;
    return (s - 1) / 2147483646;
  };
}

function easeStroke(p: number): number {
  const c = Math.max(0, Math.min(1, p));
  const smooth = c * c * (3 - 2 * c);
  return 0.35 * c + 0.65 * smooth;
}

interface StrokePoint {
  x: number;
  y: number;
  p: number;
}

function buildPreviewPoints(
  style: MarkingStyleId,
  width: number,
  height: number,
  seed: number,
  count = 360
): StrokePoint[] {
  const rand = seededRandom(seed + 7);
  const p1 = rand() * Math.PI * 2;
  const p2 = rand() * Math.PI * 2;
  const p3 = rand() * Math.PI * 2;
  const cx = width * 0.5;
  const cy = height * 0.5;
  const rx = width * 0.34;
  const ry = height * 0.31;
  const pts: StrokePoint[] = [];

  if (style === "double_ellipse" || style === "single_ellipse") {
    const loops = style === "double_ellipse" ? 1.24 : 1.06;
    const startAngle = 2.15;
    const tilt = (-4.5 * Math.PI) / 180;
    const cosT = Math.cos(tilt);
    const sinT = Math.sin(tilt);

    for (let i = 0; i < count; i++) {
      const u = i / (count - 1);
      const theta = startAngle - u * Math.PI * 2 * loops;
      const wobble =
        1 +
        0.022 * Math.sin(2 * theta + p1) +
        0.014 * Math.cos(3 * theta + p2) +
        0.008 * Math.sin(5 * theta + p3);
      const drift = Math.pow(Math.max(0, (u - 0.72) / 0.28), 1.5);
      const lx = rx * wobble * (1 + 0.035 * drift) * Math.cos(theta);
      const ly = ry * wobble * (1 - 0.025 * drift) * Math.sin(theta) + height * 0.018 * drift;
      const x = cx + lx * cosT - ly * sinT;
      const y = cy + lx * sinT + ly * cosT;
      const taperIn = Math.min(1, Math.max(0.35, u / 0.045));
      const taperOut = Math.min(1, Math.max(0.25, (1 - u) / 0.075));
      const p = taperIn * taperOut * (0.9 + 0.1 * Math.sin(7 * u * Math.PI + p1));
      pts.push({ x, y, p });
    }
    return pts;
  }

  if (style === "highlighter_box") {
    const hw = width * 0.34;
    const hh = height * 0.27;
    for (let i = 0; i < count; i++) {
      const u = i / (count - 1);
      const s = u * 4.24;
      let x = cx;
      let y = cy;
      if (s <= 1) {
        x = cx - hw + 2 * hw * s;
        y = cy - hh - Math.sin(s * Math.PI) * height * 0.012;
      } else if (s <= 2) {
        const t = s - 1;
        x = cx + hw + Math.sin(t * Math.PI) * width * 0.008;
        y = cy - hh + 2 * hh * t;
      } else if (s <= 3) {
        const t = s - 2;
        x = cx + hw - 2 * hw * t;
        y = cy + hh + Math.sin(t * Math.PI) * height * 0.011;
      } else if (s <= 4) {
        const t = s - 3;
        x = cx - hw - Math.sin(t * Math.PI) * width * 0.009;
        y = cy + hh - 2 * hh * t;
      } else {
        const t = s - 4;
        x = cx - hw + 2 * hw * t;
        y = cy - hh + height * 0.014 * t;
      }
      x += width * 0.004 * Math.sin(9 * u * Math.PI + p1);
      y += height * 0.004 * Math.cos(7 * u * Math.PI + p2);
      const taperIn = Math.min(1, Math.max(0.4, u / 0.04));
      const taperOut = Math.min(1, Math.max(0.25, (1 - u) / 0.07));
      pts.push({ x, y, p: taperIn * taperOut });
    }
    return pts;
  }

  // underline_swoosh
  const span = width * 0.66;
  for (let i = 0; i < count; i++) {
    const u = i / (count - 1);
    if (u < 0.56) {
      const t = u / 0.56;
      pts.push({
        x: cx - span * 0.5 + span * t,
        y: cy + height * 0.04 - height * 0.035 * Math.sin(t * Math.PI),
        p: Math.min(1, Math.max(0.35, t / 0.08)) * Math.min(1, Math.max(0.35, (1 - t) / 0.12)),
      });
    } else if (u < 0.62) {
      const t = (u - 0.56) / 0.06;
      pts.push({
        x: (cx + span * 0.5) * (1 - t) + (cx - span * 0.36) * t,
        y: cy + height * 0.075,
        p: 0,
      });
    } else {
      const t = (u - 0.62) / 0.38;
      pts.push({
        x: cx - span * 0.36 + span * 0.74 * t,
        y: cy + height * 0.095 - height * 0.022 * Math.sin(t * Math.PI),
        p: 0.85 * Math.min(1, Math.max(0.3, t / 0.1)) * Math.min(1, Math.max(0.25, (1 - t) / 0.15)),
      });
    }
  }
  return pts;
}

function parseTimeInput(raw: string): number | null {
  const s = raw.trim();
  if (!s) return null;
  if (s.includes(":")) {
    const parts = s.split(":").map((p) => Number(p));
    if (parts.some((n) => Number.isNaN(n) || n < 0)) return null;
    if (parts.length === 2) return parts[0] * 60 + parts[1];
    if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
    return null;
  }
  const n = Number(s);
  return Number.isNaN(n) || n < 0 ? null : n;
}

function fmtSec(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(2).padStart(5, "0");
  return `${m}:${s}`;
}

export function MarkingsPanel({
  fps,
  bridgeConnected,
  busyLabel,
  onBusyChange,
  onError,
  onSuccess,
  onRefreshHealth,
}: MarkingsPanelProps) {
  const [styles, setStyles] = useState<MarkingStylePresetInfo[]>(FALLBACK_STYLES);
  const [colors, setColors] = useState<ColorPresetInfo[]>(FALLBACK_COLORS);
  const [scratchSounds, setScratchSounds] = useState<ScratchSoundPresetInfo[]>(FALLBACK_SCRATCH);
  const [settings, setSettings] = useState<MarkingRenderSettings>(DEFAULT_SETTINGS);

  const [videoTrack, setVideoTrack] = useState(3);
  const [audioTrack, setAudioTrack] = useState(3);
  const [playhead, setPlayhead] = useState<PlayheadInfoResponse | null>(null);
  const [placements, setPlacements] = useState<MarkingPlacementItem[]>([]);
  const [newTimeInput, setNewTimeInput] = useState("0:05.00");
  const [lastRender, setLastRender] = useState<MarkingRenderResponse | null>(null);
  const [range, setRange] = useState<MarkInOutState>(DEFAULT_MARK_IN_OUT);

  useWorkflowStepBinding("markings", {
    getConfig: () => ({
      settings,
      video_track: videoTrack,
      audio_track: audioTrack,
      placements,
      range,
    }),
    loadConfig: (cfg) => {
      if (cfg.settings && typeof cfg.settings === "object") {
        setSettings({ ...DEFAULT_SETTINGS, ...(cfg.settings as Partial<MarkingRenderSettings>) });
      }
      if (typeof cfg.video_track === "number") setVideoTrack(cfg.video_track);
      if (typeof cfg.audio_track === "number") setAudioTrack(cfg.audio_track);
      if (Array.isArray(cfg.placements)) setPlacements(cfg.placements as MarkingPlacementItem[]);
      if (cfg.range && typeof cfg.range === "object") {
        setRange({ ...DEFAULT_MARK_IN_OUT, ...(cfg.range as Partial<MarkInOutState>) });
      }
    },
    getSummary: () => `Markings · ${settings.style} · V${videoTrack}/A${audioTrack}`,
    getTrackIndex: () => videoTrack,
  });

  // Live canvas preview state
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const rafRef = useRef<number | null>(null);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [isPlaying, setIsPlaying] = useState(false);
  const [previewProgress, setPreviewProgress] = useState(1.0);

  useEffect(() => {
    fetchMarkingsPresets()
      .then((res) => {
        if (res.styles.length) setStyles(res.styles);
        if (res.colors.length) setColors(res.colors);
        if (res.scratch_sounds.length) setScratchSounds(res.scratch_sounds);
      })
      .catch(() => {
        // Use fallback presets silently
      });
  }, []);

  const timing = useMemo(() => {
    const spec = styles.find((s) => s.id === settings.style) ?? FALLBACK_STYLES[0];
    if (settings.proportional_speed) {
      const total = Math.max(0.6, settings.total_duration_sec);
      const draw = Number((total * spec.default_draw_ratio).toFixed(2));
      const fade = Number((total * spec.default_fade_ratio).toFixed(2));
      const hold = Number(Math.max(0, total - draw - fade).toFixed(2));
      return { total, draw, hold, fade };
    }
    const total = Number(
      (settings.draw_duration_sec + settings.hold_duration_sec + settings.fade_out_sec).toFixed(2)
    );
    return {
      total,
      draw: settings.draw_duration_sec,
      hold: settings.hold_duration_sec,
      fade: settings.fade_out_sec,
    };
  }, [settings, styles]);

  const speedLabel = useMemo(() => {
    if (timing.draw <= 0.55) return { text: "Fast & Snappy", cls: "text-amber-300" };
    if (timing.draw <= 1.25) return { text: "Natural Pen Pace", cls: "text-emerald-300" };
    return { text: "Slow & Deliberate", cls: "text-sky-300" };
  }, [timing.draw]);

  const drawFrameAt = useCallback(
    (elapsedSec: number) => {
      const canvas = canvasRef.current;
      if (!canvas) return;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;

      const w = canvas.width;
      const h = canvas.height;
      ctx.clearRect(0, 0, w, h);

      // Subtle dark video backdrop + sample highlight box so user sees alpha transparency
      ctx.fillStyle = "#09090b";
      ctx.fillRect(0, 0, w, h);
      ctx.strokeStyle = "rgba(255,255,255,0.06)";
      ctx.lineWidth = 1;
      for (let gx = 0; gx < w; gx += 40) {
        ctx.beginPath();
        ctx.moveTo(gx, 0);
        ctx.lineTo(gx, h);
        ctx.stroke();
      }
      for (let gy = 0; gy < h; gy += 40) {
        ctx.beginPath();
        ctx.moveTo(0, gy);
        ctx.lineTo(w, gy);
        ctx.stroke();
      }

      // Faint sample UI target in center to visualize marking
      ctx.fillStyle = "rgba(255,255,255,0.08)";
      ctx.font = "600 20px system-ui, -apple-system, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText("HIGHLIGHT TARGET", w * 0.5, h * 0.5);

      const pts = buildPreviewPoints(settings.style, w, h, settings.seed, 340);
      const drawProgress = timing.draw > 0 ? Math.min(1, Math.max(0, elapsedSec / timing.draw)) : 1;
      const eased = easeStroke(drawProgress);
      const maxIdx = Math.min(pts.length - 1, Math.floor(eased * (pts.length - 1)));

      let alphaMult = 1.0;
      const fadeStart = timing.draw + timing.hold;
      if (timing.fade > 0 && elapsedSec > fadeStart) {
        const fp = Math.min(1, (elapsedSec - fadeStart) / timing.fade);
        alphaMult = Math.pow(Math.max(0, 1 - fp), 1.3);
      }

      const scale = w / 1920;
      const baseWidth = Math.max(2.5, settings.stroke_width * scale);

      ctx.save();
      ctx.globalAlpha = alphaMult;
      ctx.strokeStyle = settings.color_hex;
      ctx.lineCap = "round";
      ctx.lineJoin = "round";

      for (let i = 0; i < maxIdx; i++) {
        const a = pts[i];
        const b = pts[i + 1];
        const pAvg = 0.5 * (a.p + b.p);
        if (pAvg <= 0.05) continue;
        ctx.lineWidth = Math.max(1.5, baseWidth * pAvg);
        ctx.beginPath();
        ctx.moveTo(a.x, a.y);
        ctx.lineTo(b.x, b.y);
        ctx.stroke();
      }
      ctx.restore();
    },
    [settings.color_hex, settings.seed, settings.stroke_width, settings.style, timing]
  );

  // Redraw static completed frame whenever settings change while not playing
  useEffect(() => {
    if (!isPlaying) {
      drawFrameAt(timing.draw + timing.hold * 0.5);
    }
  }, [drawFrameAt, isPlaying, timing]);

  useEffect(() => {
    return () => {
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
      if (audioRef.current) {
        audioRef.current.pause();
        audioRef.current = null;
      }
    };
  }, []);

  const handlePlayPreview = async () => {
    if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
    if (audioRef.current) {
      audioRef.current.pause();
      audioRef.current = null;
    }

    let audioObj: HTMLAudioElement | null = null;
    if (settings.scratch_sound !== "none") {
      try {
        const res = await requestScratchPreview({
          scratch_sound: settings.scratch_sound,
          draw_duration_sec: timing.draw,
          total_duration_sec: timing.total,
          scratch_volume_db: settings.scratch_volume_db,
          style: settings.style,
          seed: settings.seed,
        });
        audioObj = new Audio(res.audio_url);
        audioRef.current = audioObj;
      } catch {
        // Still play visual preview even if audio preview fails
      }
    }

    setIsPlaying(true);
    setPreviewProgress(0);
    const startTs = performance.now();
    if (audioObj) {
      audioObj.play().catch(() => {});
    }

    const step = (now: number) => {
      const elapsed = (now - startTs) / 1000;
      const clamped = Math.min(timing.total, elapsed);
      drawFrameAt(clamped);
      setPreviewProgress(timing.total > 0 ? clamped / timing.total : 1);
      if (elapsed < timing.total) {
        rafRef.current = requestAnimationFrame(step);
      } else {
        setIsPlaying(false);
        // Show completed marking nicely after preview ends
        window.setTimeout(() => drawFrameAt(timing.draw + timing.hold * 0.5), 250);
      }
    };
    rafRef.current = requestAnimationFrame(step);
  };

  const handleReadPlayhead = async () => {
    onError(null);
    try {
      const info = await fetchResolvePlayhead();
      setPlayhead(info);
      if (!info.connected) {
        onError("Resolve bridge is not connected. Launch Workspace → Scripts → SilenceCut first.");
      } else {
        onSuccess(
          `Read Resolve playhead: ${info.timecode} (${fmtSec(info.playhead_sec)}) on "${info.timeline_name}".`
        );
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleAddPlacement = () => {
    const sec = parseTimeInput(newTimeInput);
    if (sec === null) {
      onError("Enter a valid timestamp like 0:05.20 or 12.5.");
      return;
    }
    onError(null);
    setPlacements((prev) =>
      [...prev, { offset_sec: Number(sec.toFixed(3)), label: `Mark @ ${fmtSec(sec)}` }].sort(
        (a, b) => a.offset_sec - b.offset_sec
      )
    );
  };

  const handleRender = async (dispatchToResolve: boolean) => {
    onError(null);
    onSuccess(null);
    onBusyChange(
      dispatchToResolve
        ? `Rendering 60 fps ProRes 4444 + scratch audio & placing on V${videoTrack}/A${audioTrack}...`
        : "Rendering 60 fps Muxed ProRes 4444 (Alpha) + 24-bit PCM scratch .mov..."
    );
    try {
      const res = await renderMarking({
        settings,
        placements,
        use_playhead: placements.length === 0,
        dispatch_to_resolve: dispatchToResolve,
        video_track_index: videoTrack,
        audio_track_index: audioTrack,
        bin_name: "SilenceCut_Markings",
        timeline_fps: playhead?.timeline_fps || fps,
        ...toRangePayload(range),
      });
      setLastRender(res);
      if (dispatchToResolve && res.dispatched) {
        const placedCount = Number(res.bridge_result?.placed_clips ?? Math.max(1, placements.length));
        const linked = Boolean(res.bridge_result?.natively_linked);
        onSuccess(
          `Placed ${placedCount} hand-drawn marking${placedCount > 1 ? "s" : ""} (${res.file_size_mb} MB ProRes 4444${linked ? ", V+A natively linked" : ""}) in Resolve!`
        );
      } else {
        onSuccess(
          `Rendered ${res.mov_filename} (${res.file_size_mb} MB · ${res.width}×${res.height} @ ${res.fps}fps ProRes 4444 Alpha${res.has_audio ? " + 24-bit PCM Scratch" : ""}${res.cached ? " · instant cache hit" : ""}).`
        );
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
      onRefreshHealth();
    }
  };

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      {/* Left Controls Column */}
      <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-5">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2">
            <PenTool className="h-4 w-4 text-amber-400" />
            <h2 className="text-sm font-semibold text-white">Hand-Drawn Marking Designer</h2>
          </div>
          <span className="rounded-full border border-emerald-400/30 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
            M2 Hardware ProRes 4444
          </span>
        </div>

        <MarkInOutRangeBar
          value={range}
          onChange={setRange}
          compact
          hint="Full Track places all scheduled markings; toggle Mark In / Out to filter placements to your range."
        />

        {/* Style Selector */}
        <div className="space-y-1.5">
          <div className="flex items-center justify-between text-xs text-zinc-400">
            <span>Marking Style</span>
            <button
              type="button"
              onClick={() =>
                setSettings((s) => ({ ...s, seed: Math.floor(Math.random() * 9000) + 1 }))
              }
              title="Randomize natural hand-drawn stroke variation"
              className="inline-flex items-center gap-1 text-[11px] text-amber-300 hover:text-amber-200"
            >
              <Shuffle className="h-3 w-3" /> Variation #{settings.seed}
            </button>
          </div>
          <div className="grid grid-cols-2 gap-2">
            {styles.map((st) => (
              <button
                key={st.id}
                type="button"
                onClick={() => setSettings((s) => ({ ...s, style: st.id }))}
                className={`rounded-xl border p-2.5 text-left transition ${
                  settings.style === st.id
                    ? "border-amber-400/70 bg-amber-500/15 text-amber-100"
                    : "border-zinc-800 bg-zinc-950/70 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                }`}
              >
                <div className="text-xs font-semibold">{st.label}</div>
                <div className="mt-0.5 line-clamp-2 text-[10px] opacity-75">{st.description}</div>
              </button>
            ))}
          </div>
        </div>

        {/* Color Selector */}
        <div className="space-y-2 border-t border-zinc-800/80 pt-3">
          <div className="flex items-center justify-between text-xs text-zinc-300">
            <span>Stroke Color</span>
            <span className="font-mono text-[11px] text-zinc-400">{settings.color_hex.toUpperCase()}</span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {colors.map((c) => (
              <button
                key={c.hex}
                type="button"
                title={`${c.name} — ${c.hint}`}
                onClick={() => setSettings((s) => ({ ...s, color_hex: c.hex }))}
                className={`flex h-7 w-7 items-center justify-center rounded-full border-2 transition ${
                  settings.color_hex.toUpperCase() === c.hex.toUpperCase()
                    ? "scale-110 border-amber-400 ring-2 ring-amber-400/30"
                    : "border-zinc-700 hover:scale-105"
                }`}
                style={{ backgroundColor: c.hex }}
              />
            ))}
            <label className="ml-auto inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-950 px-2 py-1 text-[11px] text-zinc-300">
              <span>Custom</span>
              <input
                type="color"
                value={settings.color_hex}
                onChange={(e) => setSettings((s) => ({ ...s, color_hex: e.target.value.toUpperCase() }))}
                className="h-5 w-6 cursor-pointer border-0 bg-transparent p-0"
              />
            </label>
          </div>
          <p className="text-[10px] text-zinc-500">
            Tip: Pick <strong>Pure White (#FFFFFF)</strong> if you want 1-drag live recoloring inside Resolve (Color Page Gain wheel or Edit Page Tint FX).
          </p>
        </div>

        {/* Duration & Proportional Speed */}
        <div className="space-y-3 border-t border-zinc-800/80 pt-3">
          <div className="flex items-center justify-between">
            <span className="inline-flex items-center gap-1.5 text-xs font-medium text-zinc-200">
              <Clock className="h-3.5 w-3.5 text-amber-400" />
              Duration &amp; Speed Control
            </span>
            <span className={`text-[11px] font-medium ${speedLabel.cls}`}>{speedLabel.text}</span>
          </div>

          <label className="flex items-center gap-2 text-xs text-zinc-300">
            <input
              type="checkbox"
              checked={settings.proportional_speed}
              onChange={(e) =>
                setSettings((s) => ({ ...s, proportional_speed: e.target.checked }))
              }
              className="rounded border-zinc-700 bg-zinc-950"
            />
            Proportional Speed (longer clip = slower draw, shorter = faster)
          </label>

          {settings.proportional_speed ? (
            <label className="block space-y-1 text-xs">
              <div className="flex justify-between text-zinc-300">
                <span>Total Clip Duration</span>
                <span className="font-mono text-amber-400">{timing.total.toFixed(1)}s</span>
              </div>
              <input
                type="range"
                min={0.8}
                max={8.0}
                step={0.1}
                value={settings.total_duration_sec}
                onChange={(e) =>
                  setSettings((s) => ({ ...s, total_duration_sec: Number(e.target.value) }))
                }
                className="w-full"
              />
              <div className="flex justify-between text-[10px] text-zinc-500">
                <span>Draw: {timing.draw.toFixed(2)}s</span>
                <span>Hold: {timing.hold.toFixed(2)}s</span>
                <span>Fade: {timing.fade.toFixed(2)}s</span>
              </div>
            </label>
          ) : (
            <div className="grid grid-cols-3 gap-2 text-xs">
              <label className="space-y-1">
                <span className="text-zinc-400">Draw ({settings.draw_duration_sec}s)</span>
                <input
                  type="range"
                  min={0.3}
                  max={4.0}
                  step={0.05}
                  value={settings.draw_duration_sec}
                  onChange={(e) =>
                    setSettings((s) => ({ ...s, draw_duration_sec: Number(e.target.value) }))
                  }
                  className="w-full"
                />
              </label>
              <label className="space-y-1">
                <span className="text-zinc-400">Hold ({settings.hold_duration_sec}s)</span>
                <input
                  type="range"
                  min={0}
                  max={6.0}
                  step={0.1}
                  value={settings.hold_duration_sec}
                  onChange={(e) =>
                    setSettings((s) => ({ ...s, hold_duration_sec: Number(e.target.value) }))
                  }
                  className="w-full"
                />
              </label>
              <label className="space-y-1">
                <span className="text-zinc-400">Fade ({settings.fade_out_sec}s)</span>
                <input
                  type="range"
                  min={0}
                  max={1.5}
                  step={0.05}
                  value={settings.fade_out_sec}
                  onChange={(e) =>
                    setSettings((s) => ({ ...s, fade_out_sec: Number(e.target.value) }))
                  }
                  className="w-full"
                />
              </label>
            </div>
          )}

          {/* Stroke Width & Resolution */}
          <div className="grid grid-cols-2 gap-3 pt-1">
            <label className="block space-y-1 text-xs">
              <div className="flex justify-between text-zinc-300">
                <span>Stroke Thickness</span>
                <span className="font-mono text-amber-400">{settings.stroke_width}px</span>
              </div>
              <input
                type="range"
                min={6}
                max={30}
                step={1}
                value={settings.stroke_width}
                onChange={(e) =>
                  setSettings((s) => ({ ...s, stroke_width: Number(e.target.value) }))
                }
                className="w-full"
              />
            </label>

            <label className="block space-y-1 text-xs">
              <span className="text-zinc-300">Master Output</span>
              <select
                value={settings.resolution}
                onChange={(e) =>
                  setSettings((s) => ({ ...s, resolution: e.target.value as ResolutionPreset }))
                }
                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-zinc-200"
              >
                <option value="1080p">1080p · 60 fps (Recommended)</option>
                <option value="720p">720p · 60 fps (Ultra-Light)</option>
              </select>
            </label>
          </div>
        </div>

        {/* Pen-on-Paper Scratch SFX */}
        <div className="space-y-2.5 border-t border-zinc-800/80 pt-3">
          <div className="flex items-center justify-between text-xs">
            <span className="inline-flex items-center gap-1.5 font-medium text-zinc-200">
              <Volume2 className="h-3.5 w-3.5 text-amber-400" />
              Synced Paper-Pen Scratch SFX
            </span>
            <span className="font-mono text-[11px] text-zinc-400">
              {settings.scratch_sound === "none" ? "Muted" : `${settings.scratch_volume_db} dB`}
            </span>
          </div>
          <select
            value={settings.scratch_sound}
            onChange={(e) =>
              setSettings((s) => ({ ...s, scratch_sound: e.target.value as ScratchSoundId }))
            }
            className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-2 text-xs text-zinc-200"
          >
            {scratchSounds.map((sf) => (
              <option key={sf.id} value={sf.id}>
                {sf.label} — {sf.description}
              </option>
            ))}
          </select>
          {settings.scratch_sound !== "none" && (
            <input
              type="range"
              min={-24}
              max={0}
              step={1}
              value={settings.scratch_volume_db}
              onChange={(e) =>
                setSettings((s) => ({ ...s, scratch_volume_db: Number(e.target.value) }))
              }
              className="w-full"
            />
          )}
        </div>
      </section>

      {/* Right Preview + Resolve Placement Column */}
      <section className="space-y-4 lg:col-span-7">
        {/* Live 60fps Canvas Preview */}
        <div className="overflow-hidden rounded-xl border border-zinc-800 bg-zinc-900/40">
          <div className="flex items-center justify-between border-b border-zinc-800 px-4 py-2.5">
            <div className="flex items-center gap-2 text-xs font-semibold text-white">
              <Film className="h-4 w-4 text-amber-400" />
              Live Stroke + Paper Scratch Preview
            </div>
            <button
              type="button"
              onClick={handlePlayPreview}
              className="inline-flex items-center gap-1.5 rounded-lg bg-amber-500 px-3 py-1.5 text-xs font-semibold text-zinc-950 hover:bg-amber-400"
            >
              <Play className="h-3.5 w-3.5 fill-current" />
              {isPlaying ? "Playing..." : "Play with Scratch SFX"}
            </button>
          </div>
          <div className="relative bg-zinc-950 p-3">
            <canvas
              ref={canvasRef}
              width={960}
              height={540}
              className="aspect-video w-full rounded-lg border border-zinc-800"
            />
            <div className="mt-2.5 h-1.5 w-full overflow-hidden rounded-full bg-zinc-800">
              <div
                className="h-full rounded-full bg-amber-400 transition-all duration-75"
                style={{ width: `${Math.round(previewProgress * 100)}%` }}
              />
            </div>
          </div>
        </div>

        {/* Resolve Timeline Placement Panel */}
        <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h3 className="flex items-center gap-1.5 text-sm font-semibold text-white">
              <Sliders className="h-4 w-4 text-emerald-400" />
              DaVinci Resolve Placement (Linked V + A)
            </h3>
            <button
              type="button"
              onClick={handleReadPlayhead}
              disabled={!bridgeConnected}
              className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1 text-xs text-zinc-200 hover:bg-zinc-800 disabled:opacity-40"
            >
              <RefreshCw className="h-3 w-3" />
              {playhead?.connected
                ? `Playhead: ${playhead.timecode} (${fmtSec(playhead.playhead_sec)})`
                : "Read Resolve Playhead"}
            </button>
          </div>

          <div className="grid grid-cols-2 gap-3 text-xs sm:grid-cols-4">
            <label className="space-y-1">
              <span className="text-zinc-400">Video Track</span>
              <select
                value={videoTrack}
                onChange={(e) => setVideoTrack(Number(e.target.value))}
                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-zinc-200"
              >
                {[2, 3, 4, 5, 6].map((t) => (
                  <option key={t} value={t}>
                    V{t} {t === 3 ? "(Above Captions)" : ""}
                  </option>
                ))}
              </select>
            </label>

            <label className="space-y-1">
              <span className="text-zinc-400">Audio Track</span>
              <select
                value={audioTrack}
                onChange={(e) => setAudioTrack(Number(e.target.value))}
                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-zinc-200"
              >
                {[2, 3, 4, 5, 6].map((t) => (
                  <option key={t} value={t}>
                    A{t}
                  </option>
                ))}
              </select>
            </label>

            <div className="col-span-2 space-y-1">
              <span className="text-zinc-400">Optional Batch Timestamps (leave empty = Playhead)</span>
              <div className="flex gap-1.5">
                <input
                  type="text"
                  value={newTimeInput}
                  onChange={(e) => setNewTimeInput(e.target.value)}
                  placeholder="0:05.20 or 12.5"
                  className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200"
                />
                <button
                  type="button"
                  onClick={handleAddPlacement}
                  className="inline-flex shrink-0 items-center gap-1 rounded-lg border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-zinc-200 hover:bg-zinc-800"
                >
                  <Plus className="h-3.5 w-3.5" /> Add
                </button>
              </div>
            </div>
          </div>

          {placements.length > 0 && (
            <div className="flex flex-wrap gap-1.5 pt-1">
              {placements.map((pl, idx) => (
                <span
                  key={`${pl.offset_sec}-${idx}`}
                  className="inline-flex items-center gap-1.5 rounded-full border border-amber-400/40 bg-amber-500/10 px-2.5 py-0.5 text-[11px] text-amber-200"
                >
                  {fmtSec(pl.offset_sec)}
                  <button
                    type="button"
                    onClick={() => setPlacements((prev) => prev.filter((_, i) => i !== idx))}
                    className="text-amber-300 hover:text-white"
                  >
                    <Trash2 className="h-3 w-3" />
                  </button>
                </span>
              ))}
            </div>
          )}

          {/* Action Buttons */}
          <div className="flex flex-wrap items-center gap-2.5 pt-1">
            <button
              type="button"
              disabled={Boolean(busyLabel) || !bridgeConnected}
              onClick={() => handleRender(true)}
              className="inline-flex flex-1 items-center justify-center gap-2 rounded-lg bg-emerald-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 hover:bg-emerald-400 disabled:opacity-40"
            >
              <Send className="h-4 w-4" />
              {placements.length > 0
                ? `Generate & Place ${placements.length} Markings in Resolve`
                : "Generate & Place at Playhead"}
            </button>
            <button
              type="button"
              disabled={Boolean(busyLabel)}
              onClick={() => handleRender(false)}
              className="inline-flex items-center justify-center gap-2 rounded-lg border border-zinc-700 bg-zinc-900 px-4 py-2.5 text-sm font-medium text-zinc-200 hover:bg-zinc-800 disabled:opacity-40"
            >
              <Download className="h-4 w-4" />
              Render ProRes .mov
            </button>
          </div>

          {lastRender && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-200">
              <div className="flex items-center gap-2">
                <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
                <span>
                  <strong>{lastRender.mov_filename}</strong> · {lastRender.file_size_mb} MB ·{" "}
                  {lastRender.codec_name.toUpperCase()} {lastRender.has_alpha ? "4444 Alpha" : ""} ·{" "}
                  {lastRender.fps}fps {lastRender.has_audio ? "+ 24-bit Scratch" : ""}
                </span>
              </div>
              <a
                href={lastRender.download_url}
                download={lastRender.mov_filename}
                className="inline-flex items-center gap-1 rounded bg-emerald-500/20 px-2 py-1 font-semibold text-emerald-200 hover:bg-emerald-500/30"
              >
                <Download className="h-3 w-3" /> Save .mov
              </a>
            </div>
          )}
        </div>

        {/* MacBook M2 & DaVinci Resolve Cheat Sheet */}
        <div className="grid grid-cols-1 gap-2.5 rounded-xl border border-zinc-800/80 bg-zinc-900/30 p-3.5 text-[11px] text-zinc-400 sm:grid-cols-3">
          <div>
            <div className="font-semibold text-zinc-200">1. Speed &amp; Duration (`Cmd+R`)</div>
            <p className="mt-0.5">
              Drag the top-right handle shorter (faster draw + scratch) or longer (silky 60fps slow-mo).
            </p>
          </div>
          <div>
            <div className="font-semibold text-zinc-200">2. Size &amp; Ellipse Stretch</div>
            <p className="mt-0.5">
              Edit Page → Inspector → Transform. Unlink Zoom X/Y to reshape the ellipse freely.
            </p>
          </div>
          <div>
            <div className="inline-flex items-center gap-1 font-semibold text-zinc-200">
              <Cpu className="h-3 w-3 text-emerald-400" /> 3. Zero M2 Lag
            </div>
            <p className="mt-0.5">
              Decoded on Apple M2&apos;s ProRes hardware engine — zero Fusion render cache on SSD.
            </p>
          </div>
        </div>
      </section>
    </div>
  );
}
