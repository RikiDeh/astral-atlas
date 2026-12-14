from __future__ import annotations

import asyncio
import json

import pytest
import websockets

from tracker.server import ServerError, TrackerServer


def payload(x: float, y: float, confidence: float = 0.7) -> dict:
    return {
        "x": x,
        "y": y,
        "confidence": confidence,
        "state": "LOCKED",
        "timestamp": 1234.5,
    }


def test_publish_and_replay_last_payload() -> None:
    async def scenario() -> None:
        server = TrackerServer(port=0)
        await server.start()
        try:
            assert server.port > 0
            first = payload(1.0, 2.0)
            assert await server.publish(first) == 0  # no clients yet
            assert json.loads(server.last_payload or "{}") == first

            async with websockets.connect(f"ws://127.0.0.1:{server.port}") as client:
                replay = json.loads(await asyncio.wait_for(client.recv(), timeout=2))
                assert replay == first

                for _ in range(100):
                    if server.client_count == 1:
                        break
                    await asyncio.sleep(0)

                second = payload(10.0, 20.0, 0.8)
                assert await server.publish(second) == 1
                received = json.loads(await asyncio.wait_for(client.recv(), timeout=2))
                assert received == second
        finally:
            await server.stop()

    asyncio.run(scenario())


def test_broadcast_to_multiple_clients() -> None:
    async def scenario() -> None:
        async with TrackerServer(port=0) as server:
            url = f"ws://127.0.0.1:{server.port}"
            async with websockets.connect(url) as first, websockets.connect(url) as second:
                for _ in range(100):
                    if server.client_count == 2:
                        break
                    await asyncio.sleep(0)
                assert server.client_count == 2
                message = payload(30.0, 40.0)
                assert await server.publish(message) == 2
                for client in (first, second):
                    received = json.loads(await asyncio.wait_for(client.recv(), timeout=2))
                    assert received == message

    asyncio.run(scenario())


def test_start_twice_and_port_conflict() -> None:
    async def scenario() -> None:
        first = TrackerServer(port=0)
        await first.start()
        try:
            with pytest.raises(ServerError, match="already running"):
                await first.start()
            second = TrackerServer(port=first.port)
            with pytest.raises(ServerError, match="cannot bind"):
                await second.start()
        finally:
            await first.stop()
        await first.stop()  # idempotent

    asyncio.run(scenario())


def test_invalid_configuration() -> None:
    with pytest.raises(ServerError):
        TrackerServer(host="", port=8765)
    with pytest.raises(ServerError):
        TrackerServer(port=-1)
    with pytest.raises(ServerError):
        TrackerServer(port=70000)


def test_payload_is_compact_json() -> None:
    async def scenario() -> None:
        server = TrackerServer(port=0)
        await server.start()
        try:
            message = payload(1.234567, 2.345678)
            await server.publish(message)
            assert server.last_payload is not None
            assert ", " not in server.last_payload
            assert ": " not in server.last_payload
        finally:
            await server.stop()

    asyncio.run(scenario())
