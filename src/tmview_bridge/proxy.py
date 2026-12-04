"""Proxy pool with rotation.

Each inbound request picks ONE proxy and uses it for everything it sends
(session priming, the TMview search and the IP echo), so the egress IP we
report is the IP TMview really saw. The next request picks the next proxy.
A proxy that fails is rested for a while and skipped.
"""

from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass
from typing import Callable, Iterable, Sequence
from urllib.parse import quote, urlsplit


def normalise_proxy(entry: str, index: int) -> str:
    """Accept scheme://user:pass@host:port, host:port:user:pass (provider lists) or host:port."""
    entry = entry.strip()
    if "://" in entry:
        return entry
    parts = entry.split(":")
    if len(parts) == 4:
        host, port, user, password = parts
        return f"http://{quote(user, safe='')}:{quote(password, safe='')}@{host}:{port}"
    if len(parts) == 2:
        return f"http://{entry}"
    # Never echo the entry: it may contain a password.
    raise ValueError(f"Proxy #{index + 1} is not in a known format (scheme://user:pass@host:port or host:port:user:pass)")


def mask_proxy(url: str) -> str:
    """host:port only, for logs and errors."""
    parts = urlsplit(url)
    return f"{parts.hostname}:{parts.port}" if parts.port else str(parts.hostname)


@dataclass(eq=False)
class Proxy:
    url: str
    label: str
    cooldown_until: float = 0.0


class ProxyPool:
    def __init__(
        self,
        entries: Iterable[str],
        *,
        strategy: str = "round_robin",
        cooldown_seconds: float = 60.0,
        start: int | None = None,
        clock: Callable[[], float] = time.monotonic,
        rng: random.Random | None = None,
    ) -> None:
        self._proxies: list[Proxy] = []
        for index, entry in enumerate(entries):
            url = normalise_proxy(entry, index)
            self._proxies.append(Proxy(url=url, label=f"#{index + 1} {mask_proxy(url)}"))
        self._strategy = strategy
        self._cooldown = cooldown_seconds
        self._clock = clock
        self._rng = rng or random.Random()
        # A random start, so fresh serverless containers don't all begin on proxy #1.
        size = len(self._proxies)
        self._next = (start if start is not None else self._rng.randrange(size)) % size if size else 0
        self._lock = threading.Lock()

    def __len__(self) -> int:
        return len(self._proxies)

    @property
    def proxies(self) -> Sequence[Proxy]:
        return tuple(self._proxies)

    def pick(self, exclude: Iterable[Proxy] = ()) -> Proxy | None:
        excluded = {id(p) for p in exclude}
        with self._lock:
            candidates = [p for p in self._proxies if id(p) not in excluded]
            if not candidates:
                return None
            now = self._clock()
            rested = [p for p in candidates if p.cooldown_until <= now]
            # If every candidate is resting, still try one rather than fail outright.
            usable = rested or candidates
            if self._strategy == "random":
                return self._rng.choice(usable)
            usable_ids = {id(p) for p in usable}
            size = len(self._proxies)
            for step in range(size):
                index = (self._next + step) % size
                proxy = self._proxies[index]
                if id(proxy) in usable_ids:
                    self._next = (index + 1) % size
                    return proxy
            return None

    def report_failure(self, proxy: Proxy | None) -> None:
        if proxy is not None:
            with self._lock:
                proxy.cooldown_until = self._clock() + self._cooldown

    def report_success(self, proxy: Proxy | None) -> None:
        if proxy is not None:
            with self._lock:
                proxy.cooldown_until = 0.0
