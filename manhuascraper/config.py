"""Settings, read from environment variables (handy for Docker)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


#: Stored paths of series in the latest releases folder start with this (4.4.0).
LATEST_PREFIX = "@latest/"



def stored_path(library_dir: Path, latest_dir: Path | None, rel: str) -> Path:
    """See :meth:`Settings.path`. Without a latest folder such paths fall back to ``_latest`` in the library."""
    if rel.startswith(LATEST_PREFIX):
        return (latest_dir or library_dir / "_latest") / rel[len(LATEST_PREFIX):]
    return library_dir / rel


@dataclass
class Settings:
    data_dir: Path
    library_dir: Path
    indexer: str = "mangaupdates"  # metadata indexer, see manhuascraper.indexers
    #: "forms": the app asks for a login (default). "external": a reverse proxy in
    #: front of the app (Authelia, Authentik ...) already did, so the app asks nothing.
    auth_method: str = "forms"
    #: Second folder for series added from the sites' latest releases (4.4.0), so they stay apart
    #: from the library; a reader app can show it as its own library. None: that feature is off.
    latest_dir: Path | None = None

    def path(self, rel: str) -> Path:
        """A stored folder or file path (relative to the library, or ``@latest/...``) as a real path."""
        return stored_path(self.library_dir, self.latest_dir, rel)

    def rel(self, path: Path) -> str:
        """The stored form of a path inside the library or the latest releases folder."""
        if self.latest_dir is not None:
            try:
                return LATEST_PREFIX + Path(path).relative_to(self.latest_dir).as_posix()
            except ValueError:
                pass
        return str(Path(path).relative_to(self.library_dir))

    def roots(self) -> list[Path]:
        return [self.library_dir] + ([self.latest_dir] if self.latest_dir is not None else [])

    @property
    def db_path(self) -> Path:
        return self.data_dir / "manhuascraper.db"

    @classmethod
    def from_env(cls) -> "Settings":
        data = Path(os.environ.get("MANHUASCRAPER_DATA", "./data")).expanduser()
        library = Path(os.environ.get("MANHUASCRAPER_LIBRARY", str(data / "library"))).expanduser()
        data.mkdir(parents=True, exist_ok=True)
        latest = os.environ.get("MANHUASCRAPER_LATEST", "").strip()
        auth = os.environ.get("MANHUASCRAPER_AUTH", "forms").strip().lower()
        return cls(data_dir=data, library_dir=library,
                   indexer=os.environ.get("MANHUASCRAPER_INDEXER", "mangaupdates"),
                   auth_method="external" if auth == "external" else "forms",
                   latest_dir=Path(latest).expanduser() if latest else None)
