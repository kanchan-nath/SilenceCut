#!/usr/bin/env python3
"""Phase 0 Smoke Test 02: MediaPool.AppendToTimeline linked V+A frame-exact cut & stack.

Run INSIDE DaVinci Resolve Free:
    Workspace -> Scripts -> Utility -> 02_append_subclips

Prerequisites:
    Open a project with a timeline containing at least 1 video+audio clip (or Media Pool clip)
    at least 5 seconds long.
"""

import json
import time

OUT_PATH = "/tmp/silencecut_smoke_02.json"


def _get_resolve():
    r = globals().get("resolve")
    if r is not None:
        return r
    import DaVinciResolveScript as dvr_script

    return dvr_script.scriptapp("Resolve")


def main() -> None:
    report: dict = {
        "source_timeline": None,
        "source_fps": None,
        "source_video_item": None,
        "source_audio_item": None,
        "new_timeline": None,
        "appended_count": 0,
        "new_video_items": [],
        "new_audio_items": [],
        "errors": [],
    }

    try:
        r = _get_resolve()
        pm = r.GetProjectManager()
        proj = pm.GetCurrentProject()
        mp = proj.GetMediaPool()
        tl = proj.GetCurrentTimeline()
        if not tl:
            raise RuntimeError("No active timeline selected.")

        fps_raw = tl.GetSetting("timelineFrameRate")
        fps = float(fps_raw)
        report["source_timeline"] = tl.GetName()
        report["source_fps"] = fps

        v_items = tl.GetItemListInTrack("video", 1) or []
        a_items = tl.GetItemListInTrack("audio", 1) or []
        if not v_items:
            raise RuntimeError("Track V1 has no clips.")

        v0 = v_items[0]
        mpi = v0.GetMediaPoolItem()
        if not mpi:
            raise RuntimeError("First V1 clip has no MediaPoolItem.")

        props = mpi.GetClipProperty() or {}
        src_start = v0.GetSourceStartFrame()
        src_end = v0.GetSourceEndFrame()
        report["source_video_item"] = {
            "name": v0.GetName(),
            "tl_start": v0.GetStart(),
            "tl_end": v0.GetEnd(),
            "duration": v0.GetDuration(),
            "left_offset": v0.GetLeftOffset(),
            "right_offset": v0.GetRightOffset(),
            "source_start_frame": src_start,
            "source_end_frame": src_end,
            "clip_fps": props.get("FPS"),
            "clip_frames": props.get("Frames"),
            "clip_start_tc": props.get("Start TC"),
            "file_path": props.get("File Path"),
        }

        if a_items:
            a0 = a_items[0]
            report["source_audio_item"] = {
                "name": a0.GetName(),
                "tl_start": a0.GetStart(),
                "tl_end": a0.GetEnd(),
                "duration": a0.GetDuration(),
                "source_start_frame": a0.GetSourceStartFrame(),
                "source_end_frame": a0.GetSourceEndFrame(),
            }

        # Slice two 1-second subclips separated by a 1-second skipped gap
        f_1s = max(12, int(round(fps)))
        seg1_start = int(src_start)
        seg1_end = seg1_start + f_1s - 1
        seg2_start = seg1_start + (2 * f_1s)
        seg2_end = seg2_start + f_1s - 1

        if src_end and seg2_end > int(src_end):
            seg2_start = seg1_start + f_1s
            seg2_end = min(int(src_end) - 1, seg2_start + max(6, f_1s // 2))

        new_name = f"SilenceCut_Smoke_02_{int(time.time())}"
        new_tl = mp.CreateEmptyTimeline(new_name)
        if not new_tl:
            raise RuntimeError(f"CreateEmptyTimeline failed for {new_name}")
        new_tl.SetSetting("useCustomSettings", "1")
        new_tl.SetSetting("timelineFrameRate", str(fps_raw))
        report["new_timeline"] = new_name

        clip_infos = [
            {"mediaPoolItem": mpi, "startFrame": seg1_start, "endFrame": seg1_end},
            {"mediaPoolItem": mpi, "startFrame": seg2_start, "endFrame": seg2_end},
        ]
        appended = mp.AppendToTimeline(clip_infos) or []
        report["appended_count"] = len(appended)

        for item in new_tl.GetItemListInTrack("video", 1) or []:
            report["new_video_items"].append(
                {
                    "name": item.GetName(),
                    "tl_start": item.GetStart(),
                    "tl_end": item.GetEnd(),
                    "duration": item.GetDuration(),
                    "source_start_frame": item.GetSourceStartFrame(),
                    "source_end_frame": item.GetSourceEndFrame(),
                }
            )
        for item in new_tl.GetItemListInTrack("audio", 1) or []:
            report["new_audio_items"].append(
                {
                    "name": item.GetName(),
                    "tl_start": item.GetStart(),
                    "tl_end": item.GetEnd(),
                    "duration": item.GetDuration(),
                    "source_start_frame": item.GetSourceStartFrame(),
                    "source_end_frame": item.GetSourceEndFrame(),
                }
            )
    except Exception as exc:
        report["errors"].append(repr(exc))

    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print("=== SilenceCut Smoke 02 ===")
    print(json.dumps(report, indent=2))
    print(f"Report written to {OUT_PATH}")


if __name__ == "__main__":
    main()
