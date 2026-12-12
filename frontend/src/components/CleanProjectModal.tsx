import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  FolderX,
  HardDrive,
  Loader2,
  RefreshCw,
  ShieldCheck,
  Trash2,
  X,
} from "lucide-react";
import {
  executeProjectCleanup,
  fetchCleanupPreview,
  type CleanupExecuteResponse,
  type CleanupPreviewResponse,
} from "../cleanupApi";

interface CleanProjectModalProps {
  isOpen: boolean;
  onClose: () => void;
  onCleaned: (result: CleanupExecuteResponse) => void;
}

function fmtBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let val = bytes;
  let idx = 0;
  while (val >= 1024 && idx < units.length - 1) {
    val /= 1024;
    idx += 1;
  }
  return `${val >= 100 || idx === 0 ? val.toFixed(0) : val.toFixed(1)} ${units[idx]}`;
}

export function CleanProjectModal({ isOpen, onClose, onCleaned }: CleanProjectModalProps) {
  const [preview, setPreview] = useState<CleanupPreviewResponse | null>(null);
  const [loadingPreview, setLoadingPreview] = useState(false);
  const [executing, setExecuting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<CleanupExecuteResponse | null>(null);

  // User-confirmed defaults: wipe active Resolve project (0 timelines), project cache,
  // project SilenceCut Media, and temp files. Global cache & _Shared are opt-in.
  const [cleanResolveProject, setCleanResolveProject] = useState(true);
  const [cleanProjectCache, setCleanProjectCache] = useState(true);
  const [cleanAllResolveCache, setCleanAllResolveCache] = useState(false);
  const [cleanProjectMedia, setCleanProjectMedia] = useState(true);
  const [cleanSharedMedia, setCleanSharedMedia] = useState(false);
  const [cleanTempFiles, setCleanTempFiles] = useState(true);

  const loadPreview = useCallback(async () => {
    setLoadingPreview(true);
    setError(null);
    try {
      const data = await fetchCleanupPreview();
      setPreview(data);
      if (!data.resolve.connected) {
        setCleanResolveProject(false);
      } else {
        setCleanResolveProject(true);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoadingPreview(false);
    }
  }, []);

  useEffect(() => {
    if (!isOpen) return;
    setResult(null);
    setError(null);
    setCleanResolveProject(true);
    setCleanProjectCache(true);
    setCleanAllResolveCache(false);
    setCleanProjectMedia(true);
    setCleanSharedMedia(false);
    setCleanTempFiles(true);
    loadPreview();
  }, [isOpen, loadPreview]);

  const estimatedBytes = useMemo(() => {
    if (!preview) return 0;
    let total = 0;
    if (cleanAllResolveCache) {
      total += preview.disk.all_resolve_cache.size_bytes;
    } else if (cleanProjectCache) {
      total += preview.disk.project_cache.size_bytes;
    }
    if (cleanProjectMedia) total += preview.disk.project_media.size_bytes;
    if (cleanSharedMedia) total += preview.disk.shared_media.size_bytes;
    if (cleanTempFiles) total += preview.disk.temp_files.size_bytes;
    return total;
  }, [
    preview,
    cleanAllResolveCache,
    cleanProjectCache,
    cleanProjectMedia,
    cleanSharedMedia,
    cleanTempFiles,
  ]);

  const anySelected =
    cleanResolveProject ||
    cleanProjectCache ||
    cleanAllResolveCache ||
    cleanProjectMedia ||
    cleanSharedMedia ||
    cleanTempFiles;

  const handleApproveAndClean = async () => {
    if (!anySelected || executing) return;
    setExecuting(true);
    setError(null);
    try {
      const res = await executeProjectCleanup({
        confirm: true,
        clean_resolve_project: cleanResolveProject,
        clean_project_cache: cleanProjectCache,
        clean_all_resolve_cache: cleanAllResolveCache,
        clean_project_media: cleanProjectMedia,
        clean_shared_media: cleanSharedMedia,
        clean_temp_files: cleanTempFiles,
      });
      setResult(res);
      onCleaned(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setExecuting(false);
    }
  };

  if (!isOpen) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
      role="dialog"
      aria-modal="true"
      aria-labelledby="clean-project-modal-title"
    >
      <div className="w-full max-w-xl overflow-hidden rounded-2xl border border-zinc-800 bg-zinc-950 shadow-2xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-zinc-800 bg-zinc-900/60 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-red-500/15 text-red-400 ring-1 ring-red-500/30">
              <Trash2 className="h-4.5 w-4.5" />
            </div>
            <div>
              <h2
                id="clean-project-modal-title"
                className="text-sm font-semibold text-white"
              >
                Clean Everything (Fresh Project Reset)
              </h2>
              <p className="text-xs text-zinc-400">
                {preview?.resolve.project_name
                  ? `Project: ${preview.resolve.project_name}`
                  : "Inspecting active DaVinci Resolve project..."}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-1.5">
            {!result && (
              <button
                type="button"
                onClick={loadPreview}
                disabled={loadingPreview || executing}
                title="Refresh preview"
                className="rounded-lg border border-zinc-800 bg-zinc-900 p-1.5 text-zinc-400 hover:bg-zinc-800 hover:text-zinc-200 disabled:opacity-40"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${loadingPreview ? "animate-spin" : ""}`} />
              </button>
            )}
            <button
              type="button"
              onClick={onClose}
              disabled={executing}
              className="rounded-lg border border-zinc-800 bg-zinc-900 p-1.5 text-zinc-400 hover:bg-zinc-800 hover:text-zinc-200 disabled:opacity-40"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Body */}
        <div className="max-h-[75vh] space-y-4 overflow-y-auto px-5 py-4 text-xs">
          {/* Safety Guarantee Banner */}
          <div className="flex items-start gap-2.5 rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3 text-emerald-200">
            <ShieldCheck className="mt-0.5 h-4 w-4 shrink-0 text-emerald-400" />
            <div className="space-y-0.5">
              <div className="font-semibold text-emerald-100">
                Safe Reset — Project Settings &amp; Raw Footage Stay Untouched
              </div>
              <p className="text-[11px] text-emerald-200/80">
                All DaVinci Resolve Project Settings (resolution, FPS, color management, working
                folders) and your original raw recordings on disk are never modified or deleted.
              </p>
            </div>
          </div>

          {error && (
            <div className="flex items-start gap-2 rounded-xl border border-red-500/35 bg-red-500/10 p-3 text-red-200">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-red-400" />
              <span>{error}</span>
            </div>
          )}

          {loadingPreview && !preview ? (
            <div className="flex items-center justify-center gap-2 py-8 text-zinc-400">
              <Loader2 className="h-4 w-4 animate-spin text-amber-400" />
              Scanning DaVinci Resolve project &amp; cache folders...
            </div>
          ) : result ? (
            /* Post-Cleanup Report */
            <div className="space-y-3">
              <div className="flex items-start gap-2.5 rounded-xl border border-emerald-500/40 bg-emerald-500/10 p-3.5 text-emerald-100">
                <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-emerald-400" />
                <div className="space-y-1">
                  <div className="text-sm font-semibold">Project Cleaned Successfully</div>
                  <p className="text-xs text-emerald-200/90">
                    {result.resolve
                      ? `Removed ${result.resolve.deleted_timelines} timeline(s), ${result.resolve.deleted_clips} Media Pool clip(s), ${result.resolve.deleted_folders} bin(s), and ${result.resolve.deleted_render_jobs} render job(s). Remaining timelines: ${result.resolve.remaining_timelines}.`
                      : "Disk cleanup completed."}
                  </p>
                  <p className="text-xs text-emerald-200/90">
                    Freed <strong>{fmtBytes(result.disk.total_bytes_freed)}</strong> across{" "}
                    <strong>{result.disk.total_files_deleted}</strong> file(s).
                  </p>
                </div>
              </div>

              {result.warnings.length > 0 && (
                <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 p-3 text-amber-200">
                  <div className="mb-1 font-semibold">Notes</div>
                  <ul className="list-disc space-y-0.5 pl-4 text-[11px]">
                    {result.warnings.map((w, i) => (
                      <li key={i}>{w}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>
          ) : preview ? (
            /* Pre-Approval Checklist & Live Stats */
            <div className="space-y-3">
              {!preview.resolve.connected && (
                <div className="flex items-start gap-2 rounded-xl border border-amber-500/35 bg-amber-500/10 p-3 text-amber-200">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-400" />
                  <span>
                    DaVinci Resolve bridge is offline. Run{" "}
                    <strong>Workspace → Scripts → SilenceCut</strong> inside Resolve to also wipe
                    timelines &amp; Media Pool, or proceed to clean local disk files only.
                  </span>
                </div>
              )}

              {/* 1. DaVinci Resolve Project */}
              <label
                className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3 transition ${
                  cleanResolveProject
                    ? "border-red-500/40 bg-red-500/10"
                    : "border-zinc-800 bg-zinc-900/40"
                } ${!preview.resolve.connected ? "opacity-50" : ""}`}
              >
                <input
                  type="checkbox"
                  checked={cleanResolveProject}
                  disabled={!preview.resolve.connected || executing}
                  onChange={(e) => setCleanResolveProject(e.target.checked)}
                  className="mt-0.5 h-4 w-4 rounded border-zinc-700 bg-zinc-950 accent-red-500"
                />
                <div className="flex-1 space-y-1">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-white">
                      Wipe DaVinci Resolve Project Contents
                    </span>
                    <span className="rounded-full bg-zinc-900 px-2 py-0.5 font-mono text-[10px] text-zinc-300">
                      0 timelines left
                    </span>
                  </div>
                  <p className="text-[11px] text-zinc-400">
                    Deletes <strong>{preview.resolve.timeline_count}</strong> timeline(s),{" "}
                    <strong>{preview.resolve.media_pool_clip_count}</strong> Media Pool clip(s),{" "}
                    <strong>{preview.resolve.media_pool_folder_count}</strong> bin(s), and{" "}
                    <strong>{preview.resolve.render_job_count}</strong> Deliver render job(s).
                  </p>
                </div>
              </label>

              {/* 2. Resolve Project CacheClip */}
              <label
                className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3 transition ${
                  cleanProjectCache || cleanAllResolveCache
                    ? "border-amber-500/35 bg-amber-500/10"
                    : "border-zinc-800 bg-zinc-900/40"
                }`}
              >
                <input
                  type="checkbox"
                  checked={cleanProjectCache || cleanAllResolveCache}
                  disabled={cleanAllResolveCache || executing}
                  onChange={(e) => setCleanProjectCache(e.target.checked)}
                  className="mt-0.5 h-4 w-4 rounded border-zinc-700 bg-zinc-950 accent-amber-500"
                />
                <div className="flex-1 space-y-0.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-white">
                      Clear This Project&apos;s Resolve Render Cache (CacheClip)
                    </span>
                    <span className="font-mono text-[11px] text-amber-300">
                      {fmtBytes(preview.disk.project_cache.size_bytes)}
                    </span>
                  </div>
                  <p className="text-[11px] text-zinc-400">
                    {preview.disk.project_cache.found
                      ? `${preview.disk.project_cache.file_count} cached file(s) matched to this project.`
                      : preview.disk.resolve_cache_root
                        ? "No project-specific CacheClip files currently on disk."
                        : "Resolve CacheClip folder not found on disk."}
                  </p>
                </div>
              </label>

              {/* 3. SilenceCut Project Media */}
              <label
                className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3 transition ${
                  cleanProjectMedia
                    ? "border-amber-500/35 bg-amber-500/10"
                    : "border-zinc-800 bg-zinc-900/40"
                }`}
              >
                <input
                  type="checkbox"
                  checked={cleanProjectMedia}
                  disabled={executing}
                  onChange={(e) => setCleanProjectMedia(e.target.checked)}
                  className="mt-0.5 h-4 w-4 rounded border-zinc-700 bg-zinc-950 accent-amber-500"
                />
                <div className="flex-1 space-y-0.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-white">
                      Delete Project&apos;s SilenceCut Media Folder
                    </span>
                    <span className="font-mono text-[11px] text-amber-300">
                      {fmtBytes(preview.disk.project_media.size_bytes)}
                    </span>
                  </div>
                  <p className="truncate text-[11px] text-zinc-400">
                    {preview.disk.project_media.file_count} file(s) in{" "}
                    <code className="text-zinc-300">{preview.disk.project_media.path}</code>
                  </p>
                </div>
              </label>

              {/* 4. SilenceCut Temp Scratch */}
              <label
                className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3 transition ${
                  cleanTempFiles
                    ? "border-zinc-700 bg-zinc-900/70"
                    : "border-zinc-800 bg-zinc-900/30"
                }`}
              >
                <input
                  type="checkbox"
                  checked={cleanTempFiles}
                  disabled={executing}
                  onChange={(e) => setCleanTempFiles(e.target.checked)}
                  className="mt-0.5 h-4 w-4 rounded border-zinc-700 bg-zinc-950 accent-amber-500"
                />
                <div className="flex-1 space-y-0.5">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-zinc-200">
                      Clear SilenceCut Temp Files (/tmp/silencecut)
                    </span>
                    <span className="font-mono text-[11px] text-zinc-300">
                      {fmtBytes(preview.disk.temp_files.size_bytes)}
                    </span>
                  </div>
                  <p className="text-[11px] text-zinc-500">
                    {preview.disk.temp_files.file_count} temporary working file(s)
                  </p>
                </div>
              </label>

              {/* Optional Deeper Sweeps (Off by Default) */}
              <div className="space-y-2 border-t border-zinc-800 pt-3">
                <div className="text-[10px] font-semibold uppercase tracking-wider text-zinc-500">
                  Optional Deeper Disk Cleanup (Off by Default)
                </div>

                <label className="flex cursor-pointer items-center justify-between gap-2 rounded-lg border border-zinc-800/80 bg-zinc-900/30 px-3 py-2 text-zinc-300 hover:border-zinc-700">
                  <span className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={cleanAllResolveCache}
                      disabled={executing || !preview.disk.all_resolve_cache.found}
                      onChange={(e) => setCleanAllResolveCache(e.target.checked)}
                      className="h-3.5 w-3.5 rounded border-zinc-700 bg-zinc-950 accent-red-500"
                    />
                    <span>
                      Also clear <strong>ALL projects&apos;</strong> Resolve CacheClip
                    </span>
                  </span>
                  <span className="font-mono text-[11px] text-zinc-400">
                    {fmtBytes(preview.disk.all_resolve_cache.size_bytes)}
                  </span>
                </label>

                <label className="flex cursor-pointer items-center justify-between gap-2 rounded-lg border border-zinc-800/80 bg-zinc-900/30 px-3 py-2 text-zinc-300 hover:border-zinc-700">
                  <span className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={cleanSharedMedia}
                      disabled={executing || !preview.disk.shared_media.found}
                      onChange={(e) => setCleanSharedMedia(e.target.checked)}
                      className="h-3.5 w-3.5 rounded border-zinc-700 bg-zinc-950 accent-red-500"
                    />
                    <span>
                      Also clear SilenceCut <code>_Shared</code> reusable cache (markings/transitions)
                    </span>
                  </span>
                  <span className="font-mono text-[11px] text-zinc-400">
                    {fmtBytes(preview.disk.shared_media.size_bytes)}
                  </span>
                </label>
              </div>

              {/* Estimated Total */}
              <div className="flex items-center justify-between rounded-xl border border-zinc-800 bg-zinc-900/60 px-3.5 py-2.5">
                <span className="inline-flex items-center gap-1.5 text-zinc-400">
                  <HardDrive className="h-3.5 w-3.5 text-zinc-500" />
                  Estimated Disk Space to Free
                </span>
                <strong className="font-mono text-sm text-white">
                  {fmtBytes(estimatedBytes)}
                </strong>
              </div>
            </div>
          ) : null}
        </div>

        {/* Footer Actions */}
        <div className="flex items-center justify-between gap-3 border-t border-zinc-800 bg-zinc-900/50 px-5 py-3.5">
          {result ? (
            <button
              type="button"
              onClick={onClose}
              className="ml-auto rounded-lg bg-emerald-500 px-5 py-2 text-xs font-semibold text-zinc-950 hover:bg-emerald-400"
            >
              Done
            </button>
          ) : (
            <>
              <span className="text-[11px] text-zinc-500">
                Cannot be undone with Cmd+Z in Resolve.
              </span>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={onClose}
                  disabled={executing}
                  className="rounded-lg border border-zinc-700 bg-zinc-900 px-3.5 py-2 text-xs font-medium text-zinc-300 hover:bg-zinc-800 disabled:opacity-40"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={handleApproveAndClean}
                  disabled={!anySelected || executing || loadingPreview}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-red-600 px-4 py-2 text-xs font-semibold text-white hover:bg-red-500 disabled:opacity-40"
                >
                  {executing ? (
                    <>
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      Cleaning...
                    </>
                  ) : (
                    <>
                      <FolderX className="h-3.5 w-3.5" />
                      Approve &amp; Clean Everything
                    </>
                  )}
                </button>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
