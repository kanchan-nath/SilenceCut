"""Shared full-timeline Resolve Audio Track transcription helper.

Reads Audio Track 1 (or any requested `audio_track_index`) across the entire active
DaVinci Resolve timeline (`0` to `timeline_end`), stitches all clips preserving gaps
and timeline offsets, and runs local mlx-whisper once. Falls back to Video Track 1
only when the requested audio track has no usable audio clips.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import HTTPException

from app.bridge.manager import (
    BridgeExecutionError,
    BridgeUnavailableError,
    bridge_manager,
)
from app.config import TEMP_ROOT
from app.core.ffmpeg_io import assemble_timeline_asr_wav, cleanup_job_dir
from app.core.transcribe import (
    InsufficientMemoryError,
    WhisperUnavailableError,
    transcribe_wav_local,
)
from app.models.schemas import TimelineAudioClipItem, TimelineClipItem, TimelineSnapshot


@dataclass
class TimelineASRWord:
    word: str
    start: float
    end: float


@dataclass
class TimelineASRResult:
    text: str
    words: list[TimelineASRWord]
    duration_sec: float
    timeline_fps: float
    timeline_name: str
    audio_track_index: int
    clips_transcribed: int
    model_key: str
    language: str
    warnings: list[str] = field(default_factory=list)


def _normalize_audio_items(raw_items: list[dict[str, Any]], track_index: int, default_fps: float) -> list[TimelineAudioClipItem]:
    out: list[TimelineAudioClipItem] = []
    for idx, it in enumerate(raw_items):
        fp = str(it.get("file_path") or "").strip()
        if not fp:
            continue
        tl_start = max(0.0, float(it.get("tl_start") or 0.0))
        tl_end = float(it.get("tl_end") or tl_start)
        if tl_end <= tl_start:
            continue
        clip_fps = float(it.get("clip_fps") or 0.0)
        if clip_fps <= 0.0:
            clip_fps = default_fps if default_fps > 0 else 24.0
        out.append(
            TimelineAudioClipItem(
                track_index=int(it.get("track_index") or track_index),
                clip_index=int(it.get("clip_index") if it.get("clip_index") is not None else idx),
                media_pool_item_id=str(it.get("media_pool_item_id") or ""),
                name=str(it.get("name") or Path(fp).name),
                file_path=fp,
                tl_start=tl_start,
                tl_end=tl_end,
                src_start_frame=int(it.get("src_start_frame") or 0),
                src_end_frame=int(it.get("src_end_frame") or 0),
                clip_fps=clip_fps,
            )
        )
    return out


async def transcribe_resolve_audio_track(
    *,
    audio_track_index: int = 1,
    model_key: str = "small",
    language: str | None = None,
    low_power_mode: bool = False,
) -> TimelineASRResult:
    """Pull full Audio Track `audio_track_index` from Resolve and transcribe via mlx-whisper."""
    track_idx = max(1, int(audio_track_index))
    warnings: list[str] = []
    timeline_fps = 24.0
    timeline_name = "Resolve Timeline"
    clips_to_stitch: list[TimelineAudioClipItem | TimelineClipItem] = []

    # 1. Primary path: read Audio Track `track_idx` directly from Resolve
    try:
        audio_snap = await bridge_manager.execute_command(
            "get_audio_track_snapshot",
            {"track_index": track_idx},
            timeout_sec=30.0,
        )
        timeline_fps = float(audio_snap.get("timeline_fps") or 24.0)
        timeline_name = str(audio_snap.get("timeline_name") or timeline_name)
        clips_to_stitch = _normalize_audio_items(audio_snap.get("items") or [], track_idx, timeline_fps)
    except BridgeUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except BridgeExecutionError as exc:
        # Older SilenceCut.lua or missing audio track command: fall through to timeline snapshot
        warnings.append(f"Audio track snapshot fallback ({exc}).")

    # 2. Fallback: if Audio Track `track_idx` returned no clips, inspect full timeline snapshot
    if not clips_to_stitch:
        try:
            raw_snap = await bridge_manager.execute_command("get_timeline_snapshot", timeout_sec=30.0)
        except BridgeUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except BridgeExecutionError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        snapshot = TimelineSnapshot.model_validate(raw_snap)
        timeline_fps = float(snapshot.timeline_fps or timeline_fps or 24.0)
        timeline_name = snapshot.timeline_name or timeline_name

        # Prefer audio_items on the requested track if present in the timeline snapshot
        track_audio = [a for a in snapshot.audio_items if a.track_index == track_idx and a.file_path]
        if track_audio:
            clips_to_stitch = list(track_audio)
        elif snapshot.audio_items:
            clips_to_stitch = [a for a in snapshot.audio_items if a.file_path]
            warnings.append(f"Audio Track A{track_idx} was empty; fell back to available timeline audio tracks.")
        elif snapshot.items:
            clips_to_stitch = list(snapshot.items)
            warnings.append(f"Audio Track A{track_idx} had no clips; fell back to Video Track V1 audio.")

    if not clips_to_stitch:
        raise HTTPException(
            status_code=400,
            detail=f"Active Resolve timeline has no audio clips on Audio Track A{track_idx} or Video Track V1.",
        )

    job_dir = TEMP_ROOT / f"timeline_asr_{uuid.uuid4().hex[:8]}"
    job_dir.mkdir(parents=True, exist_ok=True)
    stitched_wav_path = job_dir / f"track_a{track_idx}_full.wav"

    try:
        stitched_wav, _samples, _sr, total_dur, clips_stitched = await asyncio.to_thread(
            assemble_timeline_asr_wav,
            clips_to_stitch,
            stitched_wav_path,
            job_dir,
            timeline_fps,
        )
        if clips_stitched == 0 or total_dur <= 0:
            raise HTTPException(
                status_code=400,
                detail=f"Could not extract audio from Audio Track A{track_idx} clips.",
            )

        raw_words, resolved_key, _repo, detected_lang, warn = await asyncio.to_thread(
            transcribe_wav_local,
            stitched_wav,
            model_key,
            language,
            0,
            initial_prompt=None,
            low_power=low_power_mode,
        )
        if warn:
            warnings.append(warn)

        words = [
            TimelineASRWord(
                word=w.text.strip(),
                start=round(w.start_ms / 1000.0, 3),
                end=round(max(w.end_ms, w.start_ms + 80) / 1000.0, 3),
            )
            for w in raw_words
            if w.text.strip()
        ]
        full_text = " ".join(w.word for w in words).strip()
        return TimelineASRResult(
            text=full_text,
            words=words,
            duration_sec=round(total_dur, 3),
            timeline_fps=timeline_fps,
            timeline_name=timeline_name,
            audio_track_index=track_idx,
            clips_transcribed=clips_stitched,
            model_key=resolved_key,
            language=detected_lang or language or "en",
            warnings=warnings,
        )
    except (WhisperUnavailableError, InsufficientMemoryError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    finally:
        cleanup_job_dir(job_dir)
