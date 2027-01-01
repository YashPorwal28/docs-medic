from pathlib import Path
from typing import Literal, Self

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from the environment. Which tokens a process needs depends on the service it runs."""

    model_config = SettingsConfigDict(
        # A validation error would otherwise print the values it was given, keys included.
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True,
    )

    openai_api_key: SecretStr | None = None
    llm_cheap_model: str | None = None
    llm_strong_model: str | None = None
    embedding_model: str | None = None

    database_url: SecretStr | None = None
    app_token: SecretStr | None = None
    runner_token: SecretStr | None = None
    runner_url: str = "http://runner:8300"
    tools_url: str = "http://tools:8200/mcp"
    tools_token: SecretStr | None = None
    api_host: str = "127.0.0.1"
    api_port: int = 8102
    # Host names requests may use, on any port. "api" is the compose service name.
    api_allowed_hosts: list[str] = ["127.0.0.1", "localhost", "api"]
    tools_host: str = "127.0.0.1"
    tools_port: int = 8200

    max_cost_usd: float = 0.5
    max_tokens_per_run: int = 400_000
    max_concurrent_runs: int = 2
    benchmark_dir: Path = Path("benchmark")

    @property
    def provider(self) -> Literal["openai", "scripted"]:
        return "openai" if self.openai_api_key else "scripted"

    @model_validator(mode="after")
    def models_named_when_key_set(self) -> Self:
        if self.openai_api_key and not (self.llm_cheap_model and self.llm_strong_model):
            raise ValueError("with OPENAI_API_KEY, set LLM_CHEAP_MODEL and LLM_STRONG_MODEL too")
        return self
