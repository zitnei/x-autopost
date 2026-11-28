"""Watch a GitHub user's public repos and queue an announcement for each new release."""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path

from xbot.client import Transport, urllib_transport
from xbot.net import request_json
from xbot.post_queue import QUEUE_DIR, append_to_queue

log = logging.getLogger("xbot")

GITHUB_API = "https://api.github.com"
SEEN_FILE = "seen_releases.json"
RELEASE_QUEUE = "releases.json"
DEFAULT_TEMPLATE = "🚀 {repo} {tag} をリリースしました！\n{title}\n{url}\n#個人開発"
_USER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


@dataclass(frozen=True)
class Release:
    release_id: int
    repo: str
    tag: str
    title: str
    url: str


def _headers(token: str) -> dict[str, str]:
    auth = {"Authorization": f"Bearer {token}"} if token else {}
    return {"Accept": "application/vnd.github+json", **auth}


def list_repos(user: str, token: str, transport: Transport) -> tuple[str, ...]:
    url = f"{GITHUB_API}/users/{user}/repos?per_page=100&type=owner&sort=pushed"
    data = request_json("GET", url, _headers(token), transport=transport) or []
    return tuple(
        r["full_name"] for r in data
        if isinstance(r, dict) and not r.get("fork") and not r.get("archived")
        and _REPO_RE.match(str(r.get("full_name", "")))
    )


def list_releases(full_name: str, token: str, transport: Transport) -> tuple[Release, ...]:
    url = f"{GITHUB_API}/repos/{full_name}/releases?per_page=5"
    data = request_json("GET", url, _headers(token), transport=transport) or []
    repo = full_name.split("/", 1)[1]
    return tuple(
        Release(int(r["id"]), repo, str(r.get("tag_name", "")), str(r.get("name") or ""), str(r.get("html_url", "")))
        for r in data
        if isinstance(r, dict) and not r.get("draft") and not r.get("prerelease") and "id" in r
    )


def format_release(release: Release, template: str = DEFAULT_TEMPLATE) -> str:
    title = release.title if release.title and release.title != release.tag else ""
    text = template.format(repo=release.repo, tag=release.tag, title=title, url=release.url)
    return "\n".join(line for line in text.splitlines() if line.strip())


def _load_seen(path: Path) -> frozenset[int] | None:
    if not path.exists():
        return None
    return frozenset(int(i) for i in json.loads(path.read_text(encoding="utf-8")))


def _save_seen(path: Path, ids: frozenset[int]) -> None:
    path.write_text(json.dumps(sorted(ids)) + "\n", encoding="utf-8")


def check_releases(base: Path, user: str, token: str = "", transport: Transport = urllib_transport,
                   template: str = DEFAULT_TEMPLATE) -> int:
    """Returns how many announcements were queued. The very first run only records existing releases."""
    if not _USER_RE.match(user):
        raise ValueError(f"GitHub ユーザー名が不正です: {user!r}")
    seen_path = base / SEEN_FILE
    seen = _load_seen(seen_path)
    releases = tuple(r for repo in list_repos(user, token, transport) for r in list_releases(repo, token, transport))
    if seen is None:
        _save_seen(seen_path, frozenset(r.release_id for r in releases))
        log.info("初回のため既存リリース %d 件を記録だけしました（告知はしません）", len(releases))
        return 0
    new = [r for r in releases if r.release_id not in seen]
    items = [{"id": f"release-{r.release_id}", "text": format_release(r, template), "priority": True} for r in new]
    added = append_to_queue(base / QUEUE_DIR / RELEASE_QUEUE, items)
    _save_seen(seen_path, seen | frozenset(r.release_id for r in new))
    log.info("新しいリリース告知を %d 件キューに追加しました", added)
    return added
