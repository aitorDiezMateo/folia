from __future__ import annotations

import os
import sys
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_data_dir() -> Path:
    if getattr(sys, "frozen", False):
        if sys.platform == "win32":
            base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local"))
            return base / "Folia"
        if sys.platform == "darwin":
            return Path.home() / "Library" / "Application Support" / "Folia"
        base = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
        return base / "folia"
    return Path(__file__).resolve().parent.parent / ".folia"


def install_dir() -> Path:
    """The packaged app's folder: it holds the window, the bridge, the model and ``sidecar/``."""
    folder = Path(sys.executable).resolve().parent
    return folder.parent if folder.name == "sidecar" else folder


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FOLIA_", env_file=".env", extra="ignore")

    data_dir: Path = Field(default_factory=_default_data_dir)
    host: str = "127.0.0.1"
    port: int = 8765
    #: Extra host names Folia answers to, comma separated (behind a reverse proxy, for example).
    allowed_hosts: str = ""

    @property
    def db_path(self) -> Path:
        return self.data_dir / "folia.db"

    @property
    def papers_dir(self) -> Path:
        return self.data_dir / "papers"

    @property
    def bib_dir(self) -> Path:
        return self.data_dir / "bib"

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.papers_dir.mkdir(parents=True, exist_ok=True)
        self.bib_dir.mkdir(parents=True, exist_ok=True)


settings = Settings()
