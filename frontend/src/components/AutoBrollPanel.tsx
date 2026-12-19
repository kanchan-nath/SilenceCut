import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Clapperboard,
  FileJson,
  Film,
  FolderOpen,
  Layers,
  Play,
  Sparkles,
  Upload,
  Volume2,
  VolumeX,
  X,
} from "lucide-react";
import {
  applyBrollToResolve,
  buildBrollPreviewUrl,
  matchBrollPlan,
  parseBrollManifest,
  pickBrollFolder,
  scanBrollFolder,
  uploadBrollManifestFile,
  uploadBrollVideos,
  type BrollAudioMode,
  type BrollFolderScanResponse,
  type BrollManifestParseResponse,
  type BrollMatchMethod,
  type BrollMatchResponse,
  type BrollVideoAsset,
} from "../brollApi";
import {
  DEFAULT_MARK_IN_OUT,
  MarkInOutRangeBar,
  toRangePayload,
  type MarkInOutState,
} from "./MarkInOutRangeBar";
import { useWorkflowStepBinding } from "../workflowContext";

interface AutoBrollPanelProps {
  fps: number;
  bridgeConnected: boolean;
  busyLabel: string | null;
  onBusyChange: (label: string | null) => void;
  onError: (msg: string | null) => void;
  onSuccess: (msg: string | null) => void;
  onRefreshHealth: () => void;
}

const SAMPLE_MANIFEST_JSON = JSON.stringify(
  {
    schema_version: "1.0",
    project_format: "16:9",
    total_clips: 2,
    audio_policy: "sfx_only_no_music",
    clips: [
      {
        id: 1,
        title: "01_hook_kinetic_stat",
        filename: "01_hook_kinetic_stat.mp4",
        start: "00:00:02,400",
        end: "00:00:07,200",
        style: "Kinetic Typography",
        sfx_enabled: true,
        music_allowed: false,
        spoken_cue: "Most creators waste hours placing B-roll clips one by one.",
      },
      {
        id: 2,
        title: "02_pipeline_3d_flow",
        filename: "02_pipeline_3d_flow.mp4",
        start: "00:00:14,000",
        end: "00:00:19,500",
        style: "3D and Process Flow",
        sfx_enabled: true,
        music_allowed: false,
        spoken_cue: "Drop your folder and JSON once, and Resolve stacks every shot automatically.",
      },
    ],
  },
  null,
  2
);

function fmtTime(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(2).padStart(5, "0");
  return `${m}:${s}`;
}

function matchBadge(method: BrollMatchMethod): { label: string; className: string } {
  switch (method) {
    case "exact_filename":
      return {
        label: "Exact Match",
        className: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
      };
    case "slug":
      return {
        label: "Slug Match",
        className: "border-emerald-500/35 bg-emerald-500/10 text-emerald-200",
      };
    case "index_prefix":
      return {
        label: "Index Match",
        className: "border-sky-500/40 bg-sky-500/15 text-sky-300",
      };
    case "manual":
      return {
        label: "Manual",
        className: "border-purple-500/40 bg-purple-500/15 text-purple-200",
      };
    case "order_fallback":
      return {
        label: "Folder Order",
        className: "border-amber-500/40 bg-amber-500/15 text-amber-200",
      };
    default:
      return {
        label: "Unmatched",
        className: "border-red-500/40 bg-red-500/15 text-red-300",
      };
  }
}

