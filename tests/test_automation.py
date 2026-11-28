"""Tests for queue folder, release announcer, AI drafts and Discord notify."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from xbot.drafts import build_prompt, parse_drafts, run_drafts
from xbot.notify import notify
from xbot.post_queue import QueuedPost, QueueError, append_to_queue, load_all_queues
from xbot.releases import check_releases, format_release, Release
from xbot.safety import due_posts
from xbot.state import BotState

JST = timezone(timedelta(hours=9))
NOW = datetime(2026, 11, 30, 9, 0, tzinfo=JST)


def router(routes, calls=None):
    """Fake transport: routes maps URL substring -> (status, body)."""
    def transport(method, url, headers, body):
        if calls is not None:
            calls.append((method, url, headers, body))
        for key, (status, payload) in routes.items():
            if key in url:
                raw = b"" if payload is None else json.dumps(payload).encode()
                return status, {}, raw
        return 404, {}, b"{}"
    return transport


class QueueFolderTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())

    def test_empty_base_is_empty_queue(self):
        self.assertEqual(load_all_queues(self.base), ())

    def test_reads_main_and_folder(self):
        (self.base / "queue.json").write_text('[{"id": "a", "text": "A"}]', encoding="utf-8")
        folder = self.base / "queue.d"
        folder.mkdir()
        (folder / "b.json").write_text('[{"id": "b", "text": "B", "priority": true}]', encoding="utf-8")
        posts = load_all_queues(self.base)
        self.assertEqual([p.post_id for p in posts], ["a", "b"])
        self.assertTrue(posts[1].priority)

    def test_duplicate_id_across_files_rejected(self):
        (self.base / "queue.json").write_text('[{"id": "a", "text": "A"}]', encoding="utf-8")
        (self.base / "queue.d").mkdir()
        (self.base / "queue.d" / "x.json").write_text('[{"id": "a", "text": "B"}]', encoding="utf-8")
        with self.assertRaises(QueueError):
            load_all_queues(self.base)

    def test_append_skips_existing_ids(self):
        path = self.base / "queue.d" / "releases.json"
        self.assertEqual(append_to_queue(path, [{"id": "r1", "text": "x"}]), 1)
        self.assertEqual(append_to_queue(path, [{"id": "r1", "text": "x"}, {"id": "r2", "text": "y"}]), 1)
        self.assertEqual(len(json.loads(path.read_text(encoding="utf-8"))), 2)

    def test_priority_posts_come_first(self):
        queue = (QueuedPost("a", "A"), QueuedPost("b", "B", priority=True))
        self.assertEqual([p.post_id for p in due_posts(queue, BotState(), NOW)], ["b", "a"])


class ReleasesTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.routes = {
            "/users/zitnei/repos": (200, [
                {"full_name": "zitnei/app", "name": "app", "fork": False, "archived": False},
                {"full_name": "zitnei/forked", "name": "forked", "fork": True, "archived": False},
            ]),
            "/repos/zitnei/app/releases": (200, [
                {"id": 1, "tag_name": "v1.0", "name": "v1.0", "html_url": "https://github.com/zitnei/app/releases/v1.0",
                 "draft": False, "prerelease": False},
            ]),
        }

    def test_first_run_is_baseline_only(self):
        self.assertEqual(check_releases(self.base, "zitnei", "", router(self.routes)), 0)
        self.assertTrue((self.base / "seen_releases.json").exists())
        self.assertFalse((self.base / "queue.d" / "releases.json").exists())

    def test_new_release_is_queued_with_priority(self):
        check_releases(self.base, "zitnei", "", router(self.routes))
        self.routes["/repos/zitnei/app/releases"] = (200, [
            {"id": 2, "tag_name": "v1.1", "name": "大型アップデート", "html_url": "https://github.com/zitnei/app/releases/v1.1",
             "draft": False, "prerelease": False},
            {"id": 3, "tag_name": "v2.0-beta", "name": "", "html_url": "u", "draft": False, "prerelease": True},
        ])
        self.assertEqual(check_releases(self.base, "zitnei", "", router(self.routes)), 1)
        posts = load_all_queues(self.base)
        self.assertEqual(posts[0].post_id, "release-2")
        self.assertTrue(posts[0].priority)
        self.assertIn("v1.1", posts[0].text)
        self.assertEqual(check_releases(self.base, "zitnei", "", router(self.routes)), 0)

    def test_invalid_user_rejected(self):
        with self.assertRaises(ValueError):
            check_releases(self.base, "../evil", "", router(self.routes))

    def test_format_skips_title_equal_to_tag(self):
        text = format_release(Release(1, "app", "v1.0", "v1.0", "https://x"))
        self.assertEqual(text.count("v1.0"), 1)


class DraftsTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        (self.base / "profile.md").write_text("AIアプリ開発者", encoding="utf-8")

    def gemini(self, texts):
        body = {"candidates": [{"content": {"parts": [{"text": json.dumps(texts, ensure_ascii=False)}]}}]}
        return router({"generativelanguage.googleapis.com": (200, body)})

    def test_parse_handles_code_fence(self):
        resp = {"candidates": [{"content": {"parts": [{"text": '```json\n["a", "b"]\n```'}]}}]}
        self.assertEqual(parse_drafts(resp), ("a", "b"))

    def test_parse_rejects_garbage(self):
        with self.assertRaises(ValueError):
            parse_drafts({"candidates": []})

    def test_prompt_contains_profile_and_rules(self):
        prompt = build_prompt("剣道AIコーチを開発", ("前の投稿",), 3)
        self.assertIn("剣道AIコーチ", prompt)
        self.assertIn("前の投稿", prompt)
        self.assertIn("3", prompt)

    def test_run_writes_new_file_and_filters_bad(self):
        transport = self.gemini(["良い下書き", "あ" * 200, "良い下書き"])
        added = run_drafts(self.base, {"GEMINI_API_KEY": "k"}, 3, transport, NOW)
        self.assertEqual(added, 1)
        files = list((self.base / "queue.d").glob("ai-*.json"))
        self.assertEqual(len(files), 1)
        self.assertEqual(json.loads(files[0].read_text(encoding="utf-8"))[0]["text"], "良い下書き")

    def test_key_sent_in_header_not_url(self):
        calls = []
        body = {"candidates": [{"content": {"parts": [{"text": '["x"]'}]}}]}
        transport = router({"generativelanguage": (200, body)}, calls)
        run_drafts(self.base, {"GEMINI_API_KEY": "SECRETKEY"}, 1, transport, NOW)
        _, url, headers, _ = calls[0]
        self.assertNotIn("SECRETKEY", url)
        self.assertEqual(headers["x-goog-api-key"], "SECRETKEY")

    def test_missing_key_raises(self):
        with self.assertRaises(ValueError):
            run_drafts(self.base, {}, 3, self.gemini(["x"]), NOW)


class NotifyTest(unittest.TestCase):
    def test_sends_to_discord(self):
        calls = []
        ok = notify("https://discord.com/api/webhooks/1/abc", "hi", router({"discord.com": (204, None)}, calls))
        self.assertTrue(ok)
        self.assertEqual(json.loads(calls[0][3]), {"content": "hi"})

    def test_ignores_missing_or_foreign_url(self):
        self.assertFalse(notify("", "hi", router({})))
        self.assertFalse(notify("https://evil.example/hook", "hi", router({})))

    def test_failure_does_not_raise(self):
        self.assertFalse(notify("https://discord.com/api/webhooks/1/abc", "hi", router({"discord": (500, {})})))


if __name__ == "__main__":
    unittest.main()
