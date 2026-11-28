"""Posting history (state.json). Immutable in memory, atomic on disk."""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path


class StateError(ValueError):
    """Raised when state.json is unreadable. We never silently reset history."""


@dataclass(frozen=True)
class PostRecord:
    post_id: str
    text_hash: str
    tweet_id: str
    posted_at: datetime


@dataclass(frozen=True)
class BotState:
    records: tuple[PostRecord, ...] = ()

    def with_record(self, record: PostRecord) -> "BotState":
        return BotState(self.records + (record,))

    @property
    def posted_ids(self) -> frozenset[str]:
        return frozenset(r.post_id for r in self.records)

    @property
    def hashes(self) -> frozenset[str]:
        return frozenset(r.text_hash for r in self.records)

    def posts_since(self, since: datetime) -> int:
        return sum(1 for r in self.records if r.posted_at > since)

    def last_posted_at(self) -> datetime | None:
        return max((r.posted_at for r in self.records), default=None)


def load_state(path: Path) -> BotState:
    if not path.exists():
        return BotState()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        records = tuple(
            PostRecord(r["post_id"], r["text_hash"], r["tweet_id"], datetime.fromisoformat(r["posted_at"]))
            for r in data["records"]
        )
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        raise StateError(f"state.json が壊れています。二重投稿防止のため停止しました: {exc}") from exc
    return BotState(records)


def save_state(path: Path, state: BotState) -> None:
    payload = {"records": [{**asdict(r), "posted_at": r.posted_at.isoformat()} for r in state.records]}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)