export function AutoBrollPanel({
  fps,
  bridgeConnected,
  busyLabel,
  onBusyChange,
  onError,
  onSuccess,
  onRefreshHealth,
}: AutoBrollPanelProps) {
  // Step 1: JSON Manifest state
  const [rawJson, setRawJson] = useState("");
  const [manifestFileName, setManifestFileName] = useState<string | null>(null);
  const [manifest, setManifest] = useState<BrollManifestParseResponse | null>(null);
  const [isDraggingJson, setIsDraggingJson] = useState(false);
  const jsonInputRef = useRef<HTMLInputElement | null>(null);

  // Step 2: Videos Folder state
  const [folderPathInput, setFolderPathInput] = useState("");
  const [folderScan, setFolderScan] = useState<BrollFolderScanResponse | null>(null);
  const [isDraggingVideos, setIsDraggingVideos] = useState(false);
  const folderInputRef = useRef<HTMLInputElement | null>(null);
  const multiVideoInputRef = useRef<HTMLInputElement | null>(null);

  // Step 3: Matching & Placement settings
  const [allowOrderFallback, setAllowOrderFallback] = useState(true);
  const [trimToEnd, setTrimToEnd] = useState(true);
  const [preventOverlap, setPreventOverlap] = useState(true);
  const [manualOverrides, setManualOverrides] = useState<Record<string, string>>({});
  const [matchPlan, setMatchPlan] = useState<BrollMatchResponse | null>(null);

  const [videoTrackIndex, setVideoTrackIndex] = useState(2);
  const [range, setRange] = useState<MarkInOutState>(DEFAULT_MARK_IN_OUT);
  const [audioTrackIndex, setAudioTrackIndex] = useState(5);
  const [audioMode, setAudioMode] = useState<BrollAudioMode>("include_sfx");
  const [binName, setBinName] = useState("SilenceCut_BRoll");
  const [addMarkers, setAddMarkers] = useState(true);
  const [replaceExisting, setReplaceExisting] = useState(false);

  // Inline video preview modal
  const [previewVideo, setPreviewVideo] = useState<BrollVideoAsset | null>(null);

  useWorkflowStepBinding("broll", {
    getConfig: () => ({
      folder_path: folderPathInput,
      allow_order_fallback: allowOrderFallback,
      trim_to_end: trimToEnd,
      prevent_overlap: preventOverlap,
      video_track_index: videoTrackIndex,
      audio_track_index: audioTrackIndex,
      audio_mode: audioMode,
      bin_name: binName,
      add_markers: addMarkers,
      replace_existing: replaceExisting,
      range,
    }),
    loadConfig: (cfg) => {
      if (typeof cfg.folder_path === "string") setFolderPathInput(cfg.folder_path);
      if (typeof cfg.allow_order_fallback === "boolean") setAllowOrderFallback(cfg.allow_order_fallback);
      if (typeof cfg.trim_to_end === "boolean") setTrimToEnd(cfg.trim_to_end);
      if (typeof cfg.prevent_overlap === "boolean") setPreventOverlap(cfg.prevent_overlap);
      if (typeof cfg.video_track_index === "number") setVideoTrackIndex(cfg.video_track_index);
      if (typeof cfg.audio_track_index === "number") setAudioTrackIndex(cfg.audio_track_index);
      if (typeof cfg.audio_mode === "string") setAudioMode(cfg.audio_mode as BrollAudioMode);
      if (typeof cfg.bin_name === "string") setBinName(cfg.bin_name);
      if (typeof cfg.add_markers === "boolean") setAddMarkers(cfg.add_markers);
      if (typeof cfg.replace_existing === "boolean") setReplaceExisting(cfg.replace_existing);
      if (cfg.range && typeof cfg.range === "object") {
        setRange({ ...DEFAULT_MARK_IN_OUT, ...(cfg.range as Partial<MarkInOutState>) });
      }
    },
    getSummary: () => `Auto B-Roll · V${videoTrackIndex} · ${audioMode === "include_sfx" ? `A${audioTrackIndex}` : "muted"}`,
    getTrackIndex: () => videoTrackIndex,
  });

  // Re-run matcher whenever manifest, videos, options, or manual overrides change
  useEffect(() => {
    if (!manifest || manifest.clips.length === 0) {
      setMatchPlan(null);
      return;
    }
    let cancelled = false;
    matchBrollPlan({
      clips: manifest.clips,
      videos: folderScan?.videos ?? [],
      allow_order_fallback: allowOrderFallback,
      trim_to_end: trimToEnd,
      prevent_overlap: preventOverlap,
      manual_overrides: manualOverrides,
      ...toRangePayload(range),
    })
      .then((res) => {
        if (!cancelled) setMatchPlan(res);
      })
      .catch((err) => {
        if (!cancelled) onError(err instanceof Error ? err.message : String(err));
      });
    return () => {
      cancelled = true;
    };
  }, [
    manifest,
    folderScan,
    allowOrderFallback,
    trimToEnd,
    preventOverlap,
    manualOverrides,
    range,
    onError,
  ]);

  const handleParseJsonText = useCallback(
    async (textToParse?: string) => {
      const text = (textToParse ?? rawJson).trim();
      if (!text) {
        onError("Paste B-roll JSON or drop a .json file first.");
        return;
      }
      onError(null);
      onSuccess(null);
      try {
        const res = await parseBrollManifest(text);
        setManifest(res);
        setManualOverrides({});
        onSuccess(
          `Parsed ${res.total_clips} B-roll clip${res.total_clips === 1 ? "" : "s"} (${res.detected_format}).`
        );
      } catch (err) {
        setManifest(null);
        onError(err instanceof Error ? err.message : String(err));
      }
    },
    [rawJson, onError, onSuccess]
  );

  const handleManifestFile = useCallback(
    async (file: File) => {
      onError(null);
      onSuccess(null);
      onBusyChange(`Reading ${file.name}...`);
      try {
        const res = await uploadBrollManifestFile(file);
        setRawJson(res.raw_json);
        setManifestFileName(res.filename);
        setManifest(res.manifest);
        setManualOverrides({});
        onSuccess(
          `Loaded "${res.filename}" (${res.manifest.total_clips} B-roll clips · ${res.manifest.detected_format}).`
        );
      } catch (err) {
        setManifest(null);
        onError(err instanceof Error ? err.message : String(err));
      } finally {
        onBusyChange(null);
      }
    },
    [onBusyChange, onError, onSuccess]
  );

  const handlePickLocalFolder = async () => {
    onError(null);
    onSuccess(null);
    onBusyChange("Opening macOS Finder folder picker...");
    try {
      const res = await pickBrollFolder();
      if (!res.cancelled && res.scan) {
        setFolderScan(res.scan);
        setFolderPathInput(res.scan.folder_path);
        setManualOverrides({});
        onSuccess(
          `Scanned ${res.scan.total_videos} video clip${res.scan.total_videos === 1 ? "" : "s"} from ${res.scan.folder_path}.`
        );
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleScanFolderPath = async () => {
    const trimmed = folderPathInput.trim();
    if (!trimmed) {
      onError("Enter a local folder path or click Choose Folder.");
      return;
    }
    onError(null);
    onSuccess(null);
    onBusyChange("Scanning B-roll video folder with ffprobe...");
    try {
      const res = await scanBrollFolder(trimmed);
      setFolderScan(res);
      setFolderPathInput(res.folder_path);
      setManualOverrides({});
      onSuccess(`Found ${res.total_videos} video clip${res.total_videos === 1 ? "" : "s"} in folder.`);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleUploadVideoBatch = useCallback(
    async (fileList: FileList | File[]) => {
      const files = Array.from(fileList);
      if (!files.length) return;
      onError(null);
      onSuccess(null);
      onBusyChange(`Loading ${files.length} file(s) and probing video metadata...`);
      try {
        const res = await uploadBrollVideos(files);
        setFolderScan(res);
        setManualOverrides({});
        onSuccess(
          `Loaded ${res.total_videos} video clip${res.total_videos === 1 ? "" : "s"} from dropped batch.`
        );
      } catch (err) {
        onError(err instanceof Error ? err.message : String(err));
      } finally {
        onBusyChange(null);
      }
    },
    [onBusyChange, onError, onSuccess]
  );

  const matchedApplyClips = useMemo(() => {
    if (!matchPlan) return [];
    return matchPlan.items
      .filter((it) => it.video !== null)
      .map((it) => ({
        id: it.clip.id,
        title: it.clip.title,
        file_path: it.video!.file_path,
        start_sec: it.clip.start_sec,
        target_duration_sec: it.effective_duration_sec,
        source_duration_sec: it.video!.duration_sec,
        source_fps: it.video!.fps || fps,
        has_audio: it.video!.has_audio,
        style: it.clip.style,
        spoken_cue: it.clip.spoken_cue || it.clip.prompt,
      }));
  }, [matchPlan, fps]);

  const handleApplyToResolve = async () => {
    if (matchedApplyClips.length === 0) return;
    onError(null);
    onSuccess(null);
    onBusyChange(
      `Placing ${matchedApplyClips.length} B-roll clip${matchedApplyClips.length === 1 ? "" : "s"} onto Track V${videoTrackIndex} in DaVinci Resolve...`
    );
    try {
      const res = await applyBrollToResolve({
        clips: matchedApplyClips,
        bin_name: binName.trim() || "SilenceCut_BRoll",
        video_track_index: videoTrackIndex,
        audio_track_index: audioTrackIndex,
        audio_mode: audioMode,
        timeline_fps: fps,
        add_markers: addMarkers,
        replace_existing: replaceExisting,
        ...toRangePayload(range),
      });
      const br = res.bridge_result ?? {};
      const placedV = Number(br.placed_clips ?? matchedApplyClips.length);
      const placedA = Number(br.placed_audio_clips ?? 0);
      const markers = Number(br.markers_added ?? 0);
      const audioNote =
        audioMode === "include_sfx" ? ` · ${placedA} SFX audio on A${audioTrackIndex}` : " · video-only";
      const markerNote = markers > 0 ? ` · ${markers} Cyan markers` : "";
      onSuccess(
        `Placed ${placedV} B-roll clip${placedV === 1 ? "" : "s"} on V${videoTrackIndex}${audioNote}${markerNote} (${String(br.timeline_name ?? "active timeline")}).`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
      onRefreshHealth();
    }
  };

  return (
    <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
      {/* Left Column: Inputs & Resolve Track Settings */}
      <section className="space-y-4 lg:col-span-5">
        <MarkInOutRangeBar
          value={range}
          onChange={setRange}
          compact
          label="B-Roll Timeline Range Scope"
          hint="Full Track matches & places all manifest clips; toggle Mark In / Out to filter to absolute timestamps in your range."
        />

        {/* Step 1: JSON Manifest Drop Box + Paste Input */}
        <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="flex items-center justify-between">
            <h2 className="inline-flex items-center gap-2 text-sm font-semibold text-white">
              <FileJson className="h-4 w-4 text-amber-400" />
              1. B-Roll JSON Manifest
            </h2>
            <button
              type="button"
              onClick={() => {
                setRawJson(SAMPLE_MANIFEST_JSON);
                setManifestFileName("sample_broll.json");
                void handleParseJsonText(SAMPLE_MANIFEST_JSON);
              }}
              className="rounded-md border border-zinc-700 bg-zinc-950 px-2 py-1 text-[11px] text-zinc-300 hover:border-amber-400/50 hover:text-amber-200"
            >
              Load Sample JSON
            </button>
          </div>

          {/* Drag-and-Drop .json Box */}
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setIsDraggingJson(true);
            }}
            onDragLeave={() => setIsDraggingJson(false)}
            onDrop={(e) => {
              e.preventDefault();
              setIsDraggingJson(false);
              const file = e.dataTransfer.files?.[0];
              if (file) void handleManifestFile(file);
            }}
            onClick={() => jsonInputRef.current?.click()}
            className={`flex cursor-pointer flex-col items-center justify-center gap-1.5 rounded-xl border border-dashed px-4 py-4 text-center transition ${
              isDraggingJson
                ? "border-amber-400 bg-amber-500/15 text-amber-100"
                : "border-zinc-700 bg-zinc-950/70 text-zinc-300 hover:border-amber-400/60 hover:bg-zinc-900/80"
            }`}
          >
            <Upload className="h-5 w-5 text-amber-400" />
            <div className="text-xs font-medium">
              {manifestFileName
                ? `Loaded: ${manifestFileName} (drop or click to replace)`
                : "Drop your .json manifest file here or click to browse"}
            </div>
            <div className="text-[11px] text-zinc-500">
              Supports Flow B-Roll Director, Flow Omni array, or custom JSON
            </div>
            <input
              ref={jsonInputRef}
              type="file"
              accept=".json,application/json,text/plain"
              className="hidden"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) void handleManifestFile(file);
                e.target.value = "";
              }}
            />
          </div>

          {/* Raw JSON Paste Box */}
          <div className="space-y-2">
            <div className="flex items-center justify-between text-xs text-zinc-400">
              <span>Or paste JSON directly (markdown ```json fences OK):</span>
              {manifest && (
                <span className="rounded-full border border-emerald-500/35 bg-emerald-500/10 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
                  {manifest.total_clips} clips · {manifest.detected_format}
                </span>
              )}
            </div>
            <textarea
              rows={6}
              value={rawJson}
              onChange={(e) => setRawJson(e.target.value)}
              placeholder='Paste JSON array or {"clips": [...]} from your B-roll skill...'
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 p-2.5 font-mono text-xs text-zinc-100 placeholder:text-zinc-600 focus:border-amber-400/70 focus:outline-none"
            />
            <button
              type="button"
              disabled={!rawJson.trim() || Boolean(busyLabel)}
              onClick={() => void handleParseJsonText()}
              className="flex w-full items-center justify-center gap-2 rounded-lg bg-amber-500 px-3 py-2 text-xs font-semibold text-zinc-950 hover:bg-amber-400 disabled:opacity-40"
            >
              <Sparkles className="h-3.5 w-3.5" />
              Parse JSON Timestamps
            </button>
          </div>
        </div>

        {/* Step 2: B-Roll Videos Folder */}
        <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="flex items-center justify-between">
            <h2 className="inline-flex items-center gap-2 text-sm font-semibold text-white">
              <FolderOpen className="h-4 w-4 text-sky-400" />
              2. B-Roll Videos Folder
            </h2>
            {folderScan && (
              <span className="rounded-full border border-sky-500/35 bg-sky-500/10 px-2 py-0.5 text-[10px] font-medium text-sky-300">
                {folderScan.total_videos} video{folderScan.total_videos === 1 ? "" : "s"}
              </span>
            )}
          </div>

          {/* Native macOS Finder Folder Picker (Zero Copy!) */}
          <button
            type="button"
            disabled={Boolean(busyLabel)}
            onClick={handlePickLocalFolder}
            className="flex w-full items-center justify-center gap-2 rounded-lg border border-sky-500/40 bg-sky-500/15 px-3 py-2.5 text-xs font-semibold text-sky-100 hover:bg-sky-500/25 disabled:opacity-40"
          >
            <FolderOpen className="h-4 w-4" />
            Choose Videos Folder in Finder (Zero-Copy Local Path)
          </button>

          {/* Local Folder Path Input */}
          <div className="flex gap-2">
            <input
              type="text"
              value={folderPathInput}
              onChange={(e) => setFolderPathInput(e.target.value)}
              placeholder="/Users/kanchannath/Downloads/broll_clips"
              className="min-w-0 flex-1 rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-200 placeholder:text-zinc-600"
            />
            <button
              type="button"
              disabled={!folderPathInput.trim() || Boolean(busyLabel)}
              onClick={handleScanFolderPath}
              className="rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-200 hover:bg-zinc-800 disabled:opacity-40"
            >
              Scan
            </button>
          </div>

          {/* Drag-and-Drop Videos / Browser Folder Upload Fallback */}
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setIsDraggingVideos(true);
            }}
            onDragLeave={() => setIsDraggingVideos(false)}
            onDrop={(e) => {
              e.preventDefault();
              setIsDraggingVideos(false);
              if (e.dataTransfer.files?.length) {
                void handleUploadVideoBatch(e.dataTransfer.files);
              }
            }}
            className={`rounded-xl border border-dashed p-3 text-center transition ${
              isDraggingVideos
                ? "border-sky-400 bg-sky-500/15 text-sky-100"
                : "border-zinc-800 bg-zinc-950/60 text-zinc-400"
            }`}
          >
            <div className="text-[11px]">
              Or drag &amp; drop multiple <span className="font-mono text-zinc-300">.mp4/.mov</span> files here
            </div>
            <div className="mt-2 flex flex-wrap items-center justify-center gap-2">
              <button
                type="button"
                onClick={() => folderInputRef.current?.click()}
                className="rounded-md border border-zinc-700 bg-zinc-900 px-2.5 py-1 text-[11px] text-zinc-200 hover:bg-zinc-800"
              >
                Upload Folder
              </button>
              <button
                type="button"
                onClick={() => multiVideoInputRef.current?.click()}
                className="rounded-md border border-zinc-700 bg-zinc-900 px-2.5 py-1 text-[11px] text-zinc-200 hover:bg-zinc-800"
              >
                Select Video Files
              </button>
            </div>
            <input
              ref={folderInputRef}
              type="file"
              multiple
              // @ts-expect-error webkitdirectory is standard in Chromium/Safari macOS
              webkitdirectory=""
              className="hidden"
              onChange={(e) => {
                if (e.target.files?.length) void handleUploadVideoBatch(e.target.files);
                e.target.value = "";
              }}
            />
            <input
              ref={multiVideoInputRef}
              type="file"
              multiple
              accept="video/*,.mp4,.mov,.mkv,.webm,.m4v"
              className="hidden"
              onChange={(e) => {
                if (e.target.files?.length) void handleUploadVideoBatch(e.target.files);
                e.target.value = "";
              }}
            />
          </div>
        </div>

        {/* Step 3: Resolve Timeline & Audio Controls */}
        <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 text-xs">
          <h2 className="inline-flex items-center gap-2 text-sm font-semibold text-white">
            <Layers className="h-4 w-4 text-emerald-400" />
            3. Resolve Placement Controls
          </h2>

          <div className="grid grid-cols-2 gap-3">
            <label className="space-y-1">
              <span className="text-zinc-300">Video Track</span>
              <select
                value={videoTrackIndex}
                onChange={(e) => setVideoTrackIndex(Number(e.target.value))}
                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-100"
              >
                <option value={2}>V2 (Below V3 Captions)</option>
                <option value={3}>V3</option>
                <option value={4}>V4 (Above V2 Captions)</option>
                <option value={5}>V5</option>
              </select>
            </label>

            <label className="space-y-1">
              <span className="text-zinc-300">Audio Track (SFX)</span>
              <select
                value={audioTrackIndex}
                disabled={audioMode === "video_only"}
                onChange={(e) => setAudioTrackIndex(Number(e.target.value))}
                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-100 disabled:opacity-40"
              >
                <option value={5}>A5 (Dedicated B-Roll SFX)</option>
                <option value={3}>A3</option>
                <option value={2}>A2</option>
                <option value={6}>A6</option>
              </select>
            </label>
          </div>

          {/* Audio Policy Toggle */}
          <div className="grid grid-cols-2 gap-2">
            <button
              type="button"
              onClick={() => setAudioMode("include_sfx")}
              className={`flex items-center justify-center gap-1.5 rounded-lg border px-2.5 py-2 font-medium transition ${
                audioMode === "include_sfx"
                  ? "border-emerald-400/70 bg-emerald-500/15 text-emerald-200"
                  : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200"
              }`}
            >
              <Volume2 className="h-3.5 w-3.5" />
              Keep Flow SFX (A{audioTrackIndex})
            </button>
            <button
              type="button"
              onClick={() => setAudioMode("video_only")}
              className={`flex items-center justify-center gap-1.5 rounded-lg border px-2.5 py-2 font-medium transition ${
                audioMode === "video_only"
                  ? "border-amber-400/70 bg-amber-500/15 text-amber-200"
                  : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200"
              }`}
            >
              <VolumeX className="h-3.5 w-3.5" />
              Video Only (Muted)
            </button>
          </div>

          <div className="space-y-2 border-t border-zinc-800/80 pt-2.5 text-zinc-300">
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={trimToEnd}
                onChange={(e) => setTrimToEnd(e.target.checked)}
              />
              Auto-trim clips to JSON <code className="text-amber-300">end</code> timestamp
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={preventOverlap}
                onChange={(e) => setPreventOverlap(e.target.checked)}
              />
              Prevent adjacent B-roll overlaps (clamp to next start)
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={allowOrderFallback}
                onChange={(e) => setAllowOrderFallback(e.target.checked)}
              />
              Fallback to folder order when filenames do not match
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={addMarkers}
                onChange={(e) => setAddMarkers(e.target.checked)}
              />
              Add Cyan Resolve timeline markers for each B-roll beat
            </label>
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                checked={replaceExisting}
                onChange={(e) => setReplaceExisting(e.target.checked)}
              />
              Clear existing clips on Track V{videoTrackIndex} before placing
            </label>
          </div>

          <label className="block space-y-1">
            <span className="text-zinc-400">MediaPool Bin Name</span>
            <input
              type="text"
              value={binName}
              onChange={(e) => setBinName(e.target.value)}
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200"
            />
          </label>
        </div>
      </section>

      {/* Right Column: Match Preview Board & Apply Action */}
      <section className="space-y-4 lg:col-span-7">
        {/* Summary Stats */}
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
            <div className="text-xs text-zinc-400">Manifest Slots</div>
            <div className="mt-1 font-mono text-lg font-semibold text-white">
              {manifest?.total_clips ?? 0}
            </div>
          </div>
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
            <div className="text-xs text-zinc-400">Folder Videos</div>
            <div className="mt-1 font-mono text-lg font-semibold text-sky-300">
              {folderScan?.total_videos ?? 0}
            </div>
          </div>
          <div className="rounded-xl border border-emerald-500/25 bg-emerald-500/5 p-3">
            <div className="text-xs text-emerald-300">Matched Ready</div>
            <div className="mt-1 font-mono text-lg font-semibold text-emerald-400">
              {matchPlan?.matched_count ?? 0}
            </div>
          </div>
          <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
            <div className="text-xs text-zinc-400">Unmatched</div>
            <div
              className={`mt-1 font-mono text-lg font-semibold ${
                (matchPlan?.unmatched_count ?? 0) > 0 ? "text-amber-400" : "text-zinc-300"
              }`}
            >
              {matchPlan?.unmatched_count ?? 0}
            </div>
          </div>
        </div>

        {/* Warnings */}
        {((manifest?.warnings.length ?? 0) > 0 ||
          (folderScan?.warnings.length ?? 0) > 0 ||
          (matchPlan?.warnings.length ?? 0) > 0) && (
          <div className="space-y-1 rounded-xl border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-200">
            {[
              ...(manifest?.warnings ?? []),
              ...(folderScan?.warnings ?? []),
              ...(matchPlan?.warnings ?? []),
            ].map((w, i) => (
              <div key={i} className="flex items-start gap-2">
                <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-400" />
                <span>{w}</span>
              </div>
            ))}
          </div>
        )}

        {/* Match Board */}
        <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div>
              <h3 className="inline-flex items-center gap-2 text-sm font-semibold text-white">
                <Clapperboard className="h-4 w-4 text-amber-400" />
                B-Roll Timeline Placement Plan
              </h3>
              <p className="text-[11px] text-zinc-400">
                Each matched video is placed at its exact timeline timestamp on V{videoTrackIndex}
                {audioMode === "include_sfx" ? ` (SFX on A${audioTrackIndex}, A1 voice untouched)` : " (video-only)"}.
              </p>
            </div>
            <button
              type="button"
              disabled={!bridgeConnected || matchedApplyClips.length === 0 || Boolean(busyLabel)}
              onClick={handleApplyToResolve}
              className="inline-flex items-center gap-2 rounded-lg bg-emerald-500 px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-emerald-400 disabled:opacity-40"
            >
              <CheckCircle2 className="h-4 w-4" />
              Place {matchedApplyClips.length} Clip{matchedApplyClips.length === 1 ? "" : "s"} in Resolve
            </button>
          </div>

          {!matchPlan || matchPlan.items.length === 0 ? (
            <div className="flex flex-col items-center justify-center gap-2 py-12 text-center text-xs text-zinc-500">
              <Film className="h-8 w-8 text-zinc-700" />
              <p>
                Drop or paste your <strong>B-Roll JSON manifest</strong> on the left, then select
                your <strong>Google Flow videos folder</strong> to preview every timeline slot.
              </p>
            </div>
          ) : (
            <div className="max-h-[540px] space-y-2.5 overflow-y-auto pr-1">
              {matchPlan.items.map((item) => {
                const badge = matchBadge(item.match_method);
                const video = item.video;
                return (
                  <div
                    key={`${item.clip.id}-${item.clip.start_sec}`}
                    className={`rounded-xl border p-3 text-xs transition ${
                      video
                        ? "border-zinc-800 bg-zinc-950/80 hover:border-zinc-700"
                        : "border-red-500/35 bg-red-500/5"
                    }`}
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className="rounded bg-zinc-800 px-1.5 py-0.5 font-mono text-[11px] font-semibold text-amber-300">
                            #{item.clip.id}
                          </span>
                          <span className="font-mono text-zinc-200">
                            {fmtTime(item.clip.start_sec)}
                            {item.clip.end_sec !== null ? ` → ${fmtTime(item.clip.end_sec)}` : ""}
                          </span>
                          {item.effective_duration_sec !== null && (
                            <span className="rounded-full bg-zinc-800/80 px-2 py-0.5 font-mono text-[10px] text-zinc-300">
                              {item.effective_duration_sec.toFixed(2)}s
                              {item.trimmed_to_window ? " trimmed" : ""}
                              {item.clamped_for_overlap ? " clamped" : ""}
                            </span>
                          )}
                          {item.clip.style && (
                            <span className="rounded-full border border-purple-500/30 bg-purple-500/10 px-2 py-0.5 text-[10px] text-purple-200">
                              {item.clip.style}
                            </span>
                          )}
                        </div>
                        <div className="font-medium text-white">{item.clip.title}</div>
                        {(item.clip.spoken_cue || item.clip.prompt) && (
                          <div className="line-clamp-2 text-[11px] text-zinc-400">
                            {item.clip.spoken_cue || item.clip.prompt}
                          </div>
                        )}
                      </div>

                      <span
                        className={`shrink-0 rounded-full border px-2 py-0.5 text-[10px] font-medium ${badge.className}`}
                      >
                        {badge.label}
                      </span>
                    </div>

                    {/* Video Assignment & Preview Row */}
                    <div className="mt-2.5 flex flex-wrap items-center gap-2 border-t border-zinc-800/80 pt-2">
                      <select
                        value={video?.file_path ?? ""}
                        onChange={(e) => {
                          const nextPath = e.target.value;
                          setManualOverrides((prev) => {
                            const updated = { ...prev };
                            if (!nextPath) {
                              delete updated[String(item.clip.id)];
                            } else {
                              updated[String(item.clip.id)] = nextPath;
                            }
                            return updated;
                          });
                        }}
                        className="min-w-0 flex-1 rounded-lg border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-200"
                      >
                        <option value="">-- Unassigned (pick a video) --</option>
                        {(folderScan?.videos ?? []).map((v) => (
                          <option key={v.file_path} value={v.file_path}>
                            {v.filename} ({v.duration_sec.toFixed(1)}s · {v.width}x{v.height}
                            {v.has_audio ? " · SFX" : ""})
                          </option>
                        ))}
                      </select>

                      {video && (
                        <button
                          type="button"
                          onClick={() => setPreviewVideo(video)}
                          className="inline-flex items-center gap-1 rounded-lg border border-sky-500/40 bg-sky-500/10 px-2.5 py-1 text-[11px] font-medium text-sky-200 hover:bg-sky-500/20"
                        >
                          <Play className="h-3 w-3" />
                          Preview
                        </button>
                      )}
                    </div>

                    {item.warning && (
                      <div className="mt-1.5 flex items-center gap-1.5 text-[11px] text-amber-300">
                        <AlertTriangle className="h-3 w-3 shrink-0" />
                        <span>{item.warning}</span>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </section>

      {/* Inline Video Preview Modal */}
      {previewVideo && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/80 p-4 backdrop-blur-sm"
          onClick={() => setPreviewVideo(null)}
        >
          <div
            className="w-full max-w-2xl overflow-hidden rounded-2xl border border-zinc-700 bg-zinc-950 shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-zinc-800 px-4 py-3">
              <div>
                <div className="text-sm font-semibold text-white">{previewVideo.filename}</div>
                <div className="text-xs text-zinc-400">
                  {previewVideo.duration_sec.toFixed(2)}s · {previewVideo.width}x{previewVideo.height} ·{" "}
                  {previewVideo.fps} fps · {previewVideo.has_audio ? "Has Audio/SFX" : "Silent Video"}
                </div>
              </div>
              <button
                type="button"
                onClick={() => setPreviewVideo(null)}
                className="rounded-lg border border-zinc-800 p-1.5 text-zinc-400 hover:bg-zinc-800 hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="bg-black p-3">
              <video
                src={buildBrollPreviewUrl(previewVideo.file_path)}
                controls
                autoPlay
                className="mx-auto max-h-[65vh] w-full rounded-lg"
              />
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
