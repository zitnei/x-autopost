"""Load the post queue (queue.json + queue.d/*.json) and validate every item."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from xbot.textutil import text_hash

QUEUE_FILE = "queue.json"
QUEUE_DIR = "queue.d"


class QueueError(ValueError):
    """Raised when a queue file is missing or malformed."""


@dataclass(frozen=True)
class QueuedPost:
    post_id: str
    text: str
    not_before: datetime | None = None
    priority: bool = False
    alternatives: tuple[str, ...] = ()


def _parse_alternatives(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(a.strip() for a in raw if isinstance(a, str) and a.strip())


def _parse_time(raw: object, label: str) -> datetime | None:
    if raw in (None, ""):
        return None
    if not isinstance(raw, str):
        raise QueueError(f"{label}: not_before は文字列（例 2026-12-01T09:00）で指定してください")
    try:
        parsed = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise QueueError(f"{label}: not_before の日時形式が不正です: {raw!r}") from exc
    return parsed if parsed.tzinfo else parsed.astimezone()  # naive = ローカル時刻


def _parse_item(item: object, label: str) -> QueuedPost:
    if not isinstance(item, dict):
        raise QueueError(f"{label}: {{\"text\": \"...\"}} の形式にしてください")
    text = item.get("text")
    if not isinstance(text, str) or not text.strip():
        raise QueueError(f"{label}: text が空です")
    post_id = item.get("id") or text_hash(text)[:12]
    return QueuedPost(str(post_id), text.strip(), _parse_time(item.get("not_before"), label),
                      bool(item.get("priority", False)), _parse_alternatives(item.get("alternatives")))


def _read_list(path: Path) -> list:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise QueueError(f"{path.name} の JSON が不正です: {exc}") from exc
    if not isinstance(data, list):
        raise QueueError(f"{path.name} は配列 [ ... ] にしてください")
    return data


def _check_unique(posts: tuple[QueuedPost, ...]) -> tuple[QueuedPost, ...]:
    ids = [p.post_id for p in posts]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise QueueError(f"キューに重複した id があります: {', '.join(duplicates)}")
    return posts


def _load_file(path: Path) -> tuple[QueuedPost, ...]:
    return tuple(_parse_item(item, f"{path.name} の {i + 1} 件目") for i, item in enumerate(_read_list(path)))


def load_queue(path: Path) -> tuple[QueuedPost, ...]:
    if not path.exists():
        raise QueueError(f"キューファイルがありません: {path}")
    return _check_unique(_load_file(path))


def load_all_queues(base: Path) -> tuple[QueuedPost, ...]:
    """queue.json first, then queue.d/*.json in name order. Missing files are fine."""
    main = base / QUEUE_FILE
    folder = base / QUEUE_DIR
    files = ([main] if main.exists() else []) + (sorted(folder.glob("*.json")) if folder.is_dir() else [])
    return _check_unique(tuple(post for path in files for post in _load_file(path)))


def read_queue_items(path: Path) -> list:
    """Raw items of one queue file (empty when missing)."""
    return _read_list(path) if path.exists() else []


def write_queue_file(path: Path, items: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def append_to_queue(path: Path, new_items: list[dict]) -> int:
    """Append items whose id is not already in the file. Returns how many were added."""
    existing = _read_list(path) if path.exists() else []
    known = {str(item.get("id")) for item in existing if isinstance(item, dict)}
    fresh = [item for item in new_items if str(item.get("id")) not in known]
    if fresh:
        write_queue_file(path, existing + fresh)
    return len(fresh)
