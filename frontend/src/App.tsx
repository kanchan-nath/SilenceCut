import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Brain,
  Captions,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Cpu,
  Download,
  FileText,
  Gauge,
  HardDrive,
  HeartPulse,
  RefreshCw,
  RotateCcw,
  Scissors,
  SlidersHorizontal,
  Snowflake,
  Sparkles,
  Trash2,
  Upload,
  Volume2,
  Wand2,
  Workflow,
  X,
  Zap,
} from "lucide-react";
import {
  analyzeSilence,
  applyCaptions,
  applySilenceCuts,
  closeTimelineGaps,
  fetchHealth,
  parseSelectiveSrt,
  proofreadCaptions,
  rechunkCaptions,
  transcribeCaptions,
} from "./api";
import { AccuracyCorrectionsBanner } from "./components/AccuracyCorrectionsBanner";
import { AudioFxPanel } from "./components/AudioFxPanel";
import { AudioMasterPanel } from "./components/AudioMasterPanel";
import { AutoBgmPanel } from "./components/AutoBgmPanel";
import { AutoBrollPanel } from "./components/AutoBrollPanel";
import { AutoImagesPanel } from "./components/AutoImagesPanel";
import { AutoSfxPanel } from "./components/AutoSfxPanel";
import { CaptionPreview } from "./components/CaptionPreview";
import { CleanProjectModal } from "./components/CleanProjectModal";
import { DynamicZoomPanel } from "./components/DynamicZoomPanel";
import { FacecamPanel } from "./components/FacecamPanel";
import { FrameMaskPanel } from "./components/FrameMaskPanel";
import { ScreenFocusPanel } from "./components/ScreenFocusPanel";
import { ImageAnimPanel } from "./components/ImageAnimPanel";
import {
  DEFAULT_MARK_IN_OUT,
  MarkInOutRangeBar,
  toRangePayload,
  type MarkInOutState,
} from "./components/MarkInOutRangeBar";
import { MarkingsPanel } from "./components/MarkingsPanel";
import { MotionGraphicsPanel } from "./components/MotionGraphicsPanel";
import { SilenceEmotionCard } from "./components/SilenceEmotionCard";
import { SpeedPacingPanel } from "./components/SpeedPacingPanel";
import { CompoundSplitPanel } from "./components/CompoundSplitPanel";
import { TransitionsPanel } from "./components/TransitionsPanel";
import { VoiceEnhancerPanel } from "./components/VoiceEnhancerPanel";
import { WallpaperBgPanel } from "./components/WallpaperBgPanel";
import { WaveformViewer } from "./components/WaveformViewer";
import { FeatureConnectionBar } from "./components/FeatureConnectionBar";
import { WorkflowsPanel } from "./components/WorkflowsPanel";
import {
  WORKFLOW_STEPS,
  WorkflowStepper,
  type TabId,
} from "./components/WorkflowStepper";
import {
  createWorkflowApi,
  fetchWorkflowCatalog,
  fetchWorkflows,
  runWorkflowApi,
  upsertWorkflowStepApi,
  type CustomWorkflow,
  type StepRangeMode,
  type WorkflowFeatureCatalogItem,
  type WorkflowStepConfig,
} from "./workflowApi";
import {
  WorkflowCaptureProvider,
  useWorkflowCaptureContext,
  useWorkflowStepBinding,
  type PausedWorkflowRun,
  type WorkflowCaptureSession,
  type WorkflowStepBinding,
} from "./workflowContext";
import versionMeta from "../../version.json";
import { applyCorrectedSrtToCues, exportCuesToSrt } from "./srtUtils";
import type {
  AccuracyPipelineParams,
  AccuracyPipelineReport,
  CaptionCue,
  CaptionPreset,
  CaptionSfxStyle,
  CaptionStyle,
  CaptionSyncStats,
  ChunkingParams,
  HealthResponse,
  SilenceAnalyzeResponse,
  SilenceMode,
  SilenceParams,
  SilencePreset,
  WhisperModelKey,
  WordTiming,
} from "./types";

const SHORTS_TIGHT_PARAMS: SilenceParams = {
  mode: "vad_fast",
  preset: "shorts_tight",
  noise_floor_db: -36,
  auto_noise_floor: true,
  vad_threshold: 0.55,
  min_silence_ms: 140,
  min_speech_ms: 140,
  margin_before_ms: 35,
  margin_after_ms: 45,
  crossfade_frames: 0,
  suppress_breaths: true,
  prevent_margin_merge: true,
  preserve_emotional_beats: true,
  emotional_beat_ms: 280,
  remove_fillers: true,
  asr_model_key: "small",
  language: null,
};

const DEFAULT_CHUNKING: ChunkingParams = {
  max_words_per_cue: 3,
  max_chars_per_cue: 26,
  max_pause_gap_ms: 350,
  break_on_punctuation: true,
  voice_sync_smoothing: true,
  sync_offset_ms: 0,
};

const DEFAULT_STYLE: CaptionStyle = {
  preset: "hormozi_pop",
  font_size: 76,
  base_color: "#ffffff",
  highlight_color: "#ffe600",
  stroke_color: "#000000",
  stroke_width: 5,
  box_enabled: false,
  box_color: "#111827",
  y_percent: 76,
  pop_intensity: 1.12,
  uppercase: true,
};

const DEFAULT_GLOSSARY_TEXT =
  "DaVinci Resolve, SilenceCut, Next.js, Supabase, API, GitHub, hackathon, TypeScript, Python, FastAPI";
const GLOSSARY_STORAGE_KEY = "silencecut_personal_glossary_v1";
const WORKFLOW_STORAGE_PREFIX = "silencecut_workflow_done_v1:";
const LOW_CONFIDENCE_THRESHOLD = 0.72;

function loadCompletedSteps(projectKey: string): Set<TabId> {
  try {
    const raw = window.localStorage.getItem(`${WORKFLOW_STORAGE_PREFIX}${projectKey}`);
    if (!raw) return new Set();
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return new Set();
    const validIds = new Set<string>(WORKFLOW_STEPS.map((s) => s.id));
    return new Set(parsed.filter((id): id is TabId => typeof id === "string" && validIds.has(id)));
  } catch {
    return new Set();
  }
}

function parseGlossaryText(raw: string): string[] {
  return raw
    .split(/[,\n]+/)
    .map((s) => s.trim())
    .filter(Boolean);
}

function fmtSec(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(1).padStart(4, "0");
  return `${m}:${s}`;
}

function estimateWordWeight(word: string): number {
  const cleaned = word.toLowerCase().replace(/[^a-z0-9\u0900-\u097f]/g, "");
  if (!cleaned) return 1.0;
  const vowelGroups = cleaned.match(/[aeiouy\u0905-\u0914\u093e-\u094c]+/g);
  const syllables = Math.max(1, vowelGroups ? vowelGroups.length : 1);
  return Math.max(0.7, syllables * 0.65 + cleaned.length * 0.14);
}

function WorkflowReaderBridge({
  readerRef,
}: {
  readerRef: React.MutableRefObject<
    | ((featureId: string) => {
        params: Record<string, unknown>;
        summary: string;
        trackIndex: number | null;
      })
    | null
  >;
}) {
  const { readFeatureConfig } = useWorkflowCaptureContext();
  useEffect(() => {
    readerRef.current = readFeatureConfig;
    return () => {
      readerRef.current = null;
    };
  }, [readFeatureConfig, readerRef]);
  return null;
}

function WorkflowStepBinder({
  featureId,
  binding,
}: {
  featureId: string;
  binding: WorkflowStepBinding;
}) {
  useWorkflowStepBinding(featureId, binding);
  return null;
}

