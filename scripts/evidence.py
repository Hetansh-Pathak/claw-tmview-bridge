"""Evidence for the write-up: the same search, direct vs through the proxy pool.

    python scripts/evidence.py            # through the proxies in .env (default)
    python scripts/evidence.py --direct   # from this machine's own IP, no proxy

It sends at most: 1 IP echo, 1 TMview start page, 1 TMview search (2 with a retry),
with the normal 1 s gap. Run it a couple of times at most.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from tmview_bridge.config import Settings  # noqa: E402
from tmview_bridge.errors import BridgeError  # noqa: E402
from tmview_bridge.server import load_dotenv  # noqa: E402
from tmview_bridge.service import BridgeService  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--direct", action="store_true", help="no proxy: use this machine's own IP")
    parser.add_argument("--query", default="nike")
    args = parser.parse_args()

    load_dotenv(ROOT / ".env")
    if args.direct:
        # No proxy file needed for the direct run.
        settings = dataclasses.replace(Settings.from_env(proxy_urls=()), require_proxy=False)
    else:
        settings = Settings.from_env()
    service = BridgeService(settings)
    route = "direct" if args.direct else f"proxy pool ({len(service.pool)} proxies)"

    try:
        print(f"[{route}] /health ->", json.dumps(service.health()))
    except BridgeError as exc:
        print(f"[{route}] /health -> {exc.code}: {exc.message}")
    try:
        result = service.search(args.query, 1)
        first = result["results"][0] if result["results"] else None
        print(
            f"[{route}] /search?q={args.query} -> total_results={result['total_results']} "
            f"count={result['count']} egress_ip={result['egress_ip']} first={json.dumps(first, ensure_ascii=False)}"
        )
    except BridgeError as exc:
        print(f"[{route}] /search?q={args.query} -> {exc.code}: {exc.message}")


if __name__ == "__main__":
    main()
