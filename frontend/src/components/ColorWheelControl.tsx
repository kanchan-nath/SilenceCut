import { useCallback, useRef } from "react";
import { RotateCcw } from "lucide-react";
import type { ColorWheelValues } from "../facecamApi";

interface ColorWheelControlProps {
  label: string;
  subtitle: string;
  value: ColorWheelValues;
  onChange: (next: ColorWheelValues) => void;
}

const MAX_CHROMA = 0.32;

/** Convert 2D wheel point (nx, ny in [-1, 1] unit circle) to balanced RGB tint offsets. */
function xyToRgb(nx: number, ny: number): { r: number; g: number; b: number } {
  const dist = Math.min(1, Math.hypot(nx, ny));
  if (dist < 0.01) return { r: 0, g: 0, b: 0 };
  // Standard color wheel angles: Red at top-left (-120°/0°), Yellow/Warm at top, Cyan/Blue at bottom
  // Using standard HSV hue mapping matching CSS conic-gradient (0° = Red at top, clockwise)
  const angleRad = Math.atan2(nx, -ny); // 0 at 12 o'clock, +pi/2 at 3 o'clock
  const deg = ((angleRad * 180) / Math.PI + 360) % 360;

  const c = dist * MAX_CHROMA;
  const x = c * (1 - Math.abs(((deg / 60) % 2) - 1));
  let r = 0;
  let g = 0;
  let b = 0;
  if (deg < 60) {
    r = c;
    g = x;
  } else if (deg < 120) {
    r = x;
    g = c;
  } else if (deg < 180) {
    g = c;
    b = x;
  } else if (deg < 240) {
    g = x;
    b = c;
  } else if (deg < 300) {
    r = x;
    b = c;
  } else {
    r = c;
    b = x;
  }
  // Zero-mean normalize so dragging color wheel changes tint cleanly without shifting luma
  const mean = (r + g + b) / 3;
  return {
    r: Number((r - mean).toFixed(4)),
    g: Number((g - mean).toFixed(4)),
    b: Number((b - mean).toFixed(4)),
  };
}

/** Inverse mapping from zero-mean RGB tint back to wheel puck (nx, ny in [-1, 1]). */
function rgbToXy(r: number, g: number, b: number): { nx: number; ny: number } {
  const maxC = Math.max(r, g, b);
  const minC = Math.min(r, g, b);
  const delta = maxC - minC;
  if (delta < 1e-4) return { nx: 0, ny: 0 };

  let deg = 0;
  if (maxC === r) {
    deg = 60 * (((g - b) / delta) % 6);
  } else if (maxC === g) {
    deg = 60 * ((b - r) / delta + 2);
  } else {
    deg = 60 * ((r - g) / delta + 4);
  }
  deg = (deg + 360) % 360;
  const dist = Math.min(1, delta / MAX_CHROMA);
  const rad = (deg * Math.PI) / 180;
  return {
    nx: Math.sin(rad) * dist,
    ny: -Math.cos(rad) * dist,
  };
}

