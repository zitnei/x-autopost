"""OAuth 1.0a (HMAC-SHA1) request signing, stdlib only."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from typing import Mapping
from urllib.parse import quote

from xbot.config import Credentials


def _pct(value: object) -> str:
    return quote(str(value), safe="~")


def signature(method: str, url: str, params: Mapping[str, str],
              consumer_secret: str, token_secret: str) -> str:
    encoded = sorted((_pct(k), _pct(v)) for k, v in params.items())
    param_string = "&".join(f"{k}={v}" for k, v in encoded)
    base = "&".join((method.upper(), _pct(url), _pct(param_string)))
    key = f"{_pct(consumer_secret)}&{_pct(token_secret)}".encode()
    digest = hmac.new(key, base.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def authorization_header(method: str, url: str, creds: Credentials,
                         query: Mapping[str, str] | None = None) -> str:
    """JSON bodies are not part of the signature; only OAuth + query params are."""
    oauth = {
        "oauth_consumer_key": creds.api_key,
        "oauth_nonce": secrets.token_hex(16),
        "oauth_signature_method": "HMAC-SHA1",
        "oauth_timestamp": str(int(time.time())),
        "oauth_token": creds.access_token,
        "oauth_version": "1.0",
    }
    sig = signature(method, url, {**oauth, **(query or {})}, creds.api_secret, creds.access_secret)
    signed = {**oauth, "oauth_signature": sig}
    return "OAuth " + ", ".join(f'{_pct(k)}="{_pct(v)}"' for k, v in sorted(signed.items()))
