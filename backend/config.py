from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FOLIA_", env_file=".env", extra="ignore")

    data_dir: Path = Path(__file__).resolve().parent.parent / ".folia"
    host: str = "127.0.0.1"
    port: int = 8765
    embedding_dim: int = 384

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