export default function App() {
  const [tab, setTab] = useState<TabId>("silence");
  const [completedTabs, setCompletedTabs] = useState<Set<TabId>>(() =>
    loadCompletedSteps("default")
  );
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [sourceMode, setSourceMode] = useState<"resolve_timeline" | "file">("resolve_timeline");
  const [filePath, setFilePath] = useState("");
  const [fps, setFps] = useState(24);

  // Silence state
  const [silenceParams, setSilenceParams] = useState<SilenceParams>(SHORTS_TIGHT_PARAMS);
  const [silenceRange, setSilenceRange] = useState<MarkInOutState>(DEFAULT_MARK_IN_OUT);
  const [preserveOutsideRange, setPreserveOutsideRange] = useState(true);
  const [closeGapsVideoTrack, setCloseGapsVideoTrack] = useState(1);
  const [closeGapsAudioTrack, setCloseGapsAudioTrack] = useState(1);
  const [analysis, setAnalysis] = useState<SilenceAnalyzeResponse | null>(null);
  const [newTimelineName, setNewTimelineName] = useState("");
  const [isAnalyzingSilence, setIsAnalyzingSilence] = useState(false);
  const [analyzingStage, setAnalyzingStage] = useState("Scanning audio...");
  const [focusedPauseIndex, setFocusedPauseIndex] = useState<number | null>(null);

  // Captions & 3-Stage Accuracy Pipeline state
  const [coolCloudSrtMode, setCoolCloudSrtMode] = useState(true);
  const [modelKey, setModelKey] = useState<WhisperModelKey>("base");
  const [language, setLanguage] = useState("");
  const [chunking, setChunking] = useState<ChunkingParams>(DEFAULT_CHUNKING);
  const [style, setStyle] = useState<CaptionStyle>(DEFAULT_STYLE);
  const [speechClarityFilter, setSpeechClarityFilter] = useState(false);
  const [videoTopic, setVideoTopic] = useState("");
  const [glossaryText, setGlossaryText] = useState<string>(() => {
    try {
      return window.localStorage.getItem(GLOSSARY_STORAGE_KEY) || DEFAULT_GLOSSARY_TEXT;
    } catch {
      return DEFAULT_GLOSSARY_TEXT;
    }
  });
  const [referenceScript, setReferenceScript] = useState("");
  const [showScriptBox, setShowScriptBox] = useState(false);
  const [enableAiProofread, setEnableAiProofread] = useState(false);
  const [accuracyReport, setAccuracyReport] = useState<AccuracyPipelineReport | null>(null);
  const [onlyLowConfidenceCues, setOnlyLowConfidenceCues] = useState(false);
  const [words, setWords] = useState<WordTiming[]>([]);
  const [cues, setCues] = useState<CaptionCue[]>([]);
  const [syncStats, setSyncStats] = useState<CaptionSyncStats | null>(null);
  const [isTranscribing, setIsTranscribing] = useState(false);
  const [transcribingStage, setTranscribingStage] = useState("Extracting audio...");
  const [selectedCueIdx, setSelectedCueIdx] = useState(0);
  const [trackIndex, setTrackIndex] = useState(2);
  const [captionsRange, setCaptionsRange] = useState<MarkInOutState>(DEFAULT_MARK_IN_OUT);
  const srtInputRef = useRef<HTMLInputElement | null>(null);

  // Selective / Sparse SRT Word-Pop Captions state
  const [captionMode, setCaptionMode] = useState<"full_asr" | "selective_srt">("full_asr");
  const [selectiveSrtText, setSelectiveSrtText] = useState("");
  const [selectiveSrtWarnings, setSelectiveSrtWarnings] = useState<string[]>([]);
  const [enablePopSfx, setEnablePopSfx] = useState(false);
  const [sfxTrackIndex, setSfxTrackIndex] = useState(3);
  const [sfxStyle, setSfxStyle] = useState<CaptionSfxStyle>("soft_pop");
  const [sfxVolumeDb, setSfxVolumeDb] = useState(-12);
  const selectiveSrtFileRef = useRef<HTMLInputElement | null>(null);

  // Custom Workflows (Global & Permanent) state
  const [workflows, setWorkflows] = useState<CustomWorkflow[]>([]);
  const [workflowCatalog, setWorkflowCatalog] = useState<WorkflowFeatureCatalogItem[]>([]);
  const [showWorkflowsView, setShowWorkflowsView] = useState(false);
  const [selectedWorkflowId, setSelectedWorkflowId] = useState<string | null>(null);
  const [captureSession, setCaptureSession] = useState<WorkflowCaptureSession | null>(null);
  const [pausedRun, setPausedRun] = useState<PausedWorkflowRun | null>(null);
  const [savingWorkflowStep, setSavingWorkflowStep] = useState(false);
  const readFeatureConfigRef = useRef<
    | ((featureId: string) => {
        params: Record<string, unknown>;
        summary: string;
        trackIndex: number | null;
      })
    | null
  >(null);

  // UX feedback
  const [busyLabel, setBusyLabel] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);
  const [showCleanModal, setShowCleanModal] = useState(false);
  const [showVersionInfo, setShowVersionInfo] = useState(false);

  const healthPollInFlightRef = useRef(false);

  const pollHealth = useCallback(async () => {
    if (healthPollInFlightRef.current) return;
    healthPollInFlightRef.current = true;
    try {
      const h = await fetchHealth(4000);
      setHealth(h);
      if (h.bridge.timeline_fps && h.bridge.timeline_fps > 0) {
        setFps(h.bridge.timeline_fps);
      }
    } catch {
      // Backend temporarily unreachable or busy; skip silently without piling up requests
    } finally {
      healthPollInFlightRef.current = false;
    }
  }, []);

  const refreshWorkflows = useCallback(async () => {
    try {
      const [wfList, cat] = await Promise.all([fetchWorkflows(), fetchWorkflowCatalog()]);
      setWorkflows(wfList);
      setWorkflowCatalog(cat);
      setSelectedWorkflowId((prev) => {
        if (prev && wfList.some((w) => w.id === prev)) return prev;
        return wfList[0]?.id ?? null;
      });
    } catch {
      // Backend may be starting up
    }
  }, []);

  useEffect(() => {
    void pollHealth();
    void refreshWorkflows();
    const timer = window.setInterval(() => {
      void pollHealth();
    }, 3500);
    return () => window.clearInterval(timer);
  }, [pollHealth, refreshWorkflows]);

  const handleSelectTabFromStepper = useCallback(
    (nextTab: TabId) => {
      setTab(nextTab);
      setShowWorkflowsView(false);
      if (captureSession && captureSession.featureId !== nextTab) {
        setCaptureSession(null);
      }
    },
    [captureSession]
  );

  const handleConfigureStepInFeature = useCallback(
    (
      workflow: CustomWorkflow,
      feature: WorkflowFeatureCatalogItem,
      existingStep?: WorkflowStepConfig | null
    ) => {
      setErrorMsg(null);
      setSuccessMsg(null);
      setSelectedWorkflowId(workflow.id);
      setCaptureSession({
        workflowId: workflow.id,
        workflowName: workflow.name,
        stepId: existingStep?.id ?? null,
        featureId: feature.feature_id,
        featureLabel: existingStep?.label || feature.title,
        stepRangeMode: existingStep?.range_mode ?? "marked_range",
        initialConfig: existingStep?.params ?? null,
      });
      setTab(feature.feature_id as TabId);
      setShowWorkflowsView(false);
    },
    []
  );

  const handleStartCaptureForWorkflow = useCallback(
    (workflowId: string, rangeMode: StepRangeMode) => {
      const wf = workflows.find((w) => w.id === workflowId);
      if (!wf) return;
      const featTitle =
        workflowCatalog.find((c) => c.feature_id === tab)?.title ||
        WORKFLOW_STEPS.find((s) => s.id === tab)?.title ||
        tab;
      setSelectedWorkflowId(wf.id);
      setCaptureSession({
        workflowId: wf.id,
        workflowName: wf.name,
        stepId: null,
        featureId: tab,
        featureLabel: featTitle,
        stepRangeMode: rangeMode,
        initialConfig: null,
      });
    },
    [workflows, workflowCatalog, tab]
  );

  const handleCreateWorkflowAndCapture = useCallback(
    async (name: string, rangeMode: StepRangeMode) => {
      setErrorMsg(null);
      try {
        const created = await createWorkflowApi({
          name,
          range_mode: rangeMode === "marked_range" ? "marked_range" : "entire_track",
        });
        await refreshWorkflows();
        setSelectedWorkflowId(created.id);
        const featTitle =
          workflowCatalog.find((c) => c.feature_id === tab)?.title ||
          WORKFLOW_STEPS.find((s) => s.id === tab)?.title ||
          tab;
        setCaptureSession({
          workflowId: created.id,
          workflowName: created.name,
          stepId: null,
          featureId: tab,
          featureLabel: featTitle,
          stepRangeMode: rangeMode,
          initialConfig: null,
        });
        setSuccessMsg(
          `Created workflow "${created.name}" and connected ${featTitle} in Workflow Mode.`
        );
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : String(err));
      }
    },
    [refreshWorkflows, workflowCatalog, tab]
  );

  const handleSaveStepToWorkflow = useCallback(async () => {
    if (!captureSession) return;
    setSavingWorkflowStep(true);
    setErrorMsg(null);
    try {
      const live = readFeatureConfigRef.current?.(captureSession.featureId) ?? {
        params: {},
        summary: "Saved feature settings",
        trackIndex: null,
      };
      await upsertWorkflowStepApi(captureSession.workflowId, {
        step_id: captureSession.stepId ?? null,
        feature_id: captureSession.featureId,
        label: captureSession.featureLabel,
        enabled: true,
        range_mode: captureSession.stepRangeMode,
        track_index: live.trackIndex,
        summary: live.summary,
        params: live.params,
      });
      await refreshWorkflows();
      const wfName = captureSession.workflowName;
      const featLabel = captureSession.featureLabel;
      setSelectedWorkflowId(captureSession.workflowId);
      setCaptureSession(null);
      setShowWorkflowsView(true);
      setSuccessMsg(`Saved "${featLabel}" step into workflow "${wfName}".`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setSavingWorkflowStep(false);
    }
  }, [captureSession, refreshWorkflows]);

  const handlePausedAtInteractiveStep = useCallback((paused: PausedWorkflowRun) => {
    setPausedRun(paused);
    setTab(paused.featureId as TabId);
    setShowWorkflowsView(false);
  }, []);

  const handleResumePausedWorkflow = useCallback(async () => {
    if (!pausedRun) return;
    const current = pausedRun;
    setErrorMsg(null);
    setSuccessMsg(null);
    setBusyLabel(`Continuing workflow "${current.workflowName}" from Step ${current.pausedStepIndex + 2}...`);
    try {
      const res = await runWorkflowApi(current.workflowId, {
        start_from_step_index: current.pausedStepIndex + 1,
        timeline_fps: fps,
      });
      await refreshWorkflows();
      if (res.status === "paused" && res.paused_step_index !== null) {
        const nextStep = res.steps.find((s) => s.step_index === res.paused_step_index);
        if (nextStep) {
          setPausedRun({
            workflowId: current.workflowId,
            workflowName: current.workflowName,
            pausedStepIndex: res.paused_step_index,
            featureId: nextStep.feature_id,
            featureLabel: nextStep.label,
            savedParams: (nextStep.detail?.params as Record<string, unknown>) ?? {},
          });
          setTab(nextStep.feature_id as TabId);
        }
        setSuccessMsg(res.message);
      } else {
        setPausedRun(null);
        setSelectedWorkflowId(current.workflowId);
        setShowWorkflowsView(true);
        if (res.status === "completed") {
          setSuccessMsg(res.message);
        } else {
          setErrorMsg(res.message);
        }
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusyLabel(null);
    }
  }, [pausedRun, fps, refreshWorkflows]);

  // Animated stage cycling while silence analysis runs
  useEffect(() => {
    if (!isAnalyzingSilence) return;
    const stages =
      silenceParams.mode === "shorts_ai"
        ? [
            "Extracting 16 kHz mono audio...",
            "Transcribing word timestamps (mlx-whisper)...",
            "Snapping word edges & stripping breaths/fillers...",
            "Scoring emotional beats & compressing pauses...",
          ]
        : [
            "Extracting 16 kHz mono audio...",
            "Calibrating VAD-guided room noise floor...",
            "Running Silero VAD + spectral breath killer...",
            "Cutting 0.5s–1s dead air & detecting emotional beats...",
          ];
    let idx = 0;
    setAnalyzingStage(stages[0]);
    const id = window.setInterval(() => {
      idx = Math.min(stages.length - 1, idx + 1);
      setAnalyzingStage(stages[idx]);
    }, 1100);
    return () => window.clearInterval(id);
  }, [isAnalyzingSilence, silenceParams.mode]);

  // Persist personal glossary in localStorage
  useEffect(() => {
    try {
      window.localStorage.setItem(GLOSSARY_STORAGE_KEY, glossaryText);
    } catch {
      // Ignore storage quota / privacy errors
    }
  }, [glossaryText]);

  const activeProjectKey = (health?.bridge.project_name || "default").trim() || "default";

  // Load per-project workflow progress when active Resolve project changes
  useEffect(() => {
    setCompletedTabs(loadCompletedSteps(activeProjectKey));
  }, [activeProjectKey]);

  const persistCompletedTabs = useCallback(
    (next: Set<TabId>) => {
      try {
        window.localStorage.setItem(
          `${WORKFLOW_STORAGE_PREFIX}${activeProjectKey}`,
          JSON.stringify(Array.from(next))
        );
      } catch {
        // Ignore storage quota / privacy errors
      }
    },
    [activeProjectKey]
  );

  const markStepDone = useCallback(
    (stepId: TabId) => {
      setCompletedTabs((prev) => {
        if (prev.has(stepId)) return prev;
        const next = new Set(prev);
        next.add(stepId);
        persistCompletedTabs(next);
        return next;
      });
    },
    [persistCompletedTabs]
  );

  const handleToggleStepCompleted = useCallback(
    (stepId: TabId) => {
      setCompletedTabs((prev) => {
        const next = new Set(prev);
        if (next.has(stepId)) {
          next.delete(stepId);
        } else {
          next.add(stepId);
        }
        persistCompletedTabs(next);
        return next;
      });
    },
    [persistCompletedTabs]
  );

  const handleCompleteAndNext = useCallback(() => {
    markStepDone(tab);
    const idx = WORKFLOW_STEPS.findIndex((s) => s.id === tab);
    if (idx >= 0 && idx < WORKFLOW_STEPS.length - 1) {
      setTab(WORKFLOW_STEPS[idx + 1].id);
    }
  }, [markStepDone, tab]);

  const handleResetWorkflow = useCallback(() => {
    const empty = new Set<TabId>();
    setCompletedTabs(empty);
    persistCompletedTabs(empty);
  }, [persistCompletedTabs]);

  // Animated stage cycling while caption transcription runs
  useEffect(() => {
    if (!isTranscribing) return;
    const stages = coolCloudSrtMode
      ? [
          "Stitching all timeline clips into 1 single 16 kHz WAV (zero per-clip reloads)...",
          `Cool Mode: Single-pass greedy mlx-whisper (${modelKey}, temp=0.0)...`,
          "Snapping word edges to 10ms RMS voice energy...",
          "Ready for Export .srt → Claude cleanup...",
        ]
      : [
          speechClarityFilter
            ? "Stage 1: Stitching timeline & running ASR speech clarity pre-filter..."
            : "Stitching timeline clips into 1 single 16 kHz WAV...",
          `Stage 2: Context-primed mlx-whisper (${modelKey})...`,
          "Snapping word edges to 10ms RMS voice energy...",
          enableAiProofread
            ? "Stage 3: Running Glossary + Script Snap + Local AI Proofread (Qwen2.5-3B)..."
            : "Stage 3: Running Phonetic Glossary + Script Snap & confidence flagging...",
        ];
    let idx = 0;
    setTranscribingStage(stages[0]);
    const id = window.setInterval(() => {
      idx = Math.min(stages.length - 1, idx + 1);
      setTranscribingStage(stages[idx]);
    }, 1150);
    return () => window.clearInterval(id);
  }, [isTranscribing, coolCloudSrtMode, modelKey, speechClarityFilter, enableAiProofread]);

  const savedPercent = useMemo(() => {
    if (!analysis || analysis.duration_sec <= 0) return 0;
    return Math.round((analysis.removed_silence_sec / analysis.duration_sec) * 100);
  }, [analysis]);

  const applySilencePreset = (preset: SilencePreset) => {
    if (preset === "shorts_tight") {
      setSilenceParams((p) => ({
        ...p,
        preset,
        auto_noise_floor: true,
        vad_threshold: 0.55,
        min_silence_ms: 140,
        min_speech_ms: 140,
        margin_before_ms: 35,
        margin_after_ms: 45,
        suppress_breaths: true,
        prevent_margin_merge: true,
        preserve_emotional_beats: true,
        emotional_beat_ms: 280,
      }));
    } else if (preset === "balanced") {
      setSilenceParams((p) => ({
        ...p,
        preset,
        auto_noise_floor: true,
        vad_threshold: 0.48,
        min_silence_ms: 240,
        min_speech_ms: 160,
        margin_before_ms: 60,
        margin_after_ms: 80,
        suppress_breaths: true,
        prevent_margin_merge: true,
        preserve_emotional_beats: true,
        emotional_beat_ms: 320,
      }));
    } else if (preset === "podcast") {
      setSilenceParams((p) => ({
        ...p,
        preset,
        auto_noise_floor: true,
        vad_threshold: 0.42,
        min_silence_ms: 420,
        min_speech_ms: 200,
        margin_before_ms: 100,
        margin_after_ms: 130,
        suppress_breaths: false,
        prevent_margin_merge: true,
        preserve_emotional_beats: true,
        emotional_beat_ms: 420,
      }));
    }
  };

  const handleAnalyzeSilence = async () => {
    setErrorMsg(null);
    setSuccessMsg(null);
    setFocusedPauseIndex(null);
    setIsAnalyzingSilence(true);
    setBusyLabel(
      silenceParams.mode === "shorts_ai"
        ? "Running Shorts AI (Word Alignment + Emotional Beat Engine)..."
        : "Running Fast VAD+ (Silero + Breath Killer + Prosody Beats)..."
    );
    try {
      const res = await analyzeSilence({
        source_mode: sourceMode,
        file_path: sourceMode === "file" ? filePath.trim() : null,
        fps,
        params: {
          ...silenceParams,
          asr_model_key: modelKey,
          language: language.trim() || null,
        },
        ...toRangePayload(silenceRange),
        preserve_outside_range: preserveOutsideRange,
      });
      setAnalysis(res);
      setNewTimelineName(`${res.timeline_name}_SilenceCut`);
      if (res.words && res.words.length > 0) {
        setWords(res.words);
      }
      setSuccessMsg(
        `Found ${res.kept_segments.length} tight segments · cut ${(res.removed_silence_sec ?? 0).toFixed(1)}s dead air · preserved ${res.emotional_beats_count ?? 0} emotional beats.`
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setIsAnalyzingSilence(false);
      setBusyLabel(null);
      pollHealth();
    }
  };

  const handleApplySilence = async () => {
    if (!analysis || analysis.kept_segments.length === 0) return;
    setErrorMsg(null);
    setSuccessMsg(null);
    setBusyLabel("Building cut & stacked timeline in DaVinci Resolve...");
    try {
      const res = await applySilenceCuts({
        new_timeline_name: newTimelineName.trim() || null,
        timeline_fps: analysis.fps,
        kept_segments: analysis.kept_segments,
        crossfade_frames: silenceParams.crossfade_frames,
      });
      markStepDone("silence");
      setSuccessMsg(
        `Created timeline "${String(res.timeline_name ?? newTimelineName)}" with ${String(res.appended_clips ?? analysis.kept_segments.length)} stacked clips.`
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusyLabel(null);
      pollHealth();
    }
  };

  const handleCloseGaps = async () => {
    setErrorMsg(null);
    setSuccessMsg(null);
    setBusyLabel(
      `Closing empty gaps on V${closeGapsVideoTrack} + A${closeGapsAudioTrack} in-place on the active timeline...`
    );
    try {
      const res = await closeTimelineGaps({
        video_track_index: closeGapsVideoTrack,
        audio_track_index: closeGapsAudioTrack,
        ...toRangePayload(silenceRange),
      });
      if (res.already_clean) {
        setSuccessMsg(
          `Timeline "${res.timeline_name}" already has 0 gaps across ${res.clips_total} clip(s).`
        );
      } else {
        setSuccessMsg(
          `Closed ${res.gaps_found} gap(s) (${res.removed_gap_sec.toFixed(2)}s removed) and stacked ${res.stacked_clips} clip(s) in-place on "${res.timeline_name}".`
        );
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusyLabel(null);
      pollHealth();
    }
  };

  const toggleCoolCloudSrtMode = (enabled: boolean) => {
    setCoolCloudSrtMode(enabled);
    if (enabled) {
      setModelKey((prev) => (prev === "tiny" ? "tiny" : "base"));
      setSpeechClarityFilter(false);
      setEnableAiProofread(false);
    } else {
      setSpeechClarityFilter(true);
    }
  };

  const buildAccuracyParams = (): AccuracyPipelineParams => ({
    speech_clarity_filter: coolCloudSrtMode ? false : speechClarityFilter,
    topic: videoTopic.trim() || null,
    glossary: parseGlossaryText(glossaryText),
    reference_script: referenceScript.trim() || null,
    enable_ai_proofread: coolCloudSrtMode ? false : enableAiProofread,
    low_confidence_threshold: LOW_CONFIDENCE_THRESHOLD,
  });

  const handleTranscribe = async () => {
    setErrorMsg(null);
    setSuccessMsg(null);
    setIsTranscribing(true);
    setBusyLabel(
      coolCloudSrtMode
        ? `Running Cool / Cloud-SRT Mode (${modelKey} · 1-pass stitched, low M2 heat)...`
        : enableAiProofread
          ? `Running 3-Stage Accuracy Pipeline (${modelKey} + Qwen2.5-3B AI Proofread)...`
          : `Running 3-Stage Accuracy Pipeline (${modelKey} + Glossary/Script Snap)...`
    );
    try {
      const res = await transcribeCaptions({
        source_mode: sourceMode,
        file_path: sourceMode === "file" ? filePath.trim() : null,
        model_key: modelKey,
        language: language.trim() || null,
        fps,
        low_power_mode: coolCloudSrtMode,
        chunking,
        accuracy: buildAccuracyParams(),
        ...toRangePayload(captionsRange),
      });
      setWords(res.words);
      setCues(res.cues);
      setSyncStats(res.sync_stats ?? null);
      setAccuracyReport(res.accuracy_report ?? null);
      setSelectedCueIdx(0);
      const rep = res.accuracy_report;
      const fixCount = rep
        ? rep.glossary_fixes + rep.script_snap_fixes + rep.ai_proofread_fixes
        : 0;
      const fixNote = fixCount > 0 ? ` · ${fixCount} auto-fixed` : "";
      const syncNote = res.sync_stats
        ? ` · Sync ${res.sync_stats.sync_score ?? 100}% (${res.sync_stats.avg_wpm ?? 0} WPM)`
        : "";
      const stitchNote = res.single_pass_stitched
        ? ` · 1-pass stitched (${res.clips_stitched ?? 1} clips)`
        : "";
      const coolNote = res.low_power_mode ? " · Cool Mode" : "";
      setSuccessMsg(
        `Transcribed ${res.words.length} words into ${res.cues.length} cues (${res.model_key}, ${res.language})${stitchNote}${coolNote}${syncNote}${fixNote}.${res.warning ? ` Note: ${res.warning}` : ""}`
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setIsTranscribing(false);
      setBusyLabel(null);
      pollHealth();
    }
  };

  const handleProofreadNow = async () => {
    if (!words.length) return;
    setErrorMsg(null);
    setSuccessMsg(null);
    setBusyLabel(
      enableAiProofread
        ? "Running Stage 3 Local AI Proofread (Qwen2.5-3B-4bit) + Glossary/Script Snap..."
        : "Running Stage 3 Phonetic Glossary + Script Snap..."
    );
    try {
      const res = await proofreadCaptions({
        words,
        chunking,
        accuracy: buildAccuracyParams(),
      });
      setWords(res.words);
      setCues(res.cues);
      if (res.sync_stats) setSyncStats(res.sync_stats);
      setAccuracyReport(res.accuracy_report);
      const totalFixes =
        res.accuracy_report.glossary_fixes +
        res.accuracy_report.script_snap_fixes +
        res.accuracy_report.ai_proofread_fixes;
      setSuccessMsg(
        `Stage 3 complete: ${totalFixes} timestamp-locked fixes applied · ${res.accuracy_report.low_confidence_count} low-confidence words remaining.`
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusyLabel(null);
      pollHealth();
    }
  };

  const handleRechunk = async () => {
    if (!words.length) return;
    setErrorMsg(null);
    try {
      const res = await rechunkCaptions({ words, chunking });
      setCues(res.cues);
      if (res.sync_stats) setSyncStats(res.sync_stats);
      setSelectedCueIdx(0);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  };

  const handleCueTextEdit = (cueIdx: number, nextText: string) => {
    setCues((prev) =>
      prev.map((c, idx) => {
        if (idx !== cueIdx) return c;
        const tokens = nextText.trim().split(/\s+/).filter(Boolean);
        // If word count matches 1-to-1, preserve exact Whisper start_ms/end_ms timestamps!
        if (tokens.length === c.words.length) {
          const nextWords: WordTiming[] = tokens.map((tok, i) => {
            const orig = c.words[i];
            const changed = tok !== orig.text;
            return {
              ...orig,
              text: tok,
              confidence: changed ? 1.0 : orig.confidence,
              original_text: changed ? (orig.original_text ?? orig.text) : orig.original_text,
              corrected_by: changed ? "user" : orig.corrected_by,
              suggestions: changed ? [] : orig.suggestions,
            };
          });
          return { ...c, text: nextText, words: nextWords };
        }
        const span = Math.max(120, c.end_ms - c.start_ms);
        const weights = tokens.map(estimateWordWeight);
        const totalWeight = weights.reduce((acc, w) => acc + w, 0) || 1;
        let cursor = c.start_ms;
        const nextWords: WordTiming[] = tokens.map((tok, i) => {
          const startMs = Math.round(cursor);
          const dur = (span * weights[i]) / totalWeight;
          cursor += dur;
          const endMs = i === tokens.length - 1 ? c.end_ms : Math.max(startMs + 50, Math.round(cursor));
          return {
            text: tok,
            start_ms: startMs,
            end_ms: endMs,
            confidence: c.words[i]?.confidence ?? 1.0,
            corrected_by: "user",
          };
        });
        return { ...c, text: nextText, words: nextWords };
      })
    );
  };

  const handleApplySuggestion = (cueIdx: number, wordIdx: number, replacement: string) => {
    setCues((prev) =>
      prev.map((c, idx) => {
        if (idx !== cueIdx) return c;
        const nextWords = c.words.map((w, wi) =>
          wi === wordIdx
            ? {
                ...w,
                original_text: w.original_text ?? w.text,
                text: replacement,
                confidence: 1.0,
                corrected_by: "user" as const,
                suggestions: [],
              }
            : w
        );
        return { ...c, words: nextWords, text: nextWords.map((w) => w.text).join(" ") };
      })
    );
  };

  const handleUndoWordFix = (cueIdx: number, wordIdx: number) => {
    setCues((prev) =>
      prev.map((c, idx) => {
        if (idx !== cueIdx) return c;
        const nextWords = c.words.map((w, wi) =>
          wi === wordIdx && w.original_text
            ? {
                ...w,
                text: w.original_text,
                original_text: null,
                corrected_by: "none" as const,
              }
            : w
        );
        return { ...c, words: nextWords, text: nextWords.map((w) => w.text).join(" ") };
      })
    );
  };

  const handleExportSrt = () => {
    if (!cues.length) return;
    setErrorMsg(null);
    const srtContent = exportCuesToSrt(cues);
    const blob = new Blob([srtContent], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const baseName = (health?.bridge.timeline_name || analysis?.timeline_name || "SilenceCut_Captions")
      .replace(/[^a-zA-Z0-9_-]+/g, "_");
    const link = document.createElement("a");
    link.href = url;
    link.download = `${baseName}.srt`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
    setSuccessMsg(
      `Exported ${cues.length} cues to ${baseName}.srt. Fix any words in your cloud AI (keep timestamps) and click Import .srt to apply.`
    );
  };

  const handleImportSrtFile = async (file: File) => {
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      const rawText = await file.text();
      const imported = applyCorrectedSrtToCues(rawText, cues);
      setCues(imported.cues);
      setWords(imported.words);
      setSelectedCueIdx(0);
      setOnlyLowConfidenceCues(false);
      setSuccessMsg(
        `Imported "${file.name}": loaded ${imported.cues.length} cues (${imported.updatedWordCount} words updated, word-level pop-up timings preserved).`
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  };

  const SAMPLE_SELECTIVE_SRT = `1
00:00:08,200 --> 00:00:09,900
STOP DOING THIS

2
00:00:24,500 --> 00:00:26,400
10X FASTER WORKFLOW

3
00:01:12,100 --> 00:01:14,000
ZERO CLOUD COST`;

  const handleSwitchCaptionMode = (nextMode: "full_asr" | "selective_srt") => {
    setCaptionMode(nextMode);
    setErrorMsg(null);
    if (nextMode === "selective_srt") {
      setTrackIndex((prev) => (prev <= 2 ? 6 : prev));
      setStyle((s) =>
        s.preset === "hormozi_pop"
          ? {
              ...s,
              preset: "word_reveal",
              font_size: 82,
              y_percent: 72,
              pop_intensity: 1.18,
            }
          : s
      );
      setEnablePopSfx(true);
    }
  };

  const handleParseSelectiveSrt = async (rawOverride?: string) => {
    const raw = (rawOverride ?? selectiveSrtText).trim();
    if (!raw) {
      setErrorMsg("Paste selected SRT cues or upload an .srt file first.");
      return;
    }
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      const res = await parseSelectiveSrt({
        srt_text: raw,
        sync_offset_ms: chunking.sync_offset_ms,
      });
      setCues(res.cues);
      setWords(res.words);
      setSyncStats(null);
      setAccuracyReport(null);
      setSelectiveSrtWarnings(res.warnings || []);
      setSelectedCueIdx(0);
      setOnlyLowConfidenceCues(false);
      setSuccessMsg(
        `Parsed ${res.total_cues} selective pop cue(s) (${res.total_words} words · ${fmtSec(
          res.span_start_ms / 1000
        )} → ${fmtSec(res.span_end_ms / 1000)}) with character-weighted word-pop timing.`
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  };

  const handleSelectiveSrtFile = async (file: File) => {
    try {
      const rawText = await file.text();
      setSelectiveSrtText(rawText);
      await handleParseSelectiveSrt(rawText);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    }
  };

  const handlePreviewPopSfx = () => {
    const url = `/api/captions/sfx-preview/${encodeURIComponent(sfxStyle)}?volume_db=${encodeURIComponent(
      String(sfxVolumeDb)
    )}&t=${Date.now()}`;
    const audio = new Audio(url);
    void audio.play().catch((err) => {
      setErrorMsg(err instanceof Error ? err.message : "Could not play Pop SFX preview.");
    });
  };

  const handleDeleteCue = (cueIdx: number) => {
    setCues((prev) => {
      const filtered = prev
        .filter((_, idx) => idx !== cueIdx)
        .map((c, idx) => ({ ...c, index: idx }));
      setWords(filtered.flatMap((c) => c.words));
      setSelectedCueIdx((cur) => Math.max(0, Math.min(cur, filtered.length - 1)));
      return filtered;
    });
  };

  const handleApplyCaptions = async () => {
    if (!cues.length) return;
    setErrorMsg(null);
    setSuccessMsg(null);
    const sfxNote = enablePopSfx ? ` + Pop SFX on A${sfxTrackIndex}` : "";
    setBusyLabel(`Placing ${cues.length} OGraf pop-up captions onto Track V${trackIndex}${sfxNote}...`);
    try {
      const res = await applyCaptions({
        cues,
        style,
        track_index: trackIndex,
        timeline_fps: fps,
        enable_pop_sfx: enablePopSfx,
        sfx_track_index: sfxTrackIndex,
        sfx_style: sfxStyle,
        sfx_volume_db: sfxVolumeDb,
        ...toRangePayload(captionsRange),
      });
      markStepDone("captions");
      const sfxPlaced = Number(res.placed_sfx_clips ?? 0);
      const sfxSummary =
        enablePopSfx && sfxPlaced > 0
          ? ` + ${sfxPlaced} Pop SFX (${String(res.sfx_style ?? sfxStyle)}) on A${String(
              res.sfx_track_index ?? sfxTrackIndex
            )}`
          : res.sfx_warning
            ? ` (${String(res.sfx_warning)})`
            : "";
      setSuccessMsg(
        `Placed ${String(res.placed_cues ?? cues.length)} OGraf captions on V${String(
          res.track_index ?? trackIndex
        )}${sfxSummary} (${String(res.timeline_name ?? "active timeline")}).`
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    } finally {
      setBusyLabel(null);
      pollHealth();
    }
  };

  const applyPreset = (preset: CaptionPreset) => {
    if (preset === "word_reveal") {
      setStyle((s) => ({
        ...s,
        preset,
        font_size: 82,
        base_color: "#ffffff",
        highlight_color: "#ffe600",
        stroke_color: "#000000",
        stroke_width: 5,
        box_enabled: false,
        y_percent: 72,
        pop_intensity: 1.18,
        uppercase: true,
      }));
    } else if (preset === "center_punch") {
      setStyle((s) => ({
        ...s,
        preset,
        font_size: 100,
        base_color: "#ffffff",
        highlight_color: "#ffe600",
        stroke_color: "#000000",
        stroke_width: 6,
        box_enabled: false,
        y_percent: 50,
        pop_intensity: 1.24,
        uppercase: true,
      }));
    } else if (preset === "hormozi_pop") {
      setStyle((s) => ({
        ...s,
        preset,
        font_size: 76,
        base_color: "#ffffff",
        highlight_color: "#ffe600",
        stroke_color: "#000000",
        stroke_width: 5,
        box_enabled: false,
        y_percent: 76,
        pop_intensity: 1.14,
        uppercase: true,
      }));
    } else if (preset === "clean_box") {
      setStyle((s) => ({
        ...s,
        preset,
        font_size: 64,
        base_color: "#f8fafc",
        highlight_color: "#38bdf8",
        stroke_width: 0,
        box_enabled: true,
        box_color: "#0f172a",
        y_percent: 78,
        pop_intensity: 1.1,
        uppercase: false,
      }));
    } else {
      setStyle((s) => ({
        ...s,
        preset,
        font_size: 74,
        base_color: "#ffffff",
        highlight_color: "#34d399",
        stroke_width: 2,
        box_enabled: false,
        y_percent: 76,
        pop_intensity: 1.12,
        uppercase: true,
      }));
    }
  };

  const bridgeConnected = Boolean(health?.bridge.connected);
  const activeCue = cues[selectedCueIdx] ?? null;

  return (
    <div className="flex min-h-screen flex-col bg-zinc-950 text-zinc-100">
      {/* Header */}
      <header className="sticky top-0 z-20 border-b border-zinc-800/80 bg-zinc-950/90 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-5 py-3.5">
          <div className="flex items-center gap-3">
            <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-amber-500/15 text-amber-400 ring-1 ring-amber-400/30">
              <Scissors className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-base font-semibold tracking-tight text-white">SilenceCut</h1>
              <p className="text-xs text-zinc-400">
                Local Apple Silicon Studio for DaVinci Resolve Free
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <div
              className={`flex items-center gap-2 rounded-full border px-3 py-1 text-xs font-medium ${
                bridgeConnected
                  ? "border-emerald-500/30 bg-emerald-500/10 text-emerald-300"
                  : "border-amber-500/30 bg-amber-500/10 text-amber-300"
              }`}
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  bridgeConnected ? "bg-emerald-400" : "animate-pulse bg-amber-400"
                }`}
              />
              {bridgeConnected
                ? `Resolve ${health?.bridge.version || "21.2"} · ${health?.bridge.timeline_name || "Connected"}`
                : "Waiting for Workspace → Scripts → SilenceCut"}
            </div>
            <button
              type="button"
              onClick={() => setShowWorkflowsView((prev) => !prev)}
              title="Open Custom Workflows Studio (permanent multi-feature automations)"
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-semibold transition ${
                showWorkflowsView || captureSession
                  ? "border-amber-400 bg-amber-500 text-zinc-950 shadow-[0_0_16px_rgba(245,158,11,0.28)]"
                  : "border-amber-500/40 bg-amber-500/12 text-amber-200 hover:bg-amber-500/20"
              }`}
            >
              <Workflow className="h-3.5 w-3.5" />
              Workflows
              <span
                className={`rounded-full px-1.5 py-0.2 font-mono text-[10px] ${
                  showWorkflowsView || captureSession
                    ? "bg-zinc-950/20 text-zinc-950"
                    : "bg-amber-500/20 text-amber-300"
                }`}
              >
                {workflows.length}
              </span>
            </button>
            <button
              type="button"
              onClick={() => setShowCleanModal(true)}
              title="Clean Resolve timelines, Media Pool, cache, and SilenceCut project files"
              className="inline-flex items-center gap-1.5 rounded-lg border border-red-500/35 bg-red-500/10 px-2.5 py-1.5 text-xs font-medium text-red-300 transition hover:bg-red-500/20 hover:text-red-200"
            >
              <Trash2 className="h-3.5 w-3.5" />
              Clean Project
            </button>
            <button
              type="button"
              onClick={pollHealth}
              title="Refresh Resolve bridge status"
              className="rounded-lg border border-zinc-800 bg-zinc-900 p-2 text-zinc-400 hover:bg-zinc-800 hover:text-zinc-200"
            >
              <RefreshCw className="h-3.5 w-3.5" />
            </button>
            {/* Top-Corner Version Badge (Green = UI & Backend synced, Yellow = Backend needs restart) */}
            <div className="relative">
              <button
                type="button"
                onClick={() => setShowVersionInfo((prev) => !prev)}
                title={`SilenceCut v${versionMeta.version} (${versionMeta.updated_at}) — ${versionMeta.summary}`}
                className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 font-mono text-xs font-semibold transition ${
                  health?.version === versionMeta.version
                    ? "border-emerald-400/45 bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/25"
                    : "border-amber-400/50 bg-amber-500/15 text-amber-300 hover:bg-amber-500/25"
                }`}
              >
                <span
                  className={`h-2 w-2 rounded-full ${
                    health?.version === versionMeta.version
                      ? "bg-emerald-400"
                      : "animate-pulse bg-amber-400"
                  }`}
                />
                v{versionMeta.version}
              </button>
              {showVersionInfo && (
                <div className="absolute right-0 top-10 z-30 w-72 rounded-xl border border-zinc-800 bg-zinc-950/95 p-3 text-xs shadow-2xl backdrop-blur">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-mono font-semibold text-white">
                      SilenceCut v{versionMeta.version}
                    </span>
                    <span className="text-[11px] text-zinc-400">{versionMeta.updated_at}</span>
                  </div>
                  <p className="mt-1.5 text-[11px] leading-relaxed text-zinc-300">
                    {versionMeta.summary}
                  </p>
                  <div className="mt-2 flex items-center justify-between border-t border-zinc-800 pt-2 text-[11px]">
                    <span className="text-zinc-400">Backend API</span>
                    <span
                      className={`font-mono font-semibold ${
                        health?.version === versionMeta.version
                          ? "text-emerald-400"
                          : "text-amber-300"
                      }`}
                    >
                      {health
                        ? health.version === versionMeta.version
                          ? `v${health.version} (Synced)`
                          : `v${health.version} (Restart needed)`
                        : "Connecting..."}
                    </span>
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      </header>

      {/* Main Content */}
      <WorkflowCaptureProvider captureSession={captureSession} pausedRun={pausedRun}>
        <WorkflowReaderBridge readerRef={readFeatureConfigRef} />
        <WorkflowStepBinder
          featureId="silence"
          binding={{
            getConfig: () => ({
              silence_params: silenceParams,
              silence_range: silenceRange,
              preserve_outside_range: preserveOutsideRange,
              close_gaps_video_track: closeGapsVideoTrack,
              close_gaps_audio_track: closeGapsAudioTrack,
              new_timeline_name: newTimelineName,
            }),
            loadConfig: (cfg) => {
              if (cfg.silence_params && typeof cfg.silence_params === "object") {
                setSilenceParams({ ...SHORTS_TIGHT_PARAMS, ...(cfg.silence_params as Partial<SilenceParams>) });
              }
              if (cfg.silence_range && typeof cfg.silence_range === "object") {
                setSilenceRange({ ...DEFAULT_MARK_IN_OUT, ...(cfg.silence_range as Partial<MarkInOutState>) });
              }
              if (typeof cfg.preserve_outside_range === "boolean") {
                setPreserveOutsideRange(cfg.preserve_outside_range);
              }
              if (typeof cfg.close_gaps_video_track === "number") {
                setCloseGapsVideoTrack(cfg.close_gaps_video_track);
              }
              if (typeof cfg.close_gaps_audio_track === "number") {
                setCloseGapsAudioTrack(cfg.close_gaps_audio_track);
              }
              if (typeof cfg.new_timeline_name === "string") {
                setNewTimelineName(cfg.new_timeline_name);
              }
            },
            getSummary: () =>
              `Silence · ${silenceParams.mode} · ${silenceParams.preset} · ${silenceParams.min_silence_ms}ms`,
            getTrackIndex: () => closeGapsVideoTrack,
          }}
        />
        <WorkflowStepBinder
          featureId="captions"
          binding={{
            getConfig: () => ({
              caption_mode: captionMode,
              cool_cloud_srt_mode: coolCloudSrtMode,
              model_key: modelKey,
              language,
              chunking,
              style,
              speech_clarity_filter: speechClarityFilter,
              video_topic: videoTopic,
              glossary_text: glossaryText,
              enable_ai_proofread: enableAiProofread,
              track_index: trackIndex,
              captions_range: captionsRange,
              enable_pop_sfx: enablePopSfx,
              sfx_track_index: sfxTrackIndex,
              sfx_style: sfxStyle,
              sfx_volume_db: sfxVolumeDb,
            }),
            loadConfig: (cfg) => {
              if (cfg.caption_mode === "full_asr" || cfg.caption_mode === "selective_srt") {
                setCaptionMode(cfg.caption_mode);
              }
              if (typeof cfg.cool_cloud_srt_mode === "boolean") setCoolCloudSrtMode(cfg.cool_cloud_srt_mode);
              if (typeof cfg.model_key === "string") setModelKey(cfg.model_key as WhisperModelKey);
              if (typeof cfg.language === "string") setLanguage(cfg.language);
              if (cfg.chunking && typeof cfg.chunking === "object") {
                setChunking({ ...DEFAULT_CHUNKING, ...(cfg.chunking as Partial<ChunkingParams>) });
              }
              if (cfg.style && typeof cfg.style === "object") {
                setStyle({ ...DEFAULT_STYLE, ...(cfg.style as Partial<CaptionStyle>) });
              }
              if (typeof cfg.speech_clarity_filter === "boolean") setSpeechClarityFilter(cfg.speech_clarity_filter);
              if (typeof cfg.video_topic === "string") setVideoTopic(cfg.video_topic);
              if (typeof cfg.glossary_text === "string") setGlossaryText(cfg.glossary_text);
              if (typeof cfg.enable_ai_proofread === "boolean") setEnableAiProofread(cfg.enable_ai_proofread);
              if (typeof cfg.track_index === "number") setTrackIndex(cfg.track_index);
              if (cfg.captions_range && typeof cfg.captions_range === "object") {
                setCaptionsRange({ ...DEFAULT_MARK_IN_OUT, ...(cfg.captions_range as Partial<MarkInOutState>) });
              }
              if (typeof cfg.enable_pop_sfx === "boolean") setEnablePopSfx(cfg.enable_pop_sfx);
              if (typeof cfg.sfx_track_index === "number") setSfxTrackIndex(cfg.sfx_track_index);
              if (typeof cfg.sfx_style === "string") setSfxStyle(cfg.sfx_style as CaptionSfxStyle);
              if (typeof cfg.sfx_volume_db === "number") setSfxVolumeDb(cfg.sfx_volume_db);
            },
            getSummary: () =>
              `Captions · ${captionMode === "selective_srt" ? "Selective SRT" : modelKey} · ${style.preset} · V${trackIndex}`,
            getTrackIndex: () => trackIndex,
          }}
        />
        <main className="mx-auto w-full max-w-7xl flex-1 space-y-5 px-5 py-5">
          {/* Stepped Workflow Order (1 → 20) + Source Selector */}
          {!showWorkflowsView && (
            <WorkflowStepper
              activeTab={tab}
              onSelectTab={handleSelectTabFromStepper}
              completedTabs={completedTabs}
              onToggleCompleted={handleToggleStepCompleted}
              onCompleteAndNext={handleCompleteAndNext}
              onResetProgress={handleResetWorkflow}
              sourceMode={sourceMode}
              onSourceModeChange={setSourceMode}
              filePath={filePath}
              onFilePathChange={setFilePath}
              projectName={health?.bridge.project_name}
            />
          )}

          {/* Outdated Backend Guard */}
          {health && health.version !== versionMeta.version && (
            <div className="flex items-center gap-2.5 rounded-xl border border-amber-500/40 bg-amber-500/15 px-4 py-3 text-sm text-amber-200">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              Backend is still running v{health.version} while the UI is on v{versionMeta.version}.
              Restart the SilenceCut backend process to activate the latest changes.
            </div>
          )}

          {/* Alerts */}
          {busyLabel && (
            <div className="relative overflow-hidden rounded-xl border border-amber-500/35 bg-amber-500/10 px-4 py-3 text-sm text-amber-200">
              <div className="pointer-events-none absolute inset-0 bg-gradient-to-r from-transparent via-amber-400/15 to-transparent animate-shimmer" />
              <div className="relative flex items-center gap-2.5">
                <Activity className="h-4 w-4 animate-spin text-amber-400" />
                <span>{busyLabel}</span>
              </div>
            </div>
          )}
          {errorMsg && (
            <div className="flex items-center gap-2.5 rounded-xl border border-red-500/30 bg-red-500/10 px-4 py-3 text-sm text-red-200">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              {errorMsg}
            </div>
          )}
          {successMsg && (
            <div className="animate-card-reveal flex items-center gap-2.5 rounded-xl border border-emerald-500/30 bg-emerald-500/10 px-4 py-3 text-sm text-emerald-200">
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              {successMsg}
            </div>
          )}

          {showWorkflowsView ? (
            <WorkflowsPanel
              workflows={workflows}
              catalog={workflowCatalog}
              selectedWorkflowId={selectedWorkflowId}
              onSelectWorkflowId={setSelectedWorkflowId}
              onRefreshWorkflows={refreshWorkflows}
              onConfigureStepInFeature={handleConfigureStepInFeature}
              onPausedAtInteractiveStep={handlePausedAtInteractiveStep}
              onClose={() => setShowWorkflowsView(false)}
              bridgeConnected={bridgeConnected}
              fps={fps}
              busyLabel={busyLabel}
              onBusyChange={setBusyLabel}
              onError={setErrorMsg}
              onSuccess={setSuccessMsg}
            />
          ) : (
            <>
              <FeatureConnectionBar
                featureId={tab}
                featureTitle={
                  workflowCatalog.find((c) => c.feature_id === tab)?.title ||
                  WORKFLOW_STEPS.find((s) => s.id === tab)?.title ||
                  tab
                }
                workflows={workflows}
                captureSession={captureSession}
                pausedRun={pausedRun}
                onStartCaptureForWorkflow={handleStartCaptureForWorkflow}
                onCreateWorkflowAndCapture={handleCreateWorkflowAndCapture}
                onChangeCaptureRangeMode={(mode) =>
                  setCaptureSession((prev) => (prev ? { ...prev, stepRangeMode: mode } : null))
                }
                onSaveStepToWorkflow={handleSaveStepToWorkflow}
                onCancelCapture={() => setCaptureSession(null)}
                onResumePausedWorkflow={handleResumePausedWorkflow}
                onDismissPausedWorkflow={() => setPausedRun(null)}
                saving={savingWorkflowStep}
              />

        {/* TAB 1: SILENCE REMOVAL */}
        {tab === "silence" && (
          <div className="space-y-4">
          <MarkInOutRangeBar
            value={silenceRange}
            onChange={setSilenceRange}
            label="Silence Removal & Close Gaps Scope"
            hint="Full Track analyzes the entire timeline. Toggle Mark In / Out to cut silence inside a single selected clip range."
            showPreserveOutsideToggle
            preserveOutsideRange={preserveOutsideRange}
            onPreserveOutsideChange={setPreserveOutsideRange}
          />
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            {/* Controls Column */}
            <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-4">
              {/* Dual Engine Mode Selector */}
              <div className="space-y-2">
                <h2 className="text-sm font-semibold text-white">Silence Engine Mode</h2>
                <div className="grid grid-cols-2 gap-2">
                  {(
                    [
                      {
                        key: "vad_fast" as SilenceMode,
                        title: "Fast VAD+",
                        sub: "Instant · Breath Killer",
                        icon: <Zap className="h-3.5 w-3.5" />,
                      },
                      {
                        key: "shorts_ai" as SilenceMode,
                        title: "Shorts AI",
                        sub: "Word + Emotion Beats",
                        icon: <Brain className="h-3.5 w-3.5" />,
                      },
                    ]
                  ).map((m) => (
                    <button
                      key={m.key}
                      type="button"
                      onClick={() => setSilenceParams((p) => ({ ...p, mode: m.key }))}
                      className={`flex flex-col items-start gap-0.5 rounded-xl border p-2.5 text-left transition ${
                        silenceParams.mode === m.key
                          ? m.key === "shorts_ai"
                            ? "border-purple-400/70 bg-purple-500/15 text-purple-100"
                            : "border-amber-400/70 bg-amber-500/15 text-amber-100"
                          : "border-zinc-800 bg-zinc-950/70 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                      }`}
                    >
                      <span className="inline-flex items-center gap-1.5 text-xs font-semibold">
                        {m.icon}
                        {m.title}
                      </span>
                      <span className="text-[10px] opacity-80">{m.sub}</span>
                    </button>
                  ))}
                </div>
              </div>

              {/* One-Click Pacing Presets */}
              <div className="space-y-1.5">
                <div className="text-xs font-medium text-zinc-400">Pacing Preset</div>
                <div className="grid grid-cols-3 gap-1.5 text-[11px]">
                  {(
                    [
                      ["shorts_tight", "Shorts Tight"],
                      ["balanced", "Balanced"],
                      ["podcast", "Podcast"],
                    ] as Array<[SilencePreset, string]>
                  ).map(([key, label]) => (
                    <button
                      key={key}
                      type="button"
                      onClick={() => applySilencePreset(key)}
                      className={`rounded-lg border px-2 py-1.5 font-medium transition ${
                        silenceParams.preset === key
                          ? "border-amber-400 bg-amber-500/15 text-amber-300"
                          : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200"
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>
              </div>

              {/* Sliders */}
              <div className="space-y-3 border-t border-zinc-800/80 pt-3">
                <label className="block space-y-1 text-xs">
                  <div className="flex justify-between text-zinc-300">
                    <span>Min Silence Cut</span>
                    <span className="font-mono text-amber-400">
                      {silenceParams.min_silence_ms} ms
                    </span>
                  </div>
                  <input
                    type="range"
                    min={80}
                    max={1000}
                    step={20}
                    value={silenceParams.min_silence_ms}
                    onChange={(e) =>
                      setSilenceParams((p) => ({
                        ...p,
                        preset: "custom",
                        min_silence_ms: Number(e.target.value),
                      }))
                    }
                    className="w-full"
                  />
                </label>

                <div className="grid grid-cols-2 gap-3">
                  <label className="block space-y-1 text-xs">
                    <div className="flex justify-between text-zinc-300">
                      <span>Pad Before</span>
                      <span className="font-mono text-amber-400">
                        {silenceParams.margin_before_ms}ms
                      </span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={250}
                      step={5}
                      value={silenceParams.margin_before_ms}
                      onChange={(e) =>
                        setSilenceParams((p) => ({
                          ...p,
                          preset: "custom",
                          margin_before_ms: Number(e.target.value),
                        }))
                      }
                      className="w-full"
                    />
                  </label>

                  <label className="block space-y-1 text-xs">
                    <div className="flex justify-between text-zinc-300">
                      <span>Pad After</span>
                      <span className="font-mono text-amber-400">
                        {silenceParams.margin_after_ms}ms
                      </span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={250}
                      step={5}
                      value={silenceParams.margin_after_ms}
                      onChange={(e) =>
                        setSilenceParams((p) => ({
                          ...p,
                          preset: "custom",
                          margin_after_ms: Number(e.target.value),
                        }))
                      }
                      className="w-full"
                    />
                  </label>
                </div>

                {silenceParams.preserve_emotional_beats && (
                  <label className="block space-y-1 text-xs">
                    <div className="flex justify-between text-purple-300">
                      <span className="inline-flex items-center gap-1">
                        <HeartPulse className="h-3.5 w-3.5" /> Emotional Beat Length
                      </span>
                      <span className="font-mono text-purple-300">
                        {silenceParams.emotional_beat_ms} ms
                      </span>
                    </div>
                    <input
                      type="range"
                      min={150}
                      max={500}
                      step={10}
                      value={silenceParams.emotional_beat_ms}
                      onChange={(e) =>
                        setSilenceParams((p) => ({
                          ...p,
                          emotional_beat_ms: Number(e.target.value),
                        }))
                      }
                      className="w-full"
                    />
                  </label>
                )}

                <label className="block space-y-1 text-xs">
                  <div className="flex justify-between text-zinc-300">
                    <span>Silero VAD Sensitivity</span>
                    <span className="font-mono text-amber-400">
                      {silenceParams.vad_threshold.toFixed(2)}
                    </span>
                  </div>
                  <input
                    type="range"
                    min={0.2}
                    max={0.85}
                    step={0.05}
                    value={silenceParams.vad_threshold}
                    onChange={(e) =>
                      setSilenceParams((p) => ({
                        ...p,
                        preset: "custom",
                        vad_threshold: Number(e.target.value),
                      }))
                    }
                    className="w-full"
                  />
                </label>

                {!silenceParams.auto_noise_floor && (
                  <label className="block space-y-1 text-xs">
                    <div className="flex justify-between text-zinc-300">
                      <span>Manual Noise Floor</span>
                      <span className="font-mono text-amber-400">
                        {silenceParams.noise_floor_db} dBFS
                      </span>
                    </div>
                    <input
                      type="range"
                      min={-60}
                      max={-15}
                      step={1}
                      value={silenceParams.noise_floor_db}
                      onChange={(e) =>
                        setSilenceParams((p) => ({
                          ...p,
                          preset: "custom",
                          noise_floor_db: Number(e.target.value),
                        }))
                      }
                      className="w-full"
                    />
                  </label>
                )}
              </div>

              {/* Smart Toggles */}
              <div className="space-y-2 border-t border-zinc-800/80 pt-3 text-xs text-zinc-300">
                <label className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={silenceParams.preserve_emotional_beats}
                    onChange={(e) =>
                      setSilenceParams((p) => ({
                        ...p,
                        preserve_emotional_beats: e.target.checked,
                      }))
                    }
                    className="rounded border-zinc-700 bg-zinc-950"
                  />
                  Keep emotional beats (compress to {silenceParams.emotional_beat_ms}ms)
                </label>
                <label className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={silenceParams.suppress_breaths}
                    onChange={(e) =>
                      setSilenceParams((p) => ({ ...p, suppress_breaths: e.target.checked }))
                    }
                    className="rounded border-zinc-700 bg-zinc-950"
                  />
                  Kill inhales &amp; breaths inside 0.5s–1s pauses
                </label>
                {silenceParams.mode === "shorts_ai" && (
                  <label className="flex items-center gap-2">
                    <input
                      type="checkbox"
                      checked={silenceParams.remove_fillers}
                      onChange={(e) =>
                        setSilenceParams((p) => ({ ...p, remove_fillers: e.target.checked }))
                      }
                      className="rounded border-zinc-700 bg-zinc-950"
                    />
                    Strip filler words (&ldquo;uh&rdquo;, &ldquo;um&rdquo;, &ldquo;hmm&rdquo;)
                  </label>
                )}
                <label className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={silenceParams.auto_noise_floor}
                    onChange={(e) =>
                      setSilenceParams((p) => ({ ...p, auto_noise_floor: e.target.checked }))
                    }
                    className="rounded border-zinc-700 bg-zinc-950"
                  />
                  Auto VAD-guided room noise floor
                </label>
              </div>

              <button
                type="button"
                disabled={Boolean(busyLabel)}
                onClick={handleAnalyzeSilence}
                className={`flex w-full items-center justify-center gap-2 rounded-lg px-4 py-2.5 text-sm font-semibold transition disabled:opacity-50 ${
                  silenceParams.mode === "shorts_ai"
                    ? "bg-gradient-to-r from-amber-500 to-purple-500 text-white hover:brightness-110"
                    : "bg-amber-500 text-zinc-950 hover:bg-amber-400"
                }`}
              >
                <Wand2 className={`h-4 w-4 ${isAnalyzingSilence ? "animate-spin" : ""}`} />
                {silenceParams.mode === "shorts_ai"
                  ? "Analyze with Shorts AI"
                  : "Analyze with Fast VAD+"}
              </button>
            </section>

            {/* Visualization, Emotion Card & Apply Column */}
            <section className="space-y-4 lg:col-span-8">
              <WaveformViewer
                peaks={analysis?.waveform_peaks ?? []}
                durationSec={analysis?.duration_sec ?? 0}
                keptSegments={analysis?.kept_segments ?? []}
                pauseDecisions={analysis?.pause_decisions ?? []}
                isAnalyzing={isAnalyzingSilence}
                analyzingStage={analyzingStage}
                focusedPauseIndex={focusedPauseIndex}
                onSelectPause={setFocusedPauseIndex}
              />

              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
                  <div className="text-xs text-zinc-400">Original</div>
                  <div className="mt-1 font-mono text-lg font-semibold text-white">
                    {analysis ? fmtSec(analysis.duration_sec) : "--:--"}
                  </div>
                </div>
                <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
                  <div className="text-xs text-zinc-400">Kept Speech</div>
                  <div className="mt-1 font-mono text-lg font-semibold text-emerald-400">
                    {analysis ? fmtSec(analysis.kept_duration_sec) : "--:--"}
                  </div>
                </div>
                <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-3">
                  <div className="text-xs text-zinc-400">Cut Dead Air</div>
                  <div className="mt-1 font-mono text-lg font-semibold text-red-400">
                    {analysis
                      ? `${(analysis.removed_silence_sec ?? 0).toFixed(1)}s (${savedPercent}%)`
                      : "--"}
                  </div>
                </div>
                <div className="rounded-xl border border-purple-500/25 bg-purple-500/5 p-3">
                  <div className="text-xs text-purple-300">Emotion Beats</div>
                  <div className="mt-1 font-mono text-lg font-semibold text-purple-300">
                    {analysis ? (analysis.emotional_beats_count ?? 0) : 0}
                  </div>
                </div>
              </div>

              <SilenceEmotionCard
                analysis={analysis}
                isAnalyzing={isAnalyzingSilence}
                focusedPauseIndex={focusedPauseIndex}
                onSelectPause={setFocusedPauseIndex}
              />

              <div className="flex flex-wrap items-center gap-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
                <div className="min-w-52 flex-1">
                  <label className="mb-1 block text-xs text-zinc-400">
                    New Non-Destructive Timeline Name
                  </label>
                  <input
                    type="text"
                    value={newTimelineName}
                    onChange={(e) => setNewTimelineName(e.target.value)}
                    placeholder="Timeline 1_SilenceCut"
                    className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm text-white"
                  />
                </div>
                <button
                  type="button"
                  disabled={!analysis || !analysis.kept_segments.length || Boolean(busyLabel)}
                  onClick={handleApplySilence}
                  className="mt-5 inline-flex items-center gap-2 rounded-lg bg-emerald-500 px-5 py-2.5 text-sm font-semibold text-zinc-950 hover:bg-emerald-400 disabled:opacity-40"
                >
                  <Scissors className="h-4 w-4" />
                  Apply Cut &amp; Stack to Resolve
                </button>
              </div>

              {/* In-Place Gap Closer after manual take deletions (V + linked A) */}
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-sky-500/30 bg-sky-500/5 p-4">
                <div className="min-w-52 flex-1">
                  <div className="text-xs font-semibold text-sky-200">
                    Close Gaps &amp; Stack Clips (Same Timeline · V{closeGapsVideoTrack} + A{closeGapsAudioTrack})
                  </div>
                  <p className="mt-0.5 text-[11px] text-zinc-400">
                    Deleted repeated or bad takes manually? Close empty spaces on the chosen track
                    {silenceRange.useMarkInOut ? " inside Mark In / Out" : ""} in-place.
                  </p>
                </div>
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <label className="flex items-center gap-1 text-zinc-400">
                    V:
                    <select
                      value={closeGapsVideoTrack}
                      onChange={(e) => setCloseGapsVideoTrack(Number(e.target.value))}
                      className="rounded border border-zinc-700 bg-zinc-950 px-1.5 py-1 text-zinc-200"
                    >
                      {[1, 2, 3, 4, 5, 6].map((n) => (
                        <option key={n} value={n}>V{n}</option>
                      ))}
                    </select>
                  </label>
                  <label className="flex items-center gap-1 text-zinc-400">
                    A:
                    <select
                      value={closeGapsAudioTrack}
                      onChange={(e) => setCloseGapsAudioTrack(Number(e.target.value))}
                      className="rounded border border-zinc-700 bg-zinc-950 px-1.5 py-1 text-zinc-200"
                    >
                      {[1, 2, 3, 4, 5, 6].map((n) => (
                        <option key={n} value={n}>A{n}</option>
                      ))}
                    </select>
                  </label>
                  <button
                    type="button"
                    disabled={!bridgeConnected || Boolean(busyLabel)}
                    onClick={handleCloseGaps}
                    className="inline-flex items-center gap-2 rounded-lg border border-sky-400/50 bg-sky-500/15 px-4 py-2 text-xs font-semibold text-sky-200 transition hover:bg-sky-500/25 disabled:opacity-40"
                  >
                    <Zap className="h-3.5 w-3.5" />
                    Close Gaps &amp; Stack Now
                  </button>
                </div>
              </div>
            </section>
          </div>
          </div>
        )}

        {/* TAB 2: SPEED & PACING (NATIVE OTIO 1.0x / 1.25x / 1.5x) */}
        {tab === "speed" && (
          <SpeedPacingPanel
            resolveConnected={bridgeConnected}
            onApplied={() => markStepDone("speed")}
          />
        )}

        {/* TAB 3: POP-UP CAPTIONS */}
        {tab === "captions" && (
          <div className="space-y-4">
            <MarkInOutRangeBar
              value={captionsRange}
              onChange={setCaptionsRange}
              label="Captions Timeline Range Scope"
              hint="Full Track transcribes & places all captions. Toggle Mark In / Out to transcribe & place only inside your selected range (absolute timeline timestamps preserved)."
            />
            {/* Caption Workflow Mode Switcher */}
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-zinc-800 bg-zinc-900/50 p-3">
              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => handleSwitchCaptionMode("full_asr")}
                  className={`inline-flex items-center gap-2 rounded-lg border px-3.5 py-2 text-xs font-semibold transition ${
                    captionMode === "full_asr"
                      ? "border-amber-400/70 bg-amber-500/15 text-amber-200"
                      : "border-zinc-800 bg-zinc-950/70 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                  }`}
                >
                  <Sparkles className="h-3.5 w-3.5" />
                  Full Video (Whisper ASR)
                </button>
                <button
                  type="button"
                  onClick={() => handleSwitchCaptionMode("selective_srt")}
                  className={`inline-flex items-center gap-2 rounded-lg border px-3.5 py-2 text-xs font-semibold transition ${
                    captionMode === "selective_srt"
                      ? "border-purple-400/70 bg-purple-500/15 text-purple-200 shadow-[0_0_16px_rgba(168,85,247,0.16)]"
                      : "border-zinc-800 bg-zinc-950/70 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                  }`}
                >
                  <Zap className="h-3.5 w-3.5" />
                  Selective Pop SRT (Claude / Custom)
                </button>
              </div>
              <span className="text-[11px] text-zinc-400">
                {captionMode === "selective_srt"
                  ? "Drop or paste selected .srt lines → instant word-pop captions on V5–V12 + optional Pop SFX"
                  : "Local Apple Silicon Whisper transcription + 3-stage accuracy proofreading"}
              </span>
            </div>

            <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
            {/* ASR / Selective SRT & Style Controls */}
            <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-4">
              {captionMode === "selective_srt" ? (
                <div className="space-y-3">
                  <div className="flex items-center justify-between">
                    <h2 className="text-sm font-semibold text-white">Selective Pop SRT</h2>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectiveSrtText(SAMPLE_SELECTIVE_SRT);
                        void handleParseSelectiveSrt(SAMPLE_SELECTIVE_SRT);
                      }}
                      className="rounded-md border border-zinc-700 bg-zinc-950 px-2 py-0.5 text-[10px] font-medium text-zinc-300 hover:border-purple-400/60 hover:text-purple-200"
                    >
                      Load Sample SRT
                    </button>
                  </div>

                  {/* File Upload Dropzone */}
                  <div
                    onDragOver={(e) => e.preventDefault()}
                    onDrop={(e) => {
                      e.preventDefault();
                      const f = e.dataTransfer.files?.[0];
                      if (f) void handleSelectiveSrtFile(f);
                    }}
                    onClick={() => selectiveSrtFileRef.current?.click()}
                    className="flex cursor-pointer flex-col items-center justify-center gap-1.5 rounded-xl border border-dashed border-purple-500/40 bg-purple-500/5 px-3 py-4 text-center transition hover:border-purple-400 hover:bg-purple-500/10"
                  >
                    <Upload className="h-4 w-4 text-purple-300" />
                    <span className="text-xs font-medium text-purple-200">
                      Drop your selected .srt file or click to browse
                    </span>
                    <span className="text-[10px] text-zinc-400">
                      Only the cues inside your .srt are placed — empty gaps stay untouched
                    </span>
                    <input
                      ref={selectiveSrtFileRef}
                      type="file"
                      accept=".srt,text/plain"
                      className="hidden"
                      onChange={(e) => {
                        const f = e.target.files?.[0];
                        if (f) void handleSelectiveSrtFile(f);
                        e.target.value = "";
                      }}
                    />
                  </div>

                  {/* Direct Paste Textbox */}
                  <label className="block space-y-1 text-xs">
                    <span className="text-zinc-300">
                      Or paste selected SRT cues directly (Claude markdown fences OK):
                    </span>
                    <textarea
                      rows={6}
                      value={selectiveSrtText}
                      onChange={(e) => setSelectiveSrtText(e.target.value)}
                      placeholder={"1\n00:00:12,400 --> 00:00:14,200\nSTOP DOING THIS\n\n2\n00:01:05,000 --> 00:01:06,800\n10X FASTER WORKFLOW"}
                      className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-2 font-mono text-[11px] text-zinc-200 placeholder:text-zinc-600 focus:border-purple-400 focus:outline-none"
                    />
                  </label>

                  {/* Timing Shift Slider */}
                  <label className="block space-y-1 text-xs">
                    <div className="flex justify-between text-zinc-300">
                      <span>Timeline Sync Offset</span>
                      <span className="font-mono text-purple-300">
                        {chunking.sync_offset_ms > 0
                          ? `+${chunking.sync_offset_ms} ms`
                          : `${chunking.sync_offset_ms} ms`}
                      </span>
                    </div>
                    <input
                      type="range"
                      min={-250}
                      max={250}
                      step={10}
                      value={chunking.sync_offset_ms}
                      onChange={(e) =>
                        setChunking((c) => ({ ...c, sync_offset_ms: Number(e.target.value) }))
                      }
                      className="w-full"
                    />
                  </label>

                  <button
                    type="button"
                    disabled={!selectiveSrtText.trim() || Boolean(busyLabel)}
                    onClick={() => void handleParseSelectiveSrt()}
                    className="flex w-full items-center justify-center gap-2 rounded-lg bg-gradient-to-r from-purple-500 to-amber-500 px-3 py-2.5 text-sm font-semibold text-white transition hover:brightness-110 disabled:opacity-40"
                  >
                    <Zap className="h-4 w-4" />
                    Parse Selected SRT Cues
                  </button>

                  {selectiveSrtWarnings.length > 0 && (
                    <div className="rounded-lg border border-amber-500/35 bg-amber-500/10 p-2 text-[11px] text-amber-200">
                      {selectiveSrtWarnings.map((w, i) => (
                        <div key={i}>• {w}</div>
                      ))}
                    </div>
                  )}
                </div>
              ) : (
              <>
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold text-white">3-Stage Accuracy ASR</h2>
                <span className="rounded-full border border-amber-400/30 bg-amber-500/10 px-2 py-0.5 text-[10px] font-medium text-amber-300">
                  100% Local
                </span>
              </div>

              {/* Cool / Cloud-SRT Mode (M2 Low Heat) */}
              <div
                className={`rounded-xl border p-3 text-xs transition ${
                  coolCloudSrtMode
                    ? "border-sky-400/50 bg-sky-500/10 text-sky-100"
                    : "border-zinc-800 bg-zinc-950/60 text-zinc-300"
                }`}
              >
                <label className="flex cursor-pointer items-start justify-between gap-2">
                  <span className="space-y-0.5">
                    <span className="inline-flex items-center gap-1.5 font-semibold text-sky-300">
                      <Snowflake className="h-3.5 w-3.5" />
                      Cool / Cloud-SRT Mode (M2 Low Heat)
                    </span>
                    <span className="block text-[10px] text-zinc-400">
                      1-pass stitched timeline · greedy decode (no 5× GPU retries) · skips local AI/denoise. Pair with Export .srt → Claude.
                    </span>
                  </span>
                  <input
                    type="checkbox"
                    checked={coolCloudSrtMode}
                    onChange={(e) => toggleCoolCloudSrtMode(e.target.checked)}
                    className="mt-1 h-4 w-4 rounded border-sky-400/50 bg-zinc-950 accent-sky-400"
                  />
                </label>
              </div>

              <div className="space-y-2 text-xs">
                <label className="block text-zinc-300">Whisper Model (Apple Silicon Metal)</label>
                <select
                  value={modelKey}
                  onChange={(e) => setModelKey(e.target.value as WhisperModelKey)}
                  className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-2 text-zinc-200"
                >
                  <option value="tiny">
                    whisper-tiny-mlx (~75 MB RAM · Coolest / 8× Faster · Best with Claude .srt)
                  </option>
                  <option value="base">
                    whisper-base-mlx (~150 MB RAM · Cool &amp; Balanced · Best with Claude .srt)
                  </option>
                  <option value="small">whisper-small-mlx (~500 MB RAM · Light)</option>
                  <option value="large-v3-turbo-q4">
                    whisper-large-v3-turbo-q4 (~1.0 GB RAM · Heavy / Hinglish)
                  </option>
                </select>
              </div>

              {/* Stage 3 Proofread Mode Selector (Matches Fast VAD+ vs Shorts AI) */}
              <div className="space-y-1.5">
                <div className="flex items-center justify-between text-xs text-zinc-300">
                  <span>Stage 3 Proofread Mode</span>
                  {health && health.mlx_lm_available === false && enableAiProofread && (
                    <span className="text-[10px] text-amber-300">needs mlx-lm</span>
                  )}
                </div>
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => setEnableAiProofread(false)}
                    className={`flex flex-col items-start gap-0.5 rounded-xl border p-2.5 text-left transition ${
                      !enableAiProofread
                        ? "border-amber-400/70 bg-amber-500/15 text-amber-100"
                        : "border-zinc-800 bg-zinc-950/70 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                    }`}
                  >
                    <span className="inline-flex items-center gap-1.5 text-xs font-semibold">
                      <Zap className="h-3.5 w-3.5" />
                      Hybrid Fast
                    </span>
                    <span className="text-[10px] opacity-80">Instant · Glossary + Snap</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => setEnableAiProofread(true)}
                    className={`flex flex-col items-start gap-0.5 rounded-xl border p-2.5 text-left transition ${
                      enableAiProofread
                        ? "border-purple-400/70 bg-purple-500/15 text-purple-100"
                        : "border-zinc-800 bg-zinc-950/70 text-zinc-400 hover:border-zinc-700 hover:text-zinc-200"
                    }`}
                  >
                    <span className="inline-flex items-center gap-1.5 text-xs font-semibold">
                      <Brain className="h-3.5 w-3.5" />
                      AI Proofread
                    </span>
                    <span className="text-[10px] opacity-80">Qwen2.5-3B · +2–4s</span>
                  </button>
                </div>
              </div>

              {/* Stage 1 & Stage 2 Priming Controls */}
              <div className="space-y-2.5 rounded-xl border border-zinc-800 bg-zinc-950/60 p-3 text-xs">
                <label className="flex items-start gap-2 text-zinc-200">
                  <input
                    type="checkbox"
                    checked={speechClarityFilter}
                    onChange={(e) => setSpeechClarityFilter(e.target.checked)}
                    className="mt-0.5 rounded border-zinc-700 bg-zinc-950"
                  />
                  <span>
                    <strong className="font-medium text-emerald-300">
                      Stage 1 Speech Clarity Pre-Filter
                    </strong>
                    <span className="block text-[10px] text-zinc-400">
                      85 Hz HPF + denoise + voice leveling + 3 kHz consonant boost (ASR-only)
                    </span>
                  </span>
                </label>

                <label className="block space-y-1">
                  <span className="text-zinc-300">Stage 2 Video Topic (1-line hint)</span>
                  <input
                    type="text"
                    placeholder="e.g. Building SilenceCut for DaVinci Resolve"
                    value={videoTopic}
                    onChange={(e) => setVideoTopic(e.target.value)}
                    className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200 placeholder:text-zinc-600"
                  />
                </label>

                <label className="block space-y-1">
                  <span className="flex items-center justify-between text-zinc-300">
                    <span>Personal Glossary (comma-separated)</span>
                    <span className="text-[10px] text-zinc-500">
                      {parseGlossaryText(glossaryText).length} terms
                    </span>
                  </span>
                  <textarea
                    rows={2}
                    value={glossaryText}
                    onChange={(e) => setGlossaryText(e.target.value)}
                    placeholder="DaVinci Resolve, SilenceCut, Next.js, Supabase..."
                    className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-200 placeholder:text-zinc-600"
                  />
                </label>

                <div className="border-t border-zinc-800/80 pt-2">
                  <button
                    type="button"
                    onClick={() => setShowScriptBox((v) => !v)}
                    className="flex w-full items-center justify-between text-left text-zinc-300 hover:text-white"
                  >
                    <span className="inline-flex items-center gap-1.5 font-medium">
                      <FileText className="h-3.5 w-3.5 text-sky-400" />
                      Reference Script / Bullet Notes (Optional)
                    </span>
                    {showScriptBox ? (
                      <ChevronUp className="h-3.5 w-3.5 text-zinc-400" />
                    ) : (
                      <ChevronDown className="h-3.5 w-3.5 text-zinc-400" />
                    )}
                  </button>
                  {showScriptBox && (
                    <textarea
                      rows={4}
                      value={referenceScript}
                      onChange={(e) => setReferenceScript(e.target.value)}
                      placeholder="Paste rough script or talking points here so low-confidence words snap phonetically to your exact terms..."
                      className="mt-2 w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-xs text-zinc-200 placeholder:text-zinc-600"
                    />
                  )}
                </div>
              </div>

              <div className="grid grid-cols-2 gap-2.5 text-xs">
                <label className="block space-y-1">
                  <span className="text-zinc-300">Language (optional)</span>
                  <input
                    type="text"
                    placeholder="auto / en / hi"
                    value={language}
                    onChange={(e) => setLanguage(e.target.value)}
                    className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200"
                  />
                </label>
                <label className="block space-y-1">
                  <span className="text-zinc-300">Max Words / Cue</span>
                  <input
                    type="number"
                    min={1}
                    max={8}
                    value={chunking.max_words_per_cue}
                    onChange={(e) =>
                      setChunking((c) => ({ ...c, max_words_per_cue: Number(e.target.value) || 3 }))
                    }
                    className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200"
                  />
                </label>
              </div>

              {/* Voice-Sync Engine Controls */}
              <div className="space-y-2.5 rounded-lg border border-emerald-500/20 bg-emerald-500/5 p-2.5 text-xs">
                <label className="flex items-center gap-2 font-medium text-emerald-200">
                  <input
                    type="checkbox"
                    checked={chunking.voice_sync_smoothing}
                    onChange={(e) =>
                      setChunking((c) => ({ ...c, voice_sync_smoothing: e.target.checked }))
                    }
                    className="rounded border-zinc-700 bg-zinc-950"
                  />
                  Voice-Sync Smoothing (steady highlight pace)
                </label>
                <label className="block space-y-1">
                  <div className="flex justify-between text-zinc-300">
                    <span>Voice Sync Offset</span>
                    <span className="font-mono text-emerald-300">
                      {chunking.sync_offset_ms > 0
                        ? `+${chunking.sync_offset_ms} ms`
                        : `${chunking.sync_offset_ms} ms`}
                    </span>
                  </div>
                  <input
                    type="range"
                    min={-150}
                    max={150}
                    step={10}
                    value={chunking.sync_offset_ms}
                    onChange={(e) =>
                      setChunking((c) => ({ ...c, sync_offset_ms: Number(e.target.value) }))
                    }
                    className="w-full"
                  />
                </label>
              </div>

              <div className="space-y-2">
                <button
                  type="button"
                  disabled={Boolean(busyLabel)}
                  onClick={handleTranscribe}
                  className={`flex w-full items-center justify-center gap-2 rounded-lg px-3 py-2.5 text-sm font-semibold transition disabled:opacity-50 ${
                    enableAiProofread
                      ? "bg-gradient-to-r from-amber-500 to-purple-500 text-white hover:brightness-110"
                      : "bg-amber-500 text-zinc-950 hover:bg-amber-400"
                  }`}
                >
                  <Sparkles className={`h-4 w-4 ${isTranscribing ? "animate-spin" : ""}`} />
                  {isTranscribing
                    ? "Running 3-Stage Pipeline..."
                    : enableAiProofread
                      ? "Transcribe + AI Proofread"
                      : "Transcribe & Sync"}
                </button>
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    disabled={!words.length || Boolean(busyLabel)}
                    onClick={handleProofreadNow}
                    className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-purple-500/35 bg-purple-500/10 px-3 py-1.5 text-xs font-medium text-purple-200 hover:bg-purple-500/20 disabled:opacity-40"
                  >
                    <Wand2 className="h-3.5 w-3.5" />
                    {enableAiProofread ? "AI Proofread Now" : "Snap Glossary/Script"}
                  </button>
                  <button
                    type="button"
                    disabled={!words.length || Boolean(busyLabel)}
                    onClick={handleRechunk}
                    className="inline-flex items-center justify-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-200 hover:bg-zinc-800 disabled:opacity-40"
                  >
                    <SlidersHorizontal className="h-3.5 w-3.5" />
                    Re-Sync Cues
                  </button>
                </div>
              </div>

              </>
              )}

              <div className="border-t border-zinc-800 pt-3">
                <h3 className="mb-2.5 text-xs font-semibold uppercase tracking-wider text-zinc-400">
                  OGraf Pop-Up Presets
                </h3>
                <div className="grid grid-cols-2 gap-1.5 text-xs">
                  {([
                    ["word_reveal", "Word Reveal"],
                    ["hormozi_pop", "Hormozi Pop"],
                    ["clean_box", "Clean Pill"],
                    ["center_punch", "Center Punch"],
                    ["minimal_glow", "Minimal Glow"],
                  ] as Array<[CaptionPreset, string]>).map(([p, label]) => (
                    <button
                      key={p}
                      type="button"
                      onClick={() => applyPreset(p)}
                      className={`rounded-lg border px-2 py-1.5 font-medium transition ${
                        style.preset === p
                          ? "border-amber-400 bg-amber-500/15 text-amber-300"
                          : "border-zinc-800 bg-zinc-950 text-zinc-400 hover:text-zinc-200"
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>

                <div className="mt-3 grid grid-cols-3 gap-2 text-xs">
                  <label className="space-y-1">
                    <span className="text-zinc-400">Base</span>
                    <input
                      type="color"
                      value={style.base_color}
                      onChange={(e) => setStyle((s) => ({ ...s, base_color: e.target.value }))}
                      className="h-8 w-full cursor-pointer rounded border border-zinc-700 bg-zinc-950"
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="text-zinc-400">Highlight</span>
                    <input
                      type="color"
                      value={style.highlight_color}
                      onChange={(e) => setStyle((s) => ({ ...s, highlight_color: e.target.value }))}
                      className="h-8 w-full cursor-pointer rounded border border-zinc-700 bg-zinc-950"
                    />
                  </label>
                  <label className="space-y-1">
                    <span className="text-zinc-400">Box</span>
                    <input
                      type="color"
                      value={style.box_color}
                      onChange={(e) => setStyle((s) => ({ ...s, box_color: e.target.value }))}
                      className="h-8 w-full cursor-pointer rounded border border-zinc-700 bg-zinc-950"
                    />
                  </label>
                </div>

                <div className="mt-3 space-y-2 text-xs">
                  <label className="block">
                    <div className="flex justify-between text-zinc-300">
                      <span>Font Size</span>
                      <span className="font-mono text-amber-400">{style.font_size}px</span>
                    </div>
                    <input
                      type="range"
                      min={36}
                      max={130}
                      value={style.font_size}
                      onChange={(e) => setStyle((s) => ({ ...s, font_size: Number(e.target.value) }))}
                      className="w-full"
                    />
                  </label>
                  <label className="block">
                    <div className="flex justify-between text-zinc-300">
                      <span>Vertical Position (Y%)</span>
                      <span className="font-mono text-amber-400">{style.y_percent}%</span>
                    </div>
                    <input
                      type="range"
                      min={15}
                      max={88}
                      value={style.y_percent}
                      onChange={(e) => setStyle((s) => ({ ...s, y_percent: Number(e.target.value) }))}
                      className="w-full"
                    />
                  </label>
                  <div className="flex items-center justify-between pt-1">
                    <label className="flex items-center gap-1.5 text-zinc-300">
                      <input
                        type="checkbox"
                        checked={style.uppercase}
                        onChange={(e) => setStyle((s) => ({ ...s, uppercase: e.target.checked }))}
                      />
                      Uppercase
                    </label>
                    <label className="flex items-center gap-1.5 text-zinc-300">
                      <input
                        type="checkbox"
                        checked={style.box_enabled}
                        onChange={(e) => setStyle((s) => ({ ...s, box_enabled: e.target.checked }))}
                      />
                      Pill Box
                    </label>
                  </div>
                </div>
              </div>

              {/* Synced Pop SFX Controls */}
              <div className="space-y-2.5 border-t border-zinc-800 pt-3 text-xs">
                <label className="flex cursor-pointer items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1.5 font-semibold text-zinc-200">
                    <Volume2 className="h-3.5 w-3.5 text-purple-300" />
                    Synced Pop SFX on Entrance
                  </span>
                  <input
                    type="checkbox"
                    checked={enablePopSfx}
                    onChange={(e) => setEnablePopSfx(e.target.checked)}
                    className="h-4 w-4 rounded border-zinc-700 bg-zinc-950 accent-purple-400"
                  />
                </label>
                {enablePopSfx && (
                  <div className="space-y-2.5 rounded-xl border border-purple-500/30 bg-purple-500/5 p-3">
                    <div className="flex items-center gap-2">
                      <select
                        value={sfxStyle}
                        onChange={(e) => setSfxStyle(e.target.value as CaptionSfxStyle)}
                        className="flex-1 rounded-lg border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-zinc-200"
                      >
                        <option value="soft_pop">Soft Pop (Warm YouTuber)</option>
                        <option value="bubble_pop">Bubble Pop (Snappy Rise)</option>
                        <option value="crisp_tick">Crisp Tick (Editorial UI)</option>
                        <option value="whoosh_pop">Whoosh Pop (Airy Punch)</option>
                      </select>
                      <button
                        type="button"
                        onClick={handlePreviewPopSfx}
                        title="Preview Pop SFX"
                        className="inline-flex items-center gap-1 rounded-lg border border-purple-400/50 bg-purple-500/15 px-2.5 py-1.5 text-[11px] font-medium text-purple-200 hover:bg-purple-500/25"
                      >
                        <Volume2 className="h-3.5 w-3.5" />
                        Play
                      </button>
                    </div>
                    <div className="grid grid-cols-2 gap-2.5">
                      <label className="block space-y-1">
                        <span className="text-zinc-400">Audio Track</span>
                        <select
                          value={sfxTrackIndex}
                          onChange={(e) => setSfxTrackIndex(Number(e.target.value))}
                          className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-2 py-1.5 text-zinc-200"
                        >
                          {[2, 3, 4, 5, 6, 7, 8].map((a) => (
                            <option key={a} value={a}>
                              A{a}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label className="block space-y-1">
                        <div className="flex justify-between text-zinc-400">
                          <span>Volume</span>
                          <span className="font-mono text-purple-300">{sfxVolumeDb} dB</span>
                        </div>
                        <input
                          type="range"
                          min={-28}
                          max={0}
                          step={1}
                          value={sfxVolumeDb}
                          onChange={(e) => setSfxVolumeDb(Number(e.target.value))}
                          className="w-full"
                        />
                      </label>
                    </div>
                  </div>
                )}
              </div>
            </section>

            {/* Preview + Voice-Sync Telemetry + Accuracy Banner + Editable Cues + Apply */}
            <section className="space-y-4 lg:col-span-8">
              <CaptionPreview
                cue={activeCue}
                allCues={cues}
                selectedCueIdx={selectedCueIdx}
                onSelectCue={setSelectedCueIdx}
                style={style}
                isTranscribing={isTranscribing}
                transcribingStage={transcribingStage}
              />

              {syncStats && (
                <div className="animate-card-reveal grid grid-cols-2 gap-3 rounded-xl border border-emerald-500/25 bg-emerald-500/5 p-3 sm:grid-cols-4">
                  <div>
                    <div className="flex items-center gap-1 text-[11px] text-emerald-300">
                      <Gauge className="h-3.5 w-3.5" /> Sync Score
                    </div>
                    <div className="mt-0.5 font-mono text-base font-bold text-white">
                      {Math.round(syncStats.sync_score ?? 100)}%
                    </div>
                    <div className="mt-1 h-1.5 w-full overflow-hidden rounded-full bg-zinc-800">
                      <div
                        className="h-full rounded-full bg-gradient-to-r from-amber-400 to-emerald-400 transition-all duration-500"
                        style={{ width: `${Math.min(100, Math.max(0, syncStats.sync_score ?? 100))}%` }}
                      />
                    </div>
                  </div>
                  <div>
                    <div className="text-[11px] text-zinc-400">Speaking Pace</div>
                    <div className="mt-0.5 font-mono text-base font-semibold text-amber-300">
                      {Math.round(syncStats.avg_wpm ?? 0)} WPM
                    </div>
                  </div>
                  <div>
                    <div className="text-[11px] text-zinc-400">Smoothed Spikes</div>
                    <div className="mt-0.5 font-mono text-base font-semibold text-emerald-300">
                      {syncStats.repaired_words_count ?? 0} words
                    </div>
                  </div>
                  <div>
                    <div className="text-[11px] text-zinc-400">Word Speed Range</div>
                    <div className="mt-0.5 font-mono text-base font-semibold text-zinc-200">
                      {Math.round(syncStats.min_word_ms ?? 0)}–{Math.round(syncStats.max_word_ms ?? 0)}ms
                    </div>
                  </div>
                </div>
              )}

              <AccuracyCorrectionsBanner
                report={accuracyReport}
                cues={cues}
                lowConfidenceThreshold={LOW_CONFIDENCE_THRESHOLD}
                onJumpToCue={(idx) => {
                  setOnlyLowConfidenceCues(false);
                  setSelectedCueIdx(idx);
                }}
              />

              <div className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
                <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <h3 className="text-sm font-semibold text-white">
                      Editable Pop-Up Cues ({cues.length})
                    </h3>
                    {cues.length > 0 && (
                      <button
                        type="button"
                        onClick={() => setOnlyLowConfidenceCues((v) => !v)}
                        className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition ${
                          onlyLowConfidenceCues
                            ? "border-amber-400 bg-amber-500/20 text-amber-200"
                            : "border-zinc-700 bg-zinc-900 text-zinc-400 hover:text-zinc-200"
                        }`}
                      >
                        {onlyLowConfidenceCues ? "Showing Amber Only" : "Filter Low Confidence"}
                      </button>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-2 text-xs">
                    <button
                      type="button"
                      disabled={!cues.length}
                      onClick={handleExportSrt}
                      title="Download .srt to fix words in ChatGPT / Claude / Gemini"
                      className="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-500/10 px-2.5 py-1.5 text-xs font-medium text-sky-200 hover:bg-sky-500/20 disabled:opacity-40"
                    >
                      <Download className="h-3.5 w-3.5" />
                      Export .srt
                    </button>
                    <button
                      type="button"
                      onClick={() => srtInputRef.current?.click()}
                      title="Upload your corrected .srt file to update caption words while keeping pop-up timings"
                      className="inline-flex items-center gap-1.5 rounded-lg border border-purple-500/40 bg-purple-500/10 px-2.5 py-1.5 text-xs font-medium text-purple-200 hover:bg-purple-500/20"
                    >
                      <Upload className="h-3.5 w-3.5" />
                      Import .srt
                    </button>
                    <input
                      ref={srtInputRef}
                      type="file"
                      accept=".srt,text/plain"
                      className="hidden"
                      onChange={(e) => {
                        const f = e.target.files?.[0];
                        if (f) handleImportSrtFile(f);
                        e.target.value = "";
                      }}
                    />
                    <label className="flex items-center gap-1.5 text-zinc-400">
                      Track:
                      <select
                        value={trackIndex}
                        onChange={(e) => setTrackIndex(Number(e.target.value))}
                        className="rounded border border-zinc-700 bg-zinc-950 px-2 py-1 text-zinc-200"
                      >
                        {[2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12].map((v) => (
                          <option key={v} value={v}>
                            V{v}
                          </option>
                        ))}
                      </select>
                    </label>
                    <button
                      type="button"
                      disabled={!cues.length || Boolean(busyLabel)}
                      onClick={handleApplyCaptions}
                      className="inline-flex items-center gap-2 rounded-lg bg-emerald-500 px-4 py-2 text-xs font-semibold text-zinc-950 hover:bg-emerald-400 disabled:opacity-40"
                    >
                      <Captions className="h-3.5 w-3.5" />
                      Place on V{trackIndex}{enablePopSfx ? ` + A${sfxTrackIndex} SFX` : ""}
                    </button>
                  </div>
                </div>

                {cues.length === 0 ? (
                  <p className="py-6 text-center text-xs text-zinc-500">
                    {captionMode === "selective_srt"
                      ? "Drop an .srt file or paste your Claude-selected cues on the left, then click Parse Selected SRT Cues."
                      : "Click Transcribe & Sync to generate editable voice-synced pop-up cues, or switch to Selective Pop SRT for sparse highlight lines."}
                  </p>
                ) : (
                  <div className="max-h-96 space-y-2 overflow-y-auto pr-1">
                    {cues.map((cue, idx) => {
                      const hasLowConf = cue.words.some(
                        (w) => w.confidence < LOW_CONFIDENCE_THRESHOLD && w.corrected_by !== "user"
                      );
                      const hasAutoFix = cue.words.some(
                        (w) =>
                          w.corrected_by === "glossary" ||
                          w.corrected_by === "script_snap" ||
                          w.corrected_by === "ai_proofread"
                      );
                      if (onlyLowConfidenceCues && !hasLowConf) return null;

                      return (
                        <div
                          key={cue.index}
                          onClick={() => setSelectedCueIdx(idx)}
                          className={`animate-card-reveal space-y-1.5 rounded-lg border px-3 py-2 text-xs transition ${
                            selectedCueIdx === idx
                              ? "border-amber-400/70 bg-amber-500/12 shadow-[0_0_12px_rgba(245,158,11,0.12)]"
                              : hasLowConf
                                ? "border-amber-500/45 bg-amber-500/5 hover:border-amber-400/70"
                                : "border-zinc-800 bg-zinc-950/70 hover:border-zinc-700"
                          }`}
                        >
                          <div className="flex items-center gap-3">
                            <span className="w-24 shrink-0 font-mono text-[11px] text-zinc-400">
                              {fmtSec(cue.start_ms / 1000)}–{fmtSec(cue.end_ms / 1000)}
                            </span>
                            <input
                              type="text"
                              value={cue.text}
                              onChange={(e) => handleCueTextEdit(idx, e.target.value)}
                              className="w-full bg-transparent text-sm text-zinc-100 focus:outline-none"
                            />
                            {hasLowConf && (
                              <span
                                title="Contains word(s) under 72% Whisper confidence"
                                className="shrink-0 rounded-full border border-amber-400/40 bg-amber-500/15 px-2 py-0.5 text-[10px] font-medium text-amber-300"
                              >
                                Check
                              </span>
                            )}
                            {!hasLowConf && hasAutoFix && (
                              <span className="shrink-0 rounded-full border border-emerald-400/35 bg-emerald-500/15 px-2 py-0.5 text-[10px] font-medium text-emerald-300">
                                Fixed
                              </span>
                            )}
                            <button
                              type="button"
                              title="Remove cue"
                              onClick={(e) => {
                                e.stopPropagation();
                                handleDeleteCue(idx);
                              }}
                              className="shrink-0 rounded p-1 text-zinc-500 transition hover:bg-red-500/15 hover:text-red-300"
                            >
                              <X className="h-3.5 w-3.5" />
                            </button>
                          </div>

                          {/* Per-word confidence chips, 1-click suggestions & live AI fix badges */}
                          {(hasLowConf || hasAutoFix) && (
                            <div className="flex flex-wrap items-center gap-1.5 pl-24">
                              {cue.words.map((w, wi) => {
                                const isLow =
                                  w.confidence < LOW_CONFIDENCE_THRESHOLD &&
                                  w.corrected_by !== "user";
                                const isFixed =
                                  w.corrected_by === "glossary" ||
                                  w.corrected_by === "script_snap" ||
                                  w.corrected_by === "ai_proofread";

                                if (isLow) {
                                  return (
                                    <span
                                      key={`${wi}-${w.start_ms}`}
                                      className="inline-flex flex-wrap items-center gap-1 rounded-md border border-amber-400/50 bg-amber-500/15 px-1.5 py-0.5 text-[11px] text-amber-200"
                                    >
                                      <span className="font-medium">{w.text}</span>
                                      <span className="font-mono text-[10px] text-amber-300/80">
                                        {Math.round(w.confidence * 100)}%
                                      </span>
                                      {(w.suggestions ?? []).map((sugg) => (
                                        <button
                                          key={sugg}
                                          type="button"
                                          onClick={(e) => {
                                            e.stopPropagation();
                                            handleApplySuggestion(idx, wi, sugg);
                                          }}
                                          className="rounded bg-amber-400/25 px-1.5 py-0.5 text-[10px] font-semibold text-amber-100 hover:bg-amber-400 hover:text-zinc-950"
                                        >
                                          → {sugg}
                                        </button>
                                      ))}
                                    </span>
                                  );
                                }

                                if (isFixed && w.original_text) {
                                  const isAi = w.corrected_by === "ai_proofread";
                                  return (
                                    <span
                                      key={`${wi}-${w.start_ms}`}
                                      className={`inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[11px] ${
                                        isAi
                                          ? "border-purple-400/45 bg-purple-500/15 text-purple-200"
                                          : "border-emerald-400/40 bg-emerald-500/12 text-emerald-200"
                                      }`}
                                    >
                                      <span className="line-through opacity-60">
                                        {w.original_text}
                                      </span>
                                      <span>→</span>
                                      <span className="font-semibold">{w.text}</span>
                                      <button
                                        type="button"
                                        title="Undo automatic fix"
                                        onClick={(e) => {
                                          e.stopPropagation();
                                          handleUndoWordFix(idx, wi);
                                        }}
                                        className="ml-0.5 rounded p-0.5 opacity-70 hover:bg-white/10 hover:opacity-100"
                                      >
                                        <RotateCcw className="h-2.5 w-2.5" />
                                      </button>
                                    </span>
                                  );
                                }

                                return null;
                              })}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            </section>
            </div>
          </div>
        )}

        {/* TAB 3: AUTO-SFX */}
        {tab === "sfx" && (
          <AutoSfxPanel
            sourceMode={sourceMode}
            filePath={filePath}
            fps={fps}
            bridgeConnected={bridgeConnected}
            words={words}
            analysis={analysis}
            referenceScript={referenceScript}
            busyLabel={busyLabel}
            onBusyChange={setBusyLabel}
            onError={setErrorMsg}
            onSuccess={setSuccessMsg}
            onRefreshHealth={pollHealth}
          />
        )}

        {/* TAB 4: AUTO-BGM */}
        {tab === "bgm" && (
          <AutoBgmPanel
            fps={fps}
            bridgeConnected={bridgeConnected}
            analysis={analysis}
            busyLabel={busyLabel}
            onBusyChange={setBusyLabel}
            onError={setErrorMsg}
            onSuccess={setSuccessMsg}
            onRefreshHealth={pollHealth}
          />
        )}

        {/* TAB 5: VOICE ENHANCER */}
        {tab === "voice" && (
          <VoiceEnhancerPanel
            sourceMode={sourceMode}
            filePath={filePath}
            fps={fps}
            bridgeConnected={bridgeConnected}
            busyLabel={busyLabel}
            onBusyChange={setBusyLabel}
            onError={setErrorMsg}
            onSuccess={setSuccessMsg}
            onRefreshHealth={pollHealth}
          />
        )}

        {/* TAB 6: HAND-DRAWN MARKINGS */}
        {tab === "markings" && (
          <MarkingsPanel
            fps={fps}
            bridgeConnected={bridgeConnected}
            busyLabel={busyLabel}
            onBusyChange={setBusyLabel}
            onError={setErrorMsg}
            onSuccess={setSuccessMsg}
            onRefreshHealth={pollHealth}
          />
        )}

        {/* TAB 7: AUTO B-ROLL */}
        {tab === "broll" && (
          <AutoBrollPanel
            fps={fps}
            bridgeConnected={bridgeConnected}
            busyLabel={busyLabel}
            onBusyChange={setBusyLabel}
            onError={setErrorMsg}
            onSuccess={setSuccessMsg}
            onRefreshHealth={pollHealth}
          />
        )}

        {/* TAB 8: AUDIO FX */}
        {tab === "audio_fx" && (
          <AudioFxPanel
            sourceMode={sourceMode}
            filePath={filePath}
            fps={fps}
            bridgeConnected={bridgeConnected}
            busyLabel={busyLabel}
            onBusyChange={setBusyLabel}
            onError={setErrorMsg}
            onSuccess={setSuccessMsg}
            onRefreshHealth={pollHealth}
          />
        )}

        {/* TAB 9: VIDEO TRANSITIONS */}
        {tab === "transitions" && (
          <TransitionsPanel
            fps={fps}
            bridgeConnected={bridgeConnected}
            busyLabel={busyLabel}
            onBusyChange={setBusyLabel}
            onError={setErrorMsg}
            onSuccess={setSuccessMsg}
            onRefreshHealth={pollHealth}
          />
        )}

        {/* TAB 10: FACECAM PRO ENHANCER */}
        {tab === "facecam" && (
          <FacecamPanel
            sourceMode={sourceMode}
            filePath={filePath}
            fps={fps}
            bridgeConnected={bridgeConnected}
            busyLabel={busyLabel}
            onBusyChange={setBusyLabel}
            onError={setErrorMsg}
            onSuccess={setSuccessMsg}
            onRefreshHealth={pollHealth}
          />
        )}

        {/* TAB 11: DYNAMIC ZOOM (COMPOUND CLIP / TRACK) */}
        {tab === "dynamic_zoom" && (
          <DynamicZoomPanel
            fps={fps}
            bridgeConnected={bridgeConnected}
            busyLabel={busyLabel}
            onBusyChange={setBusyLabel}
            onError={setErrorMsg}
            onSuccess={setSuccessMsg}
            onRefreshHealth={pollHealth}
            onApplied={() => markStepDone("dynamic_zoom")}
          />
        )}

        {/* TAB 12: FRAME & MASK STUDIO */}
        {tab === "frame_mask" && <FrameMaskPanel resolveConnected={bridgeConnected} />}

        {/* TAB 13: FINAL AUDIO MASTER */}
        {tab === "audio_master" && (
          <AudioMasterPanel
            fps={fps}
            bridgeConnected={bridgeConnected}
            busyLabel={busyLabel}
            onBusyChange={setBusyLabel}
            onError={setErrorMsg}
            onSuccess={setSuccessMsg}
            onRefreshHealth={pollHealth}
            onApplied={() => markStepDone("audio_master")}
          />
        )}

        {/* TABS 14-16: MOTION GRAPHICS & ECLIPSE PIPELINE */}
        {(tab === "kinetic" || tab === "motion_graphics" || tab === "eclipse") && (
          <MotionGraphicsPanel
            key={tab}
            style={tab}
            fps={fps}
            bridgeConnected={bridgeConnected}
            words={words}
            busyLabel={busyLabel}
            onBusyChange={setBusyLabel}
            onError={setErrorMsg}
            onSuccess={setSuccessMsg}
            onRefreshHealth={pollHealth}
            onApplied={() => markStepDone(tab)}
          />
        )}

        {/* TAB 18: IMAGE ANIMATION + AUTO-SYNCED SFX */}
        {tab === "image_anim" && (
          <ImageAnimPanel
            bridgeConnected={bridgeConnected}
            onBusyChange={setBusyLabel}
            onError={setErrorMsg}
            onSuccess={setSuccessMsg}
            onApplied={() => markStepDone("image_anim")}
          />
        )}

        {/* TAB 19: AUTO IMAGES + GREEN SCREEN REMOVAL */}
        {tab === "auto_images" && (
          <AutoImagesPanel
            fps={fps}
            bridgeConnected={bridgeConnected}
            busyLabel={busyLabel}
            onBusyChange={setBusyLabel}
            onError={setErrorMsg}
            onSuccess={setSuccessMsg}
            onRefreshHealth={pollHealth}
            onApplied={() => markStepDone("auto_images")}
          />
        )}

        {/* TAB 20: SCREEN ZOOM & PAN FOCUS ANIMATOR */}
        {tab === "screen_focus" && (
          <ScreenFocusPanel
            resolveConnected={bridgeConnected}
            onApplied={() => markStepDone("screen_focus")}
          />
        )}

        {/* TAB 21: BACKGROUND WALLPAPER (V1 AUTO-LOOP + SMART TRACK SHIFT) */}
        {tab === "wallpaper_bg" && (
          <WallpaperBgPanel
            bridgeConnected={bridgeConnected}
            busyLabel={busyLabel}
            onBusyChange={setBusyLabel}
            onError={setErrorMsg}
            onSuccess={setSuccessMsg}
            onRefreshHealth={pollHealth}
            onApplied={() => markStepDone("wallpaper_bg")}
          />
        )}

        {/* TAB 22: TRACK SPLIT & COMPOUND (V2 -> V3 + COMPOUND/FUSION CLIPS) */}
        {tab === "compound_split" && (
          <CompoundSplitPanel
            bridgeConnected={bridgeConnected}
            busyLabel={busyLabel}
            onBusyChange={setBusyLabel}
            onError={setErrorMsg}
            onSuccess={setSuccessMsg}
            onRefreshHealth={pollHealth}
            onApplied={() => markStepDone("compound_split")}
          />
        )}
            </>
          )}
        </main>
      </WorkflowCaptureProvider>

      {/* MacBook M2 Health Footer */}
      <footer className="border-t border-zinc-800/80 bg-zinc-950 px-5 py-2.5 text-xs text-zinc-400">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-4">
            <span className="inline-flex items-center gap-1.5">
              <Cpu className="h-3.5 w-3.5 text-zinc-500" />
              RAM Free:{" "}
              <strong className={health?.system.memory_ok ? "text-emerald-400" : "text-red-400"}>
                {health ? `${(health.system.available_ram_mb / 1024).toFixed(1)} GB` : "--"}
              </strong>{" "}
              / {health ? `${(health.system.total_ram_mb / 1024).toFixed(0)} GB` : "16 GB"}
            </span>
            <span className="inline-flex items-center gap-1.5">
              <HardDrive className="h-3.5 w-3.5 text-zinc-500" />
              /tmp Free:{" "}
              <strong className="text-zinc-200">
                {health ? `${health.system.temp_free_gb} GB` : "--"}
              </strong>
            </span>
          </div>
          <span className="text-zinc-500">100% Local · Zero Cloud Cost · Resolve 21.2+ Free</span>
        </div>
      </footer>

      <CleanProjectModal
        isOpen={showCleanModal}
        onClose={() => setShowCleanModal(false)}
        onCleaned={(res) => {
          setAnalysis(null);
          setNewTimelineName("");
          setFocusedPauseIndex(null);
          setWords([]);
          setCues([]);
          setSyncStats(null);
          setAccuracyReport(null);
          setSelectedCueIdx(0);
          setErrorMsg(null);
          handleResetWorkflow();
          const freedMb = (res.disk.total_bytes_freed / (1024 * 1024)).toFixed(1);
          const projLabel = res.project_name || "Project";
          setSuccessMsg(
            res.resolve
              ? `Cleaned ${projLabel}: removed ${res.resolve.deleted_timelines} timeline(s), ${res.resolve.deleted_clips} clip(s), ${res.resolve.deleted_folders} bin(s) & freed ${freedMb} MB (Project Settings preserved).`
              : `Cleaned SilenceCut disk cache & freed ${freedMb} MB.`
          );
          pollHealth();
        }}
      />
    </div>
  );
}
