"""Settings, read from environment variables (handy for Docker)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Settings:
    data_dir: Path
    library_dir: Path
    indexer: str = "mangaupdates"  # metadata indexer, see manhuascraper.indexers
    #: "forms": the app asks for a login (default). "external": a reverse proxy in
    #: front of the app (Authelia, Authentik ...) already did, so the app asks nothing.
    auth_method: str = "forms"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "manhuascraper.db"

    @classmethod
    def from_env(cls) -> "Settings":
        data = Path(os.environ.get("MANHUASCRAPER_DATA", "./data")).expanduser()
        library = Path(os.environ.get("MANHUASCRAPER_LIBRARY", str(data / "library"))).expanduser()
        data.mkdir(parents=True, exist_ok=True)
        auth = os.environ.get("MANHUASCRAPER_AUTH", "forms").strip().lower()
        return cls(data_dir=data, library_dir=library,
                   indexer=os.environ.get("MANHUASCRAPER_INDEXER", "mangaupdates"),
                   auth_method="external" if auth == "external" else "forms")
