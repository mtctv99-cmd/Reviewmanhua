from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator


class EventHub:
    """In-process SSE fan-out.

    Activity is tracked on the *consumer* side (stream read / keepalive), not on
    publish. Updating activity on publish made zombie queues look forever-alive
    and blocked TTL eviction — the hang/crash root cause when the app was left
    idle after a long job.
    """

    _SUBSCRIBER_TTL_SEC = 300
    _MAX_SUBSCRIBERS = 20

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[str]] = set()
        self._last_activity: dict[int, float] = {}
        self._created_at: dict[int, float] = {}

    def _drop(self, queue: asyncio.Queue[str]) -> None:
        qid = id(queue)
        self._subscribers.discard(queue)
        self._last_activity.pop(qid, None)
        self._created_at.pop(qid, None)

    async def publish(self, event: str, data: dict) -> None:
        payload = f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        stale: list[asyncio.Queue[str]] = []
        now = time.monotonic()
        for queue in self._subscribers:
            try:
                # Do NOT touch last_activity here — only the live stream consumer
                # proves the connection is still draining events.
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                stale.append(queue)
        for queue in stale:
            self._drop(queue)
        self._evict_stale_subscribers(now)
        # Bound subscriber count — evict oldest if too many
        while len(self._subscribers) > self._MAX_SUBSCRIBERS and self._created_at:
            oldest_id = min(self._created_at, key=self._created_at.get)  # type: ignore[arg-type]
            for q in list(self._subscribers):
                if id(q) == oldest_id:
                    self._drop(q)
                    break
            else:
                # Orphan tracking entry without a live queue
                self._created_at.pop(oldest_id, None)
                self._last_activity.pop(oldest_id, None)

    def _evict_stale_subscribers(self, now: float) -> None:
        stale: list[asyncio.Queue[str]] = []
        for queue in self._subscribers:
            qid = id(queue)
            # Idle = time since last successful consume/keepalive in stream().
            # Zombie queues (connection dropped, finally never ran) stop updating
            # and are evicted after TTL. Live long-running jobs keepalives every
            # 15s so they stay subscribed for multi-hour renders.
            idle = now - self._last_activity.get(qid, self._created_at.get(qid, now))
            if idle > self._SUBSCRIBER_TTL_SEC:
                stale.append(queue)
        for queue in stale:
            self._drop(queue)

    async def stream(self) -> AsyncIterator[str]:
        queue: asyncio.Queue[str] = asyncio.Queue(maxsize=32)
        self._subscribers.add(queue)
        now = time.monotonic()
        qid = id(queue)
        self._last_activity[qid] = now
        self._created_at[qid] = now
        try:
            yield ": connected\n\n"
            while True:
                try:
                    payload = await asyncio.wait_for(queue.get(), timeout=15)
                    self._last_activity[qid] = time.monotonic()
                    yield payload
                except asyncio.TimeoutError:
                    # Keepalive proves the generator is still owned by a live client
                    self._last_activity[qid] = time.monotonic()
                    yield ": keepalive\n\n"
        finally:
            self._drop(queue)