export function ColorWheelControl({
  label,
  subtitle,
  value,
  onChange,
}: ColorWheelControlProps) {
  const wheelRef = useRef<HTMLDivElement | null>(null);
  const draggingRef = useRef(false);

  const updateFromPointer = useCallback(
    (clientX: number, clientY: number) => {
      const el = wheelRef.current;
      if (!el) return;
      const rect = el.getBoundingClientRect();
      const cx = rect.left + rect.width / 2;
      const cy = rect.top + rect.height / 2;
      const radius = rect.width / 2;
      let nx = (clientX - cx) / radius;
      let ny = (clientY - cy) / radius;
      const mag = Math.hypot(nx, ny);
      if (mag > 1) {
        nx /= mag;
        ny /= mag;
      }
      const rgb = xyToRgb(nx, ny);
      onChange({ ...value, ...rgb });
    },
    [value, onChange]
  );

  const { nx, ny } = rgbToXy(value.r, value.g, value.b);
  const isModified =
    Math.abs(value.r) > 0.002 ||
    Math.abs(value.g) > 0.002 ||
    Math.abs(value.b) > 0.002 ||
    Math.abs(value.master) > 0.002;

  return (
    <div className="flex flex-col items-center rounded-xl border border-zinc-800 bg-zinc-950/75 p-2.5">
      <div className="mb-2 flex w-full items-center justify-between">
        <div>
          <div className="text-xs font-semibold text-zinc-100">{label}</div>
          <div className="text-[10px] text-zinc-500">{subtitle}</div>
        </div>
        <button
          type="button"
          title={`Reset ${label}`}
          onClick={() => onChange({ r: 0, g: 0, b: 0, master: 0 })}
          disabled={!isModified}
          className="rounded p-1 text-zinc-400 transition hover:bg-zinc-800 hover:text-zinc-100 disabled:opacity-30"
        >
          <RotateCcw className="h-3 w-3" />
        </button>
      </div>

      {/* Interactive 2D Color Wheel */}
      <div
        ref={wheelRef}
        onPointerDown={(e) => {
          draggingRef.current = true;
          e.currentTarget.setPointerCapture(e.pointerId);
          updateFromPointer(e.clientX, e.clientY);
        }}
        onPointerMove={(e) => {
          if (!draggingRef.current) return;
          updateFromPointer(e.clientX, e.clientY);
        }}
        onPointerUp={(e) => {
          draggingRef.current = false;
          if (e.currentTarget.hasPointerCapture(e.pointerId)) {
            e.currentTarget.releasePointerCapture(e.pointerId);
          }
        }}
        onDoubleClick={() => onChange({ ...value, r: 0, g: 0, b: 0 })}
        className="relative h-24 w-24 cursor-crosshair touch-none rounded-full border border-zinc-700/80 shadow-inner"
        style={{
          background:
            "radial-gradient(circle, rgba(24,24,27,0.92) 0%, rgba(24,24,27,0.35) 58%, rgba(24,24,27,0.05) 100%), conic-gradient(#ef4444, #eab308, #22c55e, #06b6d4, #3b82f6, #a855f7, #ef4444)",
        }}
      >
        {/* Center crosshair */}
        <div className="pointer-events-none absolute top-1/2 left-1/2 h-2 w-2 -translate-x-1/2 -translate-y-1/2 rounded-full border border-zinc-400/50" />
        {/* Draggable Puck */}
        <div
          className="pointer-events-none absolute h-3.5 w-3.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white bg-zinc-950/70 shadow-[0_0_8px_rgba(255,255,255,0.8)]"
          style={{
            left: `${50 + nx * 44}%`,
            top: `${50 + ny * 44}%`,
          }}
        />
      </div>

      {/* RGB Tint Readout */}
      <div className="mt-2 flex w-full justify-between font-mono text-[9px] text-zinc-400">
        <span className="text-rose-400">R {value.r >= 0 ? "+" : ""}{value.r.toFixed(2)}</span>
        <span className="text-emerald-400">G {value.g >= 0 ? "+" : ""}{value.g.toFixed(2)}</span>
        <span className="text-sky-400">B {value.b >= 0 ? "+" : ""}{value.b.toFixed(2)}</span>
      </div>

      {/* Master Luma Wheel Slider */}
      <label className="mt-1.5 w-full space-y-0.5 text-[10px]">
        <div className="flex justify-between text-zinc-400">
          <span>Y (Luma)</span>
          <span className="font-mono text-amber-300">
            {value.master >= 0 ? "+" : ""}
            {value.master.toFixed(2)}
          </span>
        </div>
        <input
          type="range"
          min={-0.35}
          max={0.35}
          step={0.01}
          value={value.master}
          onChange={(e) => onChange({ ...value, master: Number(e.target.value) })}
          className="w-full"
        />
      </label>
    </div>
  );
}
