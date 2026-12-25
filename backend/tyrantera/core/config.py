from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TYR_", env_file=".env", extra="ignore")

    environment: Literal["development", "test", "production"] = "development"
    database_url: str = "postgresql+psycopg://tyrantera:tyrantera@localhost:15432/tyrantera"
    # Browser origins allowed to make state-changing requests with a session cookie.
    allowed_origins: list[str] = ["http://localhost:5173", "http://localhost:8000"]
    cookie_secure: bool = False
    session_ttl_hours: int = Field(default=24 * 7, ge=1)
    allow_signup: bool = True
    max_request_bytes: int = Field(default=1_000_000, ge=1_000)
    login_max_failures: int = Field(default=8, ge=1)
    login_window_minutes: int = Field(default=15, ge=1)
    # Where Ollama listens, for running local models. Empty turns it off.
    ollama_url: str = "http://127.0.0.1:11434"
    max_concurrent_runs: int = Field(default=4, ge=1, description="Per workspace, per process.")
    # `host:port` pairs on a private network that tools may call. Others there are refused.
    tool_private_hosts: list[str] = []
    # Built frontend to serve from the same origin. Unset when Vite serves it.
    static_dir: Path | None = None
    log_level: str = "INFO"

    @model_validator(mode="after")
    def _production_is_secure(self) -> Self:
        if self.environment == "production" and not self.cookie_secure:
            raise ValueError("TYR_COOKIE_SECURE must be true in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
