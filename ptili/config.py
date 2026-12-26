"""Application settings, read from the environment (prefix ``PTILI_``) or a ``.env`` file."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT_DIR = Path(__file__).resolve().parent.parent
PACKAGE_DIR = Path(__file__).resolve().parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="PTILI_", env_file=".env", extra="ignore")

    database_url: str = f"sqlite:///{ROOT_DIR / 'data' / 'ptili.db'}"
    content_dir: Path = ROOT_DIR / "content"
    host: str = "127.0.0.1"
    port: int = 8006
    # More host names to answer to, separated by commas ("*" for any).
    allowed_hosts: str = ""
    # Questions per study session.
    session_size: int = 20


@lru_cache
def get_settings() -> Settings:
    return Settings()
