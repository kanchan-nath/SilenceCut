#!/usr/bin/env python3
"""Phase 0 Smoke Test 01: Resolve Free internal Python 3.14 -> HTTP bridge test.

Run INSIDE DaVinci Resolve Free:
    Workspace -> Scripts -> Utility -> 01_bridge_ping

Prerequisites:
    Run `python3 tests/resolve_smoke/smoke_server.py` in Terminal first.
"""

import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request

BASE_URL = "http://127.0.0.1:8420"
OUT_PATH = "/tmp/silencecut_smoke_01.json"


def _http_json(method: str, path: str, body: dict | None = None, timeout: float = 5.0) -> dict:
    url = f"{BASE_URL}{path}"
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _get_resolve():
    r = globals().get("resolve")
    if r is not None:
        return r
    import DaVinciResolveScript as dvr_script

    return dvr_script.scriptapp("Resolve")


def main() -> None:
    report: dict = {
        "python_version": sys.version,
        "executable": sys.executable,
        "globals_present": {
            "resolve": "resolve" in globals(),
            "fusion": "fusion" in globals(),
            "bmd": "bmd" in globals(),
        },
        "resolve_info": {},
        "http_ping": None,
        "poll_events": [],
        "background_thread_ticks": [],
        "errors": [],
    }

    try:
        r = _get_resolve()
        if not r:
            raise RuntimeError("Could not obtain Resolve instance inside script.")
        pm = r.GetProjectManager()
        proj = pm.GetCurrentProject() if pm else None
        tl = proj.GetCurrentTimeline() if proj else None
        report["resolve_info"] = {
            "product": r.GetProductName(),
            "version": r.GetVersionString(),
            "project": proj.GetName() if proj else None,
            "timeline": tl.GetName() if tl else None,
            "timeline_fps": tl.GetSetting("timelineFrameRate") if tl else None,
        }
    except Exception as exc:
        report["errors"].append(f"resolve_init: {exc!r}")

    try:
        report["http_ping"] = _http_json("GET", "/smoke/ping")
        _http_json("POST", "/bridge/register", report["resolve_info"])
    except Exception as exc:
        report["errors"].append(f"http_ping: {exc!r}")

    # Test 1: Synchronous single command poll + ack
    try:
        cmd = _http_json("GET", "/bridge/next-command")
        report["poll_events"].append(cmd)
        if cmd.get("command_id"):
            _http_json(
                "POST",
                "/bridge/result",
                {"command_id": cmd["command_id"], "status": "ok", "echo": cmd.get("payload")},
            )
    except Exception as exc:
        report["errors"].append(f"sync_poll: {exc!r}")

    # Test 2: Non-daemon background thread test (checks whether Resolve keeps thread alive
    # briefly or terminates it when main() returns, and whether UI stays responsive)
    def bg_worker() -> None:
        for idx in range(3):
            time.sleep(1.0)
            tick = {"tick": idx + 1, "ts": time.time()}
            report["background_thread_ticks"].append(tick)
            try:
                _http_json("POST", "/bridge/bg-tick", tick)
            except Exception as bg_exc:
                report["errors"].append(f"bg_tick_{idx}: {bg_exc!r}")
            with open(OUT_PATH, "w", encoding="utf-8") as f:
                json.dump(report, f, indent=2)

    t = threading.Thread(target=bg_worker, daemon=False)
    t.start()

    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print("=== SilenceCut Smoke 01 ===")
    print(json.dumps(report, indent=2))
    print(f"Report written to {OUT_PATH}")
    print("Wait 4 seconds, then check Terminal smoke_server output to verify background thread ticks.")


if __name__ == "__main__":
    main()
