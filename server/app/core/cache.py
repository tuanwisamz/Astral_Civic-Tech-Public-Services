"""A small in-process cache for answers many people ask for at once (the live map's polls).

Each entry lives at most `ttl` seconds and is thrown away early when its change mark moves
(for incidents: the newest incident_events id, since every incident write adds one). Callers
with the same key share one rebuild instead of queueing the same query on the database.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core import db

MAX_ENTRIES = 2000
_entries: dict[tuple, tuple[float, Any, Any]] = {}
_locks: dict[tuple, asyncio.Lock] = {}


async def incident_mark(session: AsyncSession) -> Any:
    """Changes whenever any incident is created, confirmed or moves status, or a road's owner is
    confirmed or corrected (both show in map and priority answers)."""
    row = await db.row(
        session,
        """select (select max(id) from incident_events) as events,
                  (select max(created_at) from jurisdiction_overrides) as owners""",
    )
    return (row["events"], row["owners"])


async def cached(key: tuple, ttl: float, mark: Any, build: Callable[[], Awaitable[Any]]) -> Any:
    hit = _entries.get(key)
    if hit and hit[0] > time.monotonic() and hit[1] == mark:
        return hit[2]
    async with _locks.setdefault(key, asyncio.Lock()):
        hit = _entries.get(key)  # someone else may have rebuilt it while we waited
        if hit and hit[0] > time.monotonic() and hit[1] == mark:
            return hit[2]
        value = await build()
        if len(_entries) > MAX_ENTRIES:  # odd query strings can't grow memory without bound
            _entries.clear()
            _locks.clear()
        _entries[key] = (time.monotonic() + ttl, mark, value)
        return value


def clear() -> None:
    _entries.clear()
    _locks.clear()
