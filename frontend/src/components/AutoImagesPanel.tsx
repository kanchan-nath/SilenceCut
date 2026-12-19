import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Eye,
  FileJson,
  FolderOpen,
  Image as ImageIcon,
  Layers,
  RefreshCw,
  Sparkles,
  Upload,
  Wand2,
  X,
} from "lucide-react";
import {
  applyAutoImagesToResolve,
  buildAutoImagePreviewUrl,
  matchAutoImagesPlan,
  parseAutoImagesManifest,
  pickAutoImagesFolder,
  scanAutoImagesFolder,
  uploadAutoImagesFiles,
  uploadAutoImagesManifestFile,
  type AutoImageAsset,
  type AutoImageFolderScanResponse,
  type AutoImageManifestParseResponse,
  type AutoImageMatchedItem,
  type AutoImageMatchResponse,
  type GreenScreenMode,
} from "../autoImagesApi";
import {
  DEFAULT_MARK_IN_OUT,
  MarkInOutRangeBar,
  toRangePayload,
  type MarkInOutState,
} from "./MarkInOutRangeBar";
import { useWorkflowStepBinding } from "../workflowContext";

interface AutoImagesPanelProps {
  fps: number;
  bridgeConnected: boolean;
  busyLabel: string | null;
  onBusyChange: (label: string | null) => void;
  onError: (msg: string | null) => void;
  onSuccess: (msg: string | null) => void;
  onRefreshHealth: () => void;
  onApplied?: () => void;
}

const CHECKERBOARD_STYLE = {
  backgroundImage:
    "linear-gradient(45deg, #27272a 25%, transparent 25%), linear-gradient(-45deg, #27272a 25%, transparent 25%), linear-gradient(45deg, transparent 75%, #27272a 75%), linear-gradient(-45deg, transparent 75%, #27272a 75%)",
  backgroundSize: "12px 12px",
  backgroundPosition: "0 0, 0 6px, 6px -6px, -6px 0px",
  backgroundColor: "#18181b",
} as const;

function fmtSec(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(2).padStart(5, "0");
  return `${m}:${s}`;
}

const MATCH_BADGE: Record<string, { label: string; cls: string }> = {
  exact_filename: {
    label: "Exact",
    cls: "border-emerald-500/40 bg-emerald-500/15 text-emerald-300",
  },
  slug: {
    label: "Slug",
    cls: "border-sky-500/40 bg-sky-500/15 text-sky-300",
  },
  index_prefix: {
    label: "Index",
    cls: "border-indigo-500/40 bg-indigo-500/15 text-indigo-300",
  },
  manual: {
    label: "Manual",
    cls: "border-purple-500/40 bg-purple-500/15 text-purple-300",
  },
  order_fallback: {
    label: "Order",
    cls: "border-amber-500/40 bg-amber-500/15 text-amber-300",
  },
  unmatched: {
    label: "Missing",
    cls: "border-red-500/40 bg-red-500/15 text-red-300",
  },
};

