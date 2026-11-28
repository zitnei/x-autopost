"""Optional Discord webhook notifications. Failures are logged, never raised."""
from __future__ import annotations

import logging

from xbot.client import Transport, urllib_transport
from xbot.net import NetError, request_json

log = logging.getLogger("xbot")

ALLOWED_PREFIXES = ("https://discord.com/api/webhooks/", "https://discordapp.com/api/webhooks/")
DISCORD_LIMIT = 1900


def notify(webhook_url: str, message: str, transport: Transport = urllib_transport) -> bool:
    url = (webhook_url or "").strip()
    if not url:
        return False
    if not url.startswith(ALLOWED_PREFIXES):
        log.warning("DISCORD_WEBHOOK_URL が Discord の Webhook URL ではないため通知しません")
        return False
    try:
        request_json("POST", url, payload={"content": message[:DISCORD_LIMIT]}, transport=transport)
    except NetError as exc:
        log.warning("Discord 通知に失敗しました: %s", exc)
        return False
    return True
