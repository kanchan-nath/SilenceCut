import { useEffect, useRef } from "react";
import type { KeptSegment } from "../types";

interface WaveformViewerProps {
  peaks: number[];
  durationSec: number;
  keptSegments: KeptSegment[];
}

export function WaveformViewer({
  peaks,
  durationSec,
  keptSegments,
}: WaveformViewerProps) {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const dpr = window.devicePixelRatio || 1;
    const width = canvas.clientWidth || 800;
    const height = canvas.clientHeight || 160;
    canvas.width = Math.floor(width * dpr);
    canvas.height = Math.floor(height * dpr);
    ctx.scale(dpr, dpr);

    // Background
    ctx.fillStyle = "#09090b";
    ctx.fillRect(0, 0, width, height);

    // Subtle center line
    ctx.strokeStyle = "#27272a";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, height / 2);
    ctx.lineTo(width, height / 2);
    ctx.stroke();

    if (!peaks.length || durationSec <= 0) {
      ctx.fillStyle = "#71717a";
      ctx.font = "13px -apple-system, BlinkMacSystemFont, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText(
        "Run Silence Analysis to visualize speech vs. silence regions",
        width / 2,
        height / 2 + 5
      );
      return;
    }

    // Build timeline-relative kept windows
    const keptRanges: Array<[number, number]> = [];
    let cursor = 0;
    let maxEnd = 0;
    for (const seg of keptSegments) {
      maxEnd = Math.max(maxEnd, seg.end_sec);
    }
    const useDirect = maxEnd <= durationSec * 1.15 && keptSegments.length > 0;
    for (const seg of keptSegments) {
      if (useDirect) {
        keptRanges.push([seg.start_sec, seg.end_sec]);
      } else {
        const len = Math.max(0, seg.end_sec - seg.start_sec);
        keptRanges.push([cursor, cursor + len]);
        cursor += len;
      }
    }

    // Red tint for cut background, green highlight for kept regions
    ctx.fillStyle = "rgba(239, 68, 68, 0.08)";
    ctx.fillRect(0, 0, width, height);

    ctx.fillStyle = "rgba(16, 185, 129, 0.16)";
    for (const [s, e] of keptRanges) {
      const x1 = (s / durationSec) * width;
      const x2 = (e / durationSec) * width;
      ctx.fillRect(x1, 0, Math.max(1, x2 - x1), height);
    }

    // Draw waveform bars
    const barW = width / peaks.length;
    for (let i = 0; i < peaks.length; i++) {
      const t = ((i + 0.5) / peaks.length) * durationSec;
      const isKept = keptRanges.some(([s, e]) => t >= s && t <= e);
      const amp = Math.max(0.03, Math.min(1, peaks[i]));
      const barH = amp * (height * 0.84);
      const x = i * barW;
      const y = (height - barH) / 2;

      ctx.fillStyle = isKept ? "#34d399" : "#f87171";
      ctx.fillRect(x, y, Math.max(1, barW - 0.6), barH);
    }
  }, [peaks, durationSec, keptSegments]);

  return (
    <div className="rounded-xl border border-zinc-800 bg-zinc-950 p-3">
      <div className="mb-2 flex items-center justify-between text-xs text-zinc-400">
        <span className="font-medium text-zinc-300">Waveform &amp; Cut Map</span>
        <div className="flex items-center gap-4">
          <span className="flex items-center gap-1.5">
            <span className="inline-block h-2.5 w-2.5 rounded-sm bg-emerald-400" />
            Kept speech
          </span>
          <span className="flex items-center gap-1.5">
            <span className="inline-block h-2.5 w-2.5 rounded-sm bg-red-400" />
            Removed silence
          </span>
        </div>
      </div>
      <canvas
        ref={canvasRef}
        className="h-40 w-full rounded-lg border border-zinc-800/80"
      />
    </div>
  );
}
