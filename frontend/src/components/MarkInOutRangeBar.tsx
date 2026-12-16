import React, { useState } from "react";
import { fetchResolveMarkInOut } from "../api";

export interface MarkInOutState {
  useMarkInOut: boolean;
  markInSec: number | null;
  markOutSec: number | null;
}

export const DEFAULT_MARK_IN_OUT: MarkInOutState = {
  useMarkInOut: false,
  markInSec: null,
  markOutSec: null,
};

export function toRangePayload(state: MarkInOutState): {
  use_mark_in_out: boolean;
  mark_in_sec: number | null;
  mark_out_sec: number | null;
} {
  return {
    use_mark_in_out: state.useMarkInOut,
    mark_in_sec: state.useMarkInOut ? state.markInSec : null,
    mark_out_sec: state.useMarkInOut ? state.markOutSec : null,
  };
}

function fmtTime(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = sec - m * 60;
  return m > 0 ? `${m}m ${s.toFixed(1)}s` : `${s.toFixed(1)}s`;
}

interface MarkInOutRangeBarProps {
  value: MarkInOutState;
  onChange: (next: MarkInOutState) => void;
  label?: string;
  hint?: string;
  compact?: boolean;
  showPreserveOutsideToggle?: boolean;
  preserveOutsideRange?: boolean;
  onPreserveOutsideChange?: (preserve: boolean) => void;
}

export const MarkInOutRangeBar: React.FC<MarkInOutRangeBarProps> = ({
  value,
  onChange,
  label = "Timeline Range Scope",
  hint,
  compact = false,
  showPreserveOutsideToggle = false,
  preserveOutsideRange = true,
  onPreserveOutsideChange,
}) => {
  const [syncing, setSyncing] = useState(false);
  const [syncNote, setSyncNote] = useState<string | null>(null);

  const handleSync = async () => {
    setSyncing(true);
    setSyncNote(null);
    try {
      const res = await fetchResolveMarkInOut();
      if (!res.connected) {
        setSyncNote("Resolve bridge offline — enter In/Out manually.");
        return;
      }
      if (
        res.has_mark_in_out &&
        res.mark_in_sec !== null &&
        res.mark_out_sec !== null
      ) {
        onChange({
          useMarkInOut: true,
          markInSec: Number(res.mark_in_sec.toFixed(2)),
          markOutSec: Number(res.mark_out_sec.toFixed(2)),
        });
        setSyncNote(
          `Synced from "${res.timeline_name}": ${fmtTime(res.mark_in_sec)} – ${fmtTime(res.mark_out_sec)}`
        );
      } else {
        setSyncNote(
          "No Mark In / Out set in Resolve. Press I and O on your timeline, or enter seconds below."
        );
      }
    } catch (err) {
      setSyncNote(
        err instanceof Error ? err.message : "Failed to read Resolve Mark In/Out."
      );
    } finally {
      setSyncing(false);
    }
  };

  const spanSec =
    value.markInSec !== null &&
    value.markOutSec !== null &&
    value.markOutSec > value.markInSec
      ? value.markOutSec - value.markInSec
      : null;

  return (
    <div
      className={`rounded-xl border border-zinc-800 bg-zinc-900/70 ${
        compact ? "p-2.5" : "p-3.5"
      } space-y-2.5`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <span className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
            {label}
          </span>
          {value.useMarkInOut && spanSec !== null && (
            <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[11px] font-medium text-amber-300 border border-amber-500/30">
              {fmtTime(value.markInSec!)} → {fmtTime(value.markOutSec!)} ({spanSec.toFixed(1)}s)
            </span>
          )}
        </div>

        <div className="inline-flex rounded-lg border border-zinc-700 bg-zinc-950 p-0.5 text-xs">
          <button
            type="button"
            onClick={() => onChange({ ...value, useMarkInOut: false })}
            className={`rounded-md px-2.5 py-1 font-medium transition ${
              !value.useMarkInOut
                ? "bg-zinc-800 text-white shadow-sm"
                : "text-zinc-400 hover:text-zinc-200"
            }`}
          >
            Full Track
          </button>
          <button
            type="button"
            onClick={() => onChange({ ...value, useMarkInOut: true })}
            className={`rounded-md px-2.5 py-1 font-medium transition ${
              value.useMarkInOut
                ? "bg-amber-500 text-zinc-950 font-semibold shadow-sm"
                : "text-zinc-400 hover:text-zinc-200"
            }`}
          >
            Mark In / Out
          </button>
        </div>
      </div>

      {value.useMarkInOut && (
        <div className="space-y-2 pt-0.5">
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={handleSync}
              disabled={syncing}
              className="rounded-lg border border-amber-500/40 bg-amber-500/15 px-2.5 py-1.5 text-xs font-medium text-amber-200 hover:bg-amber-500/25 disabled:opacity-50 transition"
            >
              {syncing ? "Syncing I/O…" : "Sync from Resolve (I / O)"}
            </button>

            <label className="flex items-center gap-1.5 text-xs text-zinc-400">
              <span>In (s)</span>
              <input
                type="number"
                min={0}
                step={0.1}
                placeholder="Auto"
                value={value.markInSec ?? ""}
                onChange={(e) => {
                  const v = e.target.value;
                  onChange({
                    ...value,
                    markInSec: v === "" ? null : Math.max(0, Number(v)),
                  });
                }}
                className="w-20 rounded-md border border-zinc-700 bg-zinc-950 px-2 py-1 text-xs text-zinc-100 focus:border-amber-500 focus:outline-none"
              />
            </label>

            <label className="flex items-center gap-1.5 text-xs text-zinc-400">
              <span>Out (s)</span>
              <input
                type="number"
                min={0}
                step={0.1}
                placeholder="Auto"
                value={value.markOutSec ?? ""}
                onChange={(e) => {
                  const v = e.target.value;
                  onChange({
                    ...value,
                    markOutSec: v === "" ? null : Math.max(0, Number(v)),
                  });
                }}
                className="w-20 rounded-md border border-zinc-700 bg-zinc-950 px-2 py-1 text-xs text-zinc-100 focus:border-amber-500 focus:outline-none"
              />
            </label>

            <span className="text-[11px] text-zinc-500">
              Leave blank to auto-read Resolve I/O at run time.
            </span>
          </div>

          {showPreserveOutsideToggle && onPreserveOutsideChange && (
            <label className="flex items-center gap-2 text-xs text-zinc-300 cursor-pointer select-none pt-1">
              <input
                type="checkbox"
                checked={preserveOutsideRange}
                onChange={(e) => onPreserveOutsideChange(e.target.checked)}
                className="rounded border-zinc-600 bg-zinc-900 text-amber-500 focus:ring-amber-500"
              />
              <span>
                Preserve clips outside Mark In / Out intact{" "}
                <span className="text-zinc-500">
                  (uncheck to build a range-only cut timeline)
                </span>
              </span>
            </label>
          )}

          {syncNote && (
            <p className="text-[11px] text-amber-300/90">{syncNote}</p>
          )}
        </div>
      )}

      {hint && !value.useMarkInOut && (
        <p className="text-[11px] text-zinc-500">{hint}</p>
      )}
    </div>
  );
};
