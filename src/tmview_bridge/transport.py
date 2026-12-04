"""Outbound HTTP through one proxy (or direct, only when explicitly allowed).

Standard library only (urllib), so the Lambda zip needs no dependencies.
HTTPS goes through the proxy with an HTTP CONNECT tunnel; urllib sends the
proxy credentials from the proxy URL as Proxy-Authorization on the CONNECT.
"""

from __future__ import annotations

import gzip
import http.client
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from http.cookiejar import CookieJar
from typing import Mapping, Protocol

from .errors import TransportError

MAX_BODY_BYTES = 5 * 1024 * 1024
_CREDENTIALS = re.compile(r"//[^/@\s]+@")


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: Mapping[str, str]  # lower-case names
    body: bytes

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").lower()


class Transport(Protocol):
    primed_at: float | None

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 20.0,
    ) -> HttpResponse: ...


def _scrub(text: str) -> str:
    return _CREDENTIALS.sub("//***@", text)[:200]


def build_response(status: int, headers: Mapping[str, str] | None, data: bytes) -> HttpResponse:
    lowered = {k.lower(): v for k, v in (headers or {}).items()}
    if lowered.get("content-encoding", "").lower() == "gzip" and data:
        try:
            data = gzip.decompress(data)
        except (OSError, EOFError):
            raise TransportError("Upstream sent a broken gzip body.") from None
    return HttpResponse(status=status, headers=lowered, body=data)


class UrllibTransport:
    """One outbound route with its own cookie jar (one TMview session per proxy)."""

    def __init__(self, proxy_url: str | None) -> None:
        self.cookies = CookieJar()
        # An explicit empty dict means "no proxy", even if HTTPS_PROXY is set in the environment.
        proxies = {"http": proxy_url, "https": proxy_url} if proxy_url else {}
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler(proxies),
            urllib.request.HTTPCookieProcessor(self.cookies),
        )
        self.created_at = time.monotonic()
        self.primed_at: float | None = None

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 20.0,
    ) -> HttpResponse:
        req = urllib.request.Request(url, data=body, method=method, headers=dict(headers or {}))
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                return build_response(resp.status, resp.headers, resp.read(MAX_BODY_BYTES))
        except urllib.error.HTTPError as exc:  # a real HTTP answer with a 4xx/5xx status
            try:
                data = exc.read(MAX_BODY_BYTES)
            except OSError:
                data = b""
            return build_response(exc.code, exc.headers, data)
        except urllib.error.URLError as exc:  # proxy refused, DNS, CONNECT failed, connect timeout
            raise TransportError(f"Connection failed: {_scrub(str(exc.reason))}") from None
        except TimeoutError:
            raise TransportError(f"Timed out after {timeout:.0f}s.") from None
        except (http.client.HTTPException, OSError) as exc:
            raise TransportError(f"Connection failed: {type(exc).__name__}") from None
