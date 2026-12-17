"""Pydantic schemas for Global Custom Workflows (multi-step reusable SilenceCut automations)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

WorkflowRangeMode = Literal["step_default", "entire_track", "marked_range"]
StepRangeMode = Literal["entire_track", "marked_range"]
StepExecutionMode = Literal["auto", "interactive"]


class WorkflowFeatureCatalogItem(BaseModel):
    """Metadata for a SilenceCut feature dynamically registered in the Workflows system."""

    feature_id: str
    step: int
    short_title: str
    title: str
    phase: str
    description: str = ""
    execution_mode: StepExecutionMode = "auto"
    supports_remove: bool = False
    supports_mark_in_out: bool = True
    default_track_index: int | None = None


class WorkflowStepConfig(BaseModel):
    """One saved feature step inside a Custom Workflow."""

    id: str
    feature_id: str
    label: str
    enabled: bool = True
    range_mode: StepRangeMode = "marked_range"
    track_index: int | None = None
    summary: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    updated_at: str = ""


class CustomWorkflow(BaseModel):
    """A permanent, project-independent custom multi-feature workflow."""

    id: str
    name: str
    description: str = ""
    range_mode: WorkflowRangeMode = "marked_range"
    steps: list[WorkflowStepConfig] = Field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""
    can_undo: bool = False
    can_redo: bool = False


class WorkflowCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    description: str = Field(default="", max_length=400)
    range_mode: WorkflowRangeMode = "marked_range"


class WorkflowUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=400)
    range_mode: WorkflowRangeMode | None = None


class WorkflowStepUpsertRequest(BaseModel):
    step_id: str | None = None
    feature_id: str = Field(..., min_length=1)
    label: str | None = None
    enabled: bool = True
    range_mode: StepRangeMode = "marked_range"
    track_index: int | None = None
    summary: str = ""
    params: dict[str, Any] = Field(default_factory=dict)


class WorkflowReorderStepsRequest(BaseModel):
    step_ids: list[str] = Field(..., min_length=1)


class WorkflowRunRequest(BaseModel):
    workflow_id: str | None = None
    range_mode_override: WorkflowRangeMode | None = None
    mark_in_sec: float | None = Field(default=None, ge=0.0)
    mark_out_sec: float | None = Field(default=None, ge=0.0)
    start_from_step_index: int = Field(default=0, ge=0)
    step_track_overrides: dict[str, int] = Field(default_factory=dict)
    timeline_fps: float = Field(default=24.0, gt=0.0, le=240.0)
    timeline_width: int = Field(default=1920, ge=320, le=7680)
    timeline_height: int = Field(default=1080, ge=240, le=4320)


class WorkflowStepRunResult(BaseModel):
    step_id: str
    step_index: int
    feature_id: str
    label: str
    status: Literal["completed", "paused_interactive", "skipped", "failed"]
    message: str
    removable: bool = False
    detail: dict[str, Any] = Field(default_factory=dict)


class WorkflowRunResponse(BaseModel):
    run_id: str
    workflow_id: str
    workflow_name: str
    status: Literal["completed", "paused", "failed"]
    failed_step_index: int | None = None
    paused_step_index: int | None = None
    steps: list[WorkflowStepRunResult] = Field(default_factory=list)
    can_undo: bool = False
    can_redo: bool = False
    message: str = ""


class WorkflowRemoveRequest(BaseModel):
    range_mode_override: WorkflowRangeMode | None = None
    mark_in_sec: float | None = Field(default=None, ge=0.0)
    mark_out_sec: float | None = Field(default=None, ge=0.0)
    step_track_overrides: dict[str, int] = Field(default_factory=dict)


class WorkflowHistoryActionResponse(BaseModel):
    action: Literal["undo", "redo", "remove"]
    workflow_id: str
    steps_processed: int = 0
    results: list[WorkflowStepRunResult] = Field(default_factory=list)
    can_undo: bool = False
    can_redo: bool = False
    message: str = ""
