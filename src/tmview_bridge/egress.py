"""Which public IP do our requests leave from? Ask an IP-echo service through the same route."""

from __future__ import annotations

import ipaddress
import json
from typing import Sequence

from .errors import BridgeError, EgressLookupError
from .transport import Transport


def parse_echo_body(body: bytes) -> str:
    text = body.decode("utf-8", errors="replace").strip()
    if text.startswith("{"):
        text = str(json.loads(text).get("ip", "")).strip()
    return str(ipaddress.ip_address(text))  # raises ValueError if it is not an IP


def fetch_egress_ip(
    transport: Transport,
    echo_urls: Sequence[str],
    *,
    user_agent: str,
    timeout: float = 8.0,
) -> str:
    """Try each echo service in turn; the first valid IP wins."""
    for url in echo_urls:
        try:
            resp = transport.request(
                "GET",
                url,
                headers={"User-Agent": user_agent, "Accept": "application/json, text/plain"},
                timeout=timeout,
            )
            if resp.status == 200:
                return parse_echo_body(resp.body)
        except (BridgeError, ValueError):
            continue
    raise EgressLookupError("Could not find the egress IP: no IP-echo service answered through the proxy.")
