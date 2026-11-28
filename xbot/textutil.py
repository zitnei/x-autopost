"""Text helpers: X's weighted character count and duplicate-detection hash."""
from __future__ import annotations

import hashlib
import re
import unicodedata

MAX_WEIGHT = 280
URL_WEIGHT = 23  # every URL is shortened to t.co and counts as 23
_URL_RE = re.compile(r"https?://\S+")
# Code point ranges that weigh 1 (Latin etc.). Everything else (CJK, emoji) weighs 2.
_LIGHT_RANGES = ((0, 4351), (8192, 8205), (8208, 8223), (8242, 8247))


def _char_weight(ch: str) -> int:
    code = ord(ch)
    return 1 if any(lo <= code <= hi for lo, hi in _LIGHT_RANGES) else 2


def _plain_weight(text: str) -> int:
    return sum(_char_weight(ch) for ch in text)


def weighted_length(text: str) -> int:
    normalized = unicodedata.normalize("NFC", text)
    total, pos = 0, 0
    for match in _URL_RE.finditer(normalized):
        total += _plain_weight(normalized[pos:match.start()]) + URL_WEIGHT
        pos = match.end()
    return total + _plain_weight(normalized[pos:])


def is_within_limit(text: str) -> bool:
    return 0 < weighted_length(text) <= MAX_WEIGHT


def text_hash(text: str) -> str:
    normalized = " ".join(unicodedata.normalize("NFKC", text).casefold().split())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()
