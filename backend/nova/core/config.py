"""Central configuration for NOVA.

Every secret and environment-specific value is read from the environment.
Nothing sensitive is ever hardcoded here.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_ROOT.parent

SUPPORTED_LANGUAGES = ("en", "uz", "ru", "tr")
Language = Literal["en", "uz", "ru", "tr"]


class Settings(BaseSettings):
    """Runtime configuration.

    Reads from environment variables, falling back to `.env` at the repo root.
    """

    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", BACKEND_ROOT / ".env"),
        env_file_encoding="utf-8",
        env_prefix="NOVA_",
        extra="ignore",
    )

    # ---- Application -------------------------------------------------
    env: Literal["local", "dev", "prod"] = "local"
    app_name: str = "NOVA"
    api_prefix: str = "/api"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Signing key for confirmation tokens and session cookies.
    # MUST be overridden in any non-local deployment.
    secret_key: str = Field(default="nova-local-development-key-change-me")

    # ---- Storage -----------------------------------------------------
    # "sqlite" for local/demo, "dynamodb" for AWS deployment.
    storage_backend: Literal["sqlite", "dynamodb"] = "sqlite"
    sqlite_path: str = str(PROJECT_ROOT / "data" / "nova.db")
    dynamodb_table: str = "nova-core"

    # ---- AWS / Bedrock ------------------------------------------------
    aws_region: str = "us-east-1"

    # Where NOVA's reasoning comes from.
    #   "bedrock" — Amazon Bedrock via the Strands SDK. The real product.
    #   "local"   — a deterministic rule-based reasoner behind the same Strands
    #               Model interface. For tests, offline work, and as a labelled
    #               fallback when the Bedrock daily token quota is exhausted.
    #   "auto"    — try Bedrock, fall back to local and say so in the UI.
    # Never silently substituted: the active engine is reported by /api/health
    # and shown in the interface.
    model_provider: Literal["bedrock", "local", "auto"] = "auto"

    # Reasoning model: used by analyst / detector / prioritizer / chat.
    bedrock_model_id: str = "us.amazon.nova-pro-v1:0"
    # Fast model: used for high-volume, low-stakes classification passes.
    bedrock_fast_model_id: str = "global.amazon.nova-2-lite-v1:0"

    bedrock_max_tokens: int = 2048
    bedrock_temperature: float = 0.2
    bedrock_read_timeout: int = 90
    bedrock_connect_timeout: int = 15
    bedrock_max_retries: int = 4

    # Optional Bedrock Guardrail applied to every agent call.
    bedrock_guardrail_id: str | None = None
    bedrock_guardrail_version: str | None = None

    # Optional AgentCore Memory resource for cross-session long-term memory.
    agentcore_memory_id: str | None = None

    # ---- Observability -------------------------------------------------
    log_level: str = "INFO"
    log_format: Literal["text", "json"] = "text"
    # Emit agent metrics to CloudWatch (namespace below). Off by default locally.
    cloudwatch_metrics: bool = False
    cloudwatch_namespace: str = "NOVA/Agent"
    # OTEL export to AgentCore Observability / any collector.
    otel_enabled: bool = False

    # ---- Integrations ---------------------------------------------------
    google_client_id: str | None = None
    google_client_secret: str | None = None
    google_redirect_uri: str = "http://127.0.0.1:8000/api/integrations/google/callback"
    # Path to the client_secret_*.json Google Cloud Console downloads. Read at
    # runtime and never copied into an image or a commit.
    google_client_file: str | None = None
    # Secrets Manager id holding the Google OAuth client JSON (preferred in AWS).
    google_oauth_secret_id: str | None = None

    # ---- Agent behaviour --------------------------------------------------
    # Score at or above which NOVA interrupts the user.
    attention_threshold: int = 60
    # Max messages processed per pulse (protects cost + latency).
    pulse_batch_size: int = 25
    # Seconds between autonomous background pulses. 0 disables the scheduler.
    pulse_interval_seconds: int = 900
    # Retain extracted signals only; never persist full raw email bodies.
    store_raw_content: bool = False

    default_language: Language = "en"

    @field_validator("secret_key")
    @classmethod
    def _warn_default_secret(cls, v: str) -> str:
        return v

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def is_production(self) -> bool:
        return self.env == "prod"

    @property
    def google_oauth_configured(self) -> bool:
        """True when a client can be obtained from any of the three sources."""
        if self.google_client_id and self.google_client_secret:
            return True
        if self.google_client_file and Path(self.google_client_file).is_file():
            return True
        return bool(self.google_oauth_secret_id)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    settings = Settings()
    Path(settings.sqlite_path).parent.mkdir(parents=True, exist_ok=True)
    return settings


def reset_settings_cache() -> None:
    """Used by tests that mutate the environment."""
    get_settings.cache_clear()
    os.environ.pop("_NOVA_SETTINGS_CACHE", None)
