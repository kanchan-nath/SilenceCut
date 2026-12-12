"""Local Motion Graphics renderer service (HyperFrames + GSAP + FFmpeg).

Renders any generated `plan.js` to 30 fps H.264 (`libx264`, `yuv420p`) `.mp4` clips
with guaranteed frame-0 keyframes for DaVinci Resolve Track V2, saved persistently under
`~/Movies/SilenceCut Media/<project>/motion_broll/<job_id>/`.

Subprocess guardrail: every subprocess call passes `stdin=subprocess.DEVNULL` (and
`-nostdin` for FFmpeg) so macOS background jobs never hang on SIGTTIN.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from app.core.media_storage import get_project_media_dir
from app.core.motion_presets import get_aspect_dimensions
from app.core.motion_schemas import (
    AspectRatio,
    MotionRenderClip,
    MotionSlot,
    MotionStyle,
    RenderEngine,
)

MOTION_TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "assets" / "motion_templates"
HYPERFRAMES_VERSION = "0.9.91"
DEFAULT_MOTION_FPS = 30


@dataclass
class MotionRenderResult:
    """Output bundle from rendering a motion-graphics job."""

    job_id: str
    style: MotionStyle
    renderer_used: str
    output_dir: Path
    master_mp4_path: Path | None
    clips: list[MotionRenderClip]
    warnings: list[str] = field(default_factory=list)


def _resolve_binary(name: str) -> str | None:
    """Locate a CLI binary across PATH and standard macOS Homebrew/Node locations."""
    found = shutil.which(name)
    if found:
        return found
    for candidate in (f"/opt/homebrew/bin/{name}", f"/usr/local/bin/{name}", f"/usr/bin/{name}"):
        if Path(candidate).is_file():
            return candidate
    return None


def _subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    path_parts = env.get("PATH", "").split(":")
    for extra in ("/opt/homebrew/bin", "/usr/local/bin"):
        if extra not in path_parts:
            path_parts.insert(0, extra)
    env["PATH"] = ":".join(p for p in path_parts if p)
    return env


def _patch_index_html(template_html: str, *, duration_sec: float, width: int, height: int) -> str:
    """Update viewport and HyperFrames root composition attributes."""
    html = re.sub(
        r'content="width=\d+,\s*height=\d+"',
        f'content="width={width}, height={height}"',
        template_html,
    )
    html = re.sub(r'data-duration="[^"]+"', f'data-duration="{duration_sec:.3f}"', html)
    html = re.sub(r'data-width="\d+"', f'data-width="{width}"', html)
    html = re.sub(r'data-height="\d+"', f'data-height="{height}"', html)
    return html


def _prepare_render_workspace(
    work_dir: Path,
    *,
    plan_js: str,
    total_duration_sec: float,
    width: int,
    height: int,
) -> Path:
    """Copy bundled motion templates into a temp workspace and inject plan.js + dimensions."""
    if not MOTION_TEMPLATES_DIR.is_dir():
        raise FileNotFoundError(f"Bundled motion templates missing at {MOTION_TEMPLATES_DIR}")

    shutil.copytree(MOTION_TEMPLATES_DIR, work_dir, dirs_exist_ok=True)
    index_path = work_dir / "index.html"
    patched = _patch_index_html(
        index_path.read_text(encoding="utf-8"),
        duration_sec=total_duration_sec,
        width=width,
        height=height,
    )
    index_path.write_text(patched, encoding="utf-8")

    plan_path = work_dir / "assets" / "plan.js"
    plan_path.write_text(plan_js, encoding="utf-8")
    return work_dir


def _run_hyperframes_render(
    work_dir: Path,
    out_mp4: Path,
    *,
    fps: int = DEFAULT_MOTION_FPS,
    timeout_sec: int = 300,
) -> tuple[bool, str]:
    """Invoke `npx --yes hyperframes@0.9.91 render` to render the composition to master MP4."""
    npx_bin = _resolve_binary("npx")
    if not npx_bin:
        return False, "npx/Node.js not found on PATH."

    cmd = [
        npx_bin,
        "--yes",
        f"hyperframes@{HYPERFRAMES_VERSION}",
        "render",
        str(work_dir),
        "--output",
        str(out_mp4),
        "--fps",
        str(fps),
        "--quality",
        "high",
    ]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(work_dir),
            env=_subprocess_env(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_sec,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, f"HyperFrames render timed out after {timeout_sec}s."
    except OSError as exc:
        return False, f"Failed to launch HyperFrames: {exc}"

    if proc.returncode == 0 and out_mp4.is_file() and out_mp4.stat().st_size > 1024:
        return True, ""

    err_tail = (proc.stderr or proc.stdout or "unknown HyperFrames error").strip()[-400:]
    return False, f"HyperFrames exited with code {proc.returncode}: {err_tail}"


def _escape_drawtext(text: str) -> str:
    clean = re.sub(r"[\r\n\t]+", " ", text or "").strip()
    clean = clean.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace("%", "\\%")
    return clean[:56]


def _render_clip_ffmpeg_fast(
    slot: MotionSlot,
    out_mp4: Path,
    *,
    width: int,
    height: int,
    fps: int = DEFAULT_MOTION_FPS,
    accent_color: str = "#d30d0f",
) -> None:
    """Fast deterministic FFmpeg poster renderer (fallback when HyperFrames/Chrome is unavailable)."""
    ffmpeg_bin = _resolve_binary("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("FFmpeg binary not found on PATH.")

    bg_hex = "0x0b0a0a" if slot.world == "dark" else "0xe9e6e6"
    fg_hex = "0xf4f2ee" if slot.world == "dark" else "0x0c0b0b"
    accent_hex = "0x" + accent_color.lstrip("#")
    dur = max(0.8, round(slot.duration_sec, 3))

    # Build clean Swiss poster filtergraph (works even if drawtext fontconfig is absent)
    bar_h = max(8, height // 140)
    bar_w = int(width * 0.78)
    bar_x = (width - bar_w) // 2
    bar_y = int(height * 0.14)
    accent_w = int(width * 0.24)
    accent_y = int(height * 0.48)

    vf_parts = [
        f"drawbox=x={bar_x}:y={bar_y}:w={bar_w}:h={bar_h}:color={fg_hex}@0.35:t=fill",
        f"drawbox=x={bar_x}:y={accent_y}:w={accent_w}:h={max(12, bar_h * 2)}:color={accent_hex}:t=fill",
        f"drawbox=x={bar_x}:y={int(height * 0.86)}:w={bar_w}:h={bar_h}:color={fg_hex}@0.35:t=fill",
        "format=yuv420p",
    ]

    cmd = [
        ffmpeg_bin,
        "-nostdin",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c={bg_hex}:s={width}x{height}:r={fps}:d={dur:.3f}",
        "-vf",
        ",".join(vf_parts),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-g",
        str(fps),
        "-keyint_min",
        str(fps),
        "-sc_threshold",
        "0",
        "-force_key_frames",
        "expr:eq(n,0)",
        "-movflags",
        "+faststart",
        "-an",
        str(out_mp4),
    ]
    proc = subprocess.run(
        cmd,
        env=_subprocess_env(),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    if proc.returncode != 0 or not out_mp4.is_file():
        raise RuntimeError(f"FFmpeg motion clip render failed: {(proc.stderr or '')[-300:]}")


def _split_master_to_clip(
    master_mp4: Path,
    out_mp4: Path,
    *,
    packed_start_sec: float,
    duration_sec: float,
    width: int,
    height: int,
    fps: int = DEFAULT_MOTION_FPS,
) -> None:
    """Slice one scene from the master MP4 with frame-exact re-encode and keyframe at frame 0."""
    ffmpeg_bin = _resolve_binary("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("FFmpeg binary not found on PATH.")

    cmd = [
        ffmpeg_bin,
        "-nostdin",
        "-y",
        "-ss",
        f"{packed_start_sec:.3f}",
        "-i",
        str(master_mp4),
        "-t",
        f"{duration_sec:.3f}",
        "-vf",
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps={fps},format=yuv420p",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-g",
        str(fps),
        "-keyint_min",
        str(fps),
        "-sc_threshold",
        "0",
        "-force_key_frames",
        "expr:eq(n,0)",
        "-movflags",
        "+faststart",
        "-an",
        str(out_mp4),
    ]
    proc = subprocess.run(
        cmd,
        env=_subprocess_env(),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    if proc.returncode != 0 or not out_mp4.is_file():
        raise RuntimeError(f"FFmpeg clip split failed: {(proc.stderr or '')[-300:]}")


def verify_clip_keyframe_zero(clip_path: Path) -> bool:
    """Verify via ffprobe that frame 0 of the rendered .mp4 is an I-frame keyframe."""
    ffprobe_bin = _resolve_binary("ffprobe")
    if not ffprobe_bin or not clip_path.is_file():
        return False
    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-read_intervals",
        "%+#2",
        "-show_entries",
        "frame=key_frame,pict_type",
        "-of",
        "json",
        str(clip_path),
    ]
    proc = subprocess.run(
        cmd,
        env=_subprocess_env(),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if proc.returncode != 0:
        return False
    try:
        data = json.loads(proc.stdout or "{}")
        frames = data.get("frames") or []
        return bool(frames and int(frames[0].get("key_frame", 0)) == 1)
    except (json.JSONDecodeError, ValueError, TypeError):
        return False


def render_motion_plan(
    *,
    plan_js: str,
    slots: list[MotionSlot],
    style: MotionStyle,
    aspect_ratio: AspectRatio = "9:16",
    accent_color: str = "#d30d0f",
    fps: int = DEFAULT_MOTION_FPS,
    job_id: str | None = None,
    render_engine: RenderEngine = "auto",
    project_name: str | None = None,
    media_root: Path | None = None,
) -> MotionRenderResult:
    """Render `plan_js` via HyperFrames + GSAP (with FFmpeg fallback) and split into Resolve-ready MP4s."""
    resolved_job_id = job_id or f"motion_{style}_{uuid.uuid4().hex[:8]}"
    width, height = get_aspect_dimensions(aspect_ratio)
    out_dir = get_project_media_dir(
        "motion_broll",
        resolved_job_id,
        project_name=project_name,
        media_root=media_root,
        create=True,
    )
    (out_dir / "plan.js").write_text(plan_js, encoding="utf-8")

    total_packed_dur = sum(max(0.8, round(s.duration_sec, 3)) for s in slots)
    warnings: list[str] = []
    master_mp4: Path | None = None
    renderer_used = "ffmpeg_fast"

    if render_engine in ("auto", "hyperframes"):
        with tempfile.TemporaryDirectory(prefix="silencecut_hf_") as tmp_dir:
            work_dir = Path(tmp_dir) / "comp"
            _prepare_render_workspace(
                work_dir,
                plan_js=plan_js,
                total_duration_sec=max(1.0, total_packed_dur),
                width=width,
                height=height,
            )
            candidate_master = out_dir / f"{style}_master.mp4"
            ok, err_msg = _run_hyperframes_render(work_dir, candidate_master, fps=fps)
            if ok:
                master_mp4 = candidate_master
                renderer_used = "hyperframes"
            elif render_engine == "hyperframes":
                raise RuntimeError(err_msg)
            else:
                warnings.append(f"HyperFrames unavailable ({err_msg}); rendered via fast FFmpeg poster fallback.")

    clips: list[MotionRenderClip] = []
    packed_cursor = 0.0

    for idx, slot in enumerate(slots):
        dur = max(0.8, round(slot.duration_sec, 3))
        filename = f"{idx + 1:02d}_{slot.id}.mp4"
        clip_path = out_dir / filename

        if renderer_used == "hyperframes" and master_mp4 is not None:
            _split_master_to_clip(
                master_mp4,
                clip_path,
                packed_start_sec=packed_cursor,
                duration_sec=dur,
                width=width,
                height=height,
                fps=fps,
            )
        else:
            _render_clip_ffmpeg_fast(
                slot,
                clip_path,
                width=width,
                height=height,
                fps=fps,
                accent_color=accent_color,
            )

        packed_cursor += dur
        kf0 = verify_clip_keyframe_zero(clip_path)
        clips.append(
            MotionRenderClip(
                id=slot.id,
                index=idx,
                title=f"{style.replace('_', ' ').title()} {idx + 1:02d} — {slot.headline[:36]}",
                file_path=str(clip_path.resolve()),
                filename=filename,
                preview_url=f"/api/motion/preview/{resolved_job_id}/{filename}",
                start_sec=slot.start_sec,
                end_sec=slot.end_sec,
                duration_sec=dur,
                width=width,
                height=height,
                fps=float(fps),
                style=style,
                spoken_cue=slot.spoken_cue,
                keyframe_at_zero=kf0,
            )
        )

    return MotionRenderResult(
        job_id=resolved_job_id,
        style=style,
        renderer_used=renderer_used,
        output_dir=out_dir,
        master_mp4_path=master_mp4,
        clips=clips,
        warnings=warnings,
    )
