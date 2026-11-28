"""AI-written post options: announcements for new GitHub works, timed daily posts, and regeneration."""
from __future__ import annotations

import logging
from dataclasses import asdict, fields
from datetime import datetime, timedelta
from pathlib import Path
from typing import Mapping

from xbot.client import Transport, urllib_transport
from xbot.drafts import DEFAULT_MODEL, PROFILE_FILE, build_prompt, generate_drafts
from xbot.net import NetError
from xbot.post_queue import (QUEUE_DIR, QueuedPost, append_to_queue, load_all_queues, read_queue_items,
                             write_queue_file)
from xbot.state import load_state
from xbot.textutil import is_within_limit
from xbot.works import Work, save_scan, scan_works

log = logging.getLogger("xbot")

VARIANTS = 3
WORKS_FILE = "works.json"
DAILY_FILE = "daily.json"
DEFAULT_DAILY_TIMES = "12:00,20:00"
SLOT_WINDOW = timedelta(hours=3)  # 指定時刻から3時間以内に作る（実行の遅れに備える）
FALLBACK = {
    "repo": "🆕 新しく「{name}」を公開しました！\n{description}\n{url}",
    "release": "🚀 {name} {tag} をリリースしました！\n{description}\n{url}",
}


# ---------- shared helpers ----------

def _profile(base: Path) -> str:
    path = base / PROFILE_FILE
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _ask_ai(env: Mapping[str, str], prompt: str, transport: Transport) -> tuple[str, ...]:
    """Returns () when no key is set or the AI call fails (callers decide the fallback)."""
    key = env.get("GEMINI_API_KEY", "").strip()
    if not key:
        return ()
    try:
        return generate_drafts(key, env.get("GEMINI_MODEL", "").strip() or DEFAULT_MODEL, prompt, transport)
    except (NetError, ValueError) as exc:
        log.warning("AI で文章を作れませんでした: %s", exc)
        return ()


def _unique_valid(texts: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(t for t in texts if is_within_limit(t)))[:VARIANTS]


def _item(post_id: str, variants: tuple[str, ...], context: dict, **extra: object) -> dict:
    return {"id": post_id, "text": variants[0], "alternatives": list(variants[1:]), "context": context, **extra}


# ---------- new GitHub works ----------

def build_announce_prompt(work: Work, profile: str) -> str:
    facts = "\n".join(f"- {label}: {value}" for label, value in (
        ("種類", "新しいリポジトリの公開" if work.kind == "repo" else "新しいリリース"),
        ("名前", work.name), ("説明", work.description), ("バージョン", work.tag),
        ("リリースノート", work.notes), ("README の抜粋", work.readme)) if value)
    return f"""あなたは個人開発者の X（旧Twitter）投稿を書くアシスタントです。
次の作品の告知ポストを{VARIANTS}案、それぞれ違う切り口（できること / 作った理由 / 使ってほしい人）で書いてください。

# 投稿者
{profile.strip() or "AIを活用してアプリを作る個人開発者"}

# 作品の情報（ここに書かれていることだけを使う）
{facts}

# ルール
- 日本語。1案あたり全角90文字以内。URL は後で付けるので書かない
- 情報に無い機能・数字・実績は書かない（嘘を書かない）。誇大表現は禁止
- ハッシュタグは0〜2個。@言及、フォローやいいねのお願いは禁止

# 出力
{VARIANTS}案を JSON の文字列配列だけで出力してください。"""


def fallback_variants(work: Work) -> tuple[str, ...]:
    text = FALLBACK.get(work.kind, FALLBACK["repo"]).format(**asdict(work))
    return ("\n".join(line for line in text.splitlines() if line.strip()),)


def generate_variants(work: Work, profile: str, env: Mapping[str, str],
                      transport: Transport = urllib_transport) -> tuple[str, ...]:
    texts = _ask_ai(env, build_announce_prompt(work, profile), transport)
    with_url = tuple(f"{t.strip()}\n{work.url}" if work.url else t.strip() for t in texts)
    return _unique_valid(with_url) or fallback_variants(work)


def announce_new_works(base: Path, env: Mapping[str, str], transport: Transport = urllib_transport) -> int:
    user = env.get("XBOT_GITHUB_USER", "").strip()
    if not user:
        log.info("XBOT_GITHUB_USER が未設定のため GitHub の確認はしません")
        return 0
    scan = scan_works(base, user, env.get("GITHUB_TOKEN", "").strip(), transport)
    if scan.first_run:
        save_scan(base, scan)
        log.info("初回のため、今ある作品を記録だけしました（告知はしません）")
        return 0
    profile = _profile(base)
    items = [_item(w.work_id, generate_variants(w, profile, env, transport), asdict(w), priority=True)
             for w in scan.works]
    added = append_to_queue(base / QUEUE_DIR / WORKS_FILE, items)
    save_scan(base, scan)
    if added:
        log.info("新しい作品の告知案を %d 件作りました", added)
    return added


