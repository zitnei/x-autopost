"""Safety guards that decide whether a post may go out right now."""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Iterable

from xbot.config import Limits
from xbot.post_queue import QueuedPost
from xbot.state import BotState
from xbot.textutil import MAX_WEIGHT, is_within_limit, text_hash, weighted_length


def in_quiet_hours(hour: int, start: int, end: int) -> bool:
    if start == end:
        return False
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def global_block_reason(state: BotState, limits: Limits, now: datetime) -> str | None:
    """Account-wide checks. Returns a reason string when posting must wait."""
    if in_quiet_hours(now.hour, limits.quiet_start_hour, limits.quiet_end_hour):
        return f"休止時間帯です（{limits.quiet_start_hour}時〜{limits.quiet_end_hour}時）"
    if state.posts_since(now - timedelta(hours=24)) >= limits.max_posts_per_day:
        return f"直近24時間の投稿数が上限（{limits.max_posts_per_day}件）に達しています"
    last = state.last_posted_at()
    if last is not None and now - last < timedelta(minutes=limits.min_interval_minutes):
        return f"前回の投稿から {limits.min_interval_minutes} 分経っていません"
    return None


def item_problems(post: QueuedPost, state: BotState, ng_words: Iterable[str]) -> tuple[str, ...]:
    """Per-post checks. An empty tuple means the post is OK."""
    folded = post.text.casefold()
    checks = (
        (not is_within_limit(post.text), f"文字数オーバー（{weighted_length(post.text)}/{MAX_WEIGHT}）"),
        (text_hash(post.text) in state.hashes, "過去に同じ内容を投稿済み（重複投稿は規約違反になり得ます）"),
    ) + tuple((True, f"NGワード「{w}」を含みます") for w in ng_words if w and w.casefold() in folded)
    return tuple(message for failed, message in checks if failed)


def due_posts(queue: Iterable[QueuedPost], state: BotState, now: datetime) -> tuple[QueuedPost, ...]:
    """Unposted, due items. Priority items (e.g. release news) come first; order is otherwise kept."""
    posted = state.posted_ids
    ready = (
        p for p in queue
        if p.post_id not in posted and (p.not_before is None or p.not_before <= now)
    )
    return tuple(sorted(ready, key=lambda p: not p.priority))
