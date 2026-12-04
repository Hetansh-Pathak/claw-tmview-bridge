"""AWS Lambda entry point (API Gateway HTTP API, REST API or a Function URL).

Handler: tmview_bridge.aws_lambda.handler
The proxy list is read once per container from Secrets Manager (PROXY_SECRET_ID),
so it never sits in the code, the repo or a plain environment variable.
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any

from .api import handle_request
from .config import Settings, parse_proxy_secret, split_list
from .service import BridgeService

logging.getLogger().setLevel(os.environ.get("LOG_LEVEL", "INFO"))

_service: BridgeService | None = None
_lock = threading.Lock()


def _proxies_from_secret(secret_id: str) -> tuple[str, ...]:
    import boto3  # included in the AWS Lambda Python runtime; not needed locally

    secret = boto3.client("secretsmanager").get_secret_value(SecretId=secret_id)
    return parse_proxy_secret(secret["SecretString"])


def load_settings() -> Settings:
    proxy_urls = split_list(os.environ.get("PROXY_URLS"))
    secret_id = (os.environ.get("PROXY_SECRET_ID") or "").strip()
    if not proxy_urls and secret_id:
        proxy_urls = _proxies_from_secret(secret_id)
    return Settings.from_env(proxy_urls=proxy_urls)


def get_service() -> BridgeService:
    global _service
    with _lock:
        if _service is None:
            _service = BridgeService(load_settings())
        return _service


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    http = (event.get("requestContext") or {}).get("http") or {}
    method = http.get("method") or event.get("httpMethod") or "GET"
    path = event.get("rawPath") or event.get("path") or "/"
    params = event.get("queryStringParameters") or {}
    status, headers, body = handle_request(get_service, method, path, params)
    return {"statusCode": status, "headers": headers, "body": body}
