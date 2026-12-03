"""FastAPI application entrypoint for SilenceCut."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router as api_router
from app.bridge.routes import router as bridge_router
from app.core.ffmpeg_io import cleanup_stale_temp_dirs

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Purge stale /tmp/silencecut directories on server startup."""
    cleanup_stale_temp_dirs()
    yield


app = FastAPI(
    title="SilenceCut Local Engine",
    version="2.0.0-alpha",
    lifespan=lifespan,
)

app.include_router(api_router)
app.include_router(bridge_router)

if FRONTEND_DIR.is_dir():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/", include_in_schema=False)
async def root():
    """Serve the browser companion UI if built, otherwise return service status JSON."""
    index_file = FRONTEND_DIR / "index.html"
    if index_file.is_file():
        return FileResponse(index_file)
    return JSONResponse(
        {
            "service": "SilenceCut",
            "version": "2.0.0-alpha",
            "status": "running",
            "health_url": "/api/health",
        }
    )
