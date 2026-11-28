"""Command line entry: check / run / loop / whoami / works / daily / regenerate / drafts."""
from __future__ import annotations

import argparse
import re
import logging
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Mapping, Protocol

from xbot.announce import announce_new_works, make_daily_posts, regenerate
from xbot.client import RateLimitedError, XApiError, XClient
from xbot.config import ConfigError, load_credentials, load_env, load_limits, load_mode
from xbot.drafts import run_drafts
from xbot.handoff import ManualPoster, WorkerPoster
from xbot.net import NetError
from xbot.notify import notify
from xbot.post_queue import QueuedPost, QueueError, load_all_queues
from xbot.safety import due_posts, global_block_reason, item_problems
from xbot.state import BotState, PostRecord, StateError, load_state, save_state
from xbot.textutil import text_hash

log = logging.getLogger("xbot")

FATAL_STATUSES = frozenset({401, 403})  # auth / permission / duplicate: a human must look
MAX_CONSECUTIVE_FAILURES = 3
MIN_LOOP_MINUTES = 5
DEFAULT_RATE_LIMIT_WAIT = 15 * 60


class Poster(Protocol):
    def post_tweet(self, text: str) -> str: ...


ClientFactory = Callable[[Mapping[str, str]], Poster]
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{0,64}$")


def make_poster(env: Mapping[str, str]) -> Poster:
    """manual（既定・無料）: Discord に届けて人が押す / api: X API で自動投稿。"""
    if load_mode(env) == "api":
        return XClient(load_credentials(env))
    if env.get("XBOT_WORKER_URL", "").strip():
        return WorkerPoster(env["XBOT_WORKER_URL"].strip(), env.get("XBOT_WORKER_SECRET", "").strip())
    return ManualPoster(env.get("DISCORD_WEBHOOK_URL", "").strip(),
                        regenerate_url=env.get("XBOT_REGENERATE_URL", "").strip())


def _deliver(poster: Poster, post: QueuedPost) -> str:
    publish = getattr(poster, "publish", None)
    return publish(post) if callable(publish) else poster.post_tweet(post.text)


@dataclass(frozen=True)
class Paths:
    base: Path

    queue = property(lambda self: self.base / "queue.json")
    state = property(lambda self: self.base / "state.json")
    ng_words = property(lambda self: self.base / "ng_words.txt")
    stop = property(lambda self: self.base / "STOP")
    log = property(lambda self: self.base / "xbot.log")


@dataclass(frozen=True)
class RunResult:
    status: str  # posted | dry-run | blocked | idle | stopped
    message: str


def load_ng_words(path: Path) -> tuple[str, ...]:
    if not path.exists():
        return ()
    lines = (line.strip() for line in path.read_text(encoding="utf-8").splitlines())
    return tuple(line for line in lines if line and not line.startswith("#"))


def _pick_post(queue: tuple[QueuedPost, ...], state: BotState, ng: tuple[str, ...],
               now: datetime) -> QueuedPost | None:
    for post in due_posts(queue, state, now):
        problems = item_problems(post, state, ng)
        if not problems:
            return post
        log.warning("スキップ [%s]: %s", post.post_id, " / ".join(problems))
    return None


def run_once(base: Path, now: datetime, live: bool, client_factory: ClientFactory) -> RunResult:
    paths = Paths(base)
    if paths.stop.exists():
        return RunResult("stopped", "STOP ファイルがあるため停止中です（削除すると再開）")
    env = load_env(base)
    limits = load_limits(env)
    queue = load_all_queues(base)
    state = load_state(paths.state)
    block = global_block_reason(state, limits, now)
    if block:
        return RunResult("blocked", f"待機: {block}")
    post = _pick_post(queue, state, load_ng_words(paths.ng_words), now)
    if post is None:
        return RunResult("idle", "今投稿できるポストはありません")
    if not live:
        return RunResult("dry-run", f"[お試し] 次に投稿される内容 [{post.post_id}]: {post.text}")
    tweet_id = _deliver(client_factory(env), post)
    record = PostRecord(post.post_id, text_hash(post.text), tweet_id, now)
    save_state(paths.state, state.with_record(record))
    if tweet_id.startswith("manual-"):
        return RunResult("posted", f"Discord に投稿案を送りました [{post.post_id}]（「ポストする」はあなたが押します）")
    return RunResult("posted", f"投稿しました [{post.post_id}]: https://x.com/i/web/status/{tweet_id}")


def _rate_limit_wait(exc: RateLimitedError, now: datetime) -> float:
    if exc.reset_at is None:
        return DEFAULT_RATE_LIMIT_WAIT
    return max(60.0, exc.reset_at - now.timestamp() + 5)


