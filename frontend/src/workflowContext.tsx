import React, { createContext, useCallback, useContext, useEffect, useRef } from "react";
import type { StepRangeMode } from "./workflowApi";

export interface WorkflowStepBinding {
  getConfig: () => Record<string, unknown>;
  loadConfig?: (config: Record<string, unknown>) => void;
  getSummary?: () => string;
  getTrackIndex?: () => number | null;
}

export interface WorkflowCaptureSession {
  workflowId: string;
  workflowName: string;
  stepId?: string | null;
  featureId: string;
  featureLabel: string;
  stepRangeMode: StepRangeMode;
  initialConfig?: Record<string, unknown> | null;
}

export interface PausedWorkflowRun {
  workflowId: string;
  workflowName: string;
  pausedStepIndex: number;
  featureId: string;
  featureLabel: string;
  savedParams?: Record<string, unknown>;
}

interface WorkflowCaptureContextValue {
  captureSession: WorkflowCaptureSession | null;
  pausedRun: PausedWorkflowRun | null;
  registerBinding: (featureId: string, binding: WorkflowStepBinding) => void;
  unregisterBinding: (featureId: string) => void;
  readFeatureConfig: (featureId: string) => {
    params: Record<string, unknown>;
    summary: string;
    trackIndex: number | null;
  };
}

const WorkflowCaptureContext = createContext<WorkflowCaptureContextValue | null>(null);

export const WorkflowCaptureProvider: React.FC<{
  captureSession: WorkflowCaptureSession | null;
  pausedRun: PausedWorkflowRun | null;
  children: React.ReactNode;
}> = ({ captureSession, pausedRun, children }) => {
  const bindingsRef = useRef<Record<string, WorkflowStepBinding>>({});

  const registerBinding = useCallback((featureId: string, binding: WorkflowStepBinding) => {
    bindingsRef.current[featureId] = binding;
  }, []);

  const unregisterBinding = useCallback((featureId: string) => {
    delete bindingsRef.current[featureId];
  }, []);

  const readFeatureConfig = useCallback((featureId: string) => {
    const binding = bindingsRef.current[featureId];
    if (!binding) {
      return { params: {}, summary: "Default feature settings", trackIndex: null };
    }
    const params = binding.getConfig() ?? {};
    const summary = binding.getSummary ? binding.getSummary() : "";
    const trackIndex = binding.getTrackIndex ? binding.getTrackIndex() : null;
    return { params, summary, trackIndex };
  }, []);

  return (
    <WorkflowCaptureContext.Provider
      value={{
        captureSession,
        pausedRun,
        registerBinding,
        unregisterBinding,
        readFeatureConfig,
      }}
    >
      {children}
    </WorkflowCaptureContext.Provider>
  );
};

export function useWorkflowCaptureContext(): WorkflowCaptureContextValue {
  const ctx = useContext(WorkflowCaptureContext);
  if (!ctx) {
    throw new Error("useWorkflowCaptureContext must be used inside WorkflowCaptureProvider");
  }
  return ctx;
}

/**
 * Connect any SilenceCut feature panel to Custom Workflows in 3 lines.
 * Automatically hydrates saved settings when entering from a Workflow (or resuming a paused interactive step)
 * and exposes live panel settings whenever the user clicks "Save Step to Workflow".
 */
export function useWorkflowStepBinding(featureId: string, binding: WorkflowStepBinding): void {
  const ctx = useContext(WorkflowCaptureContext);
  const bindingRef = useRef(binding);
  bindingRef.current = binding;

  const hydratedKeyRef = useRef<string | null>(null);

  useEffect(() => {
    if (!ctx) return;
    ctx.registerBinding(featureId, {
      getConfig: () => bindingRef.current.getConfig(),
      loadConfig: (cfg) => bindingRef.current.loadConfig?.(cfg),
      getSummary: () => bindingRef.current.getSummary?.() ?? "",
      getTrackIndex: () => bindingRef.current.getTrackIndex?.() ?? null,
    });
    return () => ctx.unregisterBinding(featureId);
  }, [ctx, featureId]);

  // Hydrate when opened from a workflow step for editing
  useEffect(() => {
    if (!ctx?.captureSession) {
      hydratedKeyRef.current = null;
      return;
    }
    if (ctx.captureSession.featureId !== featureId) return;
    const key = `edit:${ctx.captureSession.workflowId}:${ctx.captureSession.stepId ?? "new"}`;
    if (hydratedKeyRef.current === key) return;
    if (
      ctx.captureSession.initialConfig &&
      Object.keys(ctx.captureSession.initialConfig).length > 0
    ) {
      bindingRef.current.loadConfig?.(ctx.captureSession.initialConfig);
    }
    hydratedKeyRef.current = key;
  }, [ctx?.captureSession, featureId]);

  // Hydrate when paused at an interactive step during workflow run
  useEffect(() => {
    if (!ctx?.pausedRun) return;
    if (ctx.pausedRun.featureId !== featureId) return;
    const key = `pause:${ctx.pausedRun.workflowId}:${ctx.pausedRun.pausedStepIndex}`;
    if (hydratedKeyRef.current === key) return;
    if (ctx.pausedRun.savedParams && Object.keys(ctx.pausedRun.savedParams).length > 0) {
      bindingRef.current.loadConfig?.(ctx.pausedRun.savedParams);
    }
    hydratedKeyRef.current = key;
  }, [ctx?.pausedRun, featureId]);
}
