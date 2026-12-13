"""In-process session store.

Sessions live in memory: with max replicas 1 they are consistent, but they are lost when the
app scales to zero or restarts. Persisting them would need external storage.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field

from agent_framework import AgentSession


@dataclass
class SessionEntry:
    session: AgentSession
    last_used: float
    turns: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class SessionStore:
    def __init__(self, ttl_seconds: int, max_sessions: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._ttl, self._max, self._clock = ttl_seconds, max_sessions, clock
        self._entries: OrderedDict[str, SessionEntry] = OrderedDict()

    def __len__(self) -> int:
        self._expire()
        return len(self._entries)

    def _expire(self) -> None:
        now = self._clock()
        for sid in [s for s, e in self._entries.items() if now - e.last_used > self._ttl]:
            del self._entries[sid]

    def create(self, session: AgentSession) -> tuple[str, SessionEntry]:
        self._expire()
        while len(self._entries) >= self._max:
            self._entries.popitem(last=False)  # evict least recently used
        sid = uuid.uuid4().hex
        entry = SessionEntry(session=session, last_used=self._clock())
        self._entries[sid] = entry
        return sid, entry

    def get(self, sid: str) -> SessionEntry | None:
        self._expire()
        entry = self._entries.get(sid)
        if entry is not None:
            entry.last_used = self._clock()
            self._entries.move_to_end(sid)
        return entry
