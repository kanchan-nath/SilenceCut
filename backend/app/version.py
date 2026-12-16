"""Single-source-of-truth application version loader for SilenceCut."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

VERSION_FILE = Path(__file__).resolve().parents[2] / "version.json"

_FALLBACK: dict[str, str] = {
    "version": "2.3.0",
    "updated_at": "",
    "summary": "",
}


def get_version_info() -> dict[str, str]:
    """Read version metadata from the repository root version.json file."""
    try:
        raw: Any = json.loads(VERSION_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {
                "version": str(raw.get("version") or _FALLBACK["version"]).strip(),
                "updated_at": str(raw.get("updated_at") or "").strip(),
                "summary": str(raw.get("summary") or "").strip(),
            }
    except (OSError, ValueError):
        pass
    return dict(_FALLBACK)


_INFO = get_version_info()
APP_VERSION: str = _INFO["version"]
APP_VERSION_UPDATED_AT: str = _INFO["updated_at"]
APP_VERSION_SUMMARY: str = _INFO["summary"]
