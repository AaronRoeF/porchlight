"""The call budget: how often porchlight may speak to Blink.

One file, one lock, shared by every porchlight process on the machine, so
two commands or an agent in a loop cannot together exceed it. There is no
background process: a call reserves its slot under the lock, then waits
for that slot outside it.
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Callable

from .errors import RateLimited
from .paths import ensure, open_lock, write_private

MIN_GAP_SECONDS = 2.0
CALLS_PER_HOUR = 120
HOUR = 3600.0


class Budget:
    def __init__(
        self,
        folder: Path,
        *,
        min_gap: float = MIN_GAP_SECONDS,
        per_hour: int = CALLS_PER_HOUR,
        clock: Callable[[], float] = time.time,
        sleep=asyncio.sleep,
    ):
        self._folder = ensure(Path(folder))
        self._state = self._folder / "budget.json"
        self._lock = self._folder / "station.lock"
        self.min_gap = min_gap
        self.per_hour = per_hour
        self._clock = clock
        self._sleep = sleep

    @contextmanager
    def _locked(self):
        with open_lock(self._lock) as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def _read(self, now: float) -> list[float]:
        try:
            calls = json.loads(self._state.read_text())["calls"]
            return [float(t) for t in calls if float(t) > now - HOUR]
        except (OSError, ValueError, KeyError, TypeError):
            return []

    def reserve(self) -> float:
        """Reserve the next slot. Returns seconds to wait before using it."""
        with self._locked():
            now = self._clock()
            calls = self._read(now)
            if len(calls) >= self.per_hour:
                retry = max(1, int(min(calls) + HOUR - now) + 1)
                raise RateLimited(
                    f"Call budget spent ({self.per_hour} an hour). Free again in {retry} s.",
                    retry_after_seconds=retry,
                )
            slot = max(now, (max(calls) + self.min_gap) if calls else now)
            calls.append(slot)
            write_private(self._state, json.dumps({"calls": calls}))
            return slot - now

    async def acquire(self, _rule=None) -> None:
        wait = self.reserve()
        if wait > 0:
            await self._sleep(wait)

    def remaining(self) -> int:
        with self._locked():
            return self.per_hour - len(self._read(self._clock()))
