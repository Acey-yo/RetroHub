"""Einfacher Event-Hub für WebSocket-Clients (Couch-UI, Admin, TV-App)."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

log = logging.getLogger("retrohub.events")


class EventHub:
    def __init__(self) -> None:
        self._subs: set[asyncio.Queue] = set()

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=256)
        self._subs.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subs.discard(q)

    def publish(self, event: dict[str, Any]) -> None:
        for q in list(self._subs):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                # langsamer Client: ältestes Event verwerfen
                try:
                    q.get_nowait()
                    q.put_nowait(event)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    pass

    @property
    def count(self) -> int:
        return len(self._subs)
