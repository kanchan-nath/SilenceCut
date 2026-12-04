"""FastAPI application entrypoint for SilenceCut."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.bgm_routes import router as bgm_router
from app.api.routes import router as api_router
from app.api.sfx_routes import router as sfx_router
from app.api.voice_routes import router as voice_router
from app.bridge.routes import router as bridge_router
from app.core.ffmpeg_io import cleanup_stale_temp_dirs

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend" / "dist"
FRONTEND_ASSETS_DIR = FRONTEND_DIR / "assets"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Purge stale /tmp/silencecut directories on server startup."""
    cleanup_stale_temp_dirs()
    yield


app = FastAPI(
    title="SilenceCut Local Engine",
    version="2.0.0",
    lifespan=lifespan,
)

app.include_router(api_router)
app.include_router(sfx_router)
app.include_router(bgm_router)
app.include_router(voice_router)
app.include_router(bridge_router)

if FRONTEND_ASSETS_DIR.is_dir():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_ASSETS_DIR)), name="assets")


@app.get("/", include_in_schema=False)
async def root():
    """Serve the built Vite + TypeScript + Tailwind SPA if present, otherwise status JSON."""
    index_file = FRONTEND_DIR / "index.html"
    if index_file.is_file():
        return FileResponse(index_file)
    return JSONResponse(
        {
            "service": "SilenceCut",
            "version": "2.0.0",
            "status": "running",
            "health_url": "/api/health",
        }
    )