def run_loop(base: Path, live: bool, interval_minutes: int, client_factory: ClientFactory,
             sleep: Callable[[float], None] = time.sleep,
             clock: Callable[[], datetime] = lambda: datetime.now().astimezone(),
             max_ticks: int | None = None) -> int:
    interval = max(MIN_LOOP_MINUTES, interval_minutes) * 60
    ticks, failures = 0, 0
    while max_ticks is None or ticks < max_ticks:
        ticks += 1
        wait = interval
        try:
            result = run_once(base, clock(), live, client_factory)
            log.info("%s", result.message)
            failures = 0
        except RateLimitedError as exc:
            wait = _rate_limit_wait(exc, clock())
            log.warning("レート制限中: %.0f 秒待ちます", wait)
        except XApiError as exc:
            if exc.status in FATAL_STATUSES:
                log.error("%s → 認証・権限・重複の問題のため停止します", exc)
                return 1
            failures += 1
            log.error("%s（連続 %d/%d 回目）", exc, failures, MAX_CONSECUTIVE_FAILURES)
            if failures >= MAX_CONSECUTIVE_FAILURES:
                log.error("連続して失敗したため停止します")
                return 1
        except (ConfigError, QueueError, StateError) as exc:
            log.error("%s", exc)
            return 1
        sleep(wait)
    return 0


def cmd_check(base: Path) -> int:
    paths = Paths(base)
    env = load_env(base)
    limits = load_limits(env)
    queue = load_all_queues(base)
    state = load_state(paths.state)
    ng = load_ng_words(paths.ng_words)
    now = datetime.now().astimezone()
    log.info("上限: 1日 %d 件 / 間隔 %d 分 / 休止 %d時〜%d時", limits.max_posts_per_day,
             limits.min_interval_minutes, limits.quiet_start_hour, limits.quiet_end_hour)
    log.info("キュー %d 件 / 投稿済み %d 件", len(queue), len(state.records))
    for post in queue:
        problems = item_problems(post, state, ng)
        mark = "済" if post.post_id in state.posted_ids else ("NG" if problems else "OK")
        log.info("  [%s] %s: %s %s", mark, post.post_id, post.text[:30], " / ".join(problems))
    try:
        load_credentials(env)
        log.info("認証情報: 設定済み")
    except ConfigError as exc:
        log.warning("%s", exc)
    log.info("今の状態: %s", global_block_reason(state, limits, now) or "投稿可能")
    return 0


def _default_factory(env: Mapping[str, str]) -> Poster:
    return make_poster(env)


def _setup_logging(log_path: Path) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    console = logging.StreamHandler(sys.stdout)
    for handler in (file_handler, console):
        handler.setFormatter(fmt)
        log.addHandler(handler)
    log.setLevel(logging.INFO)


def cmd_regenerate(base: Path, env: Mapping[str, str], item_id: str) -> int:
    if not _ID_RE.match(item_id):
        raise ValueError(f"ID の形式が不正です: {item_id!r}")
    post = regenerate(base, env, item_id)
    poster = make_poster({**env, "XBOT_MODE": "manual"})
    _deliver(poster, post)
    log.info("作り直した案を Discord に送りました [%s]", post.post_id)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="xbot", description="X 公式APIによる安全な予約投稿ボット")
    parser.add_argument("--dir", type=Path, default=Path.cwd(), help="queue.json / .env があるフォルダ")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="設定とキューを点検（投稿しない）")
    sub.add_parser("whoami", help="認証が通るか確認（投稿しない）")
    for name, desc in (("run", "1回だけ実行"), ("loop", "常駐して定期実行")):
        cmd = sub.add_parser(name, help=desc)
        cmd.add_argument("--live", action="store_true", help="本当に投稿する（無しならお試し）")
    sub.choices["loop"].add_argument("--every", type=int, default=15, help="確認間隔（分）")
    sub.add_parser("works", help="GitHub の新しい作品（公開・リリース）の告知案をAIで作成")
    sub.add_parser("daily", help="決まった時間なら、AIで日常の投稿案を作成")
    regen = sub.add_parser("regenerate", help="届いた投稿案をAIで作り直して Discord に再送")
    regen.add_argument("--id", default="", help="作り直す投稿のID（空なら最後に届いたもの）")
    drafts = sub.add_parser("drafts", help="AI(Gemini)で下書きを作成し queue.d/ に保存")
    drafts.add_argument("--count", type=int, default=5, help="作る件数（最大10）")
    return parser


def _dispatch(args: argparse.Namespace, base: Path, env: dict[str, str]) -> int:
    if args.command == "check":
        return cmd_check(base)
    if args.command == "whoami":
        log.info("認証OK: @%s", XClient(load_credentials(env)).whoami())
        return 0
    if args.command == "loop":
        return run_loop(base, args.live, args.every, _default_factory)
    if args.command == "works":
        announce_new_works(base, env)
        return 0
    if args.command == "daily":
        make_daily_posts(base, env, datetime.now().astimezone())
        return 0
    if args.command == "regenerate":
        return cmd_regenerate(base, env, args.id.strip())
    if args.command == "drafts":
        run_drafts(base, env, args.count, ng_words=load_ng_words(Paths(base).ng_words))
        return 0
    result = run_once(base, datetime.now().astimezone(), args.live, _default_factory)
    log.info("%s", result.message)
    if result.status == "posted" and load_mode(env) == "api":
        notify(env.get("DISCORD_WEBHOOK_URL", ""), f"✅ {result.message}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    base = args.dir.resolve()
    _setup_logging(Paths(base).log)
    env = load_env(base)
    try:
        return _dispatch(args, base, env)
    except (ConfigError, QueueError, StateError, XApiError, NetError, ValueError) as exc:
        log.error("%s", exc)
        notify(env.get("DISCORD_WEBHOOK_URL", ""), f"⚠️ xbot（{args.command}）でエラー: {exc}")
        return 1
