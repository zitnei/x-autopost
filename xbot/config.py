"""Load and validate credentials and safety limits from .env / environment."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

CREDENTIAL_KEYS = ("X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_SECRET")

# Hard ceilings: .env cannot loosen the limits past these values.
MAX_POSTS_PER_DAY_CEILING = 24
MIN_INTERVAL_FLOOR_MINUTES = 30


MODES = ("manual", "api")  # manual = Discord に届けて人が押す（無料） / api = X API で自動投稿


class ConfigError(ValueError):
    """Raised when configuration is missing or unsafe."""


@dataclass(frozen=True)
class Credentials:
    api_key: str
    api_secret: str
    access_token: str
    access_secret: str

    def __repr__(self) -> str:
        return "Credentials(<redacted>)"


@dataclass(frozen=True)
class Limits:
    max_posts_per_day: int = 6
    min_interval_minutes: int = 120
    quiet_start_hour: int = 23
    quiet_end_hour: int = 7


def parse_dotenv(text: str) -> dict[str, str]:
    pairs = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        pairs.append((key, value))
    return dict(pairs)


def load_env(base_dir: Path, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    env_file = base_dir / ".env"
    file_values = parse_dotenv(env_file.read_text(encoding="utf-8")) if env_file.exists() else {}
    return {**file_values, **(os.environ if environ is None else environ)}


def load_credentials(env: Mapping[str, str]) -> Credentials:
    missing = [key for key in CREDENTIAL_KEYS if not env.get(key, "").strip()]
    if missing:
        raise ConfigError(f"未設定の認証情報があります: {', '.join(missing)}（.env を確認してください）")
    return Credentials(*(env[key].strip() for key in CREDENTIAL_KEYS))


def load_mode(env: Mapping[str, str]) -> str:
    mode = env.get("XBOT_MODE", "").strip().lower() or "manual"
    if mode not in MODES:
        raise ConfigError(f"XBOT_MODE は {' / '.join(MODES)} のどれかにしてください（現在: {mode!r}）")
    return mode


def _int(env: Mapping[str, str], key: str, default: int) -> int:
    raw = env.get(key, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError(f"{key} は整数で指定してください（現在: {raw!r}）") from exc


def load_limits(env: Mapping[str, str]) -> Limits:
    defaults = Limits()
    limits = Limits(
        max_posts_per_day=_int(env, "XBOT_MAX_POSTS_PER_DAY", defaults.max_posts_per_day),
        min_interval_minutes=_int(env, "XBOT_MIN_INTERVAL_MINUTES", defaults.min_interval_minutes),
        quiet_start_hour=_int(env, "XBOT_QUIET_START_HOUR", defaults.quiet_start_hour),
        quiet_end_hour=_int(env, "XBOT_QUIET_END_HOUR", defaults.quiet_end_hour),
    )
    if not 1 <= limits.max_posts_per_day <= MAX_POSTS_PER_DAY_CEILING:
        raise ConfigError(f"XBOT_MAX_POSTS_PER_DAY は 1〜{MAX_POSTS_PER_DAY_CEILING} の範囲にしてください")
    if limits.min_interval_minutes < MIN_INTERVAL_FLOOR_MINUTES:
        raise ConfigError(f"XBOT_MIN_INTERVAL_MINUTES は {MIN_INTERVAL_FLOOR_MINUTES} 以上にしてください")
    for hour in (limits.quiet_start_hour, limits.quiet_end_hour):
        if not 0 <= hour <= 23:
            raise ConfigError("XBOT_QUIET_START_HOUR / XBOT_QUIET_END_HOUR は 0〜23 で指定してください")
    return limits
