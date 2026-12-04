"""Errors with a safe public message and the HTTP status the API answers with.

Messages never contain proxy credentials or upstream response bodies.
"""

from __future__ import annotations

from typing import Any


class BridgeError(Exception):
    status = 500
    code = "internal_error"

    def __init__(self, message: str, *, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.retry_after = retry_after
        # Extra public fields for the error response, e.g. the egress IP of a live attempt.
        self.context: dict[str, Any] = {}


class BadRequest(BridgeError):
    status = 400
    code = "bad_request"


class ProxyNotConfigured(BridgeError):
    """No proxy is configured, and calling TMview from the cloud IP is not allowed."""

    status = 503
    code = "proxy_not_configured"


class TransportError(BridgeError):
    """The outbound connection failed: proxy down or refused, timeout, TLS error."""

    status = 502
    code = "upstream_unreachable"


class UpstreamError(BridgeError):
    """TMview answered, but not with usable search results."""

    status = 502
    code = "upstream_error"


class UpstreamBlocked(UpstreamError):
    """TMview's firewall answered with its 'Request Rejected' page instead of JSON."""

    code = "upstream_blocked"


class UpstreamRateLimited(UpstreamError):
    """TMview said 429. We back off instead of retrying through another IP."""

    status = 503
    code = "upstream_rate_limited"


class EgressLookupError(BridgeError):
    """No IP-echo service answered through the chosen proxy."""

    status = 503
    code = "egress_lookup_failed"
