export type WorkflowRangeMode = "step_default" | "entire_track" | "marked_range";
export type StepRangeMode = "entire_track" | "marked_range";
export type StepExecutionMode = "auto" | "interactive";

export interface WorkflowFeatureCatalogItem {
  feature_id: string;
  step: number;
  short_title: string;
  title: string;
  phase: string;
  description: string;
  execution_mode: StepExecutionMode;
  supports_remove: boolean;
  supports_mark_in_out: boolean;
  default_track_index: number | null;
}

export interface WorkflowStepConfig {
  id: string;
  feature_id: string;
  label: string;
  enabled: boolean;
  range_mode: StepRangeMode;
  track_index: number | null;
  summary: string;
  params: Record<string, unknown>;
  updated_at: string;
}

export interface CustomWorkflow {
  id: string;
  name: string;
  description: string;
  range_mode: WorkflowRangeMode;
  steps: WorkflowStepConfig[];
  created_at: string;
  updated_at: string;
  can_undo: boolean;
  can_redo: boolean;
}

export interface WorkflowStepRunResult {
  step_id: string;
  step_index: number;
  feature_id: string;
  label: string;
  status: "completed" | "paused_interactive" | "skipped" | "failed";
  message: string;
  removable: boolean;
  detail: Record<string, unknown>;
}

export interface WorkflowRunResponse {
  run_id: string;
  workflow_id: string;
  workflow_name: string;
  status: "completed" | "paused" | "failed";
  failed_step_index: number | null;
  paused_step_index: number | null;
  steps: WorkflowStepRunResult[];
  can_undo: boolean;
  can_redo: boolean;
  message: string;
}

export interface WorkflowHistoryActionResponse {
  action: "undo" | "redo" | "remove";
  workflow_id: string;
  steps_processed: number;
  results: WorkflowStepRunResult[];
  can_undo: boolean;
  can_redo: boolean;
  message: string;
}

async function wfFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    ...init,
  });
  if (!res.ok) {
    let detail = `HTTP ${res.status}`;
    try {
      const data = await res.json();
      if (data?.detail) detail = String(data.detail);
    } catch {
      // ignore
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export function fetchWorkflowCatalog(): Promise<WorkflowFeatureCatalogItem[]> {
  return wfFetch<WorkflowFeatureCatalogItem[]>("/api/workflows/catalog");
}

export function fetchWorkflows(): Promise<CustomWorkflow[]> {
  return wfFetch<CustomWorkflow[]>("/api/workflows");
}

export function createWorkflowApi(payload: {
  name: string;
  description?: string;
  range_mode?: WorkflowRangeMode;
}): Promise<CustomWorkflow> {
  return wfFetch<CustomWorkflow>("/api/workflows", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateWorkflowApi(
  workflowId: string,
  payload: { name?: string; description?: string; range_mode?: WorkflowRangeMode }
): Promise<CustomWorkflow> {
  return wfFetch<CustomWorkflow>(`/api/workflows/${encodeURIComponent(workflowId)}`, {
    method: "PUT",
    body: JSON.stringify(payload),
  });
}

export function duplicateWorkflowApi(workflowId: string): Promise<CustomWorkflow> {
  return wfFetch<CustomWorkflow>(
    `/api/workflows/${encodeURIComponent(workflowId)}/duplicate`,
    { method: "POST" }
  );
}

export function deleteWorkflowApi(workflowId: string): Promise<{ deleted: boolean }> {
  return wfFetch<{ deleted: boolean }>(`/api/workflows/${encodeURIComponent(workflowId)}`, {
    method: "DELETE",
  });
}

export function upsertWorkflowStepApi(
  workflowId: string,
  payload: {
    step_id?: string | null;
    feature_id: string;
    label?: string;
    enabled?: boolean;
    range_mode: StepRangeMode;
    track_index?: number | null;
    summary?: string;
    params: Record<string, unknown>;
  }
): Promise<CustomWorkflow> {
  return wfFetch<CustomWorkflow>(`/api/workflows/${encodeURIComponent(workflowId)}/steps`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function deleteWorkflowStepApi(
  workflowId: string,
  stepId: string
): Promise<CustomWorkflow> {
  return wfFetch<CustomWorkflow>(
    `/api/workflows/${encodeURIComponent(workflowId)}/steps/${encodeURIComponent(stepId)}`,
    { method: "DELETE" }
  );
}

export function reorderWorkflowStepsApi(
  workflowId: string,
  stepIds: string[]
): Promise<CustomWorkflow> {
  return wfFetch<CustomWorkflow>(
    `/api/workflows/${encodeURIComponent(workflowId)}/steps/reorder`,
    {
      method: "POST",
      body: JSON.stringify({ step_ids: stepIds }),
    }
  );
}

export function runWorkflowApi(
  workflowId: string,
  payload: {
    range_mode_override?: WorkflowRangeMode | null;
    mark_in_sec?: number | null;
    mark_out_sec?: number | null;
    start_from_step_index?: number;
    step_track_overrides?: Record<string, number>;
    timeline_fps?: number;
    timeline_width?: number;
    timeline_height?: number;
  }
): Promise<WorkflowRunResponse> {
  return wfFetch<WorkflowRunResponse>(`/api/workflows/${encodeURIComponent(workflowId)}/run`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function undoWorkflowApi(workflowId: string): Promise<WorkflowHistoryActionResponse> {
  return wfFetch<WorkflowHistoryActionResponse>(
    `/api/workflows/${encodeURIComponent(workflowId)}/undo`,
    { method: "POST" }
  );
}

export function redoWorkflowApi(workflowId: string): Promise<WorkflowHistoryActionResponse> {
  return wfFetch<WorkflowHistoryActionResponse>(
    `/api/workflows/${encodeURIComponent(workflowId)}/redo`,
    { method: "POST" }
  );
}

export function removeWorkflowEffectsApi(
  workflowId: string,
  payload: {
    range_mode_override?: WorkflowRangeMode | null;
    mark_in_sec?: number | null;
    mark_out_sec?: number | null;
    step_track_overrides?: Record<string, number>;
  }
): Promise<WorkflowHistoryActionResponse> {
  return wfFetch<WorkflowHistoryActionResponse>(
    `/api/workflows/${encodeURIComponent(workflowId)}/remove`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}
