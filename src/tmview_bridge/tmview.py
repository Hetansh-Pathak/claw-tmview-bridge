"""The TMview search call, as the TMview web app makes it.

Found in the browser's Network tab while searching "nike" on
https://www.tmdn.org/tmview/ :

    POST https://www.tmdn.org/tmview/api/search/results?translate=true
    Accept: application/json
    Content-Type: application/json; charset=utf-8
    {"page":"1","pageSize":"30","criteria":"C","basicSearch":"nike",
     "fields":["ST13","markImageURI","tmName", ...]}

The response is JSON: {"tradeMarks": [...], "page": 1, "totalPages": 534, "totalResults": 15997}.
"""

from __future__ import annotations

import json
import re
import time
from typing import Any, Callable

from .config import Settings
from .errors import UpstreamBlocked, UpstreamError, UpstreamRateLimited
from .throttle import Throttle
from .transport import HttpResponse, Transport

# Only the fields we return (the web app also asks for markImageURI; we skip it).
SEARCH_FIELDS = (
    "ST13",
    "tmName",
    "tmOffice",
    "applicationNumber",
    "applicationDate",
    "tradeMarkStatus",
    "niceClass",
    "applicantName",
)
CRITERIA_CONTAINS = "C"  # the "Contains" option of the search box
_SUPPORT_ID = re.compile(rb"support id is:\D{0,8}(\d+)", re.IGNORECASE)


def build_search_body(query: str, page: int, page_size: int) -> dict[str, Any]:
    # The web app sends page and pageSize as strings; we do the same.
    return {
        "page": str(page),
        "pageSize": str(page_size),
        "criteria": CRITERIA_CONTAINS,
        "basicSearch": query,
        "fields": list(SEARCH_FIELDS),
    }


def is_waf_rejection(resp: HttpResponse) -> bool:
    """TMview's firewall (F5) answers 200 + an HTML 'Request Rejected' page, not an error status."""
    head = resp.body[:4096].lower()
    return b"request rejected" in head or b"the requested url was rejected" in head


def waf_support_id(resp: HttpResponse) -> str | None:
    match = _SUPPORT_ID.search(resp.body[:4096])
    return match.group(1).decode() if match else None


def retry_after_seconds(resp: HttpResponse, default: int = 60) -> int:
    raw = resp.headers.get("retry-after", "").strip()
    return int(raw) if raw.isdigit() else default


def parse_search_response(resp: HttpResponse) -> dict[str, Any]:
    if resp.status == 429:
        raise UpstreamRateLimited(
            "TMview is rate limiting this exit IP; please try again later.",
            retry_after=retry_after_seconds(resp),
        )
    if is_waf_rejection(resp):
        support_id = waf_support_id(resp)
        suffix = f" (support ID {support_id})" if support_id else ""
        raise UpstreamBlocked(
            f"TMview's firewall rejected the request{suffix}. "
            "This bridge does not disguise its requests to get past it."
        )
    if resp.status != 200:
        raise UpstreamError(f"TMview returned HTTP {resp.status}.")
    try:
        data = json.loads(resp.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise UpstreamError("TMview returned a response that is not JSON.") from None
    if not isinstance(data, dict) or ("tradeMarks" not in data and "totalResults" not in data):
        raise UpstreamError("TMview's response did not have the expected shape.")
    if not isinstance(data.get("tradeMarks", []), list):
        raise UpstreamError("TMview's response did not have the expected shape.")
    return data


class TMviewClient:
    def __init__(self, settings: Settings, throttle: Throttle, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.settings = settings
        self.throttle = throttle
        self._clock = clock

    def _base_headers(self) -> dict[str, str]:
        return {
            "User-Agent": self.settings.user_agent,
            "Accept-Language": "en",
            "Accept-Encoding": "gzip",
        }

    def api_headers(self) -> dict[str, str]:
        headers = self._base_headers()
        headers.update({"Accept": "application/json", "Content-Type": "application/json; charset=utf-8"})
        headers.update(self.settings.extra_headers)
        return headers

    def ensure_session(self, transport: Transport) -> None:
        """Load the public TMview page once per route, like a browser, to get its session cookies.

        The cookies stay in that route's jar and are reused for TMVIEW_SESSION_TTL_SECONDS,
        so this costs one extra request per proxy per session, not one per search.
        """
        if not self.settings.prime_session:
            return
        primed_at = transport.primed_at
        if primed_at is not None and self._clock() - primed_at < self.settings.session_ttl_seconds:
            return
        self.throttle.wait()
        headers = self._base_headers()
        headers["Accept"] = "text/html,application/xhtml+xml"
        headers.update(self.settings.extra_headers)
        resp = transport.request("GET", self.settings.home_url, headers=headers, timeout=self.settings.timeout_seconds)
        if resp.status == 429:
            raise UpstreamRateLimited(
                "TMview is rate limiting this exit IP; please try again later.",
                retry_after=retry_after_seconds(resp),
            )
        if is_waf_rejection(resp):
            raise UpstreamBlocked("TMview's firewall rejected the session request.")
        if resp.status != 200:
            raise UpstreamError(f"TMview's start page returned HTTP {resp.status}.")
        transport.primed_at = self._clock()

    def search(self, transport: Transport, query: str, page: int) -> dict[str, Any]:
        self.ensure_session(transport)
        self.throttle.wait()
        body = json.dumps(build_search_body(query, page, self.settings.page_size)).encode("utf-8")
        resp = transport.request(
            "POST",
            self.settings.search_url,
            headers=self.api_headers(),
            body=body,
            timeout=self.settings.timeout_seconds,
        )
        return parse_search_response(resp)
