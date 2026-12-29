"""Lightweight in-process async pub/sub event bus for real-time mission SSE streaming."""

from __future__ import annotations

import asyncio
from typing import Any


class MissionEventBus:
    """Broadcasts typed mission lifecycle events to active SSE subscribers per mission."""

    def __init__(self, *, max_queue_size: int = 256) -> None:
        self._max_queue_size = max_queue_size
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = {}

    def subscribe(self, mission_id: str) -> asyncio.Queue[dict[str, Any]]:
        """Register and return a bounded asyncio queue for events on `mission_id`."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._max_queue_size)
        self._subscribers.setdefault(mission_id, set()).add(queue)
        return queue

    def unsubscribe(self, mission_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        """Remove a subscriber queue and clean up empty mission buckets."""
        bucket = self._subscribers.get(mission_id)
        if bucket is None:
            return
        bucket.discard(queue)
        if not bucket:
            self._subscribers.pop(mission_id, None)

    def publish(self, mission_id: str, event: str, data: dict[str, Any]) -> None:
        """Publish an event to every subscriber of `mission_id` without blocking."""
        bucket = self._subscribers.get(mission_id)
        if not bucket:
            return
        payload = {"event": event, "data": data}
        for queue in list(bucket):
            if queue.full():
                try:
                    queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            try:
                queue.put_nowait(payload)
            except asyncio.QueueFull:
                pass

    def close_all(self) -> None:
        """Drop all subscriber references during graceful server shutdown."""
        self._subscribers.clear()
