import { RotateCcw } from "lucide-react";

const BANDS: { key: string; label: string }[] = [
  { key: "31", label: "31" },
  { key: "62", label: "62" },
  { key: "125", label: "125" },
  { key: "250", label: "250" },
  { key: "500", label: "500" },
  { key: "1000", label: "1k" },
  { key: "2000", label: "2k" },
  { key: "4000", label: "4k" },
  { key: "8000", label: "8k" },
  { key: "16000", label: "16k" },
];

interface GraphicEq10BandProps {
  values: Record<string, number>;
  onChange: (next: Record<string, number>) => void;
}

export function GraphicEq10Band({ values, onChange }: GraphicEq10BandProps) {
  const handleBand = (key: string, val: number) => {
    onChange({ ...values, [key]: val });
  };

  const handleReset = () => {
    const flat: Record<string, number> = {};
    for (const b of BANDS) flat[b.key] = 0;
    onChange(flat);
  };

  return (
    <div className="space-y-2 rounded-lg border border-zinc-800 bg-zinc-900/50 p-2.5">
      <div className="flex items-center justify-between">
        <span className="text-[11px] font-semibold text-zinc-200">
          10-Band Graphic EQ (Audacity Style)
        </span>
        <button
          type="button"
          onClick={handleReset}
          className="inline-flex items-center gap-1 rounded border border-zinc-700 bg-zinc-950 px-2 py-0.5 text-[10px] text-zinc-300 hover:bg-zinc-800"
        >
          <RotateCcw className="h-2.5 w-2.5" /> Flat
        </button>
      </div>
      <div className="grid grid-cols-10 gap-1 pt-1">
        {BANDS.map((band) => {
          const val = Number(values[band.key] ?? 0);
          return (
            <div key={band.key} className="flex flex-col items-center gap-1">
              <span
                className={`font-mono text-[9px] ${
                  val > 0.05
                    ? "text-emerald-400"
                    : val < -0.05
                    ? "text-sky-400"
                    : "text-zinc-500"
                }`}
              >
                {val > 0 ? `+${val.toFixed(0)}` : val.toFixed(0)}
              </span>
              <div className="flex h-24 items-center justify-center">
                <input
                  type="range"
                  min={-12}
                  max={12}
                  step={0.5}
                  value={val}
                  onChange={(e) => handleBand(band.key, Number(e.target.value))}
                  className="h-1.5 w-20 -rotate-90 cursor-pointer accent-amber-400"
                  title={`${band.label} Hz: ${val > 0 ? "+" : ""}${val.toFixed(1)} dB`}
                />
              </div>
              <span className="font-mono text-[9px] text-zinc-400">{band.label}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
