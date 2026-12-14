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


def engine_options(url: str) -> tuple[str, dict]:
    """Make hosted-Postgres URLs work with asyncpg. Returns (url, connect_args).

    Neon (and others) hand out URLs ending in ?sslmode=require&channel_binding=require.
    asyncpg rejects both as unknown keyword arguments, so they're removed here and TLS is
    turned on the asyncpg way - with full certificate checking, which is stricter than
    sslmode=require. Pooled hosts (PgBouncer, e.g. "-pooler" in a Neon hostname) can't
    use prepared-statement caches, so those are switched off.
    """
    if not url.startswith("postgresql+asyncpg://"):
        return url, {}
    import ssl

    from sqlalchemy.engine import make_url

    u = make_url(url)
    query = dict(u.query)
    sslmode = str(query.pop("sslmode", "") or "").lower()
    query.pop("channel_binding", None)
    connect_args: dict = {}
    if sslmode and sslmode not in ("disable", "allow", "prefer"):
        connect_args["ssl"] = ssl.create_default_context()
    if "-pooler" in (u.host or ""):
        connect_args["statement_cache_size"] = 0
        query["prepared_statement_cache_size"] = "0"
    return u.set(query=query).render_as_string(hide_password=False), connect_args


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
    # Dashboard (Phase 2)
    github_client_id: str | None = None
    github_client_secret: str | None = None
    session_secret: str | None = None
    public_url: str = "http://localhost:8000"  # where GitHub sends people back after login
    auth_mode: str = "github"  # "github" (Sign in with GitHub) or "dev" (no login, local only)
    dashboard_dir: str = "dashboard/dist"
    after_login_url: str = "/"  # e.g. http://localhost:5173/ while running the Vite dev server
    github_web_url: str = "https://github.com"
    # Look for missed pull requests / unfinished reviews at startup (see catchup.py)
    catch_up_on_startup: bool = False

    @property
    def secure_cookies(self) -> bool:
        return self.public_url.startswith("https://")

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
            github_client_id=os.getenv("GITHUB_CLIENT_ID") or None,
            github_client_secret=os.getenv("GITHUB_CLIENT_SECRET") or None,
            session_secret=os.getenv("SESSION_SECRET") or None,
            public_url=(os.getenv("PUBLIC_URL") or "http://localhost:8000").rstrip("/"),
            auth_mode=(os.getenv("AUTH_MODE") or "github").lower(),
            dashboard_dir=os.getenv("DASHBOARD_DIR") or "dashboard/dist",
            after_login_url=os.getenv("AFTER_LOGIN_URL") or "/",
            github_web_url=(os.getenv("GITHUB_WEB_URL") or "https://github.com").rstrip("/"),
            catch_up_on_startup=os.getenv("CATCH_UP_ON_STARTUP", "true").lower() in ("1", "true"),
        )

    def missing_dashboard_settings(self) -> list[str]:
        """What's needed for 'Sign in with GitHub'. Dev mode only needs a session secret."""
        missing = [] if self.session_secret else ["SESSION_SECRET"]
        if self.auth_mode == "github":
            if not self.github_client_id:
                missing.append("GITHUB_CLIENT_ID")
            if not self.github_client_secret:
                missing.append("GITHUB_CLIENT_SECRET")
        return missing

    def missing_app_settings(self) -> list[str]:
        missing = []
        if not self.github_app_id:
            missing.append("GITHUB_APP_ID")
        if not self.github_private_key:
            missing.append("GITHUB_APP_PRIVATE_KEY_PATH (or GITHUB_APP_PRIVATE_KEY)")
        if not self.webhook_secret:
            missing.append("GITHUB_WEBHOOK_SECRET")
        return missing