# ---------- timed daily posts ----------

def parse_times(raw: str) -> tuple[tuple[int, int], ...]:
    if raw.strip().lower() in ("", "off", "none"):
        return ()
    slots = []
    for part in raw.split(","):
        try:
            hour, minute = (int(x) for x in part.strip().split(":"))
        except ValueError as exc:
            raise ValueError(f"XBOT_DAILY_TIMES の形式が不正です: {part!r}（例 12:00,20:00）") from exc
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError(f"XBOT_DAILY_TIMES の時刻が不正です: {part!r}")
        slots = [*slots, (hour, minute)]
    return tuple(slots)


def _daily_variants(base: Path, env: Mapping[str, str], transport: Transport) -> tuple[str, ...]:
    recent = tuple(p.text for p in load_all_queues(base))[-20:]
    return _unique_valid(_ask_ai(env, build_prompt(_profile(base), recent, VARIANTS), transport))


def make_daily_posts(base: Path, env: Mapping[str, str], now: datetime,
                     transport: Transport = urllib_transport) -> int:
    """At each configured time, create one AI post (3 options) that is delivered right away."""
    slots = parse_times(env.get("XBOT_DAILY_TIMES", DEFAULT_DAILY_TIMES))
    known = {p.post_id for p in load_all_queues(base)}
    added = 0
    for hour, minute in slots:
        slot = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        post_id = f"daily-{slot:%Y%m%d-%H%M}"
        if not slot <= now < slot + SLOT_WINDOW or post_id in known:
            continue
        variants = _daily_variants(base, env, transport)
        if not variants:
            log.warning("定時投稿の文章を作れませんでした（GEMINI_API_KEY を確認してください）")
            continue
        added += append_to_queue(base / QUEUE_DIR / DAILY_FILE,
                                 [_item(post_id, variants, {"kind": "daily"}, not_before=slot.isoformat())])
    return added


# ---------- regenerate ----------

def _ai_files(base: Path) -> tuple[Path, ...]:
    return (base / QUEUE_DIR / WORKS_FILE, base / QUEUE_DIR / DAILY_FILE)


def _pick_target(base: Path, item_id: str) -> tuple[Path, dict]:
    located = {str(item.get("id")): (path, item)
               for path in _ai_files(base) for item in read_queue_items(path) if isinstance(item, dict)}
    if not item_id:
        delivered = [r.post_id for r in load_state(base / "state.json").records if r.post_id in located]
        if not delivered:
            raise ValueError("作り直せる投稿がまだありません")
        item_id = delivered[-1]
    if item_id not in located:
        raise ValueError(f"ID「{item_id}」の投稿が見つかりません")
    return located[item_id]


def _variants_for(base: Path, context: Mapping, env: Mapping[str, str], transport: Transport) -> tuple[str, ...]:
    if context.get("kind") == "daily":
        return _daily_variants(base, env, transport)
    names = {f.name for f in fields(Work)}
    work = Work(**{k: str(v) for k, v in context.items() if k in names})
    texts = _ask_ai(env, build_announce_prompt(work, _profile(base)), transport)
    return _unique_valid(tuple(f"{t.strip()}\n{work.url}" if work.url else t.strip() for t in texts))


def regenerate(base: Path, env: Mapping[str, str], item_id: str = "",
               transport: Transport = urllib_transport) -> QueuedPost:
    if not env.get("GEMINI_API_KEY", "").strip():
        raise ValueError("作り直しには GEMINI_API_KEY が必要です")
    path, target = _pick_target(base, item_id)
    context = target.get("context") if isinstance(target.get("context"), dict) else {"kind": "daily"}
    try:
        variants = _variants_for(base, context, env, transport)
    except TypeError as exc:
        raise ValueError("この投稿の元情報が壊れているため作り直せません") from exc
    if not variants:
        raise ValueError("AI で新しい案を作れませんでした。少し時間をおいて試してください")
    updated = {**target, "text": variants[0], "alternatives": list(variants[1:])}
    items = [updated if isinstance(i, dict) and i.get("id") == target["id"] else i for i in read_queue_items(path)]
    write_queue_file(path, items)
    return QueuedPost(str(target["id"]), variants[0], alternatives=variants[1:])
