import React, { useState } from "react";
import { ArrowLeft, Check, Play, Plus, Workflow, X } from "lucide-react";
import type { CustomWorkflow, StepRangeMode } from "../workflowApi";
import type { PausedWorkflowRun, WorkflowCaptureSession } from "../workflowContext";

interface FeatureConnectionBarProps {
  featureId: string;
  featureTitle: string;
  workflows: CustomWorkflow[];
  captureSession: WorkflowCaptureSession | null;
  pausedRun: PausedWorkflowRun | null;
  onStartCaptureForWorkflow: (workflowId: string, rangeMode: StepRangeMode) => void;
  onCreateWorkflowAndCapture: (name: string, rangeMode: StepRangeMode) => Promise<void>;
  onChangeCaptureRangeMode: (rangeMode: StepRangeMode) => void;
  onSaveStepToWorkflow: () => Promise<void>;
  onCancelCapture: () => void;
  onResumePausedWorkflow: () => Promise<void>;
  onDismissPausedWorkflow: () => void;
  saving?: boolean;
}

export const FeatureConnectionBar: React.FC<FeatureConnectionBarProps> = ({
  featureId,
  featureTitle,
  workflows,
  captureSession,
  pausedRun,
  onStartCaptureForWorkflow,
  onCreateWorkflowAndCapture,
  onChangeCaptureRangeMode,
  onSaveStepToWorkflow,
  onCancelCapture,
  onResumePausedWorkflow,
  onDismissPausedWorkflow,
  saving = false,
}) => {
  const isWorkflowConnected = Boolean(captureSession && captureSession.featureId === featureId);
  const isPausedHere = Boolean(pausedRun && pausedRun.featureId === featureId);

  const [showQuickPicker, setShowQuickPicker] = useState(false);
  const [newWfName, setNewWfName] = useState("");
  const [quickRange, setQuickRange] = useState<StepRangeMode>("marked_range");

  return (
    <div
      className={`rounded-xl border px-3.5 py-2.5 text-xs transition ${
        isWorkflowConnected
          ? "border-amber-400/60 bg-amber-500/12 shadow-[0_0_20px_rgba(245,158,11,0.12)]"
          : isPausedHere
            ? "border-purple-400/60 bg-purple-500/12"
            : "border-zinc-800 bg-zinc-900/60"
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        {/* Left: Timeline vs Workflow Connection Toggle */}
        <div className="flex flex-wrap items-center gap-2.5">
          <span className="text-[11px] font-semibold uppercase tracking-wider text-zinc-400">
            Connected To
          </span>
          <div className="inline-flex rounded-lg border border-zinc-700 bg-zinc-950 p-0.5">
            <button
              type="button"
              onClick={() => {
                setShowQuickPicker(false);
                if (isWorkflowConnected) onCancelCapture();
              }}
              className={`rounded-md px-2.5 py-1 text-[11px] font-semibold transition ${
                !isWorkflowConnected
                  ? "bg-emerald-500/20 text-emerald-300 ring-1 ring-emerald-400/40"
                  : "text-zinc-400 hover:text-zinc-200"
              }`}
            >
              Timeline
            </button>
            <button
              type="button"
              onClick={() => {
                if (!isWorkflowConnected) {
                  setShowQuickPicker((prev) => !prev);
                }
              }}
              className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-[11px] font-semibold transition ${
                isWorkflowConnected
                  ? "bg-amber-500 text-zinc-950 shadow-sm"
                  : "text-zinc-400 hover:text-zinc-200"
              }`}
            >
              <Workflow className="h-3 w-3" />
              Workflow
            </button>
          </div>

          {isWorkflowConnected && captureSession ? (
            <span className="text-amber-200">
              Configuring <strong>{featureTitle}</strong> for{" "}
              <span className="rounded bg-amber-500/20 px-1.5 py-0.5 font-semibold text-amber-100">
                {captureSession.workflowName}
              </span>
            </span>
          ) : isPausedHere && pausedRun ? (
            <span className="text-purple-200">
              Workflow <strong>{pausedRun.workflowName}</strong> paused at Step{" "}
              {pausedRun.pausedStepIndex + 1} ({featureTitle}) — apply here, then click Continue.
            </span>
          ) : (
            <span className="text-zinc-400">
              Direct Resolve Timeline mode · switch to <strong>Workflow</strong> to save these
              settings into a reusable workflow.
            </span>
          )}
        </div>

        {/* Right: Actions */}
        {isWorkflowConnected && captureSession && (
          <div className="flex flex-wrap items-center gap-2">
            {/* Step-level Mark In/Out vs Entire Track toggle */}
            <div
              className="inline-flex rounded-lg border border-amber-500/40 bg-zinc-950 p-0.5"
              title="Default range scope for this step when the workflow uses each step's own scope"
            >
              <button
                type="button"
                onClick={() => onChangeCaptureRangeMode("marked_range")}
                className={`rounded-md px-2 py-1 text-[11px] font-medium transition ${
                  captureSession.stepRangeMode === "marked_range"
                    ? "bg-amber-500 text-zinc-950 font-semibold"
                    : "text-zinc-400 hover:text-zinc-200"
                }`}
              >
                Mark In / Out
              </button>
              <button
                type="button"
                onClick={() => onChangeCaptureRangeMode("entire_track")}
                className={`rounded-md px-2 py-1 text-[11px] font-medium transition ${
                  captureSession.stepRangeMode === "entire_track"
                    ? "bg-zinc-800 text-white"
                    : "text-zinc-400 hover:text-zinc-200"
                }`}
              >
                Entire Track
              </button>
            </div>

            <button
              type="button"
              disabled={saving}
              onClick={() => void onSaveStepToWorkflow()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-amber-500 px-3 py-1.5 text-xs font-semibold text-zinc-950 transition hover:bg-amber-400 disabled:opacity-50"
            >
              <Check className="h-3.5 w-3.5" />
              {saving ? "Saving..." : "Save Step to Workflow"}
            </button>

            <button
              type="button"
              onClick={onCancelCapture}
              className="inline-flex items-center gap-1 rounded-lg border border-zinc-700 bg-zinc-900 px-2.5 py-1.5 text-xs text-zinc-300 hover:bg-zinc-800 hover:text-white"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              Back
            </button>
          </div>
        )}

        {isPausedHere && pausedRun && !isWorkflowConnected && (
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void onResumePausedWorkflow()}
              className="inline-flex items-center gap-1.5 rounded-lg bg-purple-500 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-purple-400"
            >
              <Play className="h-3.5 w-3.5" />
              Continue Workflow →
            </button>
            <button
              type="button"
              onClick={onDismissPausedWorkflow}
              className="rounded-lg border border-zinc-700 bg-zinc-900 p-1.5 text-zinc-400 hover:text-white"
              title="Stop paused workflow"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}
      </div>

      {/* Quick Picker when user clicks Workflow button while in Timeline mode */}
      {showQuickPicker && !isWorkflowConnected && (
        <div className="mt-2.5 flex flex-wrap items-center gap-2 border-t border-zinc-800 pt-2.5">
          <span className="text-[11px] font-medium text-zinc-300">
            Attach <strong>{featureTitle}</strong> to:
          </span>
          {workflows.map((wf) => (
            <button
              key={wf.id}
              type="button"
              onClick={() => {
                setShowQuickPicker(false);
                onStartCaptureForWorkflow(wf.id, quickRange);
              }}
              className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 text-[11px] font-medium text-amber-200 hover:bg-amber-500/20"
            >
              + {wf.name}
            </button>
          ))}
          <div className="flex items-center gap-1.5">
            <input
              type="text"
              placeholder="New workflow name..."
              value={newWfName}
              onChange={(e) => setNewWfName(e.target.value)}
              className="w-44 rounded-lg border border-zinc-700 bg-zinc-950 px-2 py-1 text-[11px] text-zinc-100 placeholder:text-zinc-500"
            />
            <button
              type="button"
              disabled={!newWfName.trim()}
              onClick={async () => {
                const name = newWfName.trim();
                if (!name) return;
                setNewWfName("");
                setShowQuickPicker(false);
                await onCreateWorkflowAndCapture(name, quickRange);
              }}
              className="inline-flex items-center gap-1 rounded-lg bg-amber-500 px-2.5 py-1 text-[11px] font-semibold text-zinc-950 hover:bg-amber-400 disabled:opacity-40"
            >
              <Plus className="h-3 w-3" />
              Create &amp; Link
            </button>
          </div>
          <button
            type="button"
            onClick={() =>
              setQuickRange((r) => (r === "marked_range" ? "entire_track" : "marked_range"))
            }
            className="ml-auto rounded border border-zinc-700 bg-zinc-950 px-2 py-1 text-[10px] text-zinc-300 hover:text-white"
          >
            Default Scope: {quickRange === "marked_range" ? "Mark In / Out" : "Entire Track"}
          </button>
        </div>
      )}
    </div>
  );
};
