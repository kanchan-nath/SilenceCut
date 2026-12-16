"""Pydantic schemas for Tab 7 (Auto B-Roll Timeline Placement)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

MatchMethod = Literal["exact_filename", "slug", "index_prefix", "order_fallback", "manual", "unmatched"]
AudioMode = Literal["include_sfx", "video_only"]


class BrollClipEntry(BaseModel):
    """Normalized B-roll timeline entry parsed from any supported JSON manifest."""

    id: int = Field(ge=1)
    title: str
    filename: str = ""
    start_sec: float = Field(ge=0.0)
    end_sec: float | None = Field(default=None, ge=0.0)
    duration_sec: float | None = Field(default=None, ge=0.0)
    start_srt: str = ""
    end_srt: str = ""
    style: str = ""
    spoken_cue: str = ""
    prompt: str = ""
    sfx_enabled: bool = True
    music_allowed: bool = False


class BrollManifestParseRequest(BaseModel):
    """Parse raw JSON text (or markdown-fenced JSON) into normalized B-roll entries."""

    raw_json: str = Field(min_length=1)


class BrollManifestParseResponse(BaseModel):
    """Result of parsing a B-roll JSON manifest."""

    detected_format: str
    project_format: str | None = None
    audio_policy: str | None = None
    total_clips: int
    clips: list[BrollClipEntry]
    warnings: list[str] = Field(default_factory=list)


class BrollVideoAsset(BaseModel):
    """Metadata for a single local B-roll video file discovered in a folder or upload."""

    filename: str
    stem: str
    file_path: str
    file_size_mb: float = 0.0
    duration_sec: float = 0.0
    fps: float = 24.0
    width: int = 0
    height: int = 0
    has_audio: bool = False


class BrollFolderScanRequest(BaseModel):
    """Scan a local directory on macOS for B-roll video clips."""

    folder_path: str = Field(min_length=1)


class BrollFolderScanResponse(BaseModel):
    """Discovered video clips from a local folder or uploaded batch."""

    folder_path: str
    source_type: Literal["local_folder", "uploaded_batch"] = "local_folder"
    total_videos: int
    videos: list[BrollVideoAsset]
    warnings: list[str] = Field(default_factory=list)


class BrollMatchedItem(BaseModel):
    """A manifest slot paired (or unmatched) with a local video asset."""

    clip: BrollClipEntry
    video: BrollVideoAsset | None = None
    match_method: MatchMethod = "unmatched"
    effective_duration_sec: float | None = None
    trimmed_to_window: bool = False
    clamped_for_overlap: bool = False
    warning: str | None = None


class BrollMatchRequest(BaseModel):
    """Match parsed manifest clips against discovered local video assets."""

    clips: list[BrollClipEntry] = Field(min_length=1)
    videos: list[BrollVideoAsset] = Field(default_factory=list)
    allow_order_fallback: bool = True
    trim_to_end: bool = True
    prevent_overlap: bool = True
    manual_overrides: dict[str, str] = Field(
        default_factory=dict,
        description="Optional map of str(clip.id) -> video.file_path",
    )
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None


class BrollMatchResponse(BaseModel):
    """Complete B-roll placement preview plan."""

    total_clips: int
    matched_count: int
    unmatched_count: int
    items: list[BrollMatchedItem]
    warnings: list[str] = Field(default_factory=list)


class BrollApplyClip(BaseModel):
    """Single resolved B-roll clip ready for DaVinci Resolve placement."""

    id: int = Field(ge=1)
    title: str
    file_path: str
    start_sec: float = Field(ge=0.0)
    target_duration_sec: float | None = Field(default=None, ge=0.05)
    source_duration_sec: float = Field(default=0.0, ge=0.0)
    source_fps: float = Field(default=24.0, gt=0.0)
    has_audio: bool = False
    style: str = ""
    spoken_cue: str = ""


class BrollApplyRequest(BaseModel):
    """Dispatch matched B-roll clips to DaVinci Resolve via SilenceCut.lua."""

    clips: list[BrollApplyClip] = Field(min_length=1)
    bin_name: str = Field(default="SilenceCut_BRoll", min_length=1, max_length=80)
    video_track_index: int = Field(default=2, ge=2, le=12)
    audio_track_index: int = Field(default=5, ge=2, le=12)
    audio_mode: AudioMode = "include_sfx"
    timeline_fps: float = Field(default=24.0, gt=0.0)
    add_markers: bool = True
    replace_existing: bool = False
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None


class BrollApplyResponse(BaseModel):
    """Response from dispatching B-roll placement to DaVinci Resolve."""

    dispatched: bool
    requested_clips: int
    resolve_payload: dict[str, Any]
    bridge_result: dict[str, Any] | None = None
