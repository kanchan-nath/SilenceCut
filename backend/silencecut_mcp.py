#!/usr/bin/env python3
"""Executable launcher for the SilenceCut MCP stdio server."""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.mcp_server import main  # noqa: E402

if __name__ == "__main__":
    main()
