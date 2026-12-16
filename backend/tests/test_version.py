"""Tests for SilenceCut single-source-of-truth version.json and /api/health reporting."""

from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.version import APP_VERSION, VERSION_FILE, get_version_info


def test_version_json_is_valid_semver_with_summary() -> None:
    assert VERSION_FILE.is_file(), "version.json must exist at repository root"
    data = json.loads(VERSION_FILE.read_text(encoding="utf-8"))
    assert re.match(r"^\d+\.\d+\.\d+$", str(data.get("version", ""))), "version must be SemVer X.Y.Z"
    assert str(data.get("updated_at", "")).strip()
    assert str(data.get("summary", "")).strip()
    assert get_version_info()["version"] == data["version"]


def test_health_endpoint_returns_version_from_version_json() -> None:
    client = TestClient(app)
    resp = client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    info = get_version_info()
    assert body["version"] == APP_VERSION == info["version"]
    assert body["version_updated_at"] == info["updated_at"]
    assert body["version_summary"] == info["summary"]
