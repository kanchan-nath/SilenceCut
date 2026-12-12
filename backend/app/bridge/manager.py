"""In-memory command queue and session registry for the DaVinci Resolve HTTP bridge."""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from app.models.schemas import BridgeCommandResponse, BridgeRegisterRequest, BridgeResultRequest


class BridgeUnavailableError(RuntimeError):
    """Raised when DaVinci Resolve bridge has not polled or registered recently."""


class BridgeExecutionError(RuntimeError):
    """Raised when a command inside DaVinci Resolve fails or times out."""


@dataclass
class BridgeSession:
    """Latest metadata reported by the running Resolve bridge script."""

    product: str = ""
    version: str = ""
    project_name: str = ""
    timeline_name: str = ""
    timeline_fps: float = 24.0
    last_seen_at: float = 0.0


@dataclass
class _QueuedCommand:
    command_id: str
    action: str
    payload: dict[str, Any] = field(default_factory=dict)


class BridgeManager:
    """Coordinates commands between the FastAPI UI/backend and Resolve's polling Lua script."""

    def __init__(self, stale_after_sec: float = 35.0) -> None:
        self._stale_after_sec = stale_after_sec
        self._session = BridgeSession()
        self._queue: asyncio.Queue[_QueuedCommand] = asyncio.Queue()
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}

    def register(self, info: BridgeRegisterRequest) -> dict[str, Any]:
        """Record active Resolve session metadata from /bridge/register."""
        self._session = BridgeSession(
            product=info.product,
            version=info.version,
            project_name=info.project_name,
            timeline_name=info.timeline_name,
            timeline_fps=info.timeline_fps,
            last_seen_at=time.monotonic(),
        )
        return self.status()

    def touch(self) -> None:
        """Update last-seen heartbeat timestamp when Resolve polls or submits results."""
        self._session.last_seen_at = time.monotonic()

    def is_connected(self) -> bool:
        """Return True if Resolve registered or polled within stale_after_sec."""
        if self._session.last_seen_at <= 0.0:
            return False
        return (time.monotonic() - self._session.last_seen_at) <= self._stale_after_sec

    def status(self) -> dict[str, Any]:
        """Return JSON-serializable bridge connection status."""
        connected = self.is_connected()
        age = (
            round(time.monotonic() - self._session.last_seen_at, 2)
            if self._session.last_seen_at > 0.0
            else None
        )
        return {
            "connected": connected,
            "product": self._session.product,
            "version": self._session.version,
            "project_name": self._session.project_name,
            "timeline_name": self._session.timeline_name,
            "timeline_fps": self._session.timeline_fps,
            "last_seen_sec_ago": age,
        }

    async def next_command(self, timeout_sec: float = 15.0) -> BridgeCommandResponse:
        """Long-poll for the next pending Resolve action, returning noop on timeout."""
        self.touch()
        try:
            cmd = self._queue.get_nowait()
        except asyncio.QueueEmpty:
            clamped = max(0.0, min(25.0, timeout_sec))
            if clamped <= 0.0:
                return BridgeCommandResponse(command_id=None, action="noop", payload={})
            try:
                cmd = await asyncio.wait_for(self._queue.get(), timeout=clamped)
            except TimeoutError:
                self.touch()
                return BridgeCommandResponse(command_id=None, action="noop", payload={})

        self.touch()
        return BridgeCommandResponse(
            command_id=cmd.command_id,
            action=cmd.action,
            payload=cmd.payload,
        )

    def clear_timeline(self) -> None:
        """Clear cached active timeline name after all timelines are removed."""
        self._session.timeline_name = ""

    def update_context(
        self,
        *,
        project_name: str | None = None,
        timeline_name: str | None = None,
        timeline_fps: float | None = None,
    ) -> None:
        """Keep active Resolve project/timeline metadata fresh when user switches projects."""
        if project_name is not None and str(project_name).strip():
            self._session.project_name = str(project_name).strip()
        if timeline_name is not None:
            self._session.timeline_name = str(timeline_name).strip()
        if timeline_fps is not None and float(timeline_fps) > 0:
            self._session.timeline_fps = float(timeline_fps)

    def submit_result(self, result: BridgeResultRequest) -> bool:
        """Resolve or fail a pending command Future by command_id."""
        self.touch()
        if result.ok and isinstance(result.data, dict):
            self.update_context(
                project_name=result.data.get("project_name"),
                timeline_name=result.data.get("timeline_name"),
                timeline_fps=result.data.get("timeline_fps"),
            )
        fut = self._pending.pop(result.command_id, None)
        if fut is None or fut.done():
            return False
        if result.ok:
            fut.set_result(result.data)
        else:
            fut.set_exception(BridgeExecutionError(result.error or "Unknown Resolve script error"))
        return True

    async def execute_command(
        self,
        action: str,
        payload: dict[str, Any] | None = None,
        timeout_sec: float = 60.0,
    ) -> dict[str, Any]:
        """Enqueue a Resolve action and await its result from /bridge/result."""
        if not self.is_connected():
            raise BridgeUnavailableError(
                "DaVinci Resolve bridge is not connected. Run Workspace -> Scripts -> SilenceCut inside Resolve."
            )

        loop = asyncio.get_running_loop()
        command_id = uuid.uuid4().hex
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[command_id] = fut
        await self._queue.put(
            _QueuedCommand(command_id=command_id, action=action, payload=payload or {})
        )

        try:
            return await asyncio.wait_for(fut, timeout=timeout_sec)
        except TimeoutError as exc:
            self._pending.pop(command_id, None)
            raise BridgeExecutionError(
                f"Resolve timed out after {timeout_sec:.1f}s executing '{action}'."
            ) from exc

    def reset_for_tests(self) -> None:
        """Clear queue, pending futures, and session state for deterministic tests."""
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
        for fut in self._pending.values():
            if not fut.done():
                fut.cancel()
        self._pending.clear()
        self._session = BridgeSession()


bridge_manager = BridgeManager()
