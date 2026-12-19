"""FastAPI application entrypoint for SilenceCut."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.api.audio_fx_routes import router as audio_fx_router
from app.api.audio_master_routes import router as audio_master_router
from app.api.auto_images_routes import router as auto_images_router
from app.api.bgm_routes import router as bgm_router
from app.api.broll_routes import router as broll_router
from app.api.cleanup_routes import router as cleanup_router
from app.api.compound_split_routes import router as compound_split_router
from app.api.dynamic_zoom_routes import router as dynamic_zoom_router
from app.api.facecam_routes import router as facecam_router
from app.api.frame_mask_routes import router as frame_mask_router
from app.api.screen_focus_routes import router as screen_focus_router
from app.api.image_anim_routes import router as image_anim_router
from app.api.markings_routes import router as markings_router
from app.api.motion_routes import router as motion_router
from app.api.routes import router as api_router
from app.api.sfx_routes import router as sfx_router
from app.api.speed_routes import router as speed_router
from app.api.transitions_routes import router as transitions_router
from app.api.voice_routes import router as voice_router
from app.api.wallpaper_routes import router as wallpaper_router
from app.api.workflow_routes import router as workflow_router
from app.bridge.routes import router as bridge_router
from app.core.ffmpeg_io import cleanup_stale_temp_dirs
from app.version import APP_VERSION

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend" / "dist"
FRONTEND_ASSETS_DIR = FRONTEND_DIR / "assets"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Purge stale /tmp/silencecut directories on server startup."""
    cleanup_stale_temp_dirs()
    yield


app = FastAPI(
    title="SilenceCut Local Engine",
    version=APP_VERSION,
    lifespan=lifespan,
)

app.include_router(api_router)
app.include_router(cleanup_router)
app.include_router(compound_split_router)
app.include_router(speed_router)
app.include_router(sfx_router)
app.include_router(bgm_router)
app.include_router(voice_router)
app.include_router(markings_router)
app.include_router(broll_router)
app.include_router(motion_router)
app.include_router(audio_fx_router)
app.include_router(audio_master_router)
app.include_router(transitions_router)
app.include_router(facecam_router)
app.include_router(dynamic_zoom_router)
app.include_router(frame_mask_router)
app.include_router(screen_focus_router)
app.include_router(image_anim_router)
app.include_router(auto_images_router)
app.include_router(wallpaper_router)
app.include_router(workflow_router)
app.include_router(bridge_router)

if FRONTEND_ASSETS_DIR.is_dir():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_ASSETS_DIR)), name="assets")


@app.get("/", include_in_schema=False)
async def root():
    """Serve the built Vite + TypeScript + Tailwind SPA if present, otherwise status JSON."""
    index_file = FRONTEND_DIR / "index.html"
    if index_file.is_file():
        return FileResponse(
            index_file,
            headers={"Cache-Control": "no-store, max-age=0"},
        )
    return JSONResponse(
        {
            "service": "SilenceCut",
            "version": APP_VERSION,
            "status": "running",
            "health_url": "/api/health",
        }
    )