export function AutoImagesPanel({
  fps,
  bridgeConnected,
  busyLabel,
  onBusyChange,
  onError,
  onSuccess,
  onRefreshHealth,
  onApplied,
}: AutoImagesPanelProps) {
  // Step 1: Manifest state
  const [rawJson, setRawJson] = useState("");
  const [manifestFilename, setManifestFilename] = useState<string | null>(null);
  const [manifest, setManifest] = useState<AutoImageManifestParseResponse | null>(null);
  const jsonInputRef = useRef<HTMLInputElement | null>(null);

  // Step 2: Images folder state
  const [folderPathInput, setFolderPathInput] = useState("");
  const [scanResult, setScanResult] = useState<AutoImageFolderScanResponse | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const filesInputRef = useRef<HTMLInputElement | null>(null);

  // Step 3: Matching, Green Screen & Resolve placement controls
  const [allowOrderFallback, setAllowOrderFallback] = useState(false);
  const [preventOverlap, setPreventOverlap] = useState(true);
  const [manualOverrides, setManualOverrides] = useState<Record<string, string>>({});
  const [matchResult, setMatchResult] = useState<AutoImageMatchResponse | null>(null);

  const [videoTrackIndex, setVideoTrackIndex] = useState(3);
  const [range, setRange] = useState<MarkInOutState>(DEFAULT_MARK_IN_OUT);
  const [binName, setBinName] = useState("SilenceCut_Images");
  const [addMarkers, setAddMarkers] = useState(true);
  const [replaceExisting, setReplaceExisting] = useState(false);

  // Option C: 3-way Green Screen Removal selector
  const [greenScreenMode, setGreenScreenMode] = useState<GreenScreenMode>("prekey_png");
  const [chromaKeyHex, setChromaKeyHex] = useState("#00B140");
  const [keySimilarity, setKeySimilarity] = useState(0.22);
  const [keyBlend, setKeyBlend] = useState(0.08);

  // Preview lightbox
  const [previewItem, setPreviewItem] = useState<AutoImageMatchedItem | null>(null);

  useWorkflowStepBinding("auto_images", {
    getConfig: () => ({
      folder_path: folderPathInput,
      allow_order_fallback: allowOrderFallback,
      prevent_overlap: preventOverlap,
      video_track_index: videoTrackIndex,
      range,
      bin_name: binName,
      add_markers: addMarkers,
      replace_existing: replaceExisting,
      green_screen_mode: greenScreenMode,
      chroma_key_hex: chromaKeyHex,
      key_similarity: keySimilarity,
      key_blend: keyBlend,
    }),
    loadConfig: (cfg) => {
      if (typeof cfg.folder_path === "string") setFolderPathInput(cfg.folder_path);
      if (typeof cfg.allow_order_fallback === "boolean") setAllowOrderFallback(cfg.allow_order_fallback);
      if (typeof cfg.prevent_overlap === "boolean") setPreventOverlap(cfg.prevent_overlap);
      if (typeof cfg.video_track_index === "number") setVideoTrackIndex(cfg.video_track_index);
      if (cfg.range && typeof cfg.range === "object") {
        setRange({ ...DEFAULT_MARK_IN_OUT, ...(cfg.range as Partial<MarkInOutState>) });
      }
      if (typeof cfg.bin_name === "string") setBinName(cfg.bin_name);
      if (typeof cfg.add_markers === "boolean") setAddMarkers(cfg.add_markers);
      if (typeof cfg.replace_existing === "boolean") setReplaceExisting(cfg.replace_existing);
      if (typeof cfg.green_screen_mode === "string") setGreenScreenMode(cfg.green_screen_mode as GreenScreenMode);
      if (typeof cfg.chroma_key_hex === "string") setChromaKeyHex(cfg.chroma_key_hex);
      if (typeof cfg.key_similarity === "number") setKeySimilarity(cfg.key_similarity);
      if (typeof cfg.key_blend === "number") setKeyBlend(cfg.key_blend);
    },
    getSummary: () => `Auto Images · V${videoTrackIndex} · ${greenScreenMode}`,
    getTrackIndex: () => videoTrackIndex,
  });

  // Auto-run matching whenever manifest, scanned images, or options change
  const runMatch = useCallback(
    async (
      nextManifest: AutoImageManifestParseResponse | null,
      nextImages: AutoImageAsset[],
      overrides: Record<string, string>,
      orderFallback: boolean,
      overlapClamp: boolean
    ) => {
      if (!nextManifest || nextManifest.clips.length === 0) {
        setMatchResult(null);
        return;
      }
      try {
        const res = await matchAutoImagesPlan({
          clips: nextManifest.clips,
          images: nextImages,
          allow_order_fallback: orderFallback,
          max_duration_sec: 5.0,
          prevent_overlap: overlapClamp,
          manual_overrides: overrides,
          ...toRangePayload(range),
        });
        setMatchResult(res);
      } catch (err) {
        onError(err instanceof Error ? err.message : String(err));
      }
    },
    [onError, range]
  );

  useEffect(() => {
    void runMatch(
      manifest,
      scanResult?.images ?? [],
      manualOverrides,
      allowOrderFallback,
      preventOverlap
    );
  }, [manifest, scanResult, manualOverrides, allowOrderFallback, preventOverlap, runMatch]);

  const handleParseJson = async () => {
    if (!rawJson.trim()) return;
    onError(null);
    onSuccess(null);
    onBusyChange("Parsing Auto Images JSON manifest...");
    try {
      const parsed = await parseAutoImagesManifest(rawJson);
      setManifest(parsed);
      setManualOverrides({});
      if (parsed.chroma_key_hex) {
        setChromaKeyHex(parsed.chroma_key_hex);
      }
      onSuccess(
        `Parsed ${parsed.total_clips} image overlay(s)${
          parsed.chroma_key_hex ? ` · Chroma key ${parsed.chroma_key_hex} detected` : ""
        }.`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleUploadManifest = async (file: File) => {
    onError(null);
    onSuccess(null);
    onBusyChange(`Reading ${file.name}...`);
    try {
      const res = await uploadAutoImagesManifestFile(file);
      setManifestFilename(res.filename);
      setRawJson(res.raw_json);
      setManifest(res.manifest);
      setManualOverrides({});
      if (res.manifest.chroma_key_hex) {
        setChromaKeyHex(res.manifest.chroma_key_hex);
      }
      onSuccess(
        `Loaded ${res.filename}: ${res.manifest.total_clips} image overlay(s)${
          res.manifest.chroma_key_hex ? ` · Chroma key ${res.manifest.chroma_key_hex}` : ""
        }.`
      );
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handlePickFolder = async () => {
    onError(null);
    onSuccess(null);
    onBusyChange("Waiting for macOS Finder folder selection...");
    try {
      const res = await pickAutoImagesFolder();
      if (res.cancelled || !res.scan) return;
      setScanResult(res.scan);
      setFolderPathInput(res.scan.folder_path);
      setManualOverrides({});
      onSuccess(`Found ${res.scan.total_images} image(s) in ${res.scan.folder_path}.`);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleScanFolderPath = async () => {
    if (!folderPathInput.trim()) return;
    onError(null);
    onSuccess(null);
    onBusyChange("Scanning local images folder...");
    try {
      const res = await scanAutoImagesFolder(folderPathInput.trim());
      setScanResult(res);
      setFolderPathInput(res.folder_path);
      setManualOverrides({});
      onSuccess(`Scanned ${res.total_images} image(s) in ${res.folder_path}.`);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleUploadFiles = async (fileList: FileList | File[]) => {
    const arr = Array.from(fileList);
    if (!arr.length) return;
    onError(null);
    onSuccess(null);
    onBusyChange(`Uploading ${arr.length} image file(s)...`);
    try {
      const res = await uploadAutoImagesFiles(arr);
      setScanResult(res);
      setFolderPathInput(res.folder_path);
      setManualOverrides({});
      onSuccess(`Uploaded ${res.total_images} image(s) into persistent SilenceCut media storage.`);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const matchedClipsForApply = useMemo(() => {
    if (!matchResult) return [];
    return matchResult.items
      .filter((it): it is AutoImageMatchedItem & { image: AutoImageAsset } => it.image !== null)
      .map((it) => ({
        id: it.clip.id,
        title: it.clip.title,
        file_path: it.image.file_path,
        start_sec: it.clip.start_sec,
        duration_sec: it.effective_duration_sec,
        mode: it.clip.mode,
        style: it.clip.style,
        anim_preset: it.clip.anim_preset,
        spoken_cue: it.clip.spoken_cue,
      }));
  }, [matchResult]);

  const handleApplyToResolve = async () => {
    if (!matchedClipsForApply.length) return;
    onError(null);
    onSuccess(null);

    const modeLabel =
      greenScreenMode === "prekey_png"
        ? `Pre-keying ${matchedClipsForApply.length} green-screen PNG(s) & placing on Track V${videoTrackIndex}...`
        : greenScreenMode === "resolve_deltakeyer"
          ? `Placing ${matchedClipsForApply.length} image(s) + wiring Resolve Fusion DeltaKeyer on Track V${videoTrackIndex}...`
          : `Placing ${matchedClipsForApply.length} original image(s) on Track V${videoTrackIndex}...`;

    onBusyChange(modeLabel);
    try {
      const res = await applyAutoImagesToResolve({
        clips: matchedClipsForApply,
        bin_name: binName.trim() || "SilenceCut_Images",
        video_track_index: videoTrackIndex,
        timeline_fps: fps,
        add_markers: addMarkers,
        replace_existing: replaceExisting,
        green_screen_mode: greenScreenMode,
        chroma_key_hex: chromaKeyHex,
        key_similarity: keySimilarity,
        key_blend: keyBlend,
        ...toRangePayload(range),
      });

      const br = res.bridge_result ?? {};
      const placed = Number(br.placed_clips ?? res.requested_clips);
      const dkCount = Number(br.deltakeyer_applied ?? 0);
      const markerCount = Number(br.markers_added ?? 0);
      const keyNote =
        res.green_screen_mode === "prekey_png"
          ? ` · ${res.prekeyed_count} pre-keyed transparent PNGs`
          : res.green_screen_mode === "resolve_deltakeyer"
            ? ` · ${dkCount} native Fusion DeltaKeyers wired`
            : " · raw originals";
      const markerNote = markerCount > 0 ? ` · ${markerCount} markers` : "";

      onSuccess(
        `Placed ${placed} image(s) on Track V${videoTrackIndex} (${String(
          br.timeline_name ?? "active timeline"
        )})${keyNote}${markerNote}.`
      );
      onApplied?.();
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
      onRefreshHealth();
    }
  };

  const showKeyedThumbs = greenScreenMode === "prekey_png";

  return (
    <div className="space-y-5">
      <MarkInOutRangeBar
        value={range}
        onChange={setRange}
        label="Auto Images Timeline Range Scope"
        hint="Full Track matches & places all image cues; toggle Mark In / Out to filter to absolute timestamps in your range."
      />
      {/* Top 2-column setup: Step 1 (JSON Manifest) + Step 2 (Images Folder) */}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* STEP 1: JSON MANIFEST */}
        <section className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="flex h-6 w-6 items-center justify-center rounded-full bg-amber-500/20 text-xs font-bold text-amber-300">
                1
              </span>
              <h2 className="text-sm font-semibold text-white">Load Images JSON Manifest</h2>
            </div>
            <div className="flex items-center gap-2">
              {manifestFilename && (
                <span className="rounded bg-zinc-800 px-2 py-0.5 font-mono text-[11px] text-zinc-300">
                  {manifestFilename}
                </span>
              )}
              <button
                type="button"
                onClick={() => jsonInputRef.current?.click()}
                className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1 text-xs font-medium text-zinc-200 hover:border-amber-400/60 hover:text-amber-200"
              >
                <FileJson className="h-3.5 w-3.5 text-amber-400" />
                Upload .json
              </button>
              <input
                ref={jsonInputRef}
                type="file"
                accept=".json,application/json,text/plain"
                className="hidden"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) void handleUploadManifest(f);
                  e.target.value = "";
                }}
              />
            </div>
          </div>

          <textarea
            rows={7}
            value={rawJson}
            onChange={(e) => setRawJson(e.target.value)}
            placeholder={`Paste your Auto Images JSON here (supports "clips": [{ "filename", "start_seconds", "end_seconds", "anim_preset", ... }] + "chroma_key_hex": "#00B140")`}
            className="w-full rounded-lg border border-zinc-700 bg-zinc-950 p-2.5 font-mono text-xs text-zinc-200 placeholder:text-zinc-600 focus:border-amber-400/60 focus:outline-none"
          />

          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="text-xs text-zinc-400">
              {manifest ? (
                <span className="inline-flex items-center gap-1.5 text-emerald-300">
                  <CheckCircle2 className="h-3.5 w-3.5" />
                  {manifest.total_clips} clips · max 5.0s cap ·{" "}
                  {manifest.chroma_key_hex ? `key ${manifest.chroma_key_hex}` : "custom format"}
                </span>
              ) : (
                <span>Supports your exact green-screen overlay JSON &amp; SRT timestamps</span>
              )}
            </div>
            <button
              type="button"
              disabled={!rawJson.trim() || Boolean(busyLabel)}
              onClick={handleParseJson}
              className="inline-flex items-center gap-1.5 rounded-lg bg-amber-500 px-3.5 py-1.5 text-xs font-semibold text-zinc-950 hover:bg-amber-400 disabled:opacity-40"
            >
              <Wand2 className="h-3.5 w-3.5" />
              Parse JSON
            </button>
          </div>

          {manifest && manifest.warnings.length > 0 && (
            <div className="space-y-1 rounded-lg border border-amber-500/30 bg-amber-500/10 p-2.5 text-[11px] text-amber-200">
              {manifest.warnings.slice(0, 4).map((w, idx) => (
                <div key={idx} className="flex items-start gap-1.5">
                  <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0 text-amber-400" />
                  <span>{w}</span>
                </div>
              ))}
            </div>
          )}
        </section>

        {/* STEP 2: IMAGES FOLDER */}
        <section className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-6">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="flex h-6 w-6 items-center justify-center rounded-full bg-amber-500/20 text-xs font-bold text-amber-300">
                2
              </span>
              <h2 className="text-sm font-semibold text-white">Select Overlay Images Folder</h2>
            </div>
            <button
              type="button"
              disabled={Boolean(busyLabel)}
              onClick={handlePickFolder}
              className="inline-flex items-center gap-1.5 rounded-lg border border-amber-400/50 bg-amber-500/15 px-3 py-1.5 text-xs font-semibold text-amber-200 hover:bg-amber-500/25 disabled:opacity-40"
            >
              <FolderOpen className="h-3.5 w-3.5" />
              Choose Folder (Finder)
            </button>
          </div>

          <div className="flex gap-2">
            <input
              type="text"
              value={folderPathInput}
              onChange={(e) => setFolderPathInput(e.target.value)}
              placeholder="/Users/kanchannath/Downloads/overlay_images"
              className="flex-1 rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-xs text-zinc-200 placeholder:text-zinc-600"
            />
            <button
              type="button"
              disabled={!folderPathInput.trim() || Boolean(busyLabel)}
              onClick={handleScanFolderPath}
              className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-xs font-medium text-zinc-200 hover:bg-zinc-800 disabled:opacity-40"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              Scan
            </button>
          </div>

          {/* Drag-and-drop fallback */}
          <div
            onDragOver={(e) => {
              e.preventDefault();
              setIsDragging(true);
            }}
            onDragLeave={() => setIsDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setIsDragging(false);
              if (e.dataTransfer.files?.length) {
                void handleUploadFiles(e.dataTransfer.files);
              }
            }}
            onClick={() => filesInputRef.current?.click()}
            className={`flex cursor-pointer flex-col items-center justify-center gap-1.5 rounded-xl border border-dashed p-5 text-center transition ${
              isDragging
                ? "border-amber-400 bg-amber-500/10 text-amber-200"
                : "border-zinc-700 bg-zinc-950/60 text-zinc-400 hover:border-zinc-500 hover:text-zinc-200"
            }`}
          >
            <Upload className="h-5 w-5 text-zinc-400" />
            <div className="text-xs font-medium">
              Or drag &amp; drop PNG/JPG/WebP images here (or click to browse)
            </div>
            <div className="text-[11px] text-zinc-500">
              Matched by exact filename first, then slug / numeric prefix
            </div>
            <input
              ref={filesInputRef}
              type="file"
              multiple
              accept=".png,.jpg,.jpeg,.webp,.tif,.tiff,image/*"
              className="hidden"
              onChange={(e) => {
                if (e.target.files?.length) {
                  void handleUploadFiles(e.target.files);
                }
                e.target.value = "";
              }}
            />
          </div>

          {scanResult && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-200">
              <span className="inline-flex items-center gap-1.5">
                <ImageIcon className="h-3.5 w-3.5" />
                <strong>{scanResult.total_images}</strong> image(s) ready (
                {scanResult.source_type === "local_folder" ? "local folder" : "uploaded batch"})
              </span>
              <span className="truncate font-mono text-[11px] text-emerald-300/80">
                {scanResult.folder_path}
              </span>
            </div>
          )}
        </section>
      </div>

      {/* STEP 3: GREEN SCREEN REMOVAL + TRACK CONTROLS + APPLY */}
      <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <span className="flex h-6 w-6 items-center justify-center rounded-full bg-amber-500/20 text-xs font-bold text-amber-300">
              3
            </span>
            <h2 className="text-sm font-semibold text-white">
              Green Screen Removal, Track Control &amp; Timeline Placement
            </h2>
          </div>

          {matchResult && (
            <div className="flex flex-wrap items-center gap-2 text-xs">
              <span className="rounded-full border border-emerald-500/35 bg-emerald-500/15 px-2.5 py-0.5 font-medium text-emerald-300">
                {matchResult.matched_count} / {matchResult.total_clips} matched
              </span>
              {matchResult.unmatched_count > 0 && (
                <span className="rounded-full border border-red-500/35 bg-red-500/15 px-2.5 py-0.5 font-medium text-red-300">
                  {matchResult.unmatched_count} missing
                </span>
              )}
            </div>
          )}
        </div>

        {/* Option C: 3-Way Green Screen Removal Selector */}
        <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-950/70 p-3.5">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-zinc-200">
              <Sparkles className="h-3.5 w-3.5 text-emerald-400" />
              Green Screen Removal Mode
            </span>
            <span className="text-[11px] text-zinc-400">
              Originals in your folder are never modified
            </span>
          </div>

          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            {(
              [
                {
                  id: "prekey_png" as GreenScreenMode,
                  title: "Pre-Key Transparent PNG",
                  badge: "Fast · Recommended",
                  desc: "FFmpeg colorkey + despill before import. Zero Resolve Fusion load, instant M2 playback.",
                },
                {
                  id: "resolve_deltakeyer" as GreenScreenMode,
                  title: "Resolve DeltaKeyer (Fusion)",
                  badge: "Editable in Fusion",
                  desc: "Imports raw PNGs and wires a native Fusion DeltaKeyer node per clip with key color pre-set.",
                },
                {
                  id: "off" as GreenScreenMode,
                  title: "Off (Keep Original)",
                  badge: "Raw Image",
                  desc: "Places original images directly onto the timeline with no keying.",
                },
              ] as const
            ).map((opt) => (
              <button
                key={opt.id}
                type="button"
                onClick={() => setGreenScreenMode(opt.id)}
                className={`flex flex-col items-start gap-1 rounded-xl border p-3 text-left transition ${
                  greenScreenMode === opt.id
                    ? "border-emerald-400/70 bg-emerald-500/12 text-emerald-100"
                    : "border-zinc-800 bg-zinc-900/60 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                }`}
              >
                <div className="flex w-full items-center justify-between gap-1">
                  <span className="text-xs font-semibold">{opt.title}</span>
                  <span
                    className={`rounded-full px-1.5 py-0.5 text-[10px] font-medium ${
                      greenScreenMode === opt.id
                        ? "bg-emerald-400/20 text-emerald-200"
                        : "bg-zinc-800 text-zinc-400"
                    }`}
                  >
                    {opt.badge}
                  </span>
                </div>
                <p className="text-[11px] leading-snug opacity-80">{opt.desc}</p>
              </button>
            ))}
          </div>

          {greenScreenMode !== "off" && (
            <div className="grid grid-cols-1 gap-3 border-t border-zinc-800/80 pt-3 sm:grid-cols-3">
              <label className="flex items-center gap-2.5 text-xs">
                <span className="text-zinc-300">Chroma Key Color</span>
                <input
                  type="color"
                  value={chromaKeyHex}
                  onChange={(e) => setChromaKeyHex(e.target.value.toUpperCase())}
                  className="h-7 w-10 cursor-pointer rounded border border-zinc-700 bg-zinc-900"
                />
                <input
                  type="text"
                  value={chromaKeyHex}
                  onChange={(e) => setChromaKeyHex(e.target.value.toUpperCase())}
                  className="w-24 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 font-mono text-xs text-zinc-200"
                />
              </label>

              {greenScreenMode === "prekey_png" && (
                <>
                  <label className="block space-y-1 text-xs">
                    <div className="flex justify-between text-zinc-300">
                      <span>Key Tolerance (Similarity)</span>
                      <span className="font-mono text-emerald-300">
                        {keySimilarity.toFixed(2)}
                      </span>
                    </div>
                    <input
                      type="range"
                      min={0.05}
                      max={0.5}
                      step={0.01}
                      value={keySimilarity}
                      onChange={(e) => setKeySimilarity(Number(e.target.value))}
                      className="w-full"
                    />
                  </label>

                  <label className="block space-y-1 text-xs">
                    <div className="flex justify-between text-zinc-300">
                      <span>Edge Feather (Blend)</span>
                      <span className="font-mono text-emerald-300">{keyBlend.toFixed(2)}</span>
                    </div>
                    <input
                      type="range"
                      min={0.0}
                      max={0.25}
                      step={0.01}
                      value={keyBlend}
                      onChange={(e) => setKeyBlend(Number(e.target.value))}
                      className="w-full"
                    />
                  </label>
                </>
              )}
            </div>
          )}
        </div>

        {/* Track & Placement Options */}
        <div className="flex flex-wrap items-end justify-between gap-4 rounded-xl border border-zinc-800 bg-zinc-950/60 p-3.5 text-xs">
          <div className="flex flex-wrap items-end gap-4">
            <label className="space-y-1">
              <span className="block text-zinc-400">Target Video Track</span>
              <select
                value={videoTrackIndex}
                onChange={(e) => setVideoTrackIndex(Number(e.target.value))}
                className="rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 font-medium text-amber-300"
              >
                {Array.from({ length: 11 }, (_, i) => i + 2).map((t) => (
                  <option key={t} value={t}>
                    Track V{t}
                  </option>
                ))}
              </select>
            </label>

            <label className="space-y-1">
              <span className="block text-zinc-400">MediaPool Bin</span>
              <input
                type="text"
                value={binName}
                onChange={(e) => setBinName(e.target.value)}
                className="w-44 rounded-lg border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-zinc-200"
              />
            </label>

            <label className="flex items-center gap-1.5 pb-1.5 text-zinc-300">
              <input
                type="checkbox"
                checked={preventOverlap}
                onChange={(e) => setPreventOverlap(e.target.checked)}
                className="rounded border-zinc-700 bg-zinc-900"
              />
              Clamp Overlaps
            </label>

            <label className="flex items-center gap-1.5 pb-1.5 text-zinc-300">
              <input
                type="checkbox"
                checked={replaceExisting}
                onChange={(e) => setReplaceExisting(e.target.checked)}
                className="rounded border-zinc-700 bg-zinc-900"
              />
              Replace Existing on V{videoTrackIndex}
            </label>

            <label className="flex items-center gap-1.5 pb-1.5 text-zinc-300">
              <input
                type="checkbox"
                checked={addMarkers}
                onChange={(e) => setAddMarkers(e.target.checked)}
                className="rounded border-zinc-700 bg-zinc-900"
              />
              Add Markers (anim_preset + cue)
            </label>

            <label className="flex items-center gap-1.5 pb-1.5 text-zinc-400">
              <input
                type="checkbox"
                checked={allowOrderFallback}
                onChange={(e) => setAllowOrderFallback(e.target.checked)}
                className="rounded border-zinc-700 bg-zinc-900"
              />
              Order Fallback
            </label>
          </div>

          <button
            type="button"
            disabled={!bridgeConnected || matchedClipsForApply.length === 0 || Boolean(busyLabel)}
            onClick={handleApplyToResolve}
            className="inline-flex items-center gap-2 rounded-lg bg-emerald-500 px-5 py-2.5 text-xs font-semibold text-zinc-950 transition hover:bg-emerald-400 disabled:opacity-40"
          >
            <Layers className="h-4 w-4" />
            Place {matchedClipsForApply.length} Image{matchedClipsForApply.length === 1 ? "" : "s"}{" "}
            on Resolve V{videoTrackIndex}
          </button>
        </div>

        {/* Matched Timeline Plan Table */}
        {!matchResult ? (
          <div className="rounded-xl border border-zinc-800/80 bg-zinc-950/50 py-10 text-center text-xs text-zinc-500">
            Paste or upload your JSON manifest in Step 1 and choose your images folder in Step 2 to
            preview matched placements and transparent keying.
          </div>
        ) : (
          <div className="overflow-x-auto rounded-xl border border-zinc-800 bg-zinc-950/60">
            <table className="w-full text-left text-xs">
              <thead className="border-b border-zinc-800 bg-zinc-900/70 text-[11px] uppercase tracking-wider text-zinc-400">
                <tr>
                  <th className="px-3 py-2.5">#</th>
                  <th className="px-3 py-2.5">Preview</th>
                  <th className="px-3 py-2.5">Timeline Window</th>
                  <th className="px-3 py-2.5">Clip &amp; Cue</th>
                  <th className="px-3 py-2.5">Matched File</th>
                  <th className="px-3 py-2.5">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-zinc-800/70">
                {matchResult.items.map((item) => {
                  const badge = MATCH_BADGE[item.match_method] ?? MATCH_BADGE.unmatched;
                  const thumbUrl = item.image
                    ? buildAutoImagePreviewUrl(item.image.file_path, {
                        keyed: showKeyedThumbs,
                        chromaKeyHex,
                        similarity: keySimilarity,
                        blend: keyBlend,
                      })
                    : null;

                  return (
                    <tr key={item.clip.id} className="hover:bg-zinc-900/50">
                      <td className="px-3 py-2 font-mono text-zinc-400">{item.clip.id}</td>
                      <td className="px-3 py-2">
                        {thumbUrl ? (
                          <button
                            type="button"
                            onClick={() => setPreviewItem(item)}
                            title="Click to inspect full Original vs Keyed preview"
                            style={showKeyedThumbs ? CHECKERBOARD_STYLE : undefined}
                            className="group relative h-11 w-11 overflow-hidden rounded-lg border border-zinc-700 bg-zinc-900"
                          >
                            <img
                              src={thumbUrl}
                              alt={item.clip.title}
                              loading="lazy"
                              className="h-full w-full object-contain"
                            />
                            <span className="absolute inset-0 flex items-center justify-center bg-black/50 opacity-0 transition group-hover:opacity-100">
                              <Eye className="h-3.5 w-3.5 text-white" />
                            </span>
                          </button>
                        ) : (
                          <div className="flex h-11 w-11 items-center justify-center rounded-lg border border-red-500/30 bg-red-500/10 text-red-400">
                            <ImageIcon className="h-4 w-4" />
                          </div>
                        )}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2 font-mono">
                        <div className="text-zinc-200">
                          {fmtSec(item.clip.start_sec)} →{" "}
                          {fmtSec(item.clip.start_sec + item.effective_duration_sec)}
                        </div>
                        <div className="mt-0.5 flex items-center gap-1.5 text-[10px] text-zinc-400">
                          <span className="text-amber-300">
                            {item.effective_duration_sec.toFixed(2)}s
                          </span>
                          {item.capped_at_max && (
                            <span className="rounded bg-amber-500/20 px-1 text-amber-300">
                              5s cap
                            </span>
                          )}
                          {item.clamped_for_overlap && (
                            <span className="rounded bg-sky-500/20 px-1 text-sky-300">
                              clamped
                            </span>
                          )}
                        </div>
                      </td>
                      <td className="px-3 py-2">
                        <div className="font-medium text-zinc-100">{item.clip.title}</div>
                        <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[10px]">
                          {item.clip.mode && (
                            <span className="rounded bg-zinc-800 px-1.5 py-0.5 font-mono text-zinc-300">
                              {item.clip.mode}
                            </span>
                          )}
                          {item.clip.anim_preset && (
                            <span className="rounded bg-purple-500/15 px-1.5 py-0.5 font-mono text-purple-300">
                              {item.clip.anim_preset}
                            </span>
                          )}
                          {item.clip.spoken_cue && (
                            <span className="text-zinc-400">&ldquo;{item.clip.spoken_cue}&rdquo;</span>
                          )}
                        </div>
                      </td>
                      <td className="px-3 py-2">
                        <select
                          value={item.image?.file_path ?? ""}
                          onChange={(e) => {
                            const val = e.target.value;
                            setManualOverrides((prev) => {
                              const next = { ...prev };
                              if (!val) {
                                delete next[String(item.clip.id)];
                              } else {
                                next[String(item.clip.id)] = val;
                              }
                              return next;
                            });
                          }}
                          className="max-w-xs rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-xs text-zinc-200"
                        >
                          <option value="">-- Unmatched ({item.clip.filename}) --</option>
                          {(scanResult?.images ?? []).map((img) => (
                            <option key={img.file_path} value={img.file_path}>
                              {img.filename}
                              {img.width > 0 ? ` (${img.width}×${img.height})` : ""}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td className="px-3 py-2">
                        <span
                          className={`inline-flex rounded-full border px-2 py-0.5 text-[10px] font-medium ${badge.cls}`}
                        >
                          {badge.label}
                        </span>
                        {item.warning && (
                          <div className="mt-1 max-w-xs text-[10px] text-amber-300/90">
                            {item.warning}
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Side-by-Side Original vs Keyed Preview Modal */}
      {previewItem && previewItem.image && (
        <div
          onClick={() => setPreviewItem(null)}
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4 backdrop-blur-sm"
        >
          <div
            onClick={(e) => e.stopPropagation()}
            className="w-full max-w-3xl space-y-4 rounded-2xl border border-zinc-700 bg-zinc-900 p-5 shadow-2xl"
          >
            <div className="flex items-center justify-between">
              <div>
                <h3 className="text-sm font-semibold text-white">{previewItem.clip.title}</h3>
                <p className="font-mono text-[11px] text-zinc-400">
                  {previewItem.image.filename} · {fmtSec(previewItem.clip.start_sec)} (
                  {previewItem.effective_duration_sec.toFixed(2)}s)
                </p>
              </div>
              <button
                type="button"
                onClick={() => setPreviewItem(null)}
                className="rounded-lg border border-zinc-700 bg-zinc-800 p-1.5 text-zinc-300 hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div className="space-y-1.5">
                <div className="text-xs font-medium text-zinc-400">Original Image</div>
                <div className="flex aspect-square items-center justify-center overflow-hidden rounded-xl border border-zinc-700 bg-zinc-950 p-2">
                  <img
                    src={buildAutoImagePreviewUrl(previewItem.image.file_path)}
                    alt="Original"
                    className="max-h-full max-w-full object-contain"
                  />
                </div>
              </div>
              <div className="space-y-1.5">
                <div className="text-xs font-medium text-emerald-300">
                  Pre-Keyed Transparent PNG ({chromaKeyHex})
                </div>
                <div
                  style={CHECKERBOARD_STYLE}
                  className="flex aspect-square items-center justify-center overflow-hidden rounded-xl border border-emerald-500/40 p-2"
                >
                  <img
                    src={buildAutoImagePreviewUrl(previewItem.image.file_path, {
                      keyed: true,
                      chromaKeyHex,
                      similarity: keySimilarity,
                      blend: keyBlend,
                    })}
                    alt="Keyed Transparent"
                    className="max-h-full max-w-full object-contain"
                  />
                </div>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
