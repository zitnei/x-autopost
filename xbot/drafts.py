"""Generate post drafts with the Gemini API (free tier). Drafts are only queued after a human merges them."""
from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping

from xbot.client import Transport, urllib_transport
from xbot.net import request_json
from xbot.post_queue import QUEUE_DIR, QueuedPost, load_all_queues, write_queue_file
from xbot.safety import item_problems
from xbot.state import load_state

log = logging.getLogger("xbot")

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
DEFAULT_MODEL = "gemini-2.5-flash"
MAX_DRAFTS = 10
PROFILE_FILE = "profile.md"
_MODEL_RE = re.compile(r"^[a-z0-9.\-]+$")
_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$")


def build_prompt(profile: str, recent: tuple[str, ...], count: int) -> str:
    recent_block = "\n".join(f"- {t}" for t in recent) or "- （まだありません）"
    return f"""あなたは X（旧Twitter）アカウントの投稿の下書きを作るアシスタントです。

# アカウントの情報
{profile.strip()}

# ルール
- 日本語。1件あたり全角110文字以内
- 本人が書いたような自然な文体。宣伝しすぎない。開発の気づき・小ネタ・技術の話を中心に
- 確認できない具体的な数字・実績・日付・URL・製品名は書かない（嘘を書かない）
- ハッシュタグは0〜2個
- 他人への @言及、政治・宗教・炎上しそうな話題、誇大表現、フォローやいいねのお願いは禁止
- 次の既存ポストと同じ・似た内容は避ける
{recent_block}

# 出力
{count}件の下書きを、JSON の文字列配列だけで出力してください。"""


def parse_drafts(response: Mapping[str, Any]) -> tuple[str, ...]:
    try:
        text = response["candidates"][0]["content"]["parts"][0]["text"]
        drafts = json.loads(_FENCE_RE.sub("", text.strip()))
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError("Gemini の応答から下書きを読み取れませんでした") from exc
    if not isinstance(drafts, list):
        raise ValueError("Gemini の応答が配列ではありません")
    return tuple(d.strip() for d in drafts if isinstance(d, str) and d.strip())


def generate_drafts(api_key: str, model: str, prompt: str, transport: Transport) -> tuple[str, ...]:
    if not _MODEL_RE.match(model):
        raise ValueError(f"GEMINI_MODEL が不正です: {model!r}")
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.9},
    }
    response = request_json("POST", GEMINI_URL.format(model=model), {"x-goog-api-key": api_key},
                            payload, transport)
    return parse_drafts(response or {})


def _usable(texts: tuple[str, ...], base: Path, ng_words: tuple[str, ...]) -> list[str]:
    state = load_state(base / "state.json")
    kept: list[str] = []
    for text in texts:
        problems = item_problems(QueuedPost("draft", text), state, ng_words)
        if problems or text in kept:
            log.info("下書きを除外: %s（%s）", text[:30], " / ".join(problems) or "重複")
            continue
        kept = [*kept, text]
    return kept


def run_drafts(base: Path, env: Mapping[str, str], count: int, transport: Transport = urllib_transport,
               now: datetime | None = None, ng_words: tuple[str, ...] = ()) -> int:
    api_key = env.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise ValueError("GEMINI_API_KEY が設定されていません")
    now = now or datetime.now().astimezone()
    profile_path = base / PROFILE_FILE
    profile = profile_path.read_text(encoding="utf-8") if profile_path.exists() else ""
    recent = tuple(p.text for p in load_all_queues(base))[-20:]
    prompt = build_prompt(profile, recent, max(1, min(count, MAX_DRAFTS)))
    texts = generate_drafts(api_key, env.get("GEMINI_MODEL", "").strip() or DEFAULT_MODEL, prompt, transport)
    kept = _usable(texts, base, ng_words)
    if not kept:
        return 0
    stamp = now.strftime("%Y%m%d-%H%M")
    items = [{"id": f"ai-{stamp}-{i + 1}", "text": text} for i, text in enumerate(kept)]
    write_queue_file(base / QUEUE_DIR / f"ai-{stamp}.json", items)
    log.info("AI下書きを %d 件作成しました", len(items))
    return len(items)
