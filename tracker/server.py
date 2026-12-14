"""Local WebSocket bridge between the CV tracker and the web map (FR-7/FR-8).

Payload shape (PRD): ``{x, y, confidence, state, timestamp}``. The server
defaults to ``127.0.0.1`` and never binds LAN unless the caller explicitly
opts in with ``host="0.0.0.0"``.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import suppress
from typing import Any

import websockets
from websockets.asyncio.server import Server

USER_ID = "wuwa-live-map"


class ServerError(RuntimeError):
    """Raised when the WebSocket bridge cannot start or stop."""


class TrackerServer:
    """Broadcast tracker payloads to every connected browser."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        send_timeout: float = 1.0,
    ) -> None:
        if not host:
            raise ServerError("host must be non-empty")
        if not 0 <= port <= 65535:
            raise ServerError(f"port out of range: {port}")
        self.host = host
        self._requested_port = port
        self.port = port
        self.send_timeout = send_timeout
        self._server: Server | None = None
        self._clients: set[Any] = set()
        self._last_payload: str | None = None

    @property
    def is_running(self) -> bool:
        return self._server is not None

    @property
    def client_count(self) -> int:
        return len(self._clients)

    @property
    def last_payload(self) -> str | None:
        return self._last_payload

    async def _handler(self, websocket: Any) -> None:
        self._clients.add(websocket)
        try:
            if self._last_payload is not None:
                await websocket.send(self._last_payload)
            async for _message in websocket:
                # Clients are read-only; ignore anything they send.
                pass
        except websockets.ConnectionClosed:
            pass
        finally:
            self._clients.discard(websocket)

    async def start(self) -> None:
        if self._server is not None:
            raise ServerError("server is already running")
        try:
            self._server = await websockets.serve(
                self._handler,
                self.host,
                self._requested_port,
                ping_interval=20,
                ping_timeout=20,
            )
        except OSError as exc:
            raise ServerError(
                f"cannot bind ws://{self.host}:{self._requested_port}: {exc}"
            ) from exc
        sockets = self._server.sockets
        if sockets:
            self.port = int(sockets[0].getsockname()[1])
        else:  # pragma: no cover - a bound server always exposes sockets
            self.port = self._requested_port

    async def stop(self) -> None:
        server = self._server
        self._server = None
        if server is not None:
            server.close()
            await server.wait_closed()
        for client in tuple(self._clients):
            with suppress(Exception):
                await client.close()
        self._clients.clear()

    async def publish(self, payload: dict[str, Any]) -> int:
        """Serialize once and send to every client; returns delivery count."""
        message = json.dumps(payload, separators=(",", ":"))
        self._last_payload = message
        delivered = 0
        for client in tuple(self._clients):
            try:
                await asyncio.wait_for(client.send(message), timeout=self.send_timeout)
                delivered += 1
            except (TimeoutError, websockets.ConnectionClosed, OSError):
                self._clients.discard(client)
                with suppress(Exception):
                    await client.close()
        return delivered

    async def __aenter__(self) -> TrackerServer:
        await self.start()
        return self

    async def __aexit__(self, exc_type, exc, traceback) -> None:
        await self.stop()


__all__ = ["ServerError", "TrackerServer"]
