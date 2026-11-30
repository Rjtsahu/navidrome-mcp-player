"""Configuration and runtime MCP settings for Navidrome MCP Player."""

from __future__ import annotations

import logging
import secrets
from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger(__name__)


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    navidrome_url: str = Field(default="http://127.0.0.1:4533", description="Base URL of Navidrome server")
    navidrome_user: str = Field(default="", description="Navidrome username")
    navidrome_password: str = Field(default="", description="Navidrome password")

    mcp_auth_token: str = Field(default="", description="Bearer token for MCP, API, and Web UI login")
    host: str = Field(default="127.0.0.1", description="Bind host (127.0.0.1 or Tailscale IP)")
    port: int = Field(default=8765, ge=1, le=65535, description="Server port")

    mpv_path: str = Field(default="mpv", description="mpv executable name or path")
    state_file: str = Field(
        default="state.json",
        description="Path to persist queue and track state across restarts (empty to disable)",
    )
    default_volume: int = Field(default=80, ge=0, le=100)
    auto_scrobble: bool = Field(default=True)
    search_limit: int = Field(default=5, ge=1, le=25)
    queue_search_matches: bool = Field(default=True)

    @field_validator("navidrome_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.rstrip("/")

    def resolve_auth_token(self) -> str:
        """Return configured auth token or generate an ephemeral one for this process."""
        if self.mcp_auth_token:
            return self.mcp_auth_token
        ephemeral = secrets.token_urlsafe(32)
        self.mcp_auth_token = ephemeral
        logger.warning(
            "MCP_AUTH_TOKEN is not set; generated an ephemeral token for this session. "
            "Set MCP_AUTH_TOKEN in .env for persistent access."
        )
        return ephemeral


class RuntimeSettings(BaseModel):
    """Mutable MCP-level settings adjustable at runtime via the Web UI."""

    default_volume: int = Field(default=80, ge=0, le=100)
    auto_scrobble: bool = Field(default=True)
    search_limit: int = Field(default=5, ge=1, le=25)
    queue_search_matches: bool = Field(default=True)

    @classmethod
    def from_settings(cls, settings: Settings) -> RuntimeSettings:
        return cls(
            default_volume=settings.default_volume,
            auto_scrobble=settings.auto_scrobble,
            search_limit=settings.search_limit,
            queue_search_matches=settings.queue_search_matches,
        )


class RuntimeSettingsUpdate(BaseModel):
    """Partial update payload for runtime MCP settings."""

    default_volume: int | None = Field(default=None, ge=0, le=100)
    auto_scrobble: bool | None = None
    search_limit: int | None = Field(default=None, ge=1, le=25)
    queue_search_matches: bool | None = None
