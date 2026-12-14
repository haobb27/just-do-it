from functools import lru_cache
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, HttpUrl, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


class DossierEvidenceGrant(BaseModel):
    terms_url: HttpUrl
    basis: str = Field(min_length=10, max_length=1000)
    local_model_analysis: Literal[True]
    internal_excerpt_display: Literal[True]
    chinese_derivation: Literal[True]
    include_title: bool = False


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(ROOT / ".env", ROOT / ".env.access"), env_file_encoding="utf-8", extra="ignore"
    )

    database_url: str = "postgresql+psycopg://futurelens:futurelens@127.0.0.1:5432/futurelens"
    llm_provider: Literal["disabled", "openai-compatible", "qoder-sdk", "local-llama"] = "disabled"
    qoder_access_token: SecretStr = SecretStr("")
    catalog_analysis_enabled: bool = False
    dossier_analysis_enabled: bool = False
    dossier_evidence_grants: dict[UUID, DossierEvidenceGrant] = Field(default_factory=dict)
    llm_base_url: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = ""
    llm_timeout_seconds: float = Field(default=120, ge=1, le=240)
    llm_max_tokens: int = Field(default=16384, ge=500, le=32000)
    llm_max_calls: int = Field(default=0, ge=0, le=1_000_000)
    local_translation_dir: Path | None = None
    feed_timeout_seconds: float = Field(default=20, ge=1, le=60)
    feed_max_bytes: int = Field(default=4_000_000, ge=1000, le=10_000_000)
    feed_max_items: int = Field(default=30, ge=1, le=100)
    allow_demo: bool = True
    allowed_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]
    log_level: str = "INFO"
    outbound_proxy: HttpUrl | None = None
    demo_access_username: str = ""
    demo_access_password: SecretStr = SecretStr("")
    demo_allowed_hosts: list[str] = ["localhost", "127.0.0.1", "[::1]"]
    team_admin_key: SecretStr = SecretStr("")
    team_key_file: Path | None = ROOT / ".local" / "team_admin.json"
    auto_sync_interval_minutes: int = Field(default=30, ge=0, le=1440)

    @property
    def demo_access_configured(self) -> bool:
        return bool(
            self.demo_access_username
            and ":" not in self.demo_access_username
            and len(self.demo_access_password.get_secret_value()) >= 32
        )

    @model_validator(mode="after")
    def validate_database(self):
        if not self.database_url.startswith("postgresql+psycopg://"):
            raise ValueError("FutureLens requires a PostgreSQL psycopg connection URL")
        return self

    @property
    def llm_configured(self) -> bool:
        if self.llm_provider == "local-llama":
            from urllib.parse import urlsplit
            url = urlsplit(self.llm_base_url)
            return bool(self.llm_model and url.scheme == "http" and url.hostname == "127.0.0.1"
                        and not (url.username or url.password or url.query or url.fragment))
        if self.llm_provider == "qoder-sdk":
            return bool(self.qoder_access_token.get_secret_value() and self.llm_model)
        return self.llm_provider == "openai-compatible" and bool(
            self.llm_base_url and self.llm_api_key.get_secret_value() and self.llm_model
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
