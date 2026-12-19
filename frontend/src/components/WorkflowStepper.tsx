import type { ComponentType } from "react";
import {
  ArrowRight,
  Boxes,
  Camera,
  Captions,
  Check,
  CheckCircle2,
  ChevronLeft,
  Clapperboard,
  Frame,
  Gauge,
  Image,
  Images,
  Layers,
  Mic,
  Music,
  PenTool,
  RotateCcw,
  Scissors,
  Shuffle,
  Sliders,
  SlidersHorizontal,
  Sparkles,
  Type,
  Volume2,
  ZoomIn,
} from "lucide-react";

export type TabId =
  | "silence"
  | "speed"
  | "facecam"
  | "dynamic_zoom"
  | "frame_mask"
  | "voice"
  | "audio_fx"
  | "captions"
  | "broll"
  | "markings"
  | "transitions"
  | "sfx"
  | "bgm"
  | "audio_master"
  | "kinetic"
  | "motion_graphics"
  | "eclipse"
  | "image_anim"
  | "auto_images"
  | "screen_focus"
  | "wallpaper_bg"
  | "compound_split";

export interface WorkflowStepDef {
  id: TabId;
  step: number;
  shortTitle: string;
  title: string;
  phase: string;
  whyNow: string;
  icon: ComponentType<{ className?: string }>;
}

