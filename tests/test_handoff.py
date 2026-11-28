"""Tests for the free 'hand-off' mode: Discord gets pre-filled X links, the human presses Post."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from xbot.cli import make_poster, run_once
from xbot.client import XApiError, XClient
from xbot.config import ConfigError, load_mode
from xbot.handoff import ManualPoster, intent_url
from xbot.post_queue import QueuedPost
from xbot.state import load_state

JST = timezone(timedelta(hours=9))
NOON = datetime(2026, 11, 30, 12, 0, tzinfo=JST)
HOOK = "https://discord.com/api/webhooks/1/abc"
REGEN = "https://github.com/zitnei/x-autopost/actions/workflows/regenerate.yml"


def discord_ok(calls):
    def transport(method, url, headers, body):
        calls.append(json.loads(body)["content"])
        return 204, {}, b""
    return transport


def discord_down(*_):
    return 500, {}, b"{}"


class IntentUrlTest(unittest.TestCase):
    def test_text_roundtrips(self):
        text = "新しいアプリ公開！ #個人開発 & more+1\n2行目"
        url = intent_url(text)
        self.assertTrue(url.startswith("https://x.com/intent/post?text="))
        self.assertEqual(parse_qs(urlsplit(url).query)["text"], [text])


class ModeTest(unittest.TestCase):
    def test_default_is_manual(self):
        self.assertEqual(load_mode({}), "manual")

    def test_api_mode(self):
        self.assertEqual(load_mode({"XBOT_MODE": "API"}), "api")

    def test_invalid_mode(self):
        with self.assertRaises(ConfigError):
            load_mode({"XBOT_MODE": "browser-bot"})

    def test_factory_picks_poster(self):
        self.assertIsInstance(make_poster({"DISCORD_WEBHOOK_URL": HOOK}), ManualPoster)
        keys = {k: "x" for k in ("X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_SECRET")}
        self.assertIsInstance(make_poster({**keys, "XBOT_MODE": "api"}), XClient)


class ManualPosterTest(unittest.TestCase):
    def test_sends_one_message_per_option(self):
        calls = []
        poster = ManualPoster(HOOK, discord_ok(calls), regenerate_url=REGEN)
        ref = poster.publish(QueuedPost("w1", "案その1", alternatives=("案その2", "案その3")))
        self.assertTrue(ref.startswith("manual-"))
        self.assertEqual(len(calls), 4)  # header + 3 options
        self.assertIn(REGEN, calls[0])
        for i, text in enumerate(("案その1", "案その2", "案その3"), start=1):
            self.assertIn(text, calls[i])
            self.assertIn("https://x.com/intent/post?text=", calls[i])

    def test_foreign_regenerate_url_is_dropped(self):
        calls = []
        ManualPoster(HOOK, discord_ok(calls), regenerate_url="https://evil.example").post_tweet("x")
        self.assertNotIn("evil", calls[0])

    def test_delivery_failure_raises(self):
        with self.assertRaises(XApiError):
            ManualPoster("", discord_down).post_tweet("hi")
        with self.assertRaises(XApiError):
            ManualPoster(HOOK, discord_down).post_tweet("hi")

    def test_long_text_fits_discord_limit(self):
        calls = []
        ManualPoster(HOOK, discord_ok(calls)).post_tweet("あ" * 140)
        self.assertTrue(all(len(c) <= 2000 for c in calls))
        self.assertIn("intent/post", calls[1])


class ManualRunTest(unittest.TestCase):
    def test_run_records_handoff(self):
        base = Path(tempfile.mkdtemp())
        (base / "queue.json").write_text('[{"id": "p1", "text": "テスト"}]', encoding="utf-8")
        calls = []
        poster = ManualPoster(HOOK, discord_ok(calls))
        result = run_once(base, NOON, live=True, client_factory=lambda env: poster)
        self.assertEqual(result.status, "posted")
        self.assertIn("Discord", result.message)
        self.assertEqual(load_state(base / "state.json").records[0].post_id, "p1")


class WorkerPosterTest(unittest.TestCase):
    URL = "https://xbot.example.workers.dev"

    def test_delivers_with_secret_and_title(self):
        from xbot.handoff import WorkerPoster
        calls = []

        def transport(method, url, headers, body):
            calls.append((url, headers, json.loads(body)))
            return 200, {}, b'{"ok": true}'

        ref = WorkerPoster(self.URL, "secret", transport).publish(
            QueuedPost("release-5", "新リリース", alternatives=("案2",)))
        self.assertTrue(ref.startswith("manual-"))
        url, headers, body = calls[0]
        self.assertEqual(url, f"{self.URL}/deliver")
        self.assertEqual(headers["Authorization"], "Bearer secret")
        self.assertEqual(body["texts"], ["新リリース", "案2"])
        self.assertIn("作品", body["title"])

    def test_failure_raises(self):
        from xbot.handoff import WorkerPoster
        with self.assertRaises(XApiError):
            WorkerPoster(self.URL, "secret", lambda *a: (401, {}, b"{}")).post_tweet("x")

    def test_rejects_insecure_url(self):
        from xbot.handoff import WorkerPoster
        with self.assertRaises(XApiError):
            WorkerPoster("http://example.com", "secret", lambda *a: (200, {}, b"{}")).post_tweet("x")

    def test_factory_prefers_worker(self):
        from xbot.handoff import WorkerPoster
        env = {"XBOT_WORKER_URL": self.URL, "XBOT_WORKER_SECRET": "s", "DISCORD_WEBHOOK_URL": HOOK}
        self.assertIsInstance(make_poster(env), WorkerPoster)


if __name__ == "__main__":
    unittest.main()
