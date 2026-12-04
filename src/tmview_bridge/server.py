"""Local development server (standard library WSGI).

    python run_local.py            # reads .env, serves http://127.0.0.1:8000
"""

from __future__ import annotations

import logging
import os
from http import HTTPStatus
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import parse_qs
from wsgiref.simple_server import make_server

from .api import handle_request
from .config import Settings
from .service import BridgeService


def load_dotenv(path: str | os.PathLike[str] = ".env") -> None:
    """Minimal .env reader: KEY=VALUE lines; real environment variables win."""
    file = Path(path)
    if not file.exists():
        return
    for line in file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


def make_app(get_service: Callable[[], BridgeService]) -> Callable[..., Iterable[bytes]]:
    def app(environ: dict[str, Any], start_response: Callable[..., Any]) -> Iterable[bytes]:
        params = {k: v[-1] for k, v in parse_qs(environ.get("QUERY_STRING", ""), keep_blank_values=True).items()}
        status, headers, body = handle_request(
            get_service, environ.get("REQUEST_METHOD", "GET"), environ.get("PATH_INFO") or "/", params
        )
        data = body.encode("utf-8")
        start_response(
            f"{status} {HTTPStatus(status).phrase}",
            [*headers.items(), ("Content-Length", str(len(data)))],
        )
        return [data]

    return app


def main() -> None:
    load_dotenv()
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(message)s")
    try:
        settings = Settings.from_env()
    except ValueError as exc:
        raise SystemExit(f"Configuration error: {exc}") from None
    service = BridgeService(settings)
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    print(f"tmview-live-bridge on http://{host}:{port}  ({len(service.pool)} proxies, rotation={service.settings.rotation})")
    with make_server(host, port, make_app(lambda: service)) as httpd:
        httpd.serve_forever()


if __name__ == "__main__":
    main()