export const WORKFLOW_STEPS: readonly WorkflowStepDef[] = [
  {
    id: "silence",
    step: 1,
    shortTitle: "Silence Cut",
    title: "Silence Removal",
    phase: "Structure",
    whyNow:
      "Run first so dead air is cut and your final timeline duration & cut timestamps are locked before any overlays or audio mix.",
    icon: Scissors,
  },
  {
    id: "speed",
    step: 2,
    shortTitle: "Speed",
    title: "Speed & Pacing",
    phase: "Structure",
    whyNow:
      "Tighten slow long-form talking pace to 1.25× or 1.5× (V1 + A1 synced natively via OTIO, zero re-encoding) across the whole timeline or a Mark In/Out range.",
    icon: Gauge,
  },
  {
    id: "facecam",
    step: 3,
    shortTitle: "Facecam Pro",
    title: "Facecam Pro",
    phase: "Visual Base",
    whyNow:
      "Color-grades and sharpens your base A-roll webcam clips on V1 before stacking B-roll, markings, transitions, or captions.",
    icon: Camera,
  },
  {
    id: "dynamic_zoom",
    step: 4,
    shortTitle: "Dynamic Zoom",
    title: "Dynamic Zoom",
    phase: "Visual Base",
    whyNow:
      "Applies smooth Hold → Zoom In → Hold → Zoom Out motion natively across your merged Compound Clip / facecam track before overlays.",
    icon: ZoomIn,
  },
  {
    id: "frame_mask",
    step: 5,
    shortTitle: "Frame & Mask",
    title: "Frame & Mask Studio",
    phase: "Visual Base",
    whyNow:
      "Shapes facecams into circles/ellipses with inner face-pan displacement and rounds sharp macOS screen corners natively via Fusion.",
    icon: Frame,
  },
  {
    id: "voice",
    step: 6,
    shortTitle: "Voice Clean",
    title: "Voice Enhancer",
    phase: "Audio Base",
    whyNow:
      "Denoises, EQs, and loudness-levels dialogue first so Whisper captions are cleaner and SFX/BGM duck against steady speech.",
    icon: Mic,
  },
  {
    id: "audio_fx",
    step: 7,
    shortTitle: "Audio FX",
    title: "Audio FX",
    phase: "Audio Base",
    whyNow:
      "Applies creative vocal effects (telephone, vintage radio, echo, pitch) to specific dialogue moments once base voice is clean.",
    icon: Sliders,
  },
  {
    id: "captions",
    step: 8,
    shortTitle: "Captions",
    title: "Pop-Up Captions (OGraf)",
    phase: "Visuals & Pacing",
    whyNow:
      "Transcribes the locked cut timeline into word-synced OGraf captions and exports .srt for B-roll timing and Auto-SFX.",
    icon: Captions,
  },
  {
    id: "broll",
    step: 9,
    shortTitle: "Auto B-Roll",
    title: "Auto B-Roll",
    phase: "Visuals & Pacing",
    whyNow:
      "Drops B-roll clips onto upper video tracks using your .srt / JSON manifest so visual pacing is locked before callouts & transitions.",
    icon: Clapperboard,
  },
  {
    id: "markings",
    step: 10,
    shortTitle: "Markings",
    title: "Hand Markings",
    phase: "Visuals & Pacing",
    whyNow:
      "Draws animated circles, highlights, and swooshes (with synced scratch SFX) over your finalized A-roll and B-roll shots.",
    icon: PenTool,
  },
  {
    id: "transitions",
    step: 11,
    shortTitle: "Transitions",
    title: "Transitions",
    phase: "Visuals & Pacing",
    whyNow:
      "Polishes cut points between A-roll and B-roll with native transitions or ProRes 4444 alpha overlays once all cuts are final.",
    icon: Shuffle,
  },
  {
    id: "sfx",
    step: 12,
    shortTitle: "Auto-SFX",
    title: "Auto-SFX",
    phase: "Final Mix",
    whyNow:
      "Scans your finalized visual cuts, popups, flashes, and captions to place frame-accurate whooshes, pops, hits, and risers.",
    icon: Volume2,
  },
  {
    id: "bgm",
    step: 13,
    shortTitle: "Auto-BGM",
    title: "Auto-BGM",
    phase: "Final Mix",
    whyNow:
      "Arranges music beats to the final timeline length and prepares the musical bed before final mastering.",
    icon: Music,
  },
  {
    id: "audio_master",
    step: 14,
    shortTitle: "Audio Master",
    title: "Final Audio Master",
    phase: "Final Mix",
    whyNow:
      "Run last: measures every individual clip across all audio tracks, levels each clip to its role target relative to Voiceover, ducks B-Roll/BGM, and renders toggleable stems or a single mastered mix.",
    icon: SlidersHorizontal,
  },
  {
    id: "kinetic",
    step: 15,
    shortTitle: "Kinetic",
    title: "Kinetic Motion Graphics",
    phase: "Motion B-Roll",
    whyNow:
      "Generates fast word-onset kinetic typography clips (zero AI matting, 30 fps H.264) and stacks them directly onto Resolve Track V2.",
    icon: Type,
  },
  {
    id: "motion_graphics",
    step: 16,
    shortTitle: "Motion GFX",
    title: "Normal Motion Graphics",
    phase: "Motion B-Roll",
    whyNow:
      "Renders animated HUD callout cards, progress bars, 3D geometric solids, and CC0 cut-outs onto Resolve Track V2.",
    icon: Layers,
  },
  {
    id: "eclipse",
    step: 17,
    shortTitle: "Eclipse",
    title: "Eclipse Videographics",
    phase: "Motion B-Roll",
    whyNow:
      "Creates Swiss/Japanese alternating light/dark posters with red geometric accents, CC0 art cut-outs, and a red-to-black eclipse finale on Resolve Track V2.",
    icon: Sparkles,
  },
  {
    id: "image_anim",
    step: 18,
    shortTitle: "Image Anim",
    title: "Image Animation + SFX",
    phase: "Overlays",
    whyNow:
      "Animates positioned/keyed image overlays (DeltaKeyer-safe) with 9 popular YouTuber pops, drops, and whips plus zero-silence synced SFX, Undo, and Remove.",
    icon: Image,
  },
  {
    id: "auto_images",
    step: 19,
    shortTitle: "Auto Images",
    title: "Auto Images + Green Screen",
    phase: "Overlays",
    whyNow:
      "Batch-places JSON-timed overlay images (capped <=5s, clamped overlaps) onto any Resolve track V2–V12 with automatic Pre-Key transparent PNG or native Fusion DeltaKeyer.",
    icon: Images,
  },
  {
    id: "screen_focus",
    step: 20,
    shortTitle: "Screen Focus",
    title: "Screen Zoom & Pan Focus",
    phase: "Overlays",
    whyNow:
      "Smoothly zoom into any macOS screenshot or timeline clip, pan left-to-right across waypoints with spotlight/highlight emphasis and synced whoosh SFX, plus 1-click Undo/Remove.",
    icon: ZoomIn,
  },
  {
    id: "wallpaper_bg",
    step: 21,
    shortTitle: "Wallpaper V1",
    title: "Background Wallpaper (V1)",
    phase: "Visual Base",
    whyNow:
      "Auto-detects your macOS wallpaper clip or Compound Clip in Resolve Media Pool, shifts existing video tracks up (+1) preserving properties & audio, tiles video-only to timeline end, and locks Track V1.",
    icon: Layers,
  },
  {
    id: "compound_split",
    step: 22,
    shortTitle: "Split & Compound",
    title: "Track Split & Compound (V2 → V3)",
    phase: "Visual Base",
    whyNow:
      "Duplicates all V2 clips to V3 (video only, zero duplicate audio), merges V2 into 'macOS_screen' and V3 into 'facecam' native Compound/Fusion clips, and inspects all Compound & Fusion clips in Resolve.",
    icon: Boxes,
  },
] as const;

