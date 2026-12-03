#!/usr/bin/env python3
"""Phase 0 Smoke Test 03: Insert OGraf Pop-Up Template on V2 & inspect scriptable inputs.

Run INSIDE DaVinci Resolve Free:
    Workspace -> Scripts -> Utility -> 03_ograf_insert_test

Prerequisites:
    1. Run `bash tests/resolve_smoke/install_smoke.sh` (and restart Resolve once so it indexes OGraf).
    2. Open a timeline with at least 1 clip on V1.
"""

import json
import os
import time

OUT_PATH = "/tmp/silencecut_smoke_03.json"
TITLE_NAME = "SilenceCut Smoke PopUp"
OGRAF_BUNDLE_FILE = os.path.expanduser(
    "~/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Templates/Edit/Titles/OGraf/SilenceCutSmokePopUp/SilenceCutSmokePopUp.ograf.json"
)


def _get_resolve():
    r = globals().get("resolve")
    if r is not None:
        return r
    import DaVinciResolveScript as dvr_script

    return dvr_script.scriptapp("Resolve")


def _inspect_fusion_comp(item) -> dict:
    info: dict = {"comp_count": 0, "tools": []}
    if not item:
        return info
    cnt = item.GetFusionCompCount()
    info["comp_count"] = cnt
    if cnt < 1:
        return info
    comp = item.GetFusionCompByIndex(1)
    if not comp:
        return info
    tools = comp.GetToolList(False) or {}
    for _, tool in tools.items():
        t_entry = {
            "name": tool.Name,
            "id": tool.ID,
            "inputs": [],
            "set_payload_result": None,
        }
        try:
            inps = tool.GetInputList() or {}
            for _, inp in inps.items():
                attrs = inp.GetAttrs() or {}
                t_entry["inputs"].append(
                    {
                        "id": attrs.get("INPS_ID"),
                        "name": attrs.get("INPS_Name"),
                        "type": attrs.get("INPS_DataType"),
                    }
                )
        except Exception as exc:
            t_entry["input_error"] = repr(exc)

        # Test mutating captionPayload if present
        test_payload = json.dumps(
            {
                "words": [
                    {"text": "SILENCE", "startMs": 0, "endMs": 500},
                    {"text": "CUT", "startMs": 500, "endMs": 1000},
                    {"text": "WORKS", "startMs": 1000, "endMs": 1800},
                ]
            }
        )
        try:
            current_val = tool.GetInput("captionPayload")
            if current_val is not None:
                tool.SetInput("captionPayload", test_payload)
                after_val = tool.GetInput("captionPayload")
                t_entry["set_payload_result"] = {
                    "before": current_val,
                    "after": after_val,
                    "updated": after_val == test_payload,
                }
        except Exception as exc:
            t_entry["set_payload_error"] = repr(exc)

        info["tools"].append(t_entry)
    return info


def main() -> None:
    report: dict = {
        "ograf_manifest_exists": os.path.exists(OGRAF_BUNDLE_FILE),
        "video_tracks_before": 0,
        "video_tracks_after": 0,
        "insert_title_result": None,
        "insert_fusion_title_result": None,
        "fusion_comp_inspection": None,
        "set_position_v2_result": None,
        "mediapool_import_ograf_result": None,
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

        v_count = int(tl.GetTrackCount("video"))
        report["video_tracks_before"] = v_count
        if v_count < 2:
            tl.AddTrack("video")
        report["video_tracks_after"] = int(tl.GetTrackCount("video"))

        # Test A1: InsertTitleIntoTimeline with OGraf title name
        placed_item = None
        try:
            item_a = tl.InsertTitleIntoTimeline(TITLE_NAME)
            report["insert_title_result"] = {
                "ok": item_a is not None,
                "name": item_a.GetName() if item_a else None,
                "start": item_a.GetStart() if item_a else None,
                "end": item_a.GetEnd() if item_a else None,
            }
            if item_a:
                placed_item = item_a
        except Exception as exc:
            report["errors"].append(f"InsertTitleIntoTimeline: {exc!r}")

        # Test A2: InsertFusionTitleIntoTimeline fallback check
        if placed_item is None:
            try:
                item_b = tl.InsertFusionTitleIntoTimeline(TITLE_NAME)
                report["insert_fusion_title_result"] = {
                    "ok": item_b is not None,
                    "name": item_b.GetName() if item_b else None,
                    "start": item_b.GetStart() if item_b else None,
                    "end": item_b.GetEnd() if item_b else None,
                }
                if item_b:
                    placed_item = item_b
            except Exception as exc:
                report["errors"].append(f"InsertFusionTitleIntoTimeline: {exc!r}")

        if placed_item is not None:
            report["fusion_comp_inspection"] = _inspect_fusion_comp(placed_item)
            try:
                tl_start = int(tl.GetStartFrame())
                moved = placed_item.SetPosition(
                    {"trackType": "video", "trackIndex": 2, "startFrame": tl_start + 10},
                    True,
                )
                report["set_position_v2_result"] = {
                    "moved": moved,
                    "start_after": placed_item.GetStart(),
                    "end_after": placed_item.GetEnd(),
                }
            except Exception as exc:
                report["errors"].append(f"SetPosition_V2: {exc!r}")

        # Test B: Check if .ograf archive can be imported into MediaPool directly
        dot_ograf = "/tmp/SilenceCutSmokePopUp.ograf"
        if os.path.exists(dot_ograf):
            imported = mp.ImportMedia([dot_ograf]) or []
            report["mediapool_import_ograf_result"] = {
                "count": len(imported),
                "names": [m.GetName() for m in imported],
            }
    except Exception as exc:
        report["errors"].append(repr(exc))

    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print("=== SilenceCut Smoke 03 ===")
    print(json.dumps(report, indent=2))
    print(f"Report written to {OUT_PATH}")


if __name__ == "__main__":
    main()
