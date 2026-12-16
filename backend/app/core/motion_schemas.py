"""Pydantic schemas for SilenceCut Motion Graphics & Eclipse Pipeline (Features 13, 14, 15)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

MotionStyle = Literal["kinetic", "motion_graphics", "eclipse"]
MotionTheme = Literal["auto", "light", "dark"]
MotionDensity = Literal["subtle", "balanced", "dense"]
AspectRatio = Literal["9:16", "16:9", "1:1"]
RenderEngine = Literal["auto", "hyperframes", "ffmpeg_fast"]


class MotionWord(BaseModel):
    """Single word with onset and offset timestamps in seconds."""

    word: str = Field(..., min_length=1)
    start: float = Field(..., ge=0.0)
    end: float = Field(..., ge=0.0)


class MotionSlot(BaseModel):
    """A single planned motion-graphic B-roll beat on the timeline."""

    id: str
    index: int
    start_sec: float = Field(..., ge=0.0)
    end_sec: float = Field(..., gt=0.0)
    duration_sec: float = Field(..., gt=0.0)
    style: MotionStyle
    world: Literal["light", "dark"] = "light"
    headline: str
    subtext: str = ""
    kicker: str = ""
    art_asset: str | None = None
    words: list[MotionWord] = Field(default_factory=list)
    spoken_cue: str = ""


class MotionPlanRequest(BaseModel):
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    """Request to plan motion-graphic B-roll slots and compile a deterministic plan.js."""

    style: MotionStyle = "eclipse"
    theme: MotionTheme = "auto"
    density: MotionDensity = "balanced"
    aspect_ratio: AspectRatio = "9:16"
    accent_color: str = Field(default="#d30d0f", pattern=r"^#[0-9A-Fa-f]{6}$")
    source_mode: Literal["resolve_timeline", "words", "script"] = "resolve_timeline"
    words: list[MotionWord] = Field(default_factory=list)
    script_text: str | None = None
    total_duration_sec: float | None = Field(default=None, gt=0.0)
    audio_track_index: int = Field(default=1, ge=1, le=16)
    model_key: Literal["tiny", "base", "small", "large-v3-turbo-q4"] = "small"
    language: str | None = None
    low_power_mode: bool = False


class MotionPlanResponse(BaseModel):
    """Planned motion slots + ready-to-render HyperFrames/GSAP plan.js."""

    style: MotionStyle
    theme: MotionTheme
    density: MotionDensity
    aspect_ratio: AspectRatio
    width: int
    height: int
    fps: int = 30
    total_duration_sec: float
    timeline_fps: float = 24.0
    timeline_name: str = ""
    slots: list[MotionSlot]
    plan_js: str
    warnings: list[str] = Field(default_factory=list)


class MotionRenderClip(BaseModel):
    """Single rendered and split .mp4 motion-graphic B-roll clip."""

    id: str
    index: int
    title: str
    file_path: str
    filename: str
    preview_url: str
    start_sec: float
    end_sec: float
    duration_sec: float
    width: int
    height: int
    fps: float
    style: MotionStyle
    spoken_cue: str = ""
    keyframe_at_zero: bool = True


class MotionRenderApplyRequest(BaseModel):
    """Render plan.js to 30fps H.264 .mp4 clips and optionally place them on Resolve Track V2."""

    style: MotionStyle = "eclipse"
    theme: MotionTheme = "auto"
    density: MotionDensity = "balanced"
    aspect_ratio: AspectRatio = "9:16"
    accent_color: str = Field(default="#d30d0f", pattern=r"^#[0-9A-Fa-f]{6}$")
    source_mode: Literal["resolve_timeline", "words", "script"] = "resolve_timeline"
    words: list[MotionWord] = Field(default_factory=list)
    script_text: str | None = None
    slots: list[MotionSlot] = Field(default_factory=list)
    plan_js: str | None = None
    total_duration_sec: float | None = Field(default=None, gt=0.0)
    audio_track_index: int = Field(default=1, ge=1, le=16)
    model_key: Literal["tiny", "base", "small", "large-v3-turbo-q4"] = "small"
    language: str | None = None
    low_power_mode: bool = False
    apply_to_resolve: bool = True
    video_track_index: int = Field(default=2, ge=1, le=12)
    add_markers: bool = True
    replace_existing: bool = False
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    bin_name: str = "SilenceCut_MotionBRoll"
    timeline_fps: float = Field(default=24.0, gt=0.0)
    render_engine: RenderEngine = "auto"


class MotionRenderApplyResponse(BaseModel):
    """Result of rendering motion-graphic clips and optionally dispatching to DaVinci Resolve."""

    job_id: str
    style: MotionStyle
    renderer_used: Literal["hyperframes", "ffmpeg_fast"]
    output_dir: str
    master_mp4_path: str | None = None
    clips: list[MotionRenderClip]
    plan_js: str
    dispatched: bool = False
    bridge_result: dict[str, Any] | None = None
    warnings: list[str] = Field(default_factory=list)
