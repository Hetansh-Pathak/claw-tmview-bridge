"""All settings come from environment variables (see .env.example).

Secrets (the proxy list) are never in the code or the repo: locally they come
from .env or a git-ignored file, on AWS from Secrets Manager.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

# The JSON endpoint the TMview web app calls (found in the browser's Network tab).
SEARCH_URL = "https://www.tmdn.org/tmview/api/search/results?translate=true"
# The public page a browser loads first; it sets the session cookies.
HOME_URL = "https://www.tmdn.org/tmview/"
SOURCE_URL_TEMPLATE = "https://www.tmdn.org/tmdsview-cdc/trademark/data/{st13}"
IP_ECHO_URLS = ("https://api.ipify.org?format=json", "https://icanhazip.com")
DEFAULT_USER_AGENT = "tmview-live-bridge/1.0 (low-volume take-home exercise)"


def split_list(raw: str | None) -> tuple[str, ...]:
    """Split a comma- or newline-separated list, dropping blanks and # comments."""
    if not raw:
        return ()
    items = raw.replace("\r", "\n").replace(",", "\n").split("\n")
    return tuple(i.strip() for i in items if i.strip() and not i.strip().startswith("#"))


def parse_proxy_secret(value: str) -> tuple[str, ...]:
    """Read the proxy list from a secret: JSON {"proxy_urls": [...]} or one proxy per line."""
    text = value.strip()
    if text.startswith("{"):
        data = json.loads(text)
        raw = data.get("proxy_urls") or data.get("PROXY_URLS") or []
        if isinstance(raw, str):
            return split_list(raw)
        return tuple(str(item).strip() for item in raw if str(item).strip())
    return split_list(text)


def load_proxy_urls(env: Mapping[str, str]) -> tuple[str, ...]:
    """PROXY_URLS wins; otherwise PROXY_FILE (a local, git-ignored file)."""
    urls = split_list(env.get("PROXY_URLS"))
    if urls:
        return urls
    path = (env.get("PROXY_FILE") or "").strip()
    if path:
        file = Path(path)
        if not file.is_file():
            raise ValueError(f"PROXY_FILE {path} does not exist (download your proxy list there, or empty PROXY_FILE)")
        return split_list(file.read_text(encoding="utf-8"))
    return ()


def _bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = (env.get(name) or "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"{name} must be true or false")


def _float(env: Mapping[str, str], name: str, default: float, minimum: float) -> float:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{name} must be a number") from None
    if value < minimum:
        raise ValueError(f"{name} must be at least {minimum}")
    return value


def _int(env: Mapping[str, str], name: str, default: int, minimum: int, maximum: int) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ValueError(f"{name} must be a whole number") from None
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


def _headers(env: Mapping[str, str], name: str) -> dict[str, str]:
    raw = (env.get(name) or "").strip()
    if not raw:
        return {}
    data = json.loads(raw)
    if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        raise ValueError(f"{name} must be a JSON object of header names to strings")
    return data


@dataclass(frozen=True)
class Settings:
    # Proxies and rotation
    proxy_urls: tuple[str, ...] = ()
    rotation: str = "round_robin"
    require_proxy: bool = True
    proxy_cooldown_seconds: float = 60.0
    max_attempts: int = 2
    # TMview
    search_url: str = SEARCH_URL
    home_url: str = HOME_URL
    source_url_template: str = SOURCE_URL_TEMPLATE
    user_agent: str = DEFAULT_USER_AGENT
    extra_headers: Mapping[str, str] = field(default_factory=dict)
    prime_session: bool = True
    session_ttl_seconds: float = 600.0
    page_size: int = 30
    max_page: int = 1000
    # Politeness and timeouts
    min_interval_seconds: float = 1.0
    timeout_seconds: float = 20.0
    ip_echo_urls: tuple[str, ...] = IP_ECHO_URLS

    @classmethod
    def from_env(
        cls,
        env: Mapping[str, str] | None = None,
        *,
        proxy_urls: tuple[str, ...] | None = None,
    ) -> Settings:
        env = os.environ if env is None else env
        rotation = (env.get("PROXY_ROTATION") or "round_robin").strip().lower()
        if rotation not in ("round_robin", "random"):
            raise ValueError("PROXY_ROTATION must be round_robin or random")
        return cls(
            proxy_urls=load_proxy_urls(env) if proxy_urls is None else proxy_urls,
            rotation=rotation,
            require_proxy=_bool(env, "REQUIRE_PROXY", True),
            proxy_cooldown_seconds=_float(env, "PROXY_COOLDOWN_SECONDS", 60.0, 0.0),
            max_attempts=_int(env, "MAX_ATTEMPTS", 2, 1, 3),
            source_url_template=(env.get("SOURCE_URL_TEMPLATE") or SOURCE_URL_TEMPLATE).strip(),
            user_agent=(env.get("TMVIEW_USER_AGENT") or DEFAULT_USER_AGENT).strip(),
            extra_headers=_headers(env, "TMVIEW_EXTRA_HEADERS"),
            prime_session=_bool(env, "TMVIEW_PRIME_SESSION", True),
            session_ttl_seconds=_float(env, "TMVIEW_SESSION_TTL_SECONDS", 600.0, 0.0),
            page_size=_int(env, "TMVIEW_PAGE_SIZE", 30, 1, 100),
            max_page=_int(env, "MAX_PAGE", 1000, 1, 10000),
            min_interval_seconds=_float(env, "TMVIEW_MIN_INTERVAL_SECONDS", 1.0, 0.0),
            timeout_seconds=_float(env, "TMVIEW_TIMEOUT_SECONDS", 20.0, 1.0),
            ip_echo_urls=split_list(env.get("IP_ECHO_URLS")) or IP_ECHO_URLS,
        )
