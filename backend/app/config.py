"""Runtime configuration, read from environment variables prefixed with ``AMY_``."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="AMY_", env_file=".env", extra="ignore")

    data_dir: Path = Path("/data")

    api_key: str | None = None
    hub_secret: str | None = None

    ai_url: str | None = None
    ai_key: str | None = None

    docs_url: str | None = None
    docs_key: str | None = None
    sheets_url: str | None = None
    sheets_key: str | None = None
    slides_url: str | None = None
    slides_key: str | None = None
    tasks_url: str | None = None
    tasks_key: str | None = None
    directory_url: str | None = None
    directory_key: str | None = None
    calendar_url: str | None = None
    calendar_key: str | None = None
    games_url: str | None = None
    games_key: str | None = None

    analyze_minutes: float = 30
    analyze_per_round: int = 10

    static_dir: Path = Path("/app/static")

    def directory(self) -> tuple[str, str] | None:
        """Directory, where contact details live (AMY-195), if it's connected."""
        if self.directory_url and self.directory_key:
            return self.directory_url.rstrip("/"), self.directory_key
        return None

    def context_apps(self) -> dict[str, tuple[str, str]]:
        """Apps that describe a person's world through ``/api/brain/context``: (url, key)."""
        out = {}
        for app in ("calendar", "games"):
            url, key = getattr(self, f"{app}_url"), getattr(self, f"{app}_key")
            if url and key:
                out[app] = (url.rstrip("/"), key)
        return out

    def sources(self) -> dict[str, tuple[str, str]]:
        """The apps Brain reads, by id: (url, key)."""
        out = {}
        for app in ("docs", "sheets", "slides", "tasks"):
            url, key = getattr(self, f"{app}_url"), getattr(self, f"{app}_key")
            if url and key:
                out[app] = (url.rstrip("/"), key)
        return out


@lru_cache
def get_settings() -> Settings:
    return Settings()
