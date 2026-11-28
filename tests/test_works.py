"""Tests for GitHub work detection, AI announcements, timed daily posts and regeneration."""
import base64
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from xbot.announce import (announce_new_works, generate_variants, make_daily_posts, parse_times,
                           regenerate)
from xbot.post_queue import load_all_queues
from xbot.state import BotState, PostRecord, save_state
from xbot.textutil import is_within_limit
from xbot.works import Work, scan_works

JST = timezone(timedelta(hours=9))
NOON = datetime(2026, 11, 30, 12, 17, tzinfo=JST)
APP = {"id": 10, "full_name": "zitnei/app", "name": "app", "description": "剣道AIコーチ",
       "html_url": "https://github.com/zitnei/app", "fork": False, "archived": False}
FORK = {**APP, "id": 99, "full_name": "zitnei/forked", "name": "forked", "fork": True}
GAME = {**APP, "id": 11, "full_name": "zitnei/game", "name": "game", "description": "リズムゲーム",
        "html_url": "https://github.com/zitnei/game"}


def release(rid, tag):
    return {"id": rid, "tag_name": tag, "name": tag, "body": "新機能を追加",
            "html_url": f"https://github.com/zitnei/app/releases/{tag}", "draft": False, "prerelease": False}


class FakeNet:
    """Routes GitHub, Gemini and Discord requests to in-memory data."""

    def __init__(self):
        self.repos = [APP, FORK]
        self.releases = {"zitnei/app": [release(1, "v1.0")], "zitnei/game": []}
        self.gemini_texts = ["案A", "案B", "案C"]
        self.gemini_calls = 0
        self.discord = []

    def __call__(self, method, url, headers, body):
        if "api.github.com/users/zitnei/repos" in url:
            return self._ok(self.repos)
        for full, rels in self.releases.items():
            if f"/repos/{full}/releases" in url:
                return self._ok(rels)
            if f"/repos/{full}/readme" in url:
                return self._ok({"encoding": "base64",
                                 "content": base64.b64encode("# 説明\nすごいアプリ".encode()).decode()})
        if "generativelanguage" in url:
            self.gemini_calls += 1
            text = json.dumps(self.gemini_texts, ensure_ascii=False)
            return self._ok({"candidates": [{"content": {"parts": [{"text": text}]}}]})
        if "discord.com" in url:
            self.discord.append(json.loads(body)["content"])
            return 204, {}, b""
        return 404, {}, b"{}"

    @staticmethod
    def _ok(data):
        return 200, {}, json.dumps(data, ensure_ascii=False).encode()


ENV = {"XBOT_GITHUB_USER": "zitnei", "GEMINI_API_KEY": "k",
       "DISCORD_WEBHOOK_URL": "https://discord.com/api/webhooks/1/abc"}


class ScanTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.net = FakeNet()

    def test_first_run_is_baseline(self):
        scan = scan_works(self.base, "zitnei", "", self.net)
        self.assertTrue(scan.first_run)
        self.assertEqual(scan.works, ())

    def test_detects_new_repo_and_release(self):
        self.assertEqual(announce_new_works(self.base, ENV, self.net), 0)
        self.net.repos = [APP, FORK, GAME]
        self.net.releases["zitnei/app"] = [release(2, "v1.1"), release(1, "v1.0")]
        scan = scan_works(self.base, "zitnei", "", self.net)
        ids = sorted(w.work_id for w in scan.works)
        self.assertEqual(ids, ["release-2", "repo-11"])
        game = next(w for w in scan.works if w.work_id == "repo-11")
        self.assertIn("すごいアプリ", game.readme)

    def test_new_repo_with_release_announced_once(self):
        announce_new_works(self.base, ENV, self.net)
        self.net.repos = [APP, GAME]
        self.net.releases["zitnei/game"] = [release(5, "v0.1")]
        ids = [w.work_id for w in scan_works(self.base, "zitnei", "", self.net).works]
        self.assertEqual(ids, ["release-5"])

    def test_invalid_user(self):
        with self.assertRaises(ValueError):
            scan_works(self.base, "../x", "", self.net)


class AnnounceTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.net = FakeNet()
        self.work = Work("repo-11", "repo", "game", "https://github.com/zitnei/game", "リズムゲーム")

    def test_variants_end_with_url(self):
        variants = generate_variants(self.work, "", ENV, self.net)
        self.assertEqual(len(variants), 3)
        self.assertTrue(all(v.endswith(self.work.url) and is_within_limit(v) for v in variants))

    def test_fallback_without_key(self):
        variants = generate_variants(self.work, "", {}, self.net)
        self.assertEqual(len(variants), 1)
        self.assertIn("game", variants[0])
        self.assertEqual(self.net.gemini_calls, 0)

    def test_fallback_on_bad_ai_output(self):
        self.net.gemini_texts = ["あ" * 300]
        variants = generate_variants(self.work, "", ENV, self.net)
        self.assertEqual(len(variants), 1)

    def test_new_work_queued_with_alternatives(self):
        announce_new_works(self.base, ENV, self.net)
        self.net.repos = [APP, GAME]
        self.assertEqual(announce_new_works(self.base, ENV, self.net), 1)
        post = load_all_queues(self.base)[0]
        self.assertEqual(post.post_id, "repo-11")
        self.assertTrue(post.priority)
        self.assertEqual(len(post.alternatives), 2)
        self.assertEqual(announce_new_works(self.base, ENV, self.net), 0)

    def test_no_user_is_noop(self):
        self.assertEqual(announce_new_works(self.base, {}, self.net), 0)


class DailyTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.net = FakeNet()

    def test_parse_times(self):
        self.assertEqual(parse_times("12:00, 20:30"), ((12, 0), (20, 30)))
        self.assertEqual(parse_times("off"), ())
        with self.assertRaises(ValueError):
            parse_times("25:00")

    def test_creates_once_per_slot(self):
        env = {**ENV, "XBOT_DAILY_TIMES": "12:00,20:00"}
        self.assertEqual(make_daily_posts(self.base, env, NOON, self.net), 1)
        self.assertEqual(make_daily_posts(self.base, env, NOON + timedelta(minutes=30), self.net), 0)
        post = load_all_queues(self.base)[0]
        self.assertEqual(post.post_id, "daily-20261130-1200")
        self.assertEqual((post.text, post.alternatives), ("案A", ("案B", "案C")))

    def test_outside_slot_window_does_nothing(self):
        env = {**ENV, "XBOT_DAILY_TIMES": "12:00"}
        self.assertEqual(make_daily_posts(self.base, env, NOON.replace(hour=9), self.net), 0)
        self.assertEqual(make_daily_posts(self.base, env, NOON.replace(hour=16), self.net), 0)

    def test_no_key_skips_quietly(self):
        env = {"XBOT_DAILY_TIMES": "12:00"}
        self.assertEqual(make_daily_posts(self.base, env, NOON, self.net), 0)


class RegenerateTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.net = FakeNet()
        make_daily_posts(self.base, {**ENV, "XBOT_DAILY_TIMES": "12:00"}, NOON, self.net)

    def test_regenerates_latest_delivered(self):
        save_state(self.base / "state.json",
                   BotState((PostRecord("daily-20261130-1200", "h", "manual-1", NOON),)))
        self.net.gemini_texts = ["新案1", "新案2", "新案3"]
        post = regenerate(self.base, ENV, "", self.net)
        self.assertEqual(post.post_id, "daily-20261130-1200")
        self.assertEqual(post.text, "新案1")
        self.assertEqual(load_all_queues(self.base)[0].alternatives, ("新案2", "新案3"))

    def test_unknown_id(self):
        with self.assertRaises(ValueError):
            regenerate(self.base, ENV, "nope", self.net)

    def test_requires_key(self):
        with self.assertRaises(ValueError):
            regenerate(self.base, {}, "", self.net)


if __name__ == "__main__":
    unittest.main()
