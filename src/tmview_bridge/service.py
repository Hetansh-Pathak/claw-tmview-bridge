"""/search and /health: pick a proxy, call TMview through it, report the exit IP."""

from __future__ import annotations

import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Callable, Iterator

from .config import Settings
from .egress import fetch_egress_ip
from .errors import (
    BridgeError,
    EgressLookupError,
    ProxyNotConfigured,
    TransportError,
    UpstreamError,
    UpstreamRateLimited,
)
from .mapping import build_search_response
from .proxy import Proxy, ProxyPool
from .throttle import Throttle
from .tmview import TMviewClient
from .transport import Transport, UrllibTransport

log = logging.getLogger("tmview_bridge")

# Worth one more try through a DIFFERENT proxy: only "the proxy itself failed".
# Not retried: a firewall block (it judges the client, not the IP, so another IP gets the
# same answer and TMview gets twice the requests), 429 (we back off) and 5xx (TMview is struggling).
RETRY_ON_NEXT_PROXY = (TransportError,)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


class BridgeService:
    def __init__(
        self,
        settings: Settings,
        *,
        pool: ProxyPool | None = None,
        transport_factory: Callable[[str | None], Transport] = UrllibTransport,
        throttle: Throttle | None = None,
        clock: Callable[[], float] = time.monotonic,
        now_iso: Callable[[], str] = utc_now_iso,
    ) -> None:
        self.settings = settings
        self.pool = pool if pool is not None else ProxyPool(
            settings.proxy_urls,
            strategy=settings.rotation,
            cooldown_seconds=settings.proxy_cooldown_seconds,
        )
        self.client = TMviewClient(settings, throttle or Throttle(settings.min_interval_seconds), clock=clock)
        self._transport_factory = transport_factory
        self._clock = clock
        self._now_iso = now_iso
        self._routes: dict[int, tuple[float, Transport]] = {}
        self._lock = threading.Lock()

    # Routes ---------------------------------------------------------------

    def _attempts(self) -> Iterator[Proxy | None]:
        """One route per attempt, each through a different proxy."""
        if len(self.pool) == 0:
            if self.settings.require_proxy:
                raise ProxyNotConfigured(
                    "No proxy is configured, and this service will not call TMview from the cloud IP."
                )
            yield None  # direct: only for local experiments with REQUIRE_PROXY=false
            return
        tried: list[Proxy] = []
        for _ in range(min(self.settings.max_attempts, len(self.pool))):
            proxy = self.pool.pick(exclude=tried)
            if proxy is None:
                return
            tried.append(proxy)
            yield proxy

    def _route(self, proxy: Proxy | None) -> Transport:
        """Reuse a route (and its TMview session cookies) for a while, then start fresh."""
        key = id(proxy) if proxy is not None else 0
        with self._lock:
            cached = self._routes.get(key)
            if cached and self._clock() - cached[0] < self.settings.session_ttl_seconds:
                return cached[1]
            transport = self._transport_factory(proxy.url if proxy is not None else None)
            self._routes[key] = (self._clock(), transport)
            return transport

    def _forget_route(self, proxy: Proxy | None) -> None:
        with self._lock:
            self._routes.pop(id(proxy) if proxy is not None else 0, None)

    def _egress_ip(self, transport: Transport) -> str:
        return fetch_egress_ip(
            transport,
            self.settings.ip_echo_urls,
            user_agent=self.settings.user_agent,
            timeout=min(self.settings.timeout_seconds, 8.0),
        )

    def _egress_ip_or_none(self, transport: Transport) -> str | None:
        try:
            return self._egress_ip(transport)
        except BridgeError:
            return None

    @staticmethod
    def _label(proxy: Proxy | None) -> str:
        return proxy.label if proxy is not None else "direct"

    def _log(self, **fields: Any) -> None:
        log.info(json.dumps(fields, ensure_ascii=False))

    # Endpoints ------------------------------------------------------------

    def health(self) -> dict[str, str]:
        """Only an IP echo through the next proxy. Deliberately does NOT call TMview."""
        last_error: BridgeError | None = None
        for proxy in self._attempts():
            transport = self._route(proxy)
            try:
                ip = self._egress_ip(transport)
            except BridgeError as exc:
                last_error = exc
                self.pool.report_failure(proxy)
                self._forget_route(proxy)
                self._log(event="health_attempt_failed", route=self._label(proxy), error=exc.code)
                continue
            self.pool.report_success(proxy)
            self._log(event="health_ok", route=self._label(proxy), egress_ip=ip)
            return {"status": "ok", "egress_ip": ip}
        raise last_error or EgressLookupError("No proxy route is available.")

    def search(self, query: str, page: int) -> dict[str, Any]:
        last_error: BridgeError | None = None
        for attempt, proxy in enumerate(self._attempts(), start=1):
            transport = self._route(proxy)
            started = self._clock()
            # The IP echo runs beside the TMview call, through the same proxy.
            with ThreadPoolExecutor(max_workers=1) as executor:
                egress_job = executor.submit(self._egress_ip_or_none, transport)
                try:
                    data = self.client.search(transport, query, page)
                except UpstreamError as exc:
                    # TMview answered, but not with results. Show the caller that the attempt was
                    # live and which IP it left from; do not try again through another proxy.
                    if isinstance(exc, UpstreamRateLimited):
                        self.pool.report_failure(proxy)
                    exc.context = {"egress_ip": egress_job.result(), "fetched_live_at": self._now_iso()}
                    self._log(event="search_upstream_error", route=self._label(proxy), attempt=attempt, error=exc.code)
                    raise
                except RETRY_ON_NEXT_PROXY as exc:
                    last_error = exc
                    self.pool.report_failure(proxy)
                    self._forget_route(proxy)
                    self._log(event="search_attempt_failed", route=self._label(proxy), attempt=attempt, error=exc.code)
                    continue
                fetched_live_at = self._now_iso()
                egress_ip = egress_job.result()
            self.pool.report_success(proxy)
            response = build_search_response(
                query=query,
                page=page,
                data=data,
                egress_ip=egress_ip,
                fetched_live_at=fetched_live_at,
                source_url_template=self.settings.source_url_template,
            )
            # No query text or results in logs: only sizes and timings.
            self._log(
                event="search_ok",
                route=self._label(proxy),
                attempt=attempt,
                page=page,
                q_len=len(query),
                count=response["count"],
                ms=int((self._clock() - started) * 1000),
                egress_ip=egress_ip,
            )
            return response
        raise last_error or UpstreamError("No route to TMview worked.")
