import json
import unittest
from unittest import mock

from tests.fakes import HOME_URL, SEARCH_URL_PREFIX, WAF_PAGE, FakeTransport, html_response
from tmview_bridge import aws_lambda
from tmview_bridge.api import handle_request, parse_search_params
from tmview_bridge.config import Settings
from tmview_bridge.errors import (
    BadRequest,
    ProxyNotConfigured,
    TransportError,
    UpstreamBlocked,
    UpstreamError,
    UpstreamRateLimited,
)
from tmview_bridge.proxy import ProxyPool
from tmview_bridge.service import BridgeService
from tmview_bridge.throttle import Throttle

A = "http://u:p@192.0.2.1:8000"
B = "http://u:p@192.0.2.2:8000"


def make_service(transports, **overrides):
    settings = Settings(proxy_urls=tuple(transports), min_interval_seconds=0, **overrides)
    return BridgeService(
        settings,
        pool=ProxyPool(settings.proxy_urls, start=0),
        transport_factory=lambda url: transports[url],
        throttle=Throttle(0),
        now_iso=lambda: "2026-12-04T08:00:00.000Z",
    )


class SearchTest(unittest.TestCase):
    def test_search_uses_one_proxy_for_session_search_and_egress(self):
        a, b = FakeTransport("203.0.113.1"), FakeTransport("203.0.113.2")
        result = make_service({A: a, B: b}).search("example", 1)
        self.assertEqual(result["egress_ip"], "203.0.113.1")
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["fetched_live_at"], "2026-12-04T08:00:00.000Z")
        self.assertEqual(b.calls, [])
        self.assertIn(HOME_URL, a.urls())  # session priming
        method, _, headers, body = next(c for c in a.calls if c[1].startswith(SEARCH_URL_PREFIX))
        self.assertEqual(method, "POST")
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(json.loads(body)["basicSearch"], "example")

    def test_rotation_across_calls_and_session_reuse(self):
        a, b = FakeTransport("203.0.113.1"), FakeTransport("203.0.113.2")
        service = make_service({A: a, B: b})
        ips = [service.search("example", page)["egress_ip"] for page in (1, 2, 3)]
        self.assertEqual(ips, ["203.0.113.1", "203.0.113.2", "203.0.113.1"])
        self.assertEqual(a.urls().count(HOME_URL), 1)  # primed once, then cookies reused

    def test_firewall_block_is_reported_not_retried(self):
        a = FakeTransport("203.0.113.1", search=lambda: html_response(WAF_PAGE))
        b = FakeTransport("203.0.113.2")
        with self.assertRaises(UpstreamBlocked) as ctx:
            make_service({A: a, B: b}).search("example", 1)
        self.assertEqual(b.calls, [])  # another IP would get the same answer
        self.assertEqual(ctx.exception.context["egress_ip"], "203.0.113.1")
        self.assertIn("does not disguise", ctx.exception.message)

    def test_dead_proxy_moves_to_the_next_proxy(self):
        a = FakeTransport("203.0.113.1", search=lambda: TransportError("Connection failed: refused"))
        b = FakeTransport("203.0.113.2")
        service = make_service({A: a, B: b})
        self.assertEqual(service.search("example", 1)["egress_ip"], "203.0.113.2")
        self.assertGreater(service.pool.proxies[0].cooldown_until, 0)

    def test_dead_proxy_retries_once_then_gives_up(self):
        boom = lambda: TransportError("Connection failed: refused")  # noqa: E731
        a, b = FakeTransport("203.0.113.1", search=boom), FakeTransport("203.0.113.2", search=boom)
        with self.assertRaises(TransportError):
            make_service({A: a, B: b}).search("example", 1)

    def test_429_is_not_retried_through_another_ip(self):
        a = FakeTransport("203.0.113.1", search=lambda: html_response(b"", 429, {"retry-after": "20"}))
        b = FakeTransport("203.0.113.2")
        with self.assertRaises(UpstreamRateLimited):
            make_service({A: a, B: b}).search("example", 1)
        self.assertEqual(b.calls, [])

    def test_5xx_is_not_retried(self):
        a = FakeTransport("203.0.113.1", search=lambda: html_response(b"oops", 503))
        b = FakeTransport("203.0.113.2")
        with self.assertRaises(UpstreamError):
            make_service({A: a, B: b}).search("example", 1)
        self.assertEqual(b.calls, [])

    def test_no_proxy_means_no_direct_call(self):
        created = []
        service = BridgeService(
            Settings(proxy_urls=()), transport_factory=lambda url: created.append(url), throttle=Throttle(0)
        )
        with self.assertRaises(ProxyNotConfigured):
            service.search("example", 1)
        with self.assertRaises(ProxyNotConfigured):
            service.health()
        self.assertEqual(created, [])


