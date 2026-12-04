"""A minimum gap between outbound requests to TMview (politeness)."""

from __future__ import annotations

import threading
import time
from typing import Callable


class Throttle:
    def __init__(
        self,
        min_interval_seconds: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._interval = min_interval_seconds
        self._clock = clock
        self._sleep = sleep
        self._last: float | None = None
        self._lock = threading.Lock()

    def wait(self) -> None:
        """Block until at least min_interval has passed since the previous call.

        The lock is held while sleeping on purpose: callers queue up, one at a time.
        """
        with self._lock:
            now = self._clock()
            if self._last is not None:
                delay = self._last + self._interval - now
                if delay > 0:
                    self._sleep(delay)
                    now = self._clock()
            self._last = now
