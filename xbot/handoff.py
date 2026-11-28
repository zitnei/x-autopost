"""Free 'hand-off' poster: sends options to Discord with links that open X pre-filled. The human presses Post."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from urllib.parse import quote

from xbot.client import Transport, XApiError, urllib_transport
from xbot.notify import DISCORD_LIMIT, notify
from xbot.post_queue import QueuedPost

log = logging.getLogger("xbot")

INTENT_URL = "https://x.com/intent/post"  # X 公式の「投稿画面を開く」リンク
REGENERATE_PREFIX = "https://github.com/"


def intent_url(text: str) -> str:
    return f"{INTENT_URL}?text={quote(text, safe='')}"


def _option_message(index: int, text: str) -> str:
    link = f"[▶ 案{index}で X の投稿画面を開く](<{intent_url(text)}>)"
    quoted = "\n".join(f"> {line}" for line in text.splitlines())
    full = f"**案{index}**\n{quoted}\n{link}"
    return full if len(full) <= DISCORD_LIMIT else f"**案{index}**\n{link}"


@dataclass(frozen=True)
class ManualPoster:
    webhook_url: str
    transport: Transport = urllib_transport
    regenerate_url: str = ""

    def _header(self, count: int) -> str:
        lines = [
            "📣 **投稿の時間です**",
            f"いい案の「▶」をタップ → X が開いたら内容を確認して「ポストする」を押してください（{count}案）。",
            "どれもイマイチなら何もしなくてOK（投稿されません）。",
        ]
        if self.regenerate_url.startswith(REGENERATE_PREFIX):
            lines.append(f"🔁 作り直す: <{self.regenerate_url}> を開いて「Run workflow」")
        return "\n".join(lines)

    def publish(self, post: QueuedPost) -> str:
        options = (post.text, *post.alternatives)
        if not notify(self.webhook_url, self._header(len(options)), self.transport):
            raise XApiError(0, "Discord に送れませんでした（DISCORD_WEBHOOK_URL を確認してください）")
        for index, text in enumerate(options, start=1):
            if not notify(self.webhook_url, _option_message(index, text), self.transport):
                log.warning("案%d を Discord に送れませんでした", index)
        return f"manual-{int(time.time())}"

    def post_tweet(self, text: str) -> str:
        return self.publish(QueuedPost("manual", text))