interface WorkflowStepperProps {
  activeTab: TabId;
  onSelectTab: (tab: TabId) => void;
  completedTabs: Set<TabId>;
  onToggleCompleted: (tab: TabId) => void;
  onCompleteAndNext: () => void;
  onResetProgress: () => void;
  sourceMode: "resolve_timeline" | "file";
  onSourceModeChange: (mode: "resolve_timeline" | "file") => void;
  filePath: string;
  onFilePathChange: (path: string) => void;
  projectName?: string | null;
}

export function WorkflowStepper({
  activeTab,
  onSelectTab,
  completedTabs,
  onToggleCompleted,
  onCompleteAndNext,
  onResetProgress,
  sourceMode,
  onSourceModeChange,
  filePath,
  onFilePathChange,
  projectName,
}: WorkflowStepperProps) {
  const activeIdx = Math.max(
    0,
    WORKFLOW_STEPS.findIndex((s) => s.id === activeTab)
  );
  const currentStep = WORKFLOW_STEPS[activeIdx];
  const prevStep = activeIdx > 0 ? WORKFLOW_STEPS[activeIdx - 1] : null;
  const nextStep = activeIdx < WORKFLOW_STEPS.length - 1 ? WORKFLOW_STEPS[activeIdx + 1] : null;
  const isCurrentDone = completedTabs.has(currentStep.id);
  const completedCount = completedTabs.size;

  return (
    <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/50 p-3.5">
      {/* Top Row: Pipeline Header + Progress + Source Selector */}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <span className="text-xs font-semibold uppercase tracking-wider text-zinc-300">
            Editing Order
          </span>
          <span className="rounded-full border border-amber-500/30 bg-amber-500/10 px-2.5 py-0.5 font-mono text-[11px] font-medium text-amber-300">
            Step {currentStep.step} / {WORKFLOW_STEPS.length}
          </span>
          <span
            className={`rounded-full border px-2.5 py-0.5 text-[11px] font-medium ${
              completedCount === WORKFLOW_STEPS.length
                ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                : "border-zinc-700 bg-zinc-950 text-zinc-400"
            }`}
          >
            {completedCount}/{WORKFLOW_STEPS.length} done
            {projectName ? ` · ${projectName}` : ""}
          </span>
          {completedCount > 0 && (
            <button
              type="button"
              onClick={onResetProgress}
              title="Reset completed workflow steps"
              className="inline-flex items-center gap-1 rounded-md border border-zinc-800 bg-zinc-950 px-2 py-0.5 text-[11px] text-zinc-400 transition hover:border-zinc-700 hover:text-zinc-200"
            >
              <RotateCcw className="h-3 w-3" />
              Reset
            </button>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className="text-zinc-400">Source:</span>
          <select
            value={sourceMode}
            onChange={(e) => onSourceModeChange(e.target.value as "resolve_timeline" | "file")}
            className="rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200"
          >
            <option value="resolve_timeline">Active Resolve Timeline</option>
            <option value="file">Standalone Local File</option>
          </select>
          {sourceMode === "file" && (
            <input
              type="text"
              placeholder="/Users/kanchannath/Downloads/video.mp4"
              value={filePath}
              onChange={(e) => onFilePathChange(e.target.value)}
              className="w-64 rounded-lg border border-zinc-700 bg-zinc-950 px-2.5 py-1.5 text-zinc-200 placeholder:text-zinc-600"
            />
          )}
        </div>
      </div>

      {/* Horizontal Connected Stepped Line (1 -> 10) */}
      <div className="overflow-x-auto pb-1">
        <ol
          aria-label="SilenceCut recommended feature workflow order"
          className="flex min-w-[880px] items-start justify-between"
        >
          {WORKFLOW_STEPS.map((step, idx) => {
            const Icon = step.icon;
            const isActive = step.id === activeTab;
            const isDone = completedTabs.has(step.id);
            const isLast = idx === WORKFLOW_STEPS.length - 1;

            return (
              <li key={step.id} className="relative flex flex-1 flex-col items-center">
                {/* Connecting Line to Next Step */}
                {!isLast && (
                  <div
                    aria-hidden="true"
                    className={`pointer-events-none absolute top-4 left-1/2 h-0.5 w-full transition-colors duration-300 ${
                      isDone
                        ? "bg-emerald-500/75"
                        : isActive
                          ? "bg-gradient-to-r from-amber-500/75 to-zinc-800"
                          : "bg-zinc-800"
                    }`}
                  />
                )}

                <button
                  type="button"
                  onClick={() => onSelectTab(step.id)}
                  aria-current={isActive ? "step" : undefined}
                  title={`Step ${step.step}: ${step.title} (${step.phase}) — ${step.whyNow}`}
                  className="group relative z-10 flex flex-col items-center gap-1.5 px-1 focus:outline-none"
                >
                  {/* Step Node Circle */}
                  <span
                    className={`flex h-8 w-8 items-center justify-center rounded-full border text-xs font-bold transition-all ${
                      isActive
                        ? "scale-110 border-amber-400 bg-amber-500 text-zinc-950 shadow-[0_0_14px_rgba(245,158,11,0.45)] ring-4 ring-amber-500/20"
                        : isDone
                          ? "border-emerald-400/80 bg-emerald-500/20 text-emerald-300 group-hover:bg-emerald-500/30"
                          : "border-zinc-700 bg-zinc-950 text-zinc-400 group-hover:border-zinc-500 group-hover:text-zinc-100"
                    }`}
                  >
                    {isDone && !isActive ? (
                      <Check className="h-4 w-4 stroke-[2.5]" />
                    ) : (
                      step.step
                    )}
                  </span>

                  {/* Label + Mini Icon */}
                  <span
                    className={`inline-flex items-center gap-1 whitespace-nowrap rounded-md px-1.5 py-0.5 text-[11px] font-medium transition ${
                      isActive
                        ? "bg-amber-500/15 text-amber-300"
                        : isDone
                          ? "text-emerald-300/90 group-hover:text-emerald-200"
                          : "text-zinc-400 group-hover:text-zinc-200"
                    }`}
                  >
                    <Icon className="h-3 w-3 shrink-0" />
                    {step.shortTitle}
                  </span>
                </button>
              </li>
            );
          })}
        </ol>
      </div>

      {/* Current Step Guidance & Next-Step Action Strip */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-zinc-800/90 bg-zinc-950/75 px-3 py-2 text-xs">
        <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
          <span className="shrink-0 rounded bg-zinc-800 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-zinc-300">
            {currentStep.phase}
          </span>
          <span className="shrink-0 font-semibold text-white">
            {currentStep.step}. {currentStep.title}
          </span>
          <span className="text-zinc-400">{currentStep.whyNow}</span>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {prevStep && (
            <button
              type="button"
              onClick={() => onSelectTab(prevStep.id)}
              title={`Back to Step ${prevStep.step}: ${prevStep.shortTitle}`}
              className="inline-flex items-center gap-1 rounded-lg border border-zinc-800 bg-zinc-900 px-2.5 py-1.5 text-[11px] font-medium text-zinc-300 transition hover:bg-zinc-800 hover:text-white"
            >
              <ChevronLeft className="h-3.5 w-3.5" />
              Prev
            </button>
          )}
          <button
            type="button"
            onClick={() => onToggleCompleted(currentStep.id)}
            className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-[11px] font-medium transition ${
              isCurrentDone
                ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300 hover:bg-emerald-500/25"
                : "border-zinc-700 bg-zinc-900 text-zinc-300 hover:bg-zinc-800 hover:text-white"
            }`}
          >
            <CheckCircle2 className="h-3.5 w-3.5" />
            {isCurrentDone ? "Done" : "Mark Done"}
          </button>
          {nextStep ? (
            <button
              type="button"
              onClick={onCompleteAndNext}
              className="inline-flex items-center gap-1.5 rounded-lg bg-amber-500 px-3 py-1.5 text-[11px] font-semibold text-zinc-950 transition hover:bg-amber-400"
            >
              Next: {nextStep.step}. {nextStep.shortTitle}
              <ArrowRight className="h-3.5 w-3.5" />
            </button>
          ) : (
            <button
              type="button"
              onClick={onCompleteAndNext}
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 px-3 py-1.5 text-[11px] font-semibold text-zinc-950 transition hover:bg-emerald-400"
            >
              <CheckCircle2 className="h-3.5 w-3.5" />
              Complete Workflow
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
