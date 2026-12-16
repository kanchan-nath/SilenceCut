"""Pydantic schemas for Step 19 (Auto Images Timeline Placement + Green Screen Removal)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

ImageMatchMethod = Literal[
    "exact_filename",
    "slug",
    "index_prefix",
    "order_fallback",
    "manual",
    "unmatched",
]
GreenScreenMode = Literal["prekey_png", "resolve_deltakeyer", "off"]


class AutoImageClipEntry(BaseModel):
    """Normalized image overlay timeline entry parsed from JSON manifest."""

    id: int = Field(ge=1)
    title: str
    filename: str = ""
    start_sec: float = Field(ge=0.0)
    end_sec: float | None = Field(default=None, ge=0.0)
    duration_sec: float | None = Field(default=None, ge=0.0)
    start_srt: str = ""
    end_srt: str = ""
    mode: str = ""
    style: str = ""
    anim_preset: str = ""
    spoken_cue: str = ""
    prompt: str = ""


class AutoImageManifestParseRequest(BaseModel):
    """Parse raw JSON text (or markdown-fenced JSON) into normalized image entries."""

    raw_json: str = Field(min_length=1)


class AutoImageManifestParseResponse(BaseModel):
    """Result of parsing an Auto Images JSON manifest."""

    detected_format: str
    project_format: str | None = None
    chroma_key_hex: str | None = None
    total_clips: int
    clips: list[AutoImageClipEntry]
    warnings: list[str] = Field(default_factory=list)


class AutoImageAsset(BaseModel):
    """Metadata for a single local image file discovered in a folder or upload."""

    filename: str
    stem: str
    file_path: str
    file_size_kb: float = 0.0
    width: int = 0
    height: int = 0


class AutoImageFolderScanRequest(BaseModel):
    """Scan a local directory on macOS for image overlay files."""

    folder_path: str = Field(min_length=1)


class AutoImageFolderScanResponse(BaseModel):
    """Discovered image files from a local folder or uploaded batch."""

    folder_path: str
    source_type: Literal["local_folder", "uploaded_batch"] = "local_folder"
    total_images: int
    images: list[AutoImageAsset]
    warnings: list[str] = Field(default_factory=list)


class AutoImageMatchedItem(BaseModel):
    """A manifest slot paired (or unmatched) with a local image asset."""

    clip: AutoImageClipEntry
    image: AutoImageAsset | None = None
    match_method: ImageMatchMethod = "unmatched"
    effective_duration_sec: float = Field(ge=0.05, le=5.0)
    capped_at_max: bool = False
    clamped_for_overlap: bool = False
    warning: str | None = None


class AutoImageMatchRequest(BaseModel):
    """Match parsed manifest image entries against discovered local image assets."""

    clips: list[AutoImageClipEntry] = Field(min_length=1)
    images: list[AutoImageAsset] = Field(default_factory=list)
    allow_order_fallback: bool = False
    max_duration_sec: float = Field(default=5.0, ge=0.2, le=5.0)
    prevent_overlap: bool = True
    manual_overrides: dict[str, str] = Field(
        default_factory=dict,
        description="Optional map of str(clip.id) -> image.file_path",
    )
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None


class AutoImageMatchResponse(BaseModel):
    """Complete Auto Images placement preview plan."""

    total_clips: int
    matched_count: int
    unmatched_count: int
    items: list[AutoImageMatchedItem]
    warnings: list[str] = Field(default_factory=list)


class AutoImageApplyClip(BaseModel):
    """Single resolved image clip ready for DaVinci Resolve placement."""

    id: int = Field(ge=1)
    title: str
    file_path: str
    start_sec: float = Field(ge=0.0)
    duration_sec: float = Field(default=2.0, ge=0.05, le=5.0)
    mode: str = ""
    style: str = ""
    anim_preset: str = ""
    spoken_cue: str = ""


class AutoImageApplyRequest(BaseModel):
    """Dispatch matched images to DaVinci Resolve via SilenceCut.lua."""

    clips: list[AutoImageApplyClip] = Field(min_length=1)
    bin_name: str = Field(default="SilenceCut_Images", min_length=1, max_length=80)
    video_track_index: int = Field(default=3, ge=2, le=12)
    timeline_fps: float = Field(default=24.0, gt=0.0)
    add_markers: bool = True
    replace_existing: bool = False
    use_mark_in_out: bool = False
    mark_in_sec: float | None = None
    mark_out_sec: float | None = None
    green_screen_mode: GreenScreenMode = "prekey_png"
    chroma_key_hex: str = Field(default="#00B140")
    key_similarity: float = Field(default=0.22, ge=0.01, le=0.6)
    key_blend: float = Field(default=0.08, ge=0.0, le=0.4)


class AutoImageApplyResponse(BaseModel):
    """Response from dispatching Auto Images placement to DaVinci Resolve."""

    dispatched: bool
    requested_clips: int
    green_screen_mode: GreenScreenMode
    prekeyed_count: int = 0
    resolve_payload: dict[str, Any]
    bridge_result: dict[str, Any] | None = None
