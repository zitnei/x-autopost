"""Integration tests: API client with a fake transport, and the run cycle end to end."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from xbot.cli import run_loop, run_once
from xbot.client import RateLimitedError, XApiError, XClient
from xbot.config import Credentials
from xbot.state import load_state

JST = timezone(timedelta(hours=9))
NOON = datetime(2026, 11, 28, 12, 0, tzinfo=JST)
CREDS = Credentials("ckey", "csecret-XYZ", "atoken", "asecret-XYZ")


def fake_transport(status, body, headers=None, calls=None):
    def transport(method, url, hdrs, data):
        if calls is not None:
            calls.append((method, url, hdrs, data))
        return status, headers or {}, json.dumps(body).encode()
    return transport


class ClientTest(unittest.TestCase):
    def test_post_success(self):
        calls = []
        client = XClient(CREDS, fake_transport(201, {"data": {"id": "123"}}, calls=calls))
        self.assertEqual(client.post_tweet("テスト"), "123")
        method, url, headers, data = calls[0]
        self.assertEqual((method, url), ("POST", "https://api.x.com/2/tweets"))
        self.assertTrue(headers["Authorization"].startswith("OAuth "))
        self.assertEqual(json.loads(data), {"text": "テスト"})

    def test_rate_limited(self):
        client = XClient(CREDS, fake_transport(429, {"title": "Too Many Requests"},
                                               {"X-Rate-Limit-Reset": "1800000000"}))
        with self.assertRaises(RateLimitedError) as ctx:
            client.post_tweet("x")
        self.assertEqual(ctx.exception.reset_at, 1800000000)

    def test_forbidden_message_has_no_secrets(self):
        client = XClient(CREDS, fake_transport(403, {"detail": "duplicate content"}))
        with self.assertRaises(XApiError) as ctx:
            client.post_tweet("x")
        self.assertEqual(ctx.exception.status, 403)
        self.assertIn("duplicate content", str(ctx.exception))
        self.assertNotIn("XYZ", str(ctx.exception))

    def test_network_error_wrapped(self):
        def broken(*_):
            raise OSError("connection refused")
        with self.assertRaises(XApiError):
            XClient(CREDS, broken).post_tweet("x")


class FakeClient:
    def __init__(self):
        self.posted = []

    def post_tweet(self, text):
        self.posted.append(text)
        return str(1000 + len(self.posted))


class RunOnceTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        (self.base / "queue.json").write_text(json.dumps([
            {"id": "p1", "text": "一件目"},
            {"id": "p2", "text": "二件目"},
            {"id": "bad", "text": "あ" * 200},
        ]), encoding="utf-8")
        (self.base / ".env").write_text(
            "X_API_KEY=a\nX_API_SECRET=b\nX_ACCESS_TOKEN=c\nX_ACCESS_SECRET=d\n", encoding="utf-8")
        self.client = FakeClient()
        self.factory = lambda creds: self.client

    def test_dry_run_posts_nothing(self):
        result = run_once(self.base, NOON, live=False, client_factory=self.factory)
        self.assertEqual(result.status, "dry-run")
        self.assertEqual(self.client.posted, [])
        self.assertFalse((self.base / "state.json").exists())

    def test_live_posts_and_records(self):
        result = run_once(self.base, NOON, live=True, client_factory=self.factory)
        self.assertEqual(result.status, "posted")
        self.assertEqual(self.client.posted, ["一件目"])
        self.assertEqual(load_state(self.base / "state.json").records[0].tweet_id, "1001")

    def test_interval_blocks_immediate_second_post(self):
        run_once(self.base, NOON, live=True, client_factory=self.factory)
        result = run_once(self.base, NOON + timedelta(minutes=5), live=True, client_factory=self.factory)
        self.assertEqual(result.status, "blocked")
        later = run_once(self.base, NOON + timedelta(hours=3), live=True, client_factory=self.factory)
        self.assertEqual(later.status, "posted")
        self.assertEqual(self.client.posted, ["一件目", "二件目"])

    def test_invalid_item_skipped_then_idle(self):
        run_once(self.base, NOON, live=True, client_factory=self.factory)
        run_once(self.base, NOON + timedelta(hours=3), live=True, client_factory=self.factory)
        result = run_once(self.base, NOON + timedelta(hours=6), live=True, client_factory=self.factory)
        self.assertEqual(result.status, "idle")
        self.assertEqual(len(self.client.posted), 2)

    def test_stop_file_halts(self):
        (self.base / "STOP").write_text("", encoding="utf-8")
        result = run_once(self.base, NOON, live=True, client_factory=self.factory)
        self.assertEqual(result.status, "stopped")
        self.assertEqual(self.client.posted, [])


class RunLoopTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        (self.base / "queue.json").write_text('[{"text": "x"}]', encoding="utf-8")
        (self.base / ".env").write_text(
            "X_API_KEY=a\nX_API_SECRET=b\nX_ACCESS_TOKEN=c\nX_ACCESS_SECRET=d\n", encoding="utf-8")
        self.sleeps = []

    def _loop(self, client, max_ticks=3):
        return run_loop(self.base, live=True, interval_minutes=15, client_factory=lambda c: client,
                        sleep=self.sleeps.append, clock=lambda: NOON, max_ticks=max_ticks)

    def test_auth_error_stops_loop(self):
        class Denied:
            def post_tweet(self, text):
                raise XApiError(401, "Unauthorized")
        self.assertEqual(self._loop(Denied()), 1)
        self.assertEqual(self.sleeps, [])

    def test_rate_limit_waits_then_continues(self):
        class Limited:
            def post_tweet(self, text):
                raise RateLimitedError(429, "slow down", reset_at=None)
        self.assertEqual(self._loop(Limited(), max_ticks=2), 0)
        self.assertTrue(all(s >= 60 for s in self.sleeps))

    def test_repeated_failures_stop_loop(self):
        class Flaky:
            def post_tweet(self, text):
                raise XApiError(500, "server error")
        self.assertEqual(self._loop(Flaky(), max_ticks=10), 1)
        self.assertEqual(len(self.sleeps), 2)


if __name__ == "__main__":
    unittest.main()
