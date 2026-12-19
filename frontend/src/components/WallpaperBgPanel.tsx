import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  ArrowRight,
  CheckCircle2,
  Film,
  FolderOpen,
  Layers,
  Lock,
  Play,
  RefreshCw,
  Save,
  Search,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
} from "lucide-react";
import {
  applyWallpaperBg,
  fetchWallpaperContext,
  importLocalWallpaper,
  removeWallpaperBg,
  renderWallpaperPreview,
  updateWallpaperSettings,
  type WallpaperClipInfo,
  type WallpaperContextResponse,
} from "../wallpaperApi";
import { useWorkflowStepBinding } from "../workflowContext";

interface WallpaperBgPanelProps {
  bridgeConnected: boolean;
  busyLabel: string | null;
  onBusyChange: (label: string | null) => void;
  onError: (msg: string | null) => void;
  onSuccess: (msg: string | null) => void;
  onRefreshHealth: () => void;
  onApplied?: () => void;
}

function fmtDur(sec: number): string {
  if (!Number.isFinite(sec) || sec <= 0) return "0.0s";
  if (sec < 60) return `${sec.toFixed(1)}s`;
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(1).padStart(4, "0");
  return `${m}:${s}`;
}

export function WallpaperBgPanel({
  bridgeConnected,
  busyLabel,
  onBusyChange,
  onError,
  onSuccess,
  onRefreshHealth,
  onApplied,
}: WallpaperBgPanelProps) {
  const [context, setContext] = useState<WallpaperContextResponse | null>(null);
  const [loadingCtx, setLoadingCtx] = useState(false);

  // Persisted defaults & active selection
  const [defaultClipName, setDefaultClipName] = useState("");
  const [selectedClipName, setSelectedClipName] = useState("");
  const [selectedMediaId, setSelectedMediaId] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [smartShift, setSmartShift] = useState(true);
  const [lockV1, setLockV1] = useState(true);
  const [unshiftOnRemove, setUnshiftOnRemove] = useState(true);

  // Optional local import
  const [showImportBox, setShowImportBox] = useState(false);
  const [localImportPath, setLocalImportPath] = useState("");

  // Preview state
  const [renderedPreviewUrl, setRenderedPreviewUrl] = useState<string | null>(null);
  const [renderingPreview, setRenderingPreview] = useState(false);

  const workflowHydratedRef = useRef(false);

  const loadContext = useCallback(
    async (overrideClipName?: string) => {
      setLoadingCtx(true);
      try {
        const res = await fetchWallpaperContext("", overrideClipName ?? selectedClipName);
        setContext(res);
        setDefaultClipName((prev) =>
          prev === "" && res.settings.default_clip_name ? res.settings.default_clip_name : prev
        );
        if (workflowHydratedRef.current) {
          // Preserve workflow-loaded preset state
        } else if (!overrideClipName && !selectedClipName) {
          if (res.matched_clip) {
            setSelectedClipName(res.matched_clip.name);
            setSelectedMediaId(res.matched_clip.media_id);
          } else if (res.settings.default_clip_name) {
            setSelectedClipName(res.settings.default_clip_name);
          }
          setSmartShift(res.settings.smart_shift);
          setLockV1(res.settings.lock_v1);
        } else if (res.matched_clip) {
          setSelectedMediaId(res.matched_clip.media_id);
        }
      } catch (err) {
        onError(err instanceof Error ? err.message : String(err));
      } finally {
        setLoadingCtx(false);
      }
    },
    [selectedClipName, onError]
  );

  useEffect(() => {
    void loadContext();
  }, [bridgeConnected]); // eslint-disable-line react-hooks/exhaustive-deps

  const filteredClips = useMemo(() => {
    const all = context?.clips ?? [];
    const q = searchQuery.trim().toLowerCase();
    if (!q) return all;
    return all.filter(
      (c) => c.name.toLowerCase().includes(q) || c.bin_path.toLowerCase().includes(q)
    );
  }, [context?.clips, searchQuery]);

  const activeClip: WallpaperClipInfo | null = useMemo(() => {
    const all = context?.clips ?? [];
    if (selectedMediaId) {
      const byId = all.find((c) => c.media_id === selectedMediaId);
      if (byId) return byId;
    }
    const q = selectedClipName.trim().toLowerCase();
    if (q) {
      const exact = all.find((c) => c.name.toLowerCase() === q);
      if (exact) return exact;
      const sub = all.find((c) => c.name.toLowerCase().includes(q));
      if (sub) return sub;
    }
    return context?.matched_clip ?? null;
  }, [context?.clips, context?.matched_clip, selectedMediaId, selectedClipName]);

  // Reset ad-hoc rendered preview URL whenever selected clip changes
  useEffect(() => {
    setRenderedPreviewUrl(null);
  }, [activeClip?.media_id, activeClip?.name]);

  const activePreviewUrl = renderedPreviewUrl ?? activeClip?.preview_url ?? null;

  const estimatedTiles = useMemo(() => {
    if (!context || !activeClip || activeClip.duration_sec <= 0 || context.timeline_duration_sec <= 0) {
      return 0;
    }
    return Math.ceil(context.timeline_duration_sec / activeClip.duration_sec);
  }, [context, activeClip]);

  // Workflow Studio binding so this feature can be chained in Custom Workflows
  useWorkflowStepBinding("wallpaper_bg", {
    getConfig: () => ({
      clip_name: activeClip?.name || selectedClipName || defaultClipName,
      clip_media_id: activeClip?.media_id || selectedMediaId,
      smart_shift: smartShift,
      lock_v1: lockV1,
      unshift_on_remove: unshiftOnRemove,
    }),
    loadConfig: (cfg) => {
      workflowHydratedRef.current = true;
      if (typeof cfg.clip_name === "string") setSelectedClipName(cfg.clip_name);
      if (typeof cfg.clip_media_id === "string") setSelectedMediaId(cfg.clip_media_id);
      if (typeof cfg.smart_shift === "boolean") setSmartShift(cfg.smart_shift);
      if (typeof cfg.lock_v1 === "boolean") setLockV1(cfg.lock_v1);
      if (typeof cfg.unshift_on_remove === "boolean") setUnshiftOnRemove(cfg.unshift_on_remove);
    },
    getSummary: () => {
      const name = activeClip?.name || selectedClipName || defaultClipName || "Default Wallpaper";
      const flags = [smartShift ? "Shift +1" : "No Shift", lockV1 ? "Lock V1" : "Unlocked"].join(" · ");
      return `${name} (${flags})`;
    },
    getTrackIndex: () => 1,
  });

  const handleSaveDefault = async () => {
    const nameToSave = (defaultClipName || selectedClipName || activeClip?.name || "").trim();
    if (!nameToSave) {
      onError("Enter or pick a wallpaper clip name first.");
      return;
    }
    onError(null);
    onSuccess(null);
    try {
      const saved = await updateWallpaperSettings({
        default_clip_name: nameToSave,
        lock_v1: lockV1,
        smart_shift: smartShift,
      });
      setDefaultClipName(saved.default_clip_name);
      setSelectedClipName(saved.default_clip_name);
      onSuccess(`Saved "${saved.default_clip_name}" as your permanent default V1 wallpaper clip.`);
      await loadContext(saved.default_clip_name);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleSelectClip = (clip: WallpaperClipInfo) => {
    setSelectedClipName(clip.name);
    setSelectedMediaId(clip.media_id);
    void loadContext(clip.name);
  };

  const handleImportLocal = async () => {
    const cleaned = localImportPath.trim();
    if (!cleaned) {
      onError("Enter an absolute macOS path to a video file.");
      return;
    }
    onError(null);
    onSuccess(null);
    onBusyChange("Importing local wallpaper video into Resolve Media Pool...");
    try {
      const res = await importLocalWallpaper({
        file_path: cleaned,
        set_as_default: true,
      });
      if (res.clip) {
        setDefaultClipName(res.clip.name);
        setSelectedClipName(res.clip.name);
        setSelectedMediaId(res.clip.media_id);
      }
      setLocalImportPath("");
      setShowImportBox(false);
      onSuccess(res.message);
      await loadContext(res.clip?.name);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleRenderPreview = async () => {
    if (!activeClip) return;
    setRenderingPreview(true);
    onError(null);
    onSuccess(null);
    try {
      const res = await renderWallpaperPreview({
        clip_name: activeClip.name,
        clip_media_id: activeClip.media_id,
        max_duration_sec: Math.min(25, Math.max(5, activeClip.duration_sec || 20)),
      });
      setRenderedPreviewUrl(res.preview_url);
      onSuccess(res.message);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      setRenderingPreview(false);
    }
  };

  const handleApply = async () => {
    const clipName = (activeClip?.name || selectedClipName || defaultClipName).trim();
    if (!clipName) {
      onError("Select a wallpaper clip from Media Pool or enter your default clip name first.");
      return;
    }
    onError(null);
    onSuccess(null);
    onBusyChange(
      smartShift
        ? `Shifting video tracks +1 & tiling "${clipName}" video-only on Track V1...`
        : `Tiling "${clipName}" video-only on Track V1...`
    );
    try {
      const res = await applyWallpaperBg({
        clip_name: clipName,
        clip_media_id: activeClip?.media_id || selectedMediaId,
        smart_shift: smartShift,
        lock_v1: lockV1,
        save_as_default: !defaultClipName.trim(),
      });
      onSuccess(res.message);
      onApplied?.();
      onRefreshHealth();
      await loadContext(clipName);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleRemove = async () => {
    onError(null);
    onSuccess(null);
    onBusyChange("Unlocking V1 and removing Background Wallpaper clips...");
    try {
      const res = await removeWallpaperBg({
        unshift_tracks: unshiftOnRemove,
        unlock_v1: true,
        clip_name: activeClip?.name || selectedClipName || defaultClipName,
      });
      onSuccess(res.message);
      onRefreshHealth();
      await loadContext();
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      {/* Left Column: Detection, Defaults, Search & Controls */}
      <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-5">
        <div className="flex items-center justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-white">Background Wallpaper (V1)</h2>
            <p className="text-[11px] text-zinc-400">
              Native zero-re-encode looping on V1 (video only) + Smart Track Shift
            </p>
          </div>
          <button
            type="button"
            onClick={() => void loadContext()}
            disabled={loadingCtx}
            title="Rescan DaVinci Resolve Media Pool & Tracks"
            className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs font-medium text-zinc-300 hover:bg-zinc-800 hover:text-white disabled:opacity-50"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loadingCtx ? "animate-spin" : ""}`} />
            Scan Pool
          </button>
        </div>

        {/* Permanent Default Wallpaper Clip Name */}
        <div className="space-y-2 rounded-xl border border-amber-500/30 bg-amber-500/5 p-3">
          <div className="flex items-center justify-between text-xs">
            <span className="font-semibold text-amber-200">
              Saved Default Wallpaper Clip Name
            </span>
            <span className="text-[10px] text-zinc-400">Persisted permanently</span>
          </div>
          <div className="flex gap-2">
            <input
              type="text"
              value={defaultClipName}
              onChange={(e) => {
                setDefaultClipName(e.target.value);
                setSelectedClipName(e.target.value);
                setSelectedMediaId("");
              }}
              placeholder="e.g. macOS Wallpaper 20s Loop"
              className="flex-1 rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs text-white placeholder:text-zinc-600 focus:border-amber-400 focus:outline-none"
            />
            <button
              type="button"
              onClick={handleSaveDefault}
              className="inline-flex items-center gap-1 rounded-lg border border-amber-400/50 bg-amber-500/15 px-3 py-1.5 text-xs font-semibold text-amber-200 hover:bg-amber-500/25"
            >
              <Save className="h-3.5 w-3.5" />
              Save
            </button>
          </div>
          <p className="text-[10px] text-zinc-400">
            SilenceCut auto-detects this clip inside DaVinci Resolve&apos;s Media Pool (including Compound Clips) every time you open this tab or run a Workflow.
          </p>
        </div>

        {/* Live Media Pool Search + Clip Picker */}
        <div className="space-y-2">
          <div className="flex items-center justify-between text-xs">
            <span className="font-medium text-zinc-300">
              Resolve Media Pool ({context?.clips.length ?? 0} video / compound clips)
            </span>
            <button
              type="button"
              onClick={() => setShowImportBox((v) => !v)}
              className="inline-flex items-center gap-1 text-[11px] font-medium text-sky-300 hover:text-sky-200"
            >
              <Upload className="h-3 w-3" />
              {showImportBox ? "Hide Import" : "Import Local File"}
            </button>
          </div>

          {showImportBox && (
            <div className="space-y-2 rounded-xl border border-sky-500/30 bg-sky-500/5 p-3">
              <div className="text-[11px] font-medium text-sky-200">
                Import a macOS video file directly into Resolve Media Pool
              </div>
              <div className="flex gap-2">
                <input
                  type="text"
                  value={localImportPath}
                  onChange={(e) => setLocalImportPath(e.target.value)}
                  placeholder="/Users/kanchannath/Movies/macOS_Wallpaper_Loop.mp4"
                  className="flex-1 rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-200 placeholder:text-zinc-600"
                />
                <button
                  type="button"
                  disabled={!bridgeConnected || Boolean(busyLabel)}
                  onClick={handleImportLocal}
                  className="rounded-lg bg-sky-500 px-3 py-1.5 text-xs font-semibold text-zinc-950 hover:bg-sky-400 disabled:opacity-40"
                >
                  Import
                </button>
              </div>
            </div>
          )}

          <div className="relative">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-zinc-500" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search Media Pool clips or bin name..."
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 py-1.5 pl-8 pr-3 text-xs text-zinc-200 placeholder:text-zinc-600 focus:border-amber-400 focus:outline-none"
            />
          </div>

          <div className="max-h-52 space-y-1.5 overflow-y-auto pr-1">
            {!bridgeConnected ? (
              <div className="rounded-lg border border-zinc-800 bg-zinc-950/60 p-3 text-center text-xs text-zinc-500">
                Connect DaVinci Resolve (Workspace → Scripts → SilenceCut) to scan your Media Pool.
              </div>
            ) : filteredClips.length === 0 ? (
              <div className="rounded-lg border border-zinc-800 bg-zinc-950/60 p-3 text-center text-xs text-zinc-500">
                No matching clips found in Media Pool.
              </div>
            ) : (
              filteredClips.map((clip) => {
                const isSelected =
                  activeClip?.media_id
                    ? activeClip.media_id === clip.media_id
                    : activeClip?.name === clip.name;
                return (
                  <button
                    key={`${clip.media_id}-${clip.name}-${clip.bin_path}`}
                    type="button"
                    onClick={() => handleSelectClip(clip)}
                    className={`flex w-full items-center justify-between gap-2 rounded-lg border px-2.5 py-2 text-left text-xs transition ${
                      isSelected
                        ? "border-emerald-400/70 bg-emerald-500/12 text-emerald-100"
                        : "border-zinc-800 bg-zinc-950/70 text-zinc-300 hover:border-zinc-700 hover:bg-zinc-900"
                    }`}
                  >
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-1.5 truncate font-medium">
                        <Film className="h-3.5 w-3.5 shrink-0 text-amber-400" />
                        <span className="truncate">{clip.name}</span>
                      </div>
                      <div className="mt-0.5 flex items-center gap-2 text-[10px] text-zinc-400">
                        <span className="inline-flex items-center gap-0.5 truncate">
                          <FolderOpen className="h-2.5 w-2.5" />
                          {clip.bin_path}
                        </span>
                        <span>· {fmtDur(clip.duration_sec)}</span>
                        <span>· {clip.fps.toFixed(0)} fps</span>
                      </div>
                    </div>
                    <span
                      className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-medium ${
                        clip.is_compound
                          ? "border-purple-400/40 bg-purple-500/15 text-purple-200"
                          : "border-zinc-700 bg-zinc-900 text-zinc-300"
                      }`}
                    >
                      {clip.is_compound ? "Compound" : "Video"}
                    </span>
                  </button>
                );
              })
            )}
          </div>
        </div>

        {/* Behavior Toggles */}
        <div className="space-y-2.5 border-t border-zinc-800 pt-3 text-xs text-zinc-300">
          <label className="flex cursor-pointer items-start gap-2">
            <input
              type="checkbox"
              checked={smartShift}
              onChange={(e) => setSmartShift(e.target.checked)}
              className="mt-0.5 rounded border-zinc-700 bg-zinc-950 accent-emerald-400"
            />
            <span>
              <strong className="font-medium text-white">Smart Shift Existing Tracks (+1)</strong>
              <span className="block text-[10px] text-zinc-400">
                Moves V1→V2, V2→V3, V3→V4 (highest first) preserving Transform/Crop/Opacity &amp; all audio. Auto-skips shift if V1 already has this wallpaper.
              </span>
            </span>
          </label>
          <label className="flex cursor-pointer items-start gap-2">
            <input
              type="checkbox"
              checked={lockV1}
              onChange={(e) => setLockV1(e.target.checked)}
              className="mt-0.5 rounded border-zinc-700 bg-zinc-950 accent-emerald-400"
            />
            <span>
              <strong className="font-medium text-white">Lock Track V1 After Tiling</strong>
              <span className="block text-[10px] text-zinc-400">
                Places video-only (no audio track) and locks V1 so edits on V2/V3 never touch your background.
              </span>
            </span>
          </label>
        </div>

        {/* Apply & Remove Buttons */}
        <div className="space-y-2 pt-1">
          <button
            type="button"
            disabled={!bridgeConnected || Boolean(busyLabel) || !(activeClip || selectedClipName.trim())}
            onClick={handleApply}
            className="flex w-full items-center justify-center gap-2 rounded-lg bg-emerald-500 px-4 py-2.5 text-sm font-semibold text-zinc-950 transition hover:bg-emerald-400 disabled:opacity-40"
          >
            <Layers className="h-4 w-4" />
            Place Looping Wallpaper on V1{lockV1 ? " & Lock" : ""}
          </button>

          <div className="flex items-center justify-between gap-2 rounded-lg border border-zinc-800 bg-zinc-950/60 px-3 py-2">
            <label className="flex items-center gap-1.5 text-[11px] text-zinc-400">
              <input
                type="checkbox"
                checked={unshiftOnRemove}
                onChange={(e) => setUnshiftOnRemove(e.target.checked)}
                className="rounded border-zinc-700 bg-zinc-950"
              />
              Un-shift tracks back down (-1)
            </label>
            <button
              type="button"
              disabled={!bridgeConnected || Boolean(busyLabel)}
              onClick={handleRemove}
              className="inline-flex items-center gap-1.5 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-1 text-xs font-medium text-red-300 hover:bg-red-500/20 disabled:opacity-40"
            >
              <Trash2 className="h-3.5 w-3.5" />
              Remove V1
            </button>
          </div>
        </div>
      </section>

      {/* Right Column: Live Wallpaper Preview + Smart Track Shift Map */}
      <section className="space-y-4 lg:col-span-7">
        {/* Wallpaper Preview Card */}
        <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <h3 className="text-sm font-semibold text-white">Wallpaper Clip Preview</h3>
              {activeClip && (
                <span className="inline-flex items-center gap-1 rounded-full border border-emerald-500/35 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
                  <CheckCircle2 className="h-3 w-3" />
                  Detected in Media Pool
                </span>
              )}
            </div>
            <span className="inline-flex items-center gap-1 rounded-full border border-sky-500/35 bg-sky-500/10 px-2.5 py-0.5 text-[10px] font-medium text-sky-300">
              <ShieldCheck className="h-3 w-3" />
              100% Original Quality · Video Only
            </span>
          </div>

          {!activeClip ? (
            <div className="flex aspect-video flex-col items-center justify-center gap-2 rounded-xl border border-dashed border-zinc-700 bg-zinc-950/70 p-6 text-center">
              <Film className="h-8 w-8 text-zinc-600" />
              <p className="text-xs font-medium text-zinc-300">
                No wallpaper clip matched yet
              </p>
              <p className="max-w-sm text-[11px] text-zinc-500">
                Pick a clip or Compound Clip from your Resolve Media Pool on the left, or type its name in Saved Default Wallpaper Clip Name.
              </p>
            </div>
          ) : (
            <div className="space-y-3">
              {activePreviewUrl ? (
                <div className="overflow-hidden rounded-xl border border-zinc-800 bg-black">
                  <video
                    key={activePreviewUrl}
                    src={activePreviewUrl}
                    controls
                    muted
                    loop
                    playsInline
                    className="aspect-video w-full object-contain"
                  />
                </div>
              ) : (
                <div className="flex aspect-video flex-col items-center justify-center gap-3 rounded-xl border border-purple-500/30 bg-gradient-to-br from-zinc-950 via-purple-950/20 to-zinc-950 p-6 text-center">
                  <span className="rounded-full border border-purple-400/40 bg-purple-500/15 px-3 py-1 text-[11px] font-semibold text-purple-200">
                    DaVinci Resolve Compound Clip
                  </span>
                  <div className="text-base font-semibold text-white">{activeClip.name}</div>
                  <div className="flex flex-wrap items-center justify-center gap-3 font-mono text-xs text-zinc-300">
                    <span>{fmtDur(activeClip.duration_sec)}</span>
                    <span>·</span>
                    <span>{activeClip.fps.toFixed(2).replace(/\.00$/, "")} fps</span>
                    {activeClip.width > 0 && activeClip.height > 0 && (
                      <>
                        <span>·</span>
                        <span>
                          {activeClip.width}×{activeClip.height}
                        </span>
                      </>
                    )}
                    <span>·</span>
                    <span>{activeClip.bin_path}</span>
                  </div>
                  <p className="max-w-md text-[11px] text-zinc-400">
                    Compound Clips live inside Resolve&apos;s project database (not as a standalone file on disk). Click below to render a lightweight cached preview MP4 without touching your timeline.
                  </p>
                  <button
                    type="button"
                    disabled={renderingPreview || !bridgeConnected}
                    onClick={handleRenderPreview}
                    className="inline-flex items-center gap-2 rounded-lg bg-purple-500 px-4 py-2 text-xs font-semibold text-white transition hover:bg-purple-400 disabled:opacity-50"
                  >
                    {renderingPreview ? (
                      <>
                        <Sparkles className="h-3.5 w-3.5 animate-spin" />
                        Rendering Preview in Resolve...
                      </>
                    ) : (
                      <>
                        <Play className="h-3.5 w-3.5" />
                        Render 1-Click Preview
                      </>
                    )}
                  </button>
                </div>
              )}

              {/* Clip Metadata Stats Row */}
              <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
                <div className="rounded-lg border border-zinc-800 bg-zinc-950/70 p-2.5">
                  <div className="text-[10px] text-zinc-500">Loop Length</div>
                  <div className="mt-0.5 font-mono text-sm font-semibold text-white">
                    {fmtDur(activeClip.duration_sec)}
                  </div>
                </div>
                <div className="rounded-lg border border-zinc-800 bg-zinc-950/70 p-2.5">
                  <div className="text-[10px] text-zinc-500">Timeline Length</div>
                  <div className="mt-0.5 font-mono text-sm font-semibold text-amber-300">
                    {context ? fmtDur(context.timeline_duration_sec) : "--"}
                  </div>
                </div>
                <div className="rounded-lg border border-zinc-800 bg-zinc-950/70 p-2.5">
                  <div className="text-[10px] text-zinc-500">Auto-Loop Tiles</div>
                  <div className="mt-0.5 font-mono text-sm font-semibold text-emerald-300">
                    {estimatedTiles > 0 ? `${estimatedTiles}× tiles` : "--"}
                  </div>
                </div>
                <div className="rounded-lg border border-zinc-800 bg-zinc-950/70 p-2.5">
                  <div className="text-[10px] text-zinc-500">Audio Track</div>
                  <div className="mt-0.5 font-mono text-sm font-semibold text-sky-300">
                    None (Video Only)
                  </div>
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Live Track Layout & Smart Shift Preview */}
        <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="mb-2.5 flex items-center justify-between">
            <h3 className="text-sm font-semibold text-white">Track Shift &amp; V1 Lock Preview</h3>
            {context?.timeline_name && (
              <span className="font-mono text-[11px] text-zinc-400">
                {context.timeline_name} · {context.timeline_fps} fps
              </span>
            )}
          </div>

          {context?.shift_plan.summary && (
            <div
              className={`mb-3 rounded-lg border px-3 py-2 text-xs ${
                context.shift_plan.v1_already_has_wallpaper
                  ? "border-sky-500/35 bg-sky-500/10 text-sky-200"
                  : context.shift_plan.should_shift
                    ? "border-amber-500/35 bg-amber-500/10 text-amber-200"
                    : "border-emerald-500/35 bg-emerald-500/10 text-emerald-200"
              }`}
            >
              {context.shift_plan.summary}
            </div>
          )}

          <div className="space-y-1.5">
            {!context?.connected ? (
              <div className="rounded-lg border border-zinc-800 bg-zinc-950/60 p-3 text-xs text-zinc-500">
                Connect Resolve to inspect current V1/V2/V3 tracks.
              </div>
            ) : (
              <>
                {[...context.tracks]
                  .sort((a, b) => b.track_index - a.track_index)
                  .map((t) => {
                    const move = smartShift
                      ? context.shift_plan.moves.find((m) => m.from_track === t.track_index)
                      : undefined;
                    return (
                      <div
                        key={t.track_index}
                        className="flex items-center justify-between gap-3 rounded-lg border border-zinc-800 bg-zinc-950/75 px-3 py-2 text-xs"
                      >
                        <div className="flex min-w-0 items-center gap-2">
                          <span className="w-8 shrink-0 rounded bg-zinc-800 py-0.5 text-center font-mono text-[11px] font-bold text-zinc-200">
                            V{t.track_index}
                          </span>
                          <span className="truncate text-zinc-300">
                            {t.clip_count === 0
                              ? "Empty track"
                              : `${t.clip_count} clip(s): ${t.clip_names.slice(0, 2).join(", ")}${
                                  t.clip_names.length > 2 ? "…" : ""
                                }`}
                          </span>
                          {t.is_locked && (
                            <span className="inline-flex items-center gap-0.5 rounded bg-zinc-800 px-1.5 py-0.5 text-[10px] text-amber-300">
                              <Lock className="h-2.5 w-2.5" /> Locked
                            </span>
                          )}
                        </div>
                        {move ? (
                          <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-amber-400/40 bg-amber-500/15 px-2.5 py-0.5 font-mono text-[11px] font-semibold text-amber-200">
                            V{move.from_track}
                            <ArrowRight className="h-3 w-3" />
                            V{move.to_track}
                          </span>
                        ) : t.track_index === 1 && context.shift_plan.v1_already_has_wallpaper ? (
                          <span className="shrink-0 rounded-full border border-sky-400/40 bg-sky-500/15 px-2.5 py-0.5 text-[10px] font-semibold text-sky-200">
                            Re-tile in place
                          </span>
                        ) : (
                          <span className="shrink-0 text-[10px] text-zinc-500">Unchanged</span>
                        )}
                      </div>
                    );
                  })}

                {/* Resulting V1 Wallpaper Row */}
                <div className="flex items-center justify-between gap-3 rounded-lg border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-xs">
                  <div className="flex min-w-0 items-center gap-2">
                    <span className="w-8 shrink-0 rounded bg-emerald-500 py-0.5 text-center font-mono text-[11px] font-bold text-zinc-950">
                      V1
                    </span>
                    <span className="truncate font-semibold text-emerald-200">
                      {activeClip?.name || selectedClipName || "Wallpaper Loop"} (Video Only)
                    </span>
                  </div>
                  <span className="inline-flex shrink-0 items-center gap-1 rounded-full border border-emerald-400/50 bg-emerald-500/20 px-2.5 py-0.5 text-[10px] font-semibold text-emerald-200">
                    {lockV1 && <Lock className="h-2.5 w-2.5" />}
                    {estimatedTiles > 0 ? `${estimatedTiles}× Loop` : "Auto-Loop"}
                    {lockV1 ? " · Locked" : ""}
                  </span>
                </div>
              </>
            )}
          </div>
        </div>
      </section>
    </div>
  );
}