class HealthTest(unittest.TestCase):
    def test_health_shape_and_no_tmview_call(self):
        a = FakeTransport("203.0.113.1")
        self.assertEqual(make_service({A: a}).health(), {"status": "ok", "egress_ip": "203.0.113.1"})
        self.assertFalse(any("tmdn.org" in url for url in a.urls()))


class ApiTest(unittest.TestCase):
    def test_params(self):
        self.assertEqual(parse_search_params({"q": " nike "}, 1000), ("nike", 1))
        self.assertEqual(parse_search_params({"q": "nike", "page": "3"}, 1000), ("nike", 3))
        for bad in ({}, {"q": " "}, {"q": "x" * 101}, {"q": "a\x00b"}, {"q": "nike", "page": "0"},
                    {"q": "nike", "page": "abc"}, {"q": "nike", "page": "-1"}, {"q": "nike", "page": "1001"}):
            with self.assertRaises(BadRequest, msg=bad):
                parse_search_params(bad, 1000)

    def test_routes(self):
        a = FakeTransport("203.0.113.1")
        service = make_service({A: a})
        status, headers, body = handle_request(lambda: service, "GET", "/search", {"q": "example"})
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(json.loads(body)["query"], "example")
        self.assertEqual(handle_request(lambda: service, "GET", "/search", {})[0], 400)
        self.assertEqual(handle_request(lambda: service, "GET", "/nope", {})[0], 404)
        self.assertEqual(handle_request(lambda: service, "POST", "/search", {"q": "x"})[0], 405)
        self.assertEqual(handle_request(lambda: service, "GET", "/health/", {})[0], 200)

    def test_errors_become_json_with_retry_after(self):
        a = FakeTransport("203.0.113.1", search=lambda: html_response(b"", 429, {"retry-after": "20"}))
        status, headers, body = handle_request(lambda: make_service({A: a}), "GET", "/search", {"q": "x"})
        self.assertEqual(status, 503)
        self.assertEqual(headers["Retry-After"], "20")
        self.assertEqual(json.loads(body)["error"]["code"], "upstream_rate_limited")

    def test_blocked_is_a_502_that_shows_the_live_attempt(self):
        a = FakeTransport("203.0.113.1", search=lambda: html_response(WAF_PAGE))
        status, _, body = handle_request(lambda: make_service({A: a}), "GET", "/search", {"q": "x", "page": "2"})
        self.assertEqual(status, 502)
        data = json.loads(body)
        self.assertEqual(list(data), ["query", "page", "error", "egress_ip", "fetched_live_at"])
        self.assertEqual((data["query"], data["page"]), ("x", 2))
        self.assertEqual(data["error"]["code"], UpstreamBlocked.code)
        self.assertEqual(data["egress_ip"], "203.0.113.1")


class LambdaTest(unittest.TestCase):
    def test_http_api_v2_and_rest_v1_events(self):
        service = make_service({A: FakeTransport("203.0.113.1")})
        with mock.patch.object(aws_lambda, "get_service", return_value=service):
            v2 = aws_lambda.handler(
                {"rawPath": "/search", "queryStringParameters": {"q": "example", "page": "1"},
                 "requestContext": {"http": {"method": "GET"}}},
                None,
            )
            v1 = aws_lambda.handler({"path": "/health", "httpMethod": "GET"}, None)
        self.assertEqual(v2["statusCode"], 200)
        self.assertEqual(json.loads(v2["body"])["count"], 2)
        self.assertEqual(json.loads(v1["body"]), {"status": "ok", "egress_ip": "203.0.113.1"})


if __name__ == "__main__":
    unittest.main()
