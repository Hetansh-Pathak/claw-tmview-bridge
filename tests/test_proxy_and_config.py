import random
import unittest

from tmview_bridge.config import Settings, parse_proxy_secret, split_list
from tmview_bridge.proxy import ProxyPool, mask_proxy, normalise_proxy
from tmview_bridge.throttle import Throttle

A = "http://user:secret@192.0.2.1:8000"
B = "http://user:secret@192.0.2.2:8000"
C = "http://user:secret@192.0.2.3:8000"


class FakeClock:
    def __init__(self):
        self.now = 1000.0
        self.slept = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(round(seconds, 3))
        self.now += seconds


class ProxyFormatTest(unittest.TestCase):
    def test_formats(self):
        self.assertEqual(normalise_proxy(A, 0), A)
        self.assertEqual(normalise_proxy("192.0.2.1:8000:user:p@ss", 0), "http://user:p%40ss@192.0.2.1:8000")
        self.assertEqual(normalise_proxy("192.0.2.1:8000", 0), "http://192.0.2.1:8000")

    def test_bad_entry_does_not_leak_the_password(self):
        with self.assertRaises(ValueError) as ctx:
            normalise_proxy("host:1:user:secret:extra", 2)
        self.assertNotIn("secret", str(ctx.exception))
        self.assertIn("#3", str(ctx.exception))

    def test_mask(self):
        self.assertEqual(mask_proxy(A), "192.0.2.1:8000")


class RotationTest(unittest.TestCase):
    def test_round_robin(self):
        pool = ProxyPool([A, B, C], start=0)
        picks = [pool.pick().url for _ in range(4)]
        self.assertEqual(picks, [A, B, C, A])

    def test_exclude_gives_a_different_proxy(self):
        pool = ProxyPool([A, B], start=0)
        first = pool.pick()
        second = pool.pick(exclude=[first])
        self.assertNotEqual(first.url, second.url)
        self.assertIsNone(pool.pick(exclude=[first, second]))

    def test_failed_proxy_rests_then_returns(self):
        clock = FakeClock()
        pool = ProxyPool([A, B], start=0, cooldown_seconds=60, clock=clock)
        a = pool.pick()
        pool.report_failure(a)
        self.assertEqual([pool.pick().url for _ in range(3)], [B, B, B])
        clock.now += 61
        self.assertEqual({pool.pick().url for _ in range(2)}, {A, B})

    def test_all_resting_still_tries(self):
        pool = ProxyPool([A], start=0)
        pool.report_failure(pool.proxies[0])
        self.assertEqual(pool.pick().url, A)

    def test_random_strategy(self):
        pool = ProxyPool([A, B, C], strategy="random", rng=random.Random(7))
        self.assertEqual({pool.pick().url for _ in range(30)}, {A, B, C})


class ConfigTest(unittest.TestCase):
    def test_lists(self):
        self.assertEqual(split_list("a, b\n# comment\nc\r\n"), ("a", "b", "c"))
        self.assertEqual(parse_proxy_secret('{"proxy_urls": ["a", "b"]}'), ("a", "b"))
        self.assertEqual(parse_proxy_secret("a\nb\n"), ("a", "b"))

    def test_from_env_defaults_and_validation(self):
        s = Settings.from_env({"PROXY_URLS": f"{A},{B}"})
        self.assertEqual(s.proxy_urls, (A, B))
        self.assertTrue(s.require_proxy)
        self.assertEqual(s.page_size, 30)
        self.assertEqual(s.min_interval_seconds, 1.0)
        with self.assertRaises(ValueError):
            Settings.from_env({"PROXY_ROTATION": "sideways"})
        with self.assertRaises(ValueError):
            Settings.from_env({"TMVIEW_MIN_INTERVAL_SECONDS": "-1"})
        with self.assertRaises(ValueError):
            Settings.from_env({"TMVIEW_EXTRA_HEADERS": '["not", "an", "object"]'})


class ThrottleTest(unittest.TestCase):
    def test_keeps_a_minimum_gap(self):
        clock = FakeClock()
        throttle = Throttle(1.0, clock=clock, sleep=clock.sleep)
        throttle.wait()
        throttle.wait()
        clock.now += 5
        throttle.wait()
        self.assertEqual(clock.slept, [1.0])


if __name__ == "__main__":
    unittest.main()
