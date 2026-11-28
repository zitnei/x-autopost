"""Minimal X API v2 client (official endpoints only)."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from xbot.config import Credentials
from xbot.oauth1 import authorization_header

API_BASE = "https://api.x.com/2"
TIMEOUT_SECONDS = 30

Transport = Callable[[str, str, Mapping[str, str], "bytes | None"], "tuple[int, Mapping[str, str], bytes]"]


class XApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(f"X API エラー {status}: {message}")
        self.status = status


class RateLimitedError(XApiError):
    def __init__(self, status: int, message: str, reset_at: int | None) -> None:
        super().__init__(status, message)
        self.reset_at = reset_at


def urllib_transport(method: str, url: str, headers: Mapping[str, str],
                     body: bytes | None) -> tuple[int, Mapping[str, str], bytes]:
    request = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as resp:
            return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers or {}), exc.read()


def _decode(raw: bytes) -> dict[str, Any]:
    try:
        data = json.loads(raw.decode("utf-8") or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _error_for(status: int, headers: Mapping[str, str], data: Mapping[str, Any]) -> XApiError:
    detail = str(data.get("detail") or data.get("title") or "詳細不明")
    if status == 429:
        reset = {k.lower(): v for k, v in headers.items()}.get("x-rate-limit-reset")
        return RateLimitedError(status, detail, int(reset) if reset and reset.isdigit() else None)
    return XApiError(status, detail)


@dataclass(frozen=True)
class XClient:
    credentials: Credentials = field(repr=False)
    transport: Transport = urllib_transport

    def _request(self, method: str, path: str, payload: dict | None = None) -> dict[str, Any]:
        url = f"{API_BASE}{path}"
        headers = {"Authorization": authorization_header(method, url, self.credentials),
                   "User-Agent": "xbot-autopost/1.0"}
        body = None
        if payload is not None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            headers = {**headers, "Content-Type": "application/json"}
        try:
            status, resp_headers, raw = self.transport(method, url, headers, body)
        except OSError as exc:  # URLError, timeouts, connection errors
            raise XApiError(0, f"ネットワークエラー: {exc}") from exc
        data = _decode(raw)
        if 200 <= status < 300:
            return data
        raise _error_for(status, resp_headers, data)

    def post_tweet(self, text: str) -> str:
        data = self._request("POST", "/tweets", {"text": text})
        try:
            return str(data["data"]["id"])
        except (KeyError, TypeError) as exc:
            raise XApiError(201, "投稿IDがレスポンスにありません") from exc

    def whoami(self) -> str:
        data = self._request("GET", "/users/me")
        try:
            return str(data["data"]["username"])
        except (KeyError, TypeError) as exc:
            raise XApiError(200, "ユーザー情報がレスポンスにありません") from exc
