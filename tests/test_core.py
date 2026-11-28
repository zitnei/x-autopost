"""Unit tests: text length, OAuth signing, config, queue, state, safety."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from xbot.config import ConfigError, Limits, load_credentials, load_limits, parse_dotenv
from xbot.oauth1 import signature
from xbot.post_queue import QueueError, QueuedPost, load_queue
from xbot.safety import due_posts, global_block_reason, in_quiet_hours, item_problems
from xbot.state import BotState, PostRecord, StateError, load_state, save_state
from xbot.textutil import is_within_limit, text_hash, weighted_length

JST = timezone(timedelta(hours=9))
NOON = datetime(2026, 11, 28, 12, 0, tzinfo=JST)


def record(text, minutes_ago, post_id=None):
    return PostRecord(post_id or text, text_hash(text), "1", NOON - timedelta(minutes=minutes_ago))


class TextUtilTest(unittest.TestCase):
    def test_ascii_counts_one(self):
        self.assertEqual(weighted_length("hello"), 5)

    def test_japanese_counts_two(self):
        self.assertEqual(weighted_length("こんにちは"), 10)

    def test_url_counts_23(self):
        self.assertEqual(weighted_length("see https://example.com/very/long/path?x=1"), 4 + 23)

    def test_limit_is_280_weight(self):
        self.assertTrue(is_within_limit("あ" * 140))
        self.assertFalse(is_within_limit("あ" * 141))

    def test_hash_ignores_case_and_spacing(self):
        self.assertEqual(text_hash("Hello  World"), text_hash(" hello world "))


class OAuthTest(unittest.TestCase):
    def test_matches_official_example(self):
        params = {
            "status": "Hello Ladies + Gentlemen, a signed OAuth request!",
            "include_entities": "true",
            "oauth_consumer_key": "xvz1evFS4wEEPTGEFPHBog",
            "oauth_nonce": "kYjzVBB8Y0ZFabxSWbWovY3uYSQ2pTgmZeNu2VS4cg",
            "oauth_signature_method": "HMAC-SHA1",
            "oauth_timestamp": "1318622958",
            "oauth_token": "370773112-GmHxMAgYyLbNEtIKZeRNFsMKPR9EyMZeS9weJAEb",
            "oauth_version": "1.0",
        }
        sig = signature(
            "POST",
            "https://api.twitter.com/1.1/statuses/update.json",
            params,
            "kAcSOqF21Fu85e7zjz7ZN2U4ZRhfV3WpwPAoE3Z7kBw",
            "LswwdoUaIvS8ltyTt5jkRh4J50vUPVVHtR2YPi5kE",
        )
        self.assertEqual(sig, "hCtSmYh+iHYCEqBWrE7C7hYmtUk=")


class ConfigTest(unittest.TestCase):
    def test_parse_dotenv(self):
        env = parse_dotenv('# c\nA=1\nexport B="two"\n\nC=\'x=y\'\nbad line')
        self.assertEqual(env, {"A": "1", "B": "two", "C": "x=y"})

    def test_missing_credentials_listed(self):
        with self.assertRaises(ConfigError) as ctx:
            load_credentials({"X_API_KEY": "k"})
        self.assertIn("X_ACCESS_SECRET", str(ctx.exception))

    def test_limits_defaults(self):
        self.assertEqual(load_limits({}), Limits())

    def test_limits_hard_ceiling(self):
        with self.assertRaises(ConfigError):
            load_limits({"XBOT_MAX_POSTS_PER_DAY": "500"})
        with self.assertRaises(ConfigError):
            load_limits({"XBOT_MIN_INTERVAL_MINUTES": "1"})
        with self.assertRaises(ConfigError):
            load_limits({"XBOT_QUIET_START_HOUR": "abc"})

    def test_credentials_repr_redacted(self):
        creds = load_credentials({k: "secret" for k in
                                  ("X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_SECRET")})
        self.assertNotIn("secret", repr(creds))


class QueueStateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def test_load_queue(self):
        path = self.tmp / "queue.json"
        path.write_text(json.dumps([
            {"id": "a", "text": "おはよう"},
            {"text": "later", "not_before": "2026-12-01T09:00"},
        ]), encoding="utf-8")
        posts = load_queue(path)
        self.assertEqual(posts[0], QueuedPost("a", "おはよう", None))
        self.assertIsNotNone(posts[1].not_before.tzinfo)

    def test_invalid_queue_rejected(self):
        path = self.tmp / "queue.json"
        for bad in ('{"text": "x"}', '[{"text": ""}]', '[{"text": "x", "not_before": "soon"}]',
                    '[{"id": "a", "text": "x"}, {"id": "a", "text": "y"}]', "not json"):
            path.write_text(bad, encoding="utf-8")
            with self.assertRaises(QueueError, msg=bad):
                load_queue(path)

    def test_state_roundtrip(self):
        path = self.tmp / "state.json"
        state = BotState().with_record(record("hi", 5))
        save_state(path, state)
        self.assertEqual(load_state(path), state)

    def test_missing_state_is_empty_but_corrupt_fails(self):
        path = self.tmp / "state.json"
        self.assertEqual(load_state(path), BotState())
        path.write_text("{broken", encoding="utf-8")
        with self.assertRaises(StateError):
            load_state(path)

    def test_with_record_is_immutable(self):
        empty = BotState()
        empty.with_record(record("x", 1))
        self.assertEqual(empty.records, ())


class SafetyTest(unittest.TestCase):
    limits = Limits(max_posts_per_day=2, min_interval_minutes=60, quiet_start_hour=0, quiet_end_hour=7)

    def test_quiet_hours(self):
        self.assertTrue(in_quiet_hours(3, 0, 7))
        self.assertFalse(in_quiet_hours(7, 0, 7))
        self.assertTrue(in_quiet_hours(23, 22, 6))
        self.assertTrue(in_quiet_hours(5, 22, 6))
        self.assertFalse(in_quiet_hours(12, 22, 6))
        self.assertFalse(in_quiet_hours(12, 5, 5))

    def test_blocked_in_quiet_hours(self):
        self.assertIsNotNone(global_block_reason(BotState(), self.limits, NOON.replace(hour=3)))

    def test_interval(self):
        self.assertIsNotNone(global_block_reason(BotState((record("a", 30),)), self.limits, NOON))
        self.assertIsNone(global_block_reason(BotState((record("a", 61),)), self.limits, NOON))

    def test_daily_cap_rolling_24h(self):
        state = BotState((record("a", 300), record("b", 200)))
        self.assertIsNotNone(global_block_reason(state, self.limits, NOON))
        old = BotState((record("a", 60 * 25), record("b", 200)))
        self.assertIsNone(global_block_reason(old, self.limits, NOON))

    def test_item_problems(self):
        state = BotState((record("Hello World", 999),))
        self.assertEqual(item_problems(QueuedPost("1", "fresh text", None), state, ()), ())
        self.assertEqual(len(item_problems(QueuedPost("2", "hello   world", None), state, ())), 1)
        self.assertEqual(len(item_problems(QueuedPost("3", "あ" * 141, None), state, ())), 1)
        self.assertEqual(len(item_problems(QueuedPost("4", "今すぐ稼げる", None), state, ("稼げる",))), 1)

    def test_due_posts(self):
        queue = (
            QueuedPost("done", "x", None),
            QueuedPost("future", "y", NOON + timedelta(hours=1)),
            QueuedPost("ready", "z", NOON - timedelta(hours=1)),
        )
        state = BotState((record("x", 999, post_id="done"),))
        self.assertEqual([p.post_id for p in due_posts(queue, state, NOON)], ["ready"])


if __name__ == "__main__":
    unittest.main()
