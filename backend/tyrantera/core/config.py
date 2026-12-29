import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal, Self

from fastapi import Depends
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from tyrantera.core.vault import LocalVault, Vault, decode_key

_ORIGIN = re.compile(r"https?://(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::[0-9]{1,5})?")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="TYR_",
        env_file=".env",
        extra="ignore",
        # A mistake in a setting must not print the database password or a key.
        hide_input_in_errors=True,
    )

    environment: Literal["development", "test", "production"] = "development"
    database_url: str = "postgresql+psycopg://tyrantera:tyrantera@localhost:15432/tyrantera"
    # Browser origins allowed to make state-changing requests with a session cookie.
    allowed_origins: list[str] = ["http://localhost:5173", "http://localhost:8000"]
    # Where people open the Studio, for links in messages. Unset means the first allowed origin.
    public_url: str = ""
    cookie_secure: bool = False
    session_ttl_hours: int = Field(default=24 * 7, ge=1)
    allow_signup: bool = True
    max_request_bytes: int = Field(default=1_000_000, ge=1_000)
    login_max_failures: int = Field(default=8, ge=1)
    login_window_minutes: int = Field(default=15, ge=1)
    # Where Ollama listens, for running local models. Empty turns it off.
    ollama_url: str = "http://127.0.0.1:11434"
    # Where Claude models are called. Empty turns them off.
    anthropic_url: str = "https://api.anthropic.com"
    # Where OpenAI's models are called. Empty turns them off.
    openai_url: str = "https://api.openai.com/v1"
    # Where Gemini models are called. Empty turns them off.
    gemini_url: str = "https://generativelanguage.googleapis.com"
    max_concurrent_runs: int = Field(default=4, ge=1, description="Per workspace, per process.")
    max_concurrent_evaluations: int = Field(default=4, ge=1, description="Per process.")
    max_background_runs: int = Field(
        default=16, ge=1, description="Taken from the queue at once, per process."
    )
    max_waiting_runs: int = Field(default=1_000, ge=1, description="In the queue, per workspace.")
    # After this many failures in a row, a model is not called for a while. A run tries three times
    # unless its harness says otherwise, so one run alone does not get there.
    circuit_failures: int = Field(default=5, ge=1, description="Per workspace, per process.")
    circuit_open_seconds: float = Field(default=30, gt=0, le=3_600, allow_inf_nan=False)
    # `host:port` pairs on a private network that tools and review webhooks may call. Others there
    # are refused.
    tool_private_hosts: list[str] = []
    # The same for model servers whose address is in a harness, which may then also use http.
    model_private_hosts: list[str] = []
    # Encrypts stored API keys and webhooks. Unset means none can be stored.
    secret_key: SecretStr | None = None
    # Earlier keys, which can still open what they encrypted.
    old_secret_keys: list[SecretStr] = []
    # Built frontend to serve from the same origin. Unset when Vite serves it.
    static_dir: Path | None = None
    log_level: str = "INFO"

    @field_validator("public_url")
    @classmethod
    def _public_url_is_an_origin(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if value and not _ORIGIN.fullmatch(value):
            raise ValueError("write only the start of the address, such as https://studio.example")
        return value

    @field_validator("secret_key")
    @classmethod
    def _secret_key_is_a_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None or not value.get_secret_value().strip():
            return None
        decode_key(value.get_secret_value())
        return value

    @field_validator("old_secret_keys")
    @classmethod
    def _old_keys_are_keys(cls, values: list[SecretStr]) -> list[SecretStr]:
        for value in values:
            decode_key(value.get_secret_value())
        return values

    @model_validator(mode="after")
    def _production_is_secure(self) -> Self:
        if self.environment == "production" and not self.cookie_secure:
            raise ValueError("TYR_COOKIE_SECURE must be true in production")
        return self

    def studio_url(self) -> str:
        """Where links in messages lead. Never taken from a request, which anyone can word."""
        first = next(iter(self.allowed_origins), "")
        return self.public_url or (first if _ORIGIN.fullmatch(first) else "http://localhost:8000")

    def make_vault(self) -> Vault | None:
        if self.secret_key is None:
            return None
        keys = [self.secret_key, *self.old_secret_keys]
        return LocalVault([decode_key(k.get_secret_value()) for k in keys])


@lru_cache
def get_settings() -> Settings:
    return Settings()


SettingsDep = Annotated[Settings, Depends(get_settings)]
