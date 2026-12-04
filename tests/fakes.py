"""Test doubles. The trade mark rows here are SYNTHETIC (office "XX", documentation IPs):
they only exist to test the mapping and the routing logic, and are never served."""

from __future__ import annotations

import json
from typing import Callable, Mapping

from tmview_bridge.transport import HttpResponse

SEARCH_URL_PREFIX = "https://www.tmdn.org/tmview/api/search/results"
HOME_URL = "https://www.tmdn.org/tmview/"

SYNTHETIC_TMVIEW_JSON = {
    "tradeMarks": [
        {
            "ST13": "XX500000000000001",
            "tmName": "EXAMPLE",
            "tmOffice": "XX",
            "applicationNumber": "2002-000001",
            "tradeMarkStatus": "Registered",
            "niceClass": [35, 25],
            "applicantName": ["Example Ltd", "Second Owner"],
            "applicationDate": "2002-01-10T12:00:00.000Z",
        },
        {"ST13": "XX500000000000002", "tmOffice": "XX"},
    ],
    "page": 1,
    "totalPages": 1,
    "totalResults": 2,
}

WAF_PAGE = (
    b"<html><head><title>Request Rejected</title></head><body>The requested URL was rejected. "
    b"Please consult with your administrator.<br><br>Your support ID is: <1234567890><br></body></html>"
)


def json_response(data: object, status: int = 200) -> HttpResponse:
    return HttpResponse(status, {"content-type": "application/json"}, json.dumps(data).encode())


def html_response(body: bytes, status: int = 200, headers: Mapping[str, str] | None = None) -> HttpResponse:
    return HttpResponse(status, {"content-type": "text/html", **(headers or {})}, body)


def echo_response(ip: str) -> HttpResponse:
    return json_response({"ip": ip})


class FakeTransport:
    """Answers by URL. `search` decides what the TMview search call returns."""

    def __init__(self, ip: str, search: Callable[[], HttpResponse | Exception] | None = None) -> None:
        self.ip = ip
        self.search = search or (lambda: json_response(SYNTHETIC_TMVIEW_JSON))
        self.calls: list[tuple[str, str, dict[str, str], bytes | None]] = []
        self.primed_at: float | None = None

    def request(self, method, url, *, headers=None, body=None, timeout=20.0):
        self.calls.append((method, url, dict(headers or {}), body))
        if "ipify" in url or "icanhazip" in url:
            return echo_response(self.ip)
        if url == HOME_URL:
            return html_response(b"<html>TMview</html>")
        if url.startswith(SEARCH_URL_PREFIX):
            result = self.search()
            if isinstance(result, Exception):
                raise result
            return result
        raise AssertionError(f"unexpected URL in test: {url}")

    def urls(self) -> list[str]:
        return [url for _, url, _, _ in self.calls]
