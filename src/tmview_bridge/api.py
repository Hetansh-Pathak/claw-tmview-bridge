"""Routing and validation shared by every way of running the service (Lambda, local server)."""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Callable, Mapping

from .errors import BadRequest, BridgeError
from .service import BridgeService

log = logging.getLogger("tmview_bridge")

MAX_QUERY_LENGTH = 100
ENDPOINTS = ["GET /search?q=<term>&page=<n>", "GET /health"]
BASE_HEADERS = {
    "Content-Type": "application/json; charset=utf-8",
    "Cache-Control": "no-store",
}


def parse_search_params(params: Mapping[str, str], max_page: int) -> tuple[str, int]:
    query = (params.get("q") or "").strip()
    if not query:
        raise BadRequest("Query parameter 'q' is required, for example /search?q=nike")
    if len(query) > MAX_QUERY_LENGTH:
        raise BadRequest(f"'q' must be at most {MAX_QUERY_LENGTH} characters.")
    if any(ord(ch) < 32 for ch in query):
        raise BadRequest("'q' must not contain control characters.")
    raw_page = (params.get("page") or "1").strip()
    if not raw_page.isdigit():
        raise BadRequest("'page' must be a whole number starting at 1.")
    page = int(raw_page)
    if not 1 <= page <= max_page:
        raise BadRequest(f"'page' must be between 1 and {max_page}.")
    return query, page


def _route(path: str) -> str:
    path = (path or "/").rstrip("/")
    return path or "/"


def handle_request(
    get_service: Callable[[], BridgeService],
    method: str,
    path: str,
    params: Mapping[str, str],
) -> tuple[int, dict[str, str], str]:
    started = time.monotonic()
    route = _route(path)
    headers = dict(BASE_HEADERS)
    status = 200
    payload: dict[str, Any]
    request_echo: dict[str, Any] = {}
    try:
        if method.upper() != "GET":
            status, headers["Allow"] = 405, "GET"
            payload = {"error": {"code": "method_not_allowed", "message": "Only GET is supported."}}
        elif route == "/search":
            service = get_service()
            query, page = parse_search_params(params, service.settings.max_page)
            request_echo = {"query": query, "page": page}
            payload = service.search(query, page)
        elif route == "/health":
            payload = get_service().health()
        elif route == "/":
            payload = {"service": "tmview-live-bridge", "endpoints": ENDPOINTS}
        else:
            status = 404
            payload = {"error": {"code": "not_found", "message": "Unknown path.", "endpoints": ENDPOINTS}}
    except BridgeError as exc:
        status = exc.status
        # e.g. {"query": "nike", "page": 1, "error": {...}, "egress_ip": "...", "fetched_live_at": "..."}
        payload = {**request_echo, "error": {"code": exc.code, "message": exc.message}, **exc.context}
        if exc.retry_after:
            headers["Retry-After"] = str(exc.retry_after)
    except Exception:  # never leak a stack trace or a secret to the caller
        log.exception("unhandled error")
        status = 500
        payload = {"error": {"code": "internal_error", "message": "Something went wrong on our side."}}
    log.info(json.dumps({"event": "request", "route": route, "status": status, "ms": int((time.monotonic() - started) * 1000)}))
    return status, headers, json.dumps(payload, ensure_ascii=False)
