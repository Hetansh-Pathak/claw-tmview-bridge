import gzip
import json
import unittest

from tests.fakes import SYNTHETIC_TMVIEW_JSON, WAF_PAGE, html_response, json_response
from tmview_bridge.config import SOURCE_URL_TEMPLATE
from tmview_bridge.egress import parse_echo_body
from tmview_bridge.errors import TransportError, UpstreamBlocked, UpstreamError, UpstreamRateLimited
from tmview_bridge.mapping import build_search_response, to_result
from tmview_bridge.tmview import build_search_body, parse_search_response
from tmview_bridge.transport import HttpResponse, build_response


class MappingTest(unittest.TestCase):
    def test_maps_every_field(self):
        row = to_result(SYNTHETIC_TMVIEW_JSON["tradeMarks"][0], SOURCE_URL_TEMPLATE)
        self.assertEqual(
            row,
            {
                "name": "EXAMPLE",
                "office": "XX",
                "status": "Registered",
                "application_number": "2002-000001",
                "nice_classes": [25, 35],
                "applicant": "Example Ltd; Second Owner",
                "application_date": "2002-01-10",
                "st13": "XX500000000000001",
                "source_url": "https://www.tmdn.org/tmdsview-cdc/trademark/data/XX500000000000001",
            },
        )

    def test_missing_fields_become_null_or_empty(self):
        row = to_result({"ST13": "XX500000000000002"}, SOURCE_URL_TEMPLATE)
        self.assertIsNone(row["name"])
        self.assertIsNone(row["applicant"])
        self.assertIsNone(row["application_date"])
        self.assertEqual(row["nice_classes"], [])

    def test_response_shape_and_key_order(self):
        body = build_search_response(
            query="example",
            page=1,
            data=SYNTHETIC_TMVIEW_JSON,
            egress_ip="203.0.113.7",
            fetched_live_at="2026-12-04T08:00:00.000Z",
            source_url_template=SOURCE_URL_TEMPLATE,
        )
        self.assertEqual(
            list(body), ["query", "page", "total_results", "count", "results", "egress_ip", "fetched_live_at"]
        )
        self.assertEqual(body["total_results"], 2)
        self.assertEqual(body["count"], 2)

    def test_search_body_matches_the_web_app(self):
        body = build_search_body("nike", 2, 30)
        self.assertEqual(body["page"], "2")
        self.assertEqual(body["pageSize"], "30")
        self.assertEqual(body["criteria"], "C")
        self.assertEqual(body["basicSearch"], "nike")
        self.assertIn("ST13", body["fields"])


class ParseResponseTest(unittest.TestCase):
    def test_json_ok(self):
        self.assertEqual(parse_search_response(json_response(SYNTHETIC_TMVIEW_JSON))["totalResults"], 2)

    def test_firewall_page_with_status_200_is_detected(self):
        with self.assertRaises(UpstreamBlocked) as ctx:
            parse_search_response(html_response(WAF_PAGE))
        self.assertIn("1234567890", ctx.exception.message)

    def test_429_keeps_retry_after(self):
        with self.assertRaises(UpstreamRateLimited) as ctx:
            parse_search_response(html_response(b"slow down", 429, {"retry-after": "30"}))
        self.assertEqual(ctx.exception.retry_after, 30)

    def test_non_json_and_wrong_shape(self):
        with self.assertRaises(UpstreamError):
            parse_search_response(HttpResponse(200, {"content-type": "text/plain"}, b"hello"))
        with self.assertRaises(UpstreamError):
            parse_search_response(json_response({"something": "else"}))
        with self.assertRaises(UpstreamError):
            parse_search_response(json_response({"error": "x"}, status=500))

    def test_gzip_body_is_decoded(self):
        raw = json.dumps({"ok": True}).encode()
        resp = build_response(200, {"Content-Encoding": "gzip"}, gzip.compress(raw))
        self.assertEqual(resp.body, raw)
        with self.assertRaises(TransportError):
            build_response(200, {"Content-Encoding": "gzip"}, b"not gzip")

    def test_echo_body(self):
        self.assertEqual(parse_echo_body(b'{"ip":"203.0.113.7"}'), "203.0.113.7")
        self.assertEqual(parse_echo_body(b"198.51.100.4\n"), "198.51.100.4")
        with self.assertRaises(ValueError):
            parse_echo_body(b"<html>not an ip</html>")


if __name__ == "__main__":
    unittest.main()
