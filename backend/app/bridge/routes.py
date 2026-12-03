"""HTTP bridge endpoints polled by Resolve's internal Lua + OpenFX worker."""

from __future__ import annotations

from fastapi import APIRouter, Query

from app.bridge.manager import bridge_manager
from app.models.schemas import BridgeCommandResponse, BridgeRegisterRequest, BridgeResultRequest

router = APIRouter(prefix="/bridge", tags=["bridge"])


@router.post("/register")
async def register_bridge(payload: BridgeRegisterRequest) -> dict:
    """Register active Resolve Free/Studio session metadata."""
    return {"status": "ok", "bridge": bridge_manager.register(payload)}


@router.get("/next-command", response_model=BridgeCommandResponse)
async def get_next_command(
    timeout: float = Query(default=15.0, ge=0.0, le=25.0),
) -> BridgeCommandResponse:
    """Long-poll for the next command queued for DaVinci Resolve."""
    return await bridge_manager.next_command(timeout_sec=timeout)


@router.post("/result")
async def post_command_result(payload: BridgeResultRequest) -> dict:
    """Receive command execution results or errors from DaVinci Resolve."""
    accepted = bridge_manager.submit_result(payload)
    return {"status": "ok", "accepted": accepted}


@router.post("/debug")
async def post_bridge_debug(payload: dict) -> dict:
    """Print diagnostic probe data from Resolve Lua worker to server logs."""
    print(f"[BRIDGE_DEBUG] {payload}", flush=True)
    return {"status": "ok"}
