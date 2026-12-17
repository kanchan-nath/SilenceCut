import React, { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  CheckCircle2,
  Copy,
  PauseCircle,
  Play,
  Plus,
  Redo2,
  RefreshCw,
  Sliders,
  Trash2,
  Undo2,
  Workflow,
  X,
} from "lucide-react";
import { fetchResolveMarkInOut } from "../api";
import {
  createWorkflowApi,
  deleteWorkflowApi,
  deleteWorkflowStepApi,
  duplicateWorkflowApi,
  redoWorkflowApi,
  removeWorkflowEffectsApi,
  reorderWorkflowStepsApi,
  runWorkflowApi,
  undoWorkflowApi,
  updateWorkflowApi,
  upsertWorkflowStepApi,
  type CustomWorkflow,
  type WorkflowFeatureCatalogItem,
  type WorkflowRangeMode,
  type WorkflowRunResponse,
  type WorkflowStepConfig,
} from "../workflowApi";
import type { PausedWorkflowRun } from "../workflowContext";

interface WorkflowsPanelProps {
  workflows: CustomWorkflow[];
  catalog: WorkflowFeatureCatalogItem[];
  selectedWorkflowId: string | null;
  onSelectWorkflowId: (id: string | null) => void;
  onRefreshWorkflows: () => Promise<void>;
  onConfigureStepInFeature: (
    workflow: CustomWorkflow,
    feature: WorkflowFeatureCatalogItem,
    existingStep?: WorkflowStepConfig | null
  ) => void;
  onPausedAtInteractiveStep: (paused: PausedWorkflowRun) => void;
  onClose: () => void;
  bridgeConnected: boolean;
  fps: number;
  busyLabel: string | null;
  onBusyChange: (label: string | null) => void;
  onError: (msg: string | null) => void;
  onSuccess: (msg: string | null) => void;
}

