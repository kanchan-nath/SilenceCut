"""Comprehensive unit & API tests for Tab 9 (Video Transitions — Hybrid Native + Overlay)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.transitions_routes import router as transitions_router
from app.core.markings_engine import probe_mov_metadata
from app.core.transitions_engine import (
    TRANSITION_PRESETS,
    auto_select_cuts,
    compute_overlay_hash,
    detect_cut_points,
    detect_track_trigger_points,
    render_overlay_transition_mov,
    write_transition_sfx_wav,
)
from app.core.transitions_schemas import OverlayTransitionSettings, TimelineCutPoint

app = FastAPI()
app.include_router(transitions_router)


def test_detect_cut_points_and_smart_spacing_auto_pick():
    """Cut detection finds adjacent edit seams, skips gaps, and enforces min spacing."""
    items = [
        {"clip_index": 0, "name": "Intro.mp4", "tl_start": 0.0, "tl_end": 3.0, "src_start_frame": 24},
        {"clip_index": 1, "name": "Intro.mp4", "tl_start": 3.0, "tl_end": 5.0, "src_start_frame": 120},
        {"clip_index": 2, "name": "BRoll_1.mp4", "tl_start": 5.0, "tl_end": 8.5, "src_start_frame": 0},
        # 2-second gap -> NOT an adjacent cut
        {"clip_index": 3, "name": "Outro.mp4", "tl_start": 10.5, "tl_end": 14.0, "src_start_frame": 12},
        {"clip_index": 4, "name": "Outro2.mp4", "tl_start": 14.0, "tl_end": 18.0, "src_start_frame": 40},
    ]
    cuts = detect_cut_points(items, timeline_fps=24.0, track_index=1)
    assert len(cuts) == 3
    assert [c.time_sec for c in cuts] == [3.0, 5.0, 14.0]
    assert cuts[0].left_clip_index == 0 and cuts[0].right_clip_index == 1
    assert cuts[1].left_clip_name == "Intro.mp4" and cuts[1].right_clip_name == "BRoll_1.mp4"

    # With 4.0s min spacing, cut at 5.0s is skipped because it is only 2.0s after 3.0s
    picked = auto_select_cuts(cuts, mode="all_spaced", min_spacing_sec=4.0)
    assert picked == [0, 2]

    # broll_edges prefers name changes
    picked_broll = auto_select_cuts(cuts, mode="broll_edges", min_spacing_sec=1.0)
    assert 1 in picked_broll


@pytest.mark.parametrize("sfx_style", ["whoosh", "paper_rip", "glitch", "shutter"])
def test_transition_sfx_synthesizer_produces_valid_stereo_wav(tmp_path: Path, sfx_style: str):
    """Pure-NumPy transition SFX generator creates valid 48 kHz stereo PCM WAVs."""
    out_wav = tmp_path / f"sfx_{sfx_style}.wav"
    write_transition_sfx_wav(out_wav, sfx_style=sfx_style, duration_sec=0.45, volume_db=-9.0)
    assert out_wav.is_file()
    assert out_wav.stat().st_size > 20000


@pytest.mark.parametrize(
    "preset_id",
    ["whip_pan_left", "film_burn", "paper_rip", "rgb_glitch", "shutter_flash", "ink_wipe"],
)
def test_overlay_transition_renders_prores_4444_alpha_with_muxed_sfx(tmp_path: Path, preset_id: str):
    """Every Tier B overlay preset renders a tiny ProRes 4444 Alpha + PCM .mov and hits cache on 2nd call."""
    settings = OverlayTransitionSettings(
        preset_id=preset_id,  # type: ignore[arg-type]
        duration_sec=0.35,
        fps=24,
        resolution="720p",
        sfx_style="auto",
        sfx_volume_db=-9.0,
    )
    res1 = render_overlay_transition_mov(settings, cache_dir=tmp_path)
    assert Path(res1.mov_path).is_file()
    assert res1.cached is False
    assert res1.has_alpha is True
    assert res1.has_audio is True
    assert res1.width == 1280 and res1.height == 720

    meta = probe_mov_metadata(res1.mov_path)
    assert meta["has_alpha"] is True
    assert meta["has_audio"] is True
    assert "prores" in meta["codec_name"].lower()

    # Second render with identical settings must be an instant cache hit
    res2 = render_overlay_transition_mov(settings, cache_dir=tmp_path)
    assert res2.cached is True
    assert res2.mov_path == res1.mov_path
    assert compute_overlay_hash(settings) == compute_overlay_hash(settings)


def test_transitions_api_presets_autopick_and_overlay_render():
    """FastAPI /api/transitions endpoints work end-to-end without requiring Resolve connection."""
    client = TestClient(app)

    r_presets = client.get("/api/transitions/presets")
    assert r_presets.status_code == 200
    presets = r_presets.json()
    assert len(presets) == len(TRANSITION_PRESETS)
    assert any(p["tier"] == "native" for p in presets)
    assert any(p["tier"] == "overlay" for p in presets)

    cuts = [
        TimelineCutPoint(
            cut_index=0,
            time_sec=2.0,
            frame_offset=48,
            left_clip_index=0,
            right_clip_index=1,
            left_clip_name="A.mp4",
            right_clip_name="B.mp4",
        ).model_dump(),
        TimelineCutPoint(
            cut_index=1,
            time_sec=3.5,
            frame_offset=84,
            left_clip_index=1,
            right_clip_index=2,
            left_clip_name="B.mp4",
            right_clip_name="C.mp4",
        ).model_dump(),
        TimelineCutPoint(
            cut_index=2,
            time_sec=9.0,
            frame_offset=216,
            left_clip_index=2,
            right_clip_index=3,
            left_clip_name="C.mp4",
            right_clip_name="D.mp4",
        ).model_dump(),
    ]
    r_pick = client.post(
        "/api/transitions/auto-pick",
        json={"cuts": cuts, "mode": "all_spaced", "min_spacing_sec": 4.0, "max_count": 10},
    )
    assert r_pick.status_code == 200
    assert r_pick.json()["selected_cut_indices"] == [0, 2]

    # Preview SFX endpoint
    r_sfx = client.post(
        "/api/transitions/preview-sfx",
        json={"preset_id": "paper_rip", "sfx_style": "auto", "duration_sec": 0.4},
    )
    assert r_sfx.status_code == 200
    sfx_url = r_sfx.json()["audio_url"]
    assert client.get(sfx_url).status_code == 200

    # Tier B render-only (dispatch_to_resolve=False)
    r_apply = client.post(
        "/api/transitions/apply",
        json={
            "preset_id": "rgb_glitch",
            "overlay_settings": {
                "preset_id": "rgb_glitch",
                "duration_sec": 0.35,
                "fps": 24,
                "resolution": "720p",
                "sfx_style": "auto",
            },
            "cuts": [cuts[0]],
            "dispatch_to_resolve": False,
        },
    )
    assert r_apply.status_code == 200
    body = r_apply.json()
    assert body["tier"] == "overlay"
    assert body["has_alpha"] is True
    assert body["has_audio"] is True
    assert body["download_url"]
    assert client.get(body["download_url"]).status_code == 200

    # Tier A native dry-run (dispatch_to_resolve=False) returns valid Resolve payload
    r_native = client.post(
        "/api/transitions/apply",
        json={
            "preset_id": "cross_dissolve",
            "duration_frames": 12,
            "alignment": "center",
            "cuts": [cuts[0]],
            "dispatch_to_resolve": False,
        },
    )
    assert r_native.status_code == 200
    n_body = r_native.json()
    assert n_body["tier"] == "native"
    assert n_body["resolve_payload"]["transitionType"] == "Cross Dissolve"
    assert len(n_body["resolve_payload"]["cuts"]) == 1


def test_detect_track_trigger_points_for_cross_track_screen_recording():
    """Cross-track clip_starts / clip_ends / clip_both detect non-adjacent V2 screen recordings."""
    v2_items = [
        {"clip_index": 0, "name": "macOS_Demo_1.mov", "tl_start": 4.0, "tl_end": 12.0},
        {"clip_index": 1, "name": "macOS_Demo_2.mov", "tl_start": 18.5, "tl_end": 25.0},
        # Back-to-back clip touching Demo_2 -> should deduplicate seam in clip_both mode
        {"clip_index": 2, "name": "macOS_Demo_3.mov", "tl_start": 25.0, "tl_end": 30.0},
        # Short 0.4s clip filtered out when min_clip_duration_sec=1.0
        {"clip_index": 3, "name": "Tiny_Flash.mov", "tl_start": 35.0, "tl_end": 35.4},
    ]

    starts = detect_track_trigger_points(
        v2_items, mode="clip_starts", timeline_fps=24.0, track_index=2, min_clip_duration_sec=1.0
    )
    assert [c.time_sec for c in starts] == [4.0, 18.5, 25.0]
    assert all(c.edge_kind == "clip_start" for c in starts)
    assert starts[0].right_clip_name == "macOS_Demo_1.mov"

    ends = detect_track_trigger_points(
        v2_items, mode="clip_ends", timeline_fps=24.0, track_index=2, min_clip_duration_sec=1.0
    )
    assert [c.time_sec for c in ends] == [12.0, 25.0, 30.0]
    assert all(c.edge_kind == "clip_end" for c in ends)

    both = detect_track_trigger_points(
        v2_items, mode="clip_both", timeline_fps=24.0, track_index=2, min_clip_duration_sec=1.0
    )
    # 25.0s seam appears once, not twice
    assert [c.time_sec for c in both] == [4.0, 12.0, 18.5, 25.0, 30.0]


@pytest.mark.parametrize("direction", ["bottom_to_top", "full_bloom", "left_to_right"])
def test_bright_flash_renders_custom_direction_blue_glow_and_library_sfx(
    tmp_path: Path, direction: str
):
    """Bright Flash Light renders ProRes 4444 Alpha + peak-aligned real library SFX and varies cache key."""
    s1 = OverlayTransitionSettings(
        preset_id="bright_flash",
        duration_sec=0.4,
        fps=24,
        resolution="720p",
        sfx_style="flash_lens_flare",
        sfx_volume_db=-8.0,
        accent_hex="#38BDF8",
        flash_direction=direction,  # type: ignore[arg-type]
        flash_intensity=1.15,
        flash_softness=0.6,
    )
    res = render_overlay_transition_mov(s1, cache_dir=tmp_path)
    assert Path(res.mov_path).is_file()
    assert res.has_alpha is True
    assert res.has_audio is True

    # Changing flash_direction or flash_intensity must produce a different cache hash
    s2 = s1.model_copy(update={"flash_intensity": 0.7})
    assert compute_overlay_hash(s1) != compute_overlay_hash(s2)


def test_bright_flash_api_preset_sfx_and_apply():
    """FastAPI exposes bright_flash preset, real flash_lens_flare SFX preview, and render-only apply."""
    client = TestClient(app)
    presets = client.get("/api/transitions/presets").json()
    flash_preset = next((p for p in presets if p["id"] == "bright_flash"), None)
    assert flash_preset is not None
    assert flash_preset["tier"] == "overlay"
    assert flash_preset["paired_sfx"] == "flash_lens_flare"

    r_sfx = client.post(
        "/api/transitions/preview-sfx",
        json={"preset_id": "bright_flash", "sfx_style": "auto", "duration_sec": 0.42},
    )
    assert r_sfx.status_code == 200
    assert r_sfx.json()["sfx_style"] == "flash_lens_flare"
    assert client.get(r_sfx.json()["audio_url"]).status_code == 200

    r_apply = client.post(
        "/api/transitions/apply",
        json={
            "preset_id": "bright_flash",
            "overlay_settings": {
                "preset_id": "bright_flash",
                "duration_sec": 0.4,
                "fps": 24,
                "resolution": "720p",
                "sfx_style": "auto",
                "accent_hex": "#38BDF8",
                "flash_direction": "bottom_to_top",
                "flash_intensity": 1.1,
                "flash_softness": 0.55,
            },
            "use_playhead": True,
            "dispatch_to_resolve": False,
        },
    )
    assert r_apply.status_code == 200
    body = r_apply.json()
    assert body["has_alpha"] is True
    assert body["has_audio"] is True
    assert body["download_url"]

