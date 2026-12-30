"""Application configuration loaded via pydantic-settings."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

try:
    from dotenv import load_dotenv as _load_dotenv

    _load_dotenv(override=False)
except Exception:
    pass


class Settings(BaseSettings):
    """Canonical runtime settings for the FreeCAD multi-agent orchestrator."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    FREECAD_MCP_HOST: str = Field(default="127.0.0.1")
    FREECAD_MCP_PORT: int = Field(default=9875, ge=1, le=65535)
    FREECAD_MCP_TIMEOUT_S: int = Field(default=60, ge=1)
    FREECAD_FLATPAK_APP_ID: str = Field(default="org.freecad.FreeCAD")
    RUNS_ROOT: Path = Field(default=Path("runs"))
    CHECKPOINT_DB: Path = Field(default=Path("runs/checkpoints.sqlite"))
    MEMORY_DB: Path = Field(default=Path("runs/memory.sqlite"))
    DEFAULT_MAX_RETRIES: int = Field(default=3, ge=0)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return a cached Settings instance."""
    return Settings()


settings = get_settings()