export const WorkflowsPanel: React.FC<WorkflowsPanelProps> = ({
  workflows,
  catalog,
  selectedWorkflowId,
  onSelectWorkflowId,
  onRefreshWorkflows,
  onConfigureStepInFeature,
  onPausedAtInteractiveStep,
  onClose,
  bridgeConnected,
  fps,
  busyLabel,
  onBusyChange,
  onError,
  onSuccess,
}) => {
  const [newName, setNewName] = useState("");
  const [newDesc, setNewDesc] = useState("");
  const [showAddFeaturePicker, setShowAddFeaturePicker] = useState(false);

  // Run-time range override & manual Mark In/Out
  const [runRangeMode, setRunRangeMode] = useState<WorkflowRangeMode>("marked_range");
  const [markInSec, setMarkInSec] = useState<number | null>(null);
  const [markOutSec, setMarkOutSec] = useState<number | null>(null);
  const [syncingIo, setSyncingIo] = useState(false);
  const [trackOverrides, setTrackOverrides] = useState<Record<string, number>>({});
  const [lastRun, setLastRun] = useState<WorkflowRunResponse | null>(null);

  const activeWorkflow = useMemo(
    () => workflows.find((w) => w.id === selectedWorkflowId) ?? workflows[0] ?? null,
    [workflows, selectedWorkflowId]
  );

  useEffect(() => {
    if (activeWorkflow) {
      setRunRangeMode(activeWorkflow.range_mode);
      setLastRun((prev) => (prev && prev.workflow_id === activeWorkflow.id ? prev : null));
    }
  }, [activeWorkflow?.id, activeWorkflow?.range_mode]);

  const catalogById = useMemo(() => {
    const m: Record<string, WorkflowFeatureCatalogItem> = {};
    for (const c of catalog) m[c.feature_id] = c;
    return m;
  }, [catalog]);

  const catalogByPhase = useMemo(() => {
    const groups: Record<string, WorkflowFeatureCatalogItem[]> = {};
    for (const c of catalog) {
      if (!groups[c.phase]) groups[c.phase] = [];
      groups[c.phase].push(c);
    }
    return Object.entries(groups);
  }, [catalog]);

  const handleCreate = async () => {
    const name = newName.trim();
    if (!name) return;
    onError(null);
    try {
      const created = await createWorkflowApi({
        name,
        description: newDesc.trim(),
        range_mode: "marked_range",
      });
      setNewName("");
      setNewDesc("");
      await onRefreshWorkflows();
      onSelectWorkflowId(created.id);
      setShowAddFeaturePicker(true);
      onSuccess(`Created permanent workflow "${created.name}". Add feature steps below.`);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleDuplicate = async (wfId: string) => {
    onError(null);
    try {
      const copy = await duplicateWorkflowApi(wfId);
      await onRefreshWorkflows();
      onSelectWorkflowId(copy.id);
      onSuccess(`Duplicated workflow as "${copy.name}".`);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleDelete = async (wf: CustomWorkflow) => {
    onError(null);
    try {
      await deleteWorkflowApi(wf.id);
      await onRefreshWorkflows();
      if (selectedWorkflowId === wf.id) {
        onSelectWorkflowId(null);
      }
      onSuccess(`Deleted workflow "${wf.name}".`);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    }
  };

  const handleSaveRangeMode = async (mode: WorkflowRangeMode) => {
    setRunRangeMode(mode);
    if (!activeWorkflow) return;
    try {
      await updateWorkflowApi(activeWorkflow.id, { range_mode: mode });
      await onRefreshWorkflows();
    } catch {
      // keep local selection
    }
  };

  const handleSyncResolveIo = async () => {
    setSyncingIo(true);
    try {
      const res = await fetchResolveMarkInOut();
      if (res.connected && res.has_mark_in_out && res.mark_in_sec !== null && res.mark_out_sec !== null) {
        setMarkInSec(Number(res.mark_in_sec.toFixed(2)));
        setMarkOutSec(Number(res.mark_out_sec.toFixed(2)));
        onSuccess(
          `Synced Mark In/Out from "${res.timeline_name}": ${res.mark_in_sec.toFixed(1)}s → ${res.mark_out_sec.toFixed(1)}s`
        );
      } else {
        onError("No Mark In / Out set in DaVinci Resolve (press I and O on your timeline).");
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      setSyncingIo(false);
    }
  };

  const handleMoveStep = async (index: number, delta: -1 | 1) => {
    if (!activeWorkflow) return;
    const nextIdx = index + delta;
    if (nextIdx < 0 || nextIdx >= activeWorkflow.steps.length) return;
    const ids = activeWorkflow.steps.map((s) => s.id);
    const [moved] = ids.splice(index, 1);
    ids.splice(nextIdx, 0, moved);
    await reorderWorkflowStepsApi(activeWorkflow.id, ids);
    await onRefreshWorkflows();
  };

  const handleToggleStepEnabled = async (step: WorkflowStepConfig) => {
    if (!activeWorkflow) return;
    await upsertWorkflowStepApi(activeWorkflow.id, {
      step_id: step.id,
      feature_id: step.feature_id,
      label: step.label,
      enabled: !step.enabled,
      range_mode: step.range_mode,
      track_index: step.track_index,
      summary: step.summary,
      params: step.params,
    });
    await onRefreshWorkflows();
  };

  const handleDeleteStep = async (stepId: string) => {
    if (!activeWorkflow) return;
    await deleteWorkflowStepApi(activeWorkflow.id, stepId);
    await onRefreshWorkflows();
  };

  const handleRun = async (startFromStepIndex = 0) => {
    if (!activeWorkflow) return;
    onError(null);
    onSuccess(null);
    onBusyChange(
      startFromStepIndex > 0
        ? `Retrying "${activeWorkflow.name}" from Step ${startFromStepIndex + 1}...`
        : `Running workflow "${activeWorkflow.name}" (${activeWorkflow.steps.length} step(s))...`
    );
    try {
      const res = await runWorkflowApi(activeWorkflow.id, {
        range_mode_override: runRangeMode,
        mark_in_sec: runRangeMode === "marked_range" ? markInSec : null,
        mark_out_sec: runRangeMode === "marked_range" ? markOutSec : null,
        start_from_step_index: startFromStepIndex,
        step_track_overrides: trackOverrides,
        timeline_fps: fps,
      });
      setLastRun(res);
      await onRefreshWorkflows();
      if (res.status === "completed") {
        onSuccess(res.message);
      } else if (res.status === "paused" && res.paused_step_index !== null) {
        const pausedStep = res.steps.find((s) => s.step_index === res.paused_step_index);
        if (pausedStep) {
          onPausedAtInteractiveStep({
            workflowId: activeWorkflow.id,
            workflowName: activeWorkflow.name,
            pausedStepIndex: res.paused_step_index,
            featureId: pausedStep.feature_id,
            featureLabel: pausedStep.label,
            savedParams: (pausedStep.detail?.params as Record<string, unknown>) ?? {},
          });
        }
        onSuccess(res.message);
      } else if (res.status === "failed") {
        onError(res.message);
      }
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleUndo = async () => {
    if (!activeWorkflow) return;
    onError(null);
    onSuccess(null);
    onBusyChange(`Undoing last run of "${activeWorkflow.name}" in reverse order...`);
    try {
      const res = await undoWorkflowApi(activeWorkflow.id);
      await onRefreshWorkflows();
      onSuccess(res.message);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleRedo = async () => {
    if (!activeWorkflow) return;
    onError(null);
    onSuccess(null);
    onBusyChange(`Redoing "${activeWorkflow.name}"...`);
    try {
      const res = await redoWorkflowApi(activeWorkflow.id);
      await onRefreshWorkflows();
      onSuccess(res.message);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  const handleRemoveEffects = async () => {
    if (!activeWorkflow) return;
    onError(null);
    onSuccess(null);
    onBusyChange(`Removing applied effects for "${activeWorkflow.name}"...`);
    try {
      const res = await removeWorkflowEffectsApi(activeWorkflow.id, {
        range_mode_override: runRangeMode,
        mark_in_sec: runRangeMode === "marked_range" ? markInSec : null,
        mark_out_sec: runRangeMode === "marked_range" ? markOutSec : null,
        step_track_overrides: trackOverrides,
      });
      await onRefreshWorkflows();
      onSuccess(res.message);
    } catch (err) {
      onError(err instanceof Error ? err.message : String(err));
    } finally {
      onBusyChange(null);
    }
  };

  return (
    <div className="space-y-4">
      {/* Studio Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-500/35 bg-amber-500/10 px-4 py-3">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-amber-500/20 text-amber-300 ring-1 ring-amber-400/40">
            <Workflow className="h-5 w-5" />
          </div>
          <div>
            <h2 className="text-sm font-semibold text-white">
              Custom Workflows Studio (Global &amp; Permanent)
            </h2>
            <p className="text-xs text-amber-100/80">
              Chain any of SilenceCut&apos;s {catalog.length} features in order. Saved permanently to{" "}
              <code className="rounded bg-black/30 px-1 py-0.5 font-mono text-[10px]">
                ~/.silencecut/workflows.json
              </code>{" "}
              — survives project close &amp; deletion.
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-1.5 text-xs font-medium text-zinc-200 hover:bg-zinc-800"
        >
          <X className="h-3.5 w-3.5" />
          Back to Features
        </button>
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-12">
        {/* LEFT COLUMN: Saved Workflows List + New Workflow */}
        <section className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4 lg:col-span-4">
          <div className="space-y-2">
            <div className="text-xs font-semibold uppercase tracking-wider text-zinc-400">
              Create New Workflow
            </div>
            <input
              type="text"
              placeholder="e.g. Facecam Spotlight (Frame + Breathe)"
              value={newName}
              onChange={(e) => setNewName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") void handleCreate();
              }}
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-xs text-white placeholder:text-zinc-500"
            />
            <input
              type="text"
              placeholder="Optional description..."
              value={newDesc}
              onChange={(e) => setNewDesc(e.target.value)}
              className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-1.5 text-xs text-zinc-200 placeholder:text-zinc-600"
            />
            <button
              type="button"
              disabled={!newName.trim()}
              onClick={() => void handleCreate()}
              className="flex w-full items-center justify-center gap-1.5 rounded-lg bg-amber-500 px-3 py-2 text-xs font-semibold text-zinc-950 transition hover:bg-amber-400 disabled:opacity-40"
            >
              <Plus className="h-3.5 w-3.5" />
              New Workflow
            </button>
          </div>

          <div className="space-y-2 border-t border-zinc-800 pt-3">
            <div className="flex items-center justify-between text-xs font-semibold uppercase tracking-wider text-zinc-400">
              <span>Saved Workflows ({workflows.length})</span>
            </div>
            {workflows.length === 0 ? (
              <div className="rounded-lg border border-dashed border-zinc-800 bg-zinc-950/60 p-4 text-center text-xs text-zinc-500">
                No workflows yet. Create one above, then click <strong>+ Add Feature Step</strong>{" "}
                to configure features directly on their real pages.
              </div>
            ) : (
              <div className="space-y-2">
                {workflows.map((wf) => {
                  const isSelected = activeWorkflow?.id === wf.id;
                  return (
                    <div
                      key={wf.id}
                      onClick={() => onSelectWorkflowId(wf.id)}
                      className={`cursor-pointer rounded-xl border p-3 transition ${
                        isSelected
                          ? "border-amber-400/70 bg-amber-500/12"
                          : "border-zinc-800 bg-zinc-950/70 hover:border-zinc-700"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <div className="truncate text-xs font-semibold text-white">
                            {wf.name}
                          </div>
                          {wf.description && (
                            <div className="mt-0.5 truncate text-[11px] text-zinc-400">
                              {wf.description}
                            </div>
                          )}
                          <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[10px]">
                            <span className="rounded bg-zinc-800 px-1.5 py-0.5 font-mono text-zinc-300">
                              {wf.steps.length} {wf.steps.length === 1 ? "step" : "steps"}
                            </span>
                            <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-amber-300">
                              {wf.range_mode === "marked_range"
                                ? "Mark In/Out"
                                : wf.range_mode === "entire_track"
                                  ? "Entire Track"
                                  : "Per-Step Scope"}
                            </span>
                          </div>
                        </div>
                        <div className="flex items-center gap-1">
                          <button
                            type="button"
                            title="Duplicate workflow"
                            onClick={(e) => {
                              e.stopPropagation();
                              void handleDuplicate(wf.id);
                            }}
                            className="rounded p-1 text-zinc-400 hover:bg-zinc-800 hover:text-white"
                          >
                            <Copy className="h-3.5 w-3.5" />
                          </button>
                          <button
                            type="button"
                            title="Delete workflow"
                            onClick={(e) => {
                              e.stopPropagation();
                              void handleDelete(wf);
                            }}
                            className="rounded p-1 text-zinc-400 hover:bg-red-500/20 hover:text-red-300"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        </section>

        {/* RIGHT COLUMN: Active Workflow Editor, Steps & Execution */}
        <section className="space-y-4 lg:col-span-8">
          {!activeWorkflow ? (
            <div className="rounded-xl border border-dashed border-zinc-800 bg-zinc-900/30 p-10 text-center text-xs text-zinc-400">
              Create or select a workflow on the left to build your multi-feature automation.
            </div>
          ) : (
            <>
              {/* Scope & Run Controls Card */}
              <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <h3 className="text-base font-semibold text-white">{activeWorkflow.name}</h3>
                    {activeWorkflow.description && (
                      <p className="text-xs text-zinc-400">{activeWorkflow.description}</p>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={
                        !bridgeConnected || activeWorkflow.steps.length === 0 || Boolean(busyLabel)
                      }
                      onClick={() => void handleRun(0)}
                      className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 px-4 py-2 text-xs font-semibold text-zinc-950 transition hover:bg-emerald-400 disabled:opacity-40"
                    >
                      <Play className="h-3.5 w-3.5" />
                      Run Workflow
                    </button>
                    {lastRun &&
                      lastRun.workflow_id === activeWorkflow.id &&
                      lastRun.status === "failed" &&
                      lastRun.failed_step_index !== null && (
                        <button
                          type="button"
                          disabled={Boolean(busyLabel)}
                          onClick={() => void handleRun(lastRun.failed_step_index!)}
                          className="inline-flex items-center gap-1.5 rounded-lg bg-amber-500 px-3 py-2 text-xs font-semibold text-zinc-950 hover:bg-amber-400"
                        >
                          <RefreshCw className="h-3.5 w-3.5" />
                          Retry from Step {lastRun.failed_step_index + 1}
                        </button>
                      )}
                  </div>
                </div>

                {/* Workflow-Level Range Toggle */}
                <div className="space-y-2 rounded-xl border border-zinc-800 bg-zinc-950/70 p-3 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold text-zinc-300">
                      Workflow Apply Scope (Whole Workflow Toggle)
                    </span>
                    <div className="inline-flex rounded-lg border border-zinc-700 bg-zinc-900 p-0.5 text-[11px]">
                      {(
                        [
                          ["marked_range", "Mark In / Out"],
                          ["entire_track", "Entire Track"],
                          ["step_default", "Each Step's Own"],
                        ] as Array<[WorkflowRangeMode, string]>
                      ).map(([mode, label]) => (
                        <button
                          key={mode}
                          type="button"
                          onClick={() => void handleSaveRangeMode(mode)}
                          className={`rounded-md px-2.5 py-1 font-medium transition ${
                            runRangeMode === mode
                              ? "bg-amber-500 text-zinc-950 font-semibold"
                              : "text-zinc-400 hover:text-zinc-200"
                          }`}
                        >
                          {label}
                        </button>
                      ))}
                    </div>
                  </div>

                  {runRangeMode === "marked_range" && (
                    <div className="flex flex-wrap items-center gap-2 pt-1">
                      <button
                        type="button"
                        disabled={syncingIo || !bridgeConnected}
                        onClick={() => void handleSyncResolveIo()}
                        className="rounded-lg border border-amber-500/40 bg-amber-500/15 px-2.5 py-1 text-[11px] font-medium text-amber-200 hover:bg-amber-500/25 disabled:opacity-45"
                      >
                        {syncingIo ? "Syncing..." : "Sync Resolve I / O"}
                      </button>
                      <label className="flex items-center gap-1 text-[11px] text-zinc-400">
                        In (s):
                        <input
                          type="number"
                          step={0.1}
                          min={0}
                          placeholder="Auto"
                          value={markInSec ?? ""}
                          onChange={(e) =>
                            setMarkInSec(e.target.value === "" ? null : Number(e.target.value))
                          }
                          className="w-20 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-zinc-100"
                        />
                      </label>
                      <label className="flex items-center gap-1 text-[11px] text-zinc-400">
                        Out (s):
                        <input
                          type="number"
                          step={0.1}
                          min={0}
                          placeholder="Auto"
                          value={markOutSec ?? ""}
                          onChange={(e) =>
                            setMarkOutSec(e.target.value === "" ? null : Number(e.target.value))
                          }
                          className="w-20 rounded border border-zinc-700 bg-zinc-900 px-2 py-1 text-zinc-100"
                        />
                      </label>
                      <span className="text-[10px] text-zinc-500">
                        Leave blank to auto-read live Resolve Mark In / Out when clicking Run.
                      </span>
                    </div>
                  )}
                </div>

                {/* Safety Recovery Bar: Undo / Redo / Remove Effects */}
                <div className="flex flex-wrap items-center justify-between gap-2 border-t border-zinc-800 pt-3 text-xs">
                  <span className="text-[11px] text-zinc-400">
                    Accident Recovery (Reverse-Order Undo, Redo &amp; Clean Remove)
                  </span>
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      disabled={!activeWorkflow.can_undo || !bridgeConnected || Boolean(busyLabel)}
                      onClick={() => void handleUndo()}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-500/10 px-3 py-1.5 text-xs font-medium text-sky-200 hover:bg-sky-500/20 disabled:opacity-35"
                    >
                      <Undo2 className="h-3.5 w-3.5" />
                      Undo Last Run
                    </button>
                    <button
                      type="button"
                      disabled={!activeWorkflow.can_redo || !bridgeConnected || Boolean(busyLabel)}
                      onClick={() => void handleRedo()}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-purple-500/40 bg-purple-500/10 px-3 py-1.5 text-xs font-medium text-purple-200 hover:bg-purple-500/20 disabled:opacity-35"
                    >
                      <Redo2 className="h-3.5 w-3.5" />
                      Redo
                    </button>
                    <button
                      type="button"
                      disabled={
                        activeWorkflow.steps.length === 0 || !bridgeConnected || Boolean(busyLabel)
                      }
                      onClick={() => void handleRemoveEffects()}
                      className="inline-flex items-center gap-1.5 rounded-lg border border-red-500/40 bg-red-500/10 px-3 py-1.5 text-xs font-medium text-red-200 hover:bg-red-500/20 disabled:opacity-35"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      Remove Effects
                    </button>
                  </div>
                </div>
              </div>

              {/* Ordered Steps List */}
              <div className="space-y-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h4 className="text-sm font-semibold text-white">
                    Workflow Steps ({activeWorkflow.steps.length})
                  </h4>
                  <button
                    type="button"
                    onClick={() => setShowAddFeaturePicker((v) => !v)}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-amber-500 px-3 py-1.5 text-xs font-semibold text-zinc-950 hover:bg-amber-400"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    {showAddFeaturePicker ? "Hide Feature Picker" : "Add Feature Step"}
                  </button>
                </div>

                {/* Dynamic 20-Feature Picker */}
                {showAddFeaturePicker && (
                  <div className="space-y-3 rounded-xl border border-amber-500/35 bg-zinc-950/90 p-3.5">
                    <div className="text-xs text-amber-200">
                      Click any SilenceCut feature below — you&apos;ll be redirected to its real
                      panel in <strong>Workflow Mode</strong> so you can configure every micro
                      setting and click <strong>Save Step to Workflow</strong>.
                    </div>
                    <div className="space-y-2.5">
                      {catalogByPhase.map(([phase, items]) => (
                        <div key={phase} className="space-y-1.5">
                          <div className="text-[10px] font-semibold uppercase tracking-wider text-zinc-500">
                            {phase}
                          </div>
                          <div className="grid grid-cols-2 gap-1.5 sm:grid-cols-3">
                            {items.map((feat) => (
                              <button
                                key={feat.feature_id}
                                type="button"
                                onClick={() => {
                                  setShowAddFeaturePicker(false);
                                  onConfigureStepInFeature(activeWorkflow, feat, null);
                                }}
                                className="flex flex-col items-start rounded-lg border border-zinc-800 bg-zinc-900/80 px-2.5 py-2 text-left transition hover:border-amber-400/70 hover:bg-amber-500/10"
                              >
                                <div className="flex w-full items-center justify-between gap-1">
                                  <span className="text-xs font-semibold text-zinc-100">
                                    {feat.step}. {feat.short_title}
                                  </span>
                                  <span
                                    className={`rounded px-1 py-0.5 text-[9px] font-semibold uppercase ${
                                      feat.execution_mode === "auto"
                                        ? "bg-emerald-500/15 text-emerald-300"
                                        : "bg-purple-500/15 text-purple-300"
                                    }`}
                                  >
                                    {feat.execution_mode === "auto" ? "Auto" : "Interactive"}
                                  </span>
                                </div>
                                <span className="mt-0.5 line-clamp-1 text-[10px] text-zinc-400">
                                  {feat.description}
                                </span>
                              </button>
                            ))}
                          </div>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {activeWorkflow.steps.length === 0 ? (
                  <div className="rounded-lg border border-dashed border-zinc-800 bg-zinc-950/60 p-6 text-center text-xs text-zinc-500">
                    No steps yet. Click <strong>+ Add Feature Step</strong> to pick your first
                    feature (for example: Step 1 <strong>Frame &amp; Mask</strong>, Step 2{" "}
                    <strong>Dynamic Zoom</strong>).
                  </div>
                ) : (
                  <div className="space-y-2">
                    {activeWorkflow.steps.map((step, idx) => {
                      const feat = catalogById[step.feature_id];
                      const stepRun =
                        lastRun && lastRun.workflow_id === activeWorkflow.id
                          ? lastRun.steps.find((r) => r.step_id === step.id)
                          : null;
                      const effectiveTrack = trackOverrides[step.id] ?? step.track_index;

                      return (
                        <div
                          key={step.id}
                          className={`rounded-xl border p-3 transition ${
                            !step.enabled
                              ? "border-zinc-800/70 bg-zinc-950/40 opacity-55"
                              : stepRun?.status === "failed"
                                ? "border-red-500/50 bg-red-500/10"
                                : stepRun?.status === "completed"
                                  ? "border-emerald-500/40 bg-emerald-500/5"
                                  : stepRun?.status === "paused_interactive"
                                    ? "border-purple-500/50 bg-purple-500/10"
                                    : "border-zinc-800 bg-zinc-950/80"
                          }`}
                        >
                          <div className="flex flex-wrap items-center justify-between gap-2">
                            <div className="flex min-w-0 flex-1 items-center gap-2.5">
                              <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-amber-500/20 font-mono text-xs font-bold text-amber-300">
                                {idx + 1}
                              </span>
                              <div className="min-w-0">
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <span className="text-xs font-semibold text-white">
                                    {step.label}
                                  </span>
                                  <span
                                    className={`rounded px-1.5 py-0.5 text-[10px] font-medium ${
                                      feat?.execution_mode === "auto"
                                        ? "bg-emerald-500/15 text-emerald-300"
                                        : "bg-purple-500/15 text-purple-300"
                                    }`}
                                  >
                                    {feat?.execution_mode === "auto" ? "Auto" : "Interactive"}
                                  </span>
                                  <span className="rounded bg-zinc-800 px-1.5 py-0.5 text-[10px] text-zinc-300">
                                    Step Scope:{" "}
                                    {step.range_mode === "marked_range"
                                      ? "Mark In/Out"
                                      : "Entire Track"}
                                  </span>
                                </div>
                                <div className="mt-0.5 truncate text-[11px] text-zinc-400">
                                  {step.summary || "Saved feature settings"}
                                </div>
                              </div>
                            </div>

                            <div className="flex flex-wrap items-center gap-1.5 text-xs">
                              {/* Optional Quick Track Override */}
                              <select
                                title="Optional track override for this run"
                                value={effectiveTrack ?? ""}
                                onChange={(e) => {
                                  const v = e.target.value;
                                  setTrackOverrides((prev) => {
                                    const next = { ...prev };
                                    if (!v) delete next[step.id];
                                    else next[step.id] = Number(v);
                                    return next;
                                  });
                                }}
                                className="rounded-lg border border-zinc-700 bg-zinc-900 px-2 py-1 text-[11px] text-zinc-200"
                              >
                                <option value="">Track: Auto</option>
                                {[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12].map((n) => (
                                  <option key={n} value={n}>
                                    Track {n}
                                  </option>
                                ))}
                              </select>

                              <button
                                type="button"
                                onClick={() => {
                                  if (feat) {
                                    onConfigureStepInFeature(activeWorkflow, feat, step);
                                  }
                                }}
                                title="Open real feature page in Workflow Mode to edit settings"
                                className="inline-flex items-center gap-1 rounded-lg border border-amber-500/40 bg-amber-500/10 px-2.5 py-1 text-[11px] font-medium text-amber-200 hover:bg-amber-500/20"
                              >
                                <Sliders className="h-3 w-3" />
                                Configure
                              </button>

                              <button
                                type="button"
                                onClick={() => void handleToggleStepEnabled(step)}
                                className={`rounded-lg border px-2 py-1 text-[10px] font-medium ${
                                  step.enabled
                                    ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-300"
                                    : "border-zinc-700 bg-zinc-900 text-zinc-400"
                                }`}
                              >
                                {step.enabled ? "On" : "Off"}
                              </button>

                              <button
                                type="button"
                                disabled={idx === 0}
                                onClick={() => void handleMoveStep(idx, -1)}
                                className="rounded border border-zinc-800 bg-zinc-900 p-1 text-zinc-400 hover:text-white disabled:opacity-30"
                                title="Move step up"
                              >
                                <ArrowUp className="h-3 w-3" />
                              </button>
                              <button
                                type="button"
                                disabled={idx === activeWorkflow.steps.length - 1}
                                onClick={() => void handleMoveStep(idx, 1)}
                                className="rounded border border-zinc-800 bg-zinc-900 p-1 text-zinc-400 hover:text-white disabled:opacity-30"
                                title="Move step down"
                              >
                                <ArrowDown className="h-3 w-3" />
                              </button>
                              <button
                                type="button"
                                onClick={() => void handleDeleteStep(step.id)}
                                className="rounded border border-zinc-800 bg-zinc-900 p-1 text-zinc-400 hover:bg-red-500/20 hover:text-red-300"
                                title="Remove step from workflow"
                              >
                                <Trash2 className="h-3 w-3" />
                              </button>
                            </div>
                          </div>

                          {stepRun && (
                            <div className="mt-2 flex items-center gap-1.5 border-t border-zinc-800/70 pt-2 text-[11px]">
                              {stepRun.status === "completed" && (
                                <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                              )}
                              {stepRun.status === "failed" && (
                                <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-red-400" />
                              )}
                              {stepRun.status === "paused_interactive" && (
                                <PauseCircle className="h-3.5 w-3.5 shrink-0 text-purple-400" />
                              )}
                              <span
                                className={
                                  stepRun.status === "failed"
                                    ? "text-red-200"
                                    : stepRun.status === "paused_interactive"
                                      ? "text-purple-200"
                                      : "text-emerald-200"
                                }
                              >
                                {stepRun.message}
                              </span>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
};
