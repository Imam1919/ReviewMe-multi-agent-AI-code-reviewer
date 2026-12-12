"""Server settings, read from environment variables (and .env for local development)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from ..config import load_dotenv


def normalize_database_url(url: str) -> str:
    """Hosting providers hand out 'postgres://...' URLs; SQLAlchemy async needs a driver name."""
    if url.startswith("postgres://"):
        return "postgresql+asyncpg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + url[len("postgresql://") :]
    return url


def redact_url(url: str) -> str:
    """Hide the password in a database/redis URL before printing or logging it."""
    try:
        from sqlalchemy.engine import make_url

        return make_url(url).render_as_string(hide_password=True)
    except Exception:  # noqa: BLE001 - not a URL SQLAlchemy understands; hide it all
        return url.split("@")[-1] if "@" in url else url


def _int_env(name: str, default: int) -> int:
    value = os.getenv(name, "").strip()
    if not value:
        return default
    try:
        return int(value)
    except ValueError:
        raise ValueError(f"{name} must be a whole number of bytes, got {value!r}") from None


@dataclass
class ServerSettings:
    github_app_id: str | None = None
    github_private_key: str | None = None
    webhook_secret: str | None = None
    database_url: str = "sqlite+aiosqlite:///./reviewbot.db"
    redis_url: str = "redis://localhost:6379"
    queue_backend: str = "inline"  # "inline" (no Redis, dev only) or "arq" (Redis)
    max_diff_bytes: int = 500_000
    auto_create_tables: bool = False

    @classmethod
    def from_env(cls) -> ServerSettings:
        load_dotenv()
        key = os.getenv("GITHUB_APP_PRIVATE_KEY") or None
        key_path = os.getenv("GITHUB_APP_PRIVATE_KEY_PATH") or None
        if not key and key_path and Path(key_path).is_file():
            key = Path(key_path).read_text()
        if key:
            # Allows pasting the key into one env var with literal "\n"s (common on hosts)
            key = key.replace("\\n", "\n")
        return cls(
            github_app_id=os.getenv("GITHUB_APP_ID") or None,
            github_private_key=key,
            webhook_secret=os.getenv("GITHUB_WEBHOOK_SECRET") or None,
            database_url=normalize_database_url(
                os.getenv("DATABASE_URL", "sqlite+aiosqlite:///./reviewbot.db")
            ),
            redis_url=os.getenv("REDIS_URL", "redis://localhost:6379"),
            queue_backend=os.getenv("QUEUE_BACKEND", "inline").lower(),
            max_diff_bytes=_int_env("MAX_DIFF_BYTES", 500_000),
            auto_create_tables=os.getenv("AUTO_CREATE_TABLES", "false").lower() in ("1", "true"),
        )

    def missing_app_settings(self) -> list[str]:
        missing = []
        if not self.github_app_id:
            missing.append("GITHUB_APP_ID")
        if not self.github_private_key:
            missing.append("GITHUB_APP_PRIVATE_KEY_PATH (or GITHUB_APP_PRIVATE_KEY)")
        if not self.webhook_secret:
            missing.append("GITHUB_WEBHOOK_SECRET")
        return missing
