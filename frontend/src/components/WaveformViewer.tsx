import { useEffect, useMemo, useRef, useState } from "react";
import { Pause, Play, Scissors, Sparkles } from "lucide-react";
import type { KeptSegment, PauseDecision } from "../types";

interface WaveformViewerProps {
  peaks: number[];
  durationSec: number;
  keptSegments: KeptSegment[];
  pauseDecisions?: PauseDecision[];
  isAnalyzing?: boolean;
  analyzingStage?: string;
  focusedPauseIndex?: number | null;
  onSelectPause?: (index: number | null) => void;
}

export function WaveformViewer({
  peaks,
  durationSec,
  keptSegments,
  pauseDecisions = [],
  isAnalyzing = false,
  analyzingStage = "Scanning audio...",
  focusedPauseIndex = null,
  onSelectPause,
}: WaveformViewerProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const [isSimulating, setIsSimulating] = useState(false);
  const [simStatus, setSimStatus] = useState<"speech" | "snip" | "beat" | null>(null);
  const simTimeRef = useRef(0);
  const revealRef = useRef(1);

  const keptRanges = useMemo(() => {
    const ranges: Array<[number, number]> = [];
    if (!keptSegments.length || durationSec <= 0) return ranges;
    let maxEnd = 0;
    for (const seg of keptSegments) {
      maxEnd = Math.max(maxEnd, seg.end_sec);
    }
    const useDirect = maxEnd <= durationSec * 1.15;
    let cursor = 0;
    for (const seg of keptSegments) {
      if (useDirect) {
        ranges.push([seg.start_sec, seg.end_sec]);
      } else {
        const len = Math.max(0, seg.end_sec - seg.start_sec);
        ranges.push([cursor, cursor + len]);
        cursor += len;
      }
    }
    return ranges;
  }, [keptSegments, durationSec]);

  const emotionalBeats = useMemo(
    () => pauseDecisions.filter((p) => p.action === "emotional_beat"),
    [pauseDecisions]
  );

  // Trigger left-to-right reveal sweep whenever a fresh analysis arrives
  useEffect(() => {
    if (!isAnalyzing && peaks.length > 0 && durationSec > 0) {
      revealRef.current = 0;
      simTimeRef.current = 0;
      setIsSimulating(false);
      setSimStatus(null);
    }
  }, [peaks, durationSec, isAnalyzing]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    let rafId = 0;
    let lastTs = performance.now();
    let scanPhase = 0;

    const render = (now: number) => {
      const dt = Math.min(0.05, (now - lastTs) / 1000);
      lastTs = now;

      const dpr = window.devicePixelRatio || 1;
      const width = canvas.clientWidth || 800;
      const height = canvas.clientHeight || 176;
      const targetW = Math.floor(width * dpr);
      const targetH = Math.floor(height * dpr);
      if (canvas.width !== targetW || canvas.height !== targetH) {
        canvas.width = targetW;
        canvas.height = targetH;
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

      // Background
      ctx.fillStyle = "#09090b";
      ctx.fillRect(0, 0, width, height);

      // Subtle grid lines
      ctx.strokeStyle = "rgba(63, 63, 70, 0.35)";
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(0, height / 2);
      ctx.lineTo(width, height / 2);
      ctx.stroke();

      // STATE 1: LIVE SCANNING ANIMATION WHILE ANALYZING
      if (isAnalyzing) {
        scanPhase = (scanPhase + dt * 0.85) % 1;
        const barCount = 96;
        const barW = width / barCount;
        const beamX = scanPhase * width;

        for (let i = 0; i < barCount; i++) {
          const x = i * barW;
          const dist = Math.abs(x - beamX);
          const nearBeam = Math.max(0, 1 - dist / (width * 0.14));
          const wave =
            0.16 +
            0.28 * Math.abs(Math.sin(i * 0.37 + now * 0.0045)) +
            0.34 * nearBeam * Math.abs(Math.cos(i * 0.61 - now * 0.007));
          const barH = Math.min(0.88, wave) * height * 0.82;
          const y = (height - barH) / 2;

          ctx.fillStyle =
            nearBeam > 0.25
              ? `rgba(251, 191, 36, ${0.45 + nearBeam * 0.55})`
              : "rgba(113, 113, 122, 0.35)";
          ctx.fillRect(x, y, Math.max(1.5, barW - 1.8), barH);
        }

        // Glowing scan beam
        const grad = ctx.createLinearGradient(beamX - 70, 0, beamX + 20, 0);
        grad.addColorStop(0, "rgba(245, 158, 11, 0)");
        grad.addColorStop(0.75, "rgba(245, 158, 11, 0.26)");
        grad.addColorStop(1, "rgba(52, 211, 153, 0.55)");
        ctx.fillStyle = grad;
        ctx.fillRect(beamX - 70, 0, 90, height);

        ctx.strokeStyle = "#fbbf24";
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(beamX, 0);
        ctx.lineTo(beamX, height);
        ctx.stroke();

        rafId = requestAnimationFrame(render);
        return;
      }

      // STATE 2: EMPTY IDLE STATE
      if (!peaks.length || durationSec <= 0) {
        ctx.fillStyle = "#71717a";
        ctx.font = "13px -apple-system, BlinkMacSystemFont, sans-serif";
        ctx.textAlign = "center";
        ctx.fillText(
          "Click Analyze Silence to scan speech, dead air, breaths & emotional beats",
          width / 2,
          height / 2 + 5
        );
        return;
      }

      // Advance reveal sweep (0 -> 1 over ~0.65s)
      if (revealRef.current < 1) {
        revealRef.current = Math.min(1, revealRef.current + dt / 0.65);
      }
      const revealX = revealRef.current * width;

      // Red tint for removed silence
      ctx.fillStyle = "rgba(239, 68, 68, 0.08)";
      ctx.fillRect(0, 0, revealX, height);

      // Emerald tint for kept speech
      ctx.fillStyle = "rgba(16, 185, 129, 0.16)";
      for (const [s, e] of keptRanges) {
        const x1 = (s / durationSec) * width;
        const x2 = Math.min(revealX, (e / durationSec) * width);
        if (x2 > x1) {
          ctx.fillRect(x1, 0, Math.max(1, x2 - x1), height);
        }
      }

      // Violet pulsing glow for emotional beats
      const pulse = 0.55 + 0.45 * Math.sin(now * 0.006);
      for (const beat of emotionalBeats) {
        const x1 = (beat.start_sec / durationSec) * width;
        const x2 = Math.min(revealX, (beat.end_sec / durationSec) * width);
        if (x1 > revealX) continue;
        const beatW = Math.max(4, x2 - x1);
        const isFocused = focusedPauseIndex === beat.index;

        ctx.fillStyle = isFocused
          ? `rgba(192, 132, 252, ${0.32 + pulse * 0.22})`
          : `rgba(168, 85, 247, ${0.18 + pulse * 0.14})`;
        ctx.fillRect(x1, 0, beatW, height);

        // Glowing top diamond marker
        const cx = x1 + beatW / 2;
        ctx.fillStyle = isFocused ? "#f0abfc" : "#c084fc";
        ctx.beginPath();
        ctx.moveTo(cx, 5);
        ctx.lineTo(cx + 5, 11);
        ctx.lineTo(cx, 17);
        ctx.lineTo(cx - 5, 11);
        ctx.closePath();
        ctx.fill();
      }

      // Highlight focused non-beat pause if user clicked a card
      if (focusedPauseIndex !== null) {
        const target = pauseDecisions.find((p) => p.index === focusedPauseIndex);
        if (target && target.action !== "emotional_beat") {
          const x1 = (target.start_sec / durationSec) * width;
          const x2 = (target.end_sec / durationSec) * width;
          ctx.fillStyle = `rgba(251, 191, 36, ${0.18 + pulse * 0.16})`;
          ctx.fillRect(x1, 0, Math.max(4, x2 - x1), height);
          ctx.strokeStyle = "#fbbf24";
          ctx.lineWidth = 1.5;
          ctx.strokeRect(x1, 1, Math.max(4, x2 - x1), height - 2);
        }
      }

      // Waveform bars
      const barW = width / peaks.length;
      for (let i = 0; i < peaks.length; i++) {
        const x = i * barW;
        const t = ((i + 0.5) / peaks.length) * durationSec;
        const isRevealed = x <= revealX;
        const isKept = keptRanges.some(([s, e]) => t >= s && t <= e);
        const inBeat = emotionalBeats.some((b) => t >= b.start_sec && t <= b.end_sec);
        const amp = Math.max(0.03, Math.min(1, peaks[i]));
        const barH = amp * (height * 0.8);
        const y = (height - barH) / 2;

        if (!isRevealed) {
          ctx.fillStyle = "rgba(113, 113, 122, 0.35)";
        } else if (inBeat) {
          ctx.fillStyle = "#c084fc";
        } else if (isKept) {
          ctx.fillStyle = "#34d399";
        } else {
          ctx.fillStyle = "rgba(248, 113, 113, 0.72)";
        }
        ctx.fillRect(x, y, Math.max(1, barW - 0.6), barH);
      }

      // Reveal frontier beam while sweeping
      if (revealRef.current < 1) {
        ctx.strokeStyle = "#fbbf24";
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.moveTo(revealX, 0);
        ctx.lineTo(revealX, height);
        ctx.stroke();
      }

      // STATE 3: DOPAMINE PACING PLAYHEAD SIMULATOR
      if (isSimulating && durationSec > 0) {
        // Advance playhead faster than real-time (1.6x) and teleport over dead-air cuts!
        let nextT = simTimeRef.current + dt * 1.6;
        const insideKept = keptRanges.some(([s, e]) => nextT >= s && nextT <= e);
        const insideBeat = emotionalBeats.find((b) => nextT >= b.start_sec && nextT <= b.end_sec);

        if (insideBeat) {
          setSimStatus("beat");
        } else if (insideKept) {
          setSimStatus("speech");
        } else {
          // Jump to the next kept speech segment to visually demonstrate zero-silence pacing!
          const nextSeg = keptRanges.find(([s]) => s > nextT);
          if (nextSeg) {
            nextT = nextSeg[0];
            setSimStatus("snip");
          } else {
            nextT = 0;
            setIsSimulating(false);
            setSimStatus(null);
          }
        }
        if (nextT >= durationSec) {
          nextT = 0;
          setIsSimulating(false);
          setSimStatus(null);
        }
        simTimeRef.current = nextT;

        const px = (simTimeRef.current / durationSec) * width;
        ctx.strokeStyle =
          insideBeat ? "#c084fc" : insideKept ? "#34d399" : "#fbbf24";
        ctx.lineWidth = 2.5;
        ctx.beginPath();
        ctx.moveTo(px, 0);
        ctx.lineTo(px, height);
        ctx.stroke();

        // Playhead glow halo
        ctx.fillStyle = insideBeat
          ? "rgba(192, 132, 252, 0.25)"
          : "rgba(52, 211, 153, 0.2)";
        ctx.fillRect(px - 6, 0, 12, height);
      }

      const needsLoop =
        isAnalyzing ||
        revealRef.current < 1 ||
        isSimulating ||
        emotionalBeats.length > 0 ||
        focusedPauseIndex !== null;

      if (needsLoop) {
        rafId = requestAnimationFrame(render);
      }
    };

    rafId = requestAnimationFrame(render);
    return () => cancelAnimationFrame(rafId);
  }, [
    peaks,
    durationSec,
    keptRanges,
    emotionalBeats,
    pauseDecisions,
    isAnalyzing,
    isSimulating,
    focusedPauseIndex,
  ]);

  const handleCanvasClick = (e: React.MouseEvent<HTMLCanvasElement>) => {
    if (!onSelectPause || !pauseDecisions.length || durationSec <= 0) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const clickSec = ((e.clientX - rect.left) / rect.width) * durationSec;
    const hit = pauseDecisions.find(
      (p) => clickSec >= p.start_sec - 0.15 && clickSec <= p.end_sec + 0.15
    );
    onSelectPause(hit ? hit.index : null);
  };

  const toggleSimulation = () => {
    if (!keptRanges.length) return;
    if (!isSimulating) {
      simTimeRef.current = keptRanges[0]?.[0] ?? 0;
    }
    setIsSimulating((prev) => !prev);
  };

  return (
    <div className="relative overflow-hidden rounded-xl border border-zinc-800 bg-zinc-950 p-3.5">
      <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2 text-xs text-zinc-400">
        <div className="flex items-center gap-2.5">
          <span className="font-semibold text-zinc-200">Waveform &amp; Pacing Map</span>
          {isAnalyzing && (
            <span className="inline-flex items-center gap-1.5 rounded-full border border-amber-500/40 bg-amber-500/15 px-2.5 py-0.5 text-[11px] font-medium text-amber-300">
              <span className="flex h-3 items-end gap-0.5">
                <span className="animate-eq-bar h-3 w-0.5 rounded-full bg-amber-400" />
                <span
                  className="animate-eq-bar h-3 w-0.5 rounded-full bg-amber-400"
                  style={{ animationDelay: "0.18s" }}
                />
                <span
                  className="animate-eq-bar h-3 w-0.5 rounded-full bg-amber-400"
                  style={{ animationDelay: "0.35s" }}
                />
              </span>
              {analyzingStage}
            </span>
          )}
          {!isAnalyzing && isSimulating && simStatus && (
            <span
              className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[11px] font-semibold transition ${
                simStatus === "beat"
                  ? "bg-purple-500/20 text-purple-300"
                  : simStatus === "snip"
                  ? "bg-amber-500/20 text-amber-300"
                  : "bg-emerald-500/20 text-emerald-300"
              }`}
            >
              {simStatus === "beat" && (
                <>
                  <Sparkles className="h-3 w-3" /> Emotional Beat
                </>
              )}
              {simStatus === "snip" && (
                <>
                  <Scissors className="h-3 w-3" /> Snipped Dead Air
                </>
              )}
              {simStatus === "speech" && "Tight Speech"}
            </span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <span className="flex items-center gap-1.5">
            <span className="inline-block h-2.5 w-2.5 rounded-sm bg-emerald-400" />
            Kept
          </span>
          <span className="flex items-center gap-1.5">
            <span className="inline-block h-2.5 w-2.5 rounded-sm bg-red-400" />
            Cut
          </span>
          <span className="flex items-center gap-1.5">
            <span className="inline-block h-2.5 w-2.5 rotate-45 bg-purple-400" />
            Emotion Beat
          </span>
          {keptRanges.length > 0 && !isAnalyzing && (
            <button
              type="button"
              onClick={toggleSimulation}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-[11px] font-semibold transition ${
                isSimulating
                  ? "border-amber-400/60 bg-amber-500/20 text-amber-300"
                  : "border-zinc-700 bg-zinc-900 text-zinc-200 hover:border-emerald-500/50 hover:text-emerald-300"
              }`}
            >
              {isSimulating ? <Pause className="h-3 w-3" /> : <Play className="h-3 w-3" />}
              {isSimulating ? "Stop Preview" : "Preview Pacing"}
            </button>
          )}
        </div>
      </div>

      <div className="relative">
        <canvas
          ref={canvasRef}
          onClick={handleCanvasClick}
          className="h-44 w-full cursor-pointer rounded-lg border border-zinc-800/80"
        />
      </div>
    </div>
  );
}
