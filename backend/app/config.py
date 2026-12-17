from functools import lru_cache
from typing import List

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration loaded from environment variables or local .env."""

    app_name: str = "DevOnboard"
    database_url: str = Field(
        default="sqlite:///./devonboard.db",
        validation_alias=AliasChoices("DATABASE_URL", "POSTGRES_URL"),
    )
    secret_key: str = "dev-secret-key-change-in-production"
    github_token: str = ""
    openrouter_api_key: str = ""
    openrouter_model: str = "openrouter/free"
    debug: bool = False
    cors_origins: str = ""
    rate_limit_generate_max: int = 5
    rate_limit_analyze_max: int = 15
    rate_limit_window_seconds: int = 3600

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        """Normalize legacy postgres:// URLs for SQLAlchemy 2.x compatibility."""
        if not value:
            return "sqlite:///./devonboard.db"
        url = str(value).strip()
        if url.startswith("postgres://"):
            return "postgresql://" + url[len("postgres://"):]
        return url

    def parsed_cors_origins(self) -> List[str]:
        """Return configured CORS origins without wildcard-with-credentials pitfalls."""
        if self.cors_origins.strip():
            return [
                origin.strip().rstrip("/")
                for origin in self.cors_origins.split(",")
                if origin.strip()
            ]
        if self.debug:
            return [
                "http://localhost:5173",
                "http://127.0.0.1:5173",
                "http://localhost:3000",
                "http://127.0.0.1:3000",
            ]
        return []


@lru_cache()
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
