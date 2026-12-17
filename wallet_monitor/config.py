from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional


class ConfigError(SystemExit):
    def __init__(self, message: str) -> None:
        super().__init__(f"Configuration error: {message}")


@dataclass(frozen=True)
class Settings:
    bot_token: str = field(repr=False)
    etherscan_key: Optional[str] = field(default=None, repr=False)
    tron_key: Optional[str] = field(default=None, repr=False)
    db_path: Path = Path("wallets.db")
    allowed_user_ids: frozenset[int] = frozenset()
    check_interval: int = 300            # seconds between monitoring rounds
    max_wallets_per_user: int = 10
    refresh_cooldown: int = 30           # seconds between /refresh of the same user
    request_timeout: int = 10
    pause_between_wallets: float = 1.0   # keeps free API plans within their rate limits
    log_file: Optional[Path] = None


def _int(env: Mapping[str, str], name: str, default: int, minimum: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a whole number.")
    if value < minimum:
        raise ConfigError(f"{name} must be at least {minimum}.")
    return value


def load_settings(env: Mapping[str, str] = os.environ) -> Settings:
    token = env.get("BOT_TOKEN", "").strip()
    if not token:
        raise ConfigError("BOT_TOKEN is not set. Copy .env.example to .env and fill it in.")
    ids = set()
    for part in env.get("ALLOWED_USER_IDS", "").replace(";", ",").split(","):
        if part.strip():
            try:
                ids.add(int(part))
            except ValueError:
                raise ConfigError("ALLOWED_USER_IDS must be comma-separated numbers.")
    log_file = env.get("LOG_FILE", "").strip()
    return Settings(
        bot_token=token,
        etherscan_key=env.get("ETHERSCAN_API_KEY", "").strip() or None,
        tron_key=env.get("TRONGRID_API_KEY", "").strip() or None,
        db_path=Path(env.get("DB_PATH", "wallets.db")),
        allowed_user_ids=frozenset(ids),
        check_interval=_int(env, "CHECK_INTERVAL_SECONDS", 300, 30),
        max_wallets_per_user=_int(env, "MAX_WALLETS_PER_USER", 10, 1),
        refresh_cooldown=_int(env, "REFRESH_COOLDOWN_SECONDS", 30, 0),
        request_timeout=_int(env, "REQUEST_TIMEOUT_SECONDS", 10, 1),
        pause_between_wallets=float(_int(env, "PAUSE_BETWEEN_WALLETS_MS", 1000, 0)) / 1000,
        log_file=Path(log_file) if log_file else None,
    )
