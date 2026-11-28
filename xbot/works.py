"""Detect newly published works on GitHub: new public repositories and new releases."""
from __future__ import annotations

import base64
import binascii
import json
import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from xbot.client import Transport, urllib_transport
from xbot.net import NetError, request_json

log = logging.getLogger("xbot")

GITHUB_API = "https://api.github.com"
SEEN_FILE = "seen_works.json"
README_LIMIT = 1500
NOTES_LIMIT = 800
_USER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


@dataclass(frozen=True)
class Work:
    work_id: str
    kind: str  # "repo" | "release"
    name: str
    url: str
    description: str = ""
    tag: str = ""
    notes: str = ""
    readme: str = ""


@dataclass(frozen=True)
class Scan:
    works: tuple[Work, ...]
    repo_ids: frozenset[int]
    release_ids: frozenset[int]
    first_run: bool


def _get(url: str, token: str, transport: Transport) -> Any:
    auth = {"Authorization": f"Bearer {token}"} if token else {}
    return request_json("GET", url, {"Accept": "application/vnd.github+json", **auth}, transport=transport)


def fetch_repos(user: str, token: str, transport: Transport) -> tuple[dict, ...]:
    data = _get(f"{GITHUB_API}/users/{user}/repos?per_page=100&type=owner&sort=created", token, transport) or []
    return tuple(
        r for r in data
        if isinstance(r, dict) and "id" in r and not r.get("fork") and not r.get("archived")
        and not r.get("private") and _REPO_RE.match(str(r.get("full_name", "")))
    )


def fetch_releases(full_name: str, token: str, transport: Transport) -> tuple[dict, ...]:
    data = _get(f"{GITHUB_API}/repos/{full_name}/releases?per_page=5", token, transport) or []
    return tuple(r for r in data
                 if isinstance(r, dict) and "id" in r and not r.get("draft") and not r.get("prerelease"))


def fetch_readme(full_name: str, token: str, transport: Transport) -> str:
    try:
        data = _get(f"{GITHUB_API}/repos/{full_name}/readme", token, transport)
    except NetError:
        return ""  # README が無いリポジトリもある
    if not isinstance(data, dict) or data.get("encoding") != "base64":
        return ""
    try:
        return base64.b64decode(data.get("content", "")).decode("utf-8", errors="replace")[:README_LIMIT]
    except (binascii.Error, ValueError, TypeError):
        return ""


def _load_seen(path: Path) -> tuple[frozenset[int], frozenset[int]] | None:
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return frozenset(map(int, data.get("repos", []))), frozenset(map(int, data.get("releases", [])))


def save_scan(base: Path, scan: Scan) -> None:
    payload = {"repos": sorted(scan.repo_ids), "releases": sorted(scan.release_ids)}
    (base / SEEN_FILE).write_text(json.dumps(payload) + "\n", encoding="utf-8")


def _works_for_repo(repo: dict, new_releases: list[dict], readme: str) -> list[Work]:
    common = {"name": str(repo["name"]), "description": str(repo.get("description") or ""), "readme": readme}
    if not new_releases:
        return [Work(f"repo-{repo['id']}", "repo", url=str(repo.get("html_url", "")), **common)]
    return [Work(f"release-{r['id']}", "release", url=str(r.get("html_url", "")), tag=str(r.get("tag_name", "")),
                 notes=str(r.get("body") or "")[:NOTES_LIMIT], **common) for r in new_releases]


def scan_works(base: Path, user: str, token: str = "", transport: Transport = urllib_transport) -> Scan:
    """Find works not seen before. Call save_scan() after they are safely queued."""
    if not _USER_RE.match(user):
        raise ValueError(f"GitHub ユーザー名が不正です: {user!r}")
    repos = fetch_repos(user, token, transport)
    releases = {r["full_name"]: fetch_releases(r["full_name"], token, transport) for r in repos}
    repo_ids = frozenset(int(r["id"]) for r in repos)
    release_ids = frozenset(int(x["id"]) for rels in releases.values() for x in rels)
    seen = _load_seen(base / SEEN_FILE)
    if seen is None:
        return Scan((), repo_ids, release_ids, first_run=True)
    seen_repos, seen_releases = seen
    works: list[Work] = []
    for repo in repos:
        new_releases = [x for x in releases[repo["full_name"]] if int(x["id"]) not in seen_releases]
        if new_releases or int(repo["id"]) not in seen_repos:
            readme = fetch_readme(repo["full_name"], token, transport)
            works = [*works, *_works_for_repo(repo, new_releases, readme)]
    return Scan(tuple(works), repo_ids | seen_repos, release_ids | seen_releases, first_run=False)
