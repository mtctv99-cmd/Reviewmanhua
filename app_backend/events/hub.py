from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator


class EventHub:
    _SUBSCRIBER_TTL_SEC = 300

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[str]] = set()
        self._last_activity: dict[int, float] = {}

    async def publish(self, event: str, data: dict) -> None:
        payload = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        stale: list[asyncio.Queue[str]] = []
        now = time.monotonic()
        for queue in self._subscribers:
            try:
                queue.put_nowait(payload)
                self._last_activity[id(queue)] = now
            except asyncio.QueueFull:
                stale.append(queue)
        for queue in stale:
            self._subscribers.discard(queue)
            self._last_activity.pop(id(queue), None)
        self._evict_stale_subscribers(now)

    def _evict_stale_subscribers(self, now: float) -> None:
        stale: list[asyncio.Queue[str]] = []
        for queue in self._subscribers:
            last = self._last_activity.get(id(queue), 0.0)
            if now - last > self._SUBSCRIBER_TTL_SEC:
                stale.append(queue)
        for queue in stale:
            self._subscribers.discard(queue)
            self._last_activity.pop(id(queue), None)

    async def stream(self) -> AsyncIterator[str]:
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=32)
        self._subscribers.add(queue)
        self._last_activity[id(queue)] = time.monotonic()
        try:
            yield ": connected\n\n"
            while True:
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=15)
                    yield payload
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            self._subscribers.discard(queue)
            self._last_activity.pop(id(queue), None)
