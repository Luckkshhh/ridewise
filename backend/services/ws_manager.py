"""Lightweight in-memory WebSocket connection manager for live RideWise updates.

Broadcasts driver status updates, prediction refreshes, and driver offer
responses to connected Control Centre and Driver clients. Clients can fall back
to HTTP polling seamlessly if a WebSocket connection drops.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import WebSocket

logger = logging.getLogger(__name__)


class ConnectionManager:
    """Tracks active WebSocket connections and broadcasts JSON events safely."""

    def __init__(self) -> None:
        self._active: list[WebSocket] = []

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._active.append(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        if websocket in self._active:
            self._active.remove(websocket)

    @property
    def connection_count(self) -> int:
        return len(self._active)

    async def broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        """Send a structured event to all connected clients, pruning dead sockets."""
        message = {"type": event_type, "data": payload}
        stale: list[WebSocket] = []
        for ws in list(self._active):
            try:
                await ws.send_json(message)
            except Exception as exc:
                logger.debug("Pruning disconnected WebSocket client: %s", exc)
                stale.append(ws)
        for ws in stale:
            self.disconnect(ws)


ws_manager = ConnectionManager()
