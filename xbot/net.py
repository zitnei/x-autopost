"""Small JSON-over-HTTP helper shared by the GitHub, Gemini and Discord integrations."""
from __future__ import annotations

import json
from typing import Any, Mapping
from urllib.parse import urlsplit

from xbot.client import Transport, urllib_transport


class NetError(Exception):
    """Network or non-2xx response. Messages never include full URLs (they may hold secrets)."""


def request_json(method: str, url: str, headers: Mapping[str, str] | None = None,
                 payload: Any = None, transport: Transport = urllib_transport) -> Any:
    host = urlsplit(url).netloc
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    all_headers = {"User-Agent": "xbot-autopost/1.0", **(headers or {})}
    if body is not None:
        all_headers = {**all_headers, "Content-Type": "application/json"}
    try:
        status, _, raw = transport(method, url, all_headers, body)
    except OSError as exc:
        raise NetError(f"{host} に接続できません: {exc}") from exc
    if not 200 <= status < 300:
        raise NetError(f"{host} がエラー {status} を返しました")
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise NetError(f"{host} の応答が JSON ではありません") from exc
