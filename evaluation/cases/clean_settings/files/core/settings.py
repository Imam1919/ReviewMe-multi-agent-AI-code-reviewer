"""Application settings, read once at startup from environment variables."""

import logging
import os
from dataclasses import dataclass

log = logging.getLogger(__name__)


def _int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        raise SystemExit(f"{name} must be a whole number, got {raw!r}") from None


@dataclass(frozen=True)
class Settings:
    database_url: str
    api_base_url: str
    request_timeout: int
    page_size: int

    @classmethod
    def from_env(cls) -> "Settings":
        settings = cls(
            database_url=os.getenv("DATABASE_URL", "sqlite:///./local.db"),
            api_base_url=os.getenv("API_BASE_URL", "https://api.example.com").rstrip("/"),
            request_timeout=_int("REQUEST_TIMEOUT", 10),
            page_size=_int("PAGE_SIZE", 50),
        )
        log.info("Loaded settings for %s", settings.api_base_url)
        return settings
