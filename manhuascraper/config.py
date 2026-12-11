"""Settings, read from environment variables (handy for Docker)."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path


#: Stored paths of series in the latest releases folder start with this (4.4.0).
LATEST_PREFIX = "@latest/"

#: Stored paths in an extra root folder (4.7.0) start with ``@root<id>/``; the library itself has none.
_ROOT_RE = re.compile(r"^@root(\d+)/")


def root_prefix(root_id: int) -> str:
    """How stored paths in root folder ``root_id`` start ("" for the library, id 0)."""
    return f"@root{root_id}/" if root_id else ""


def root_of(rel: str | None) -> int:
    """The root folder id of a stored path: 0 for the library (and for the latest folder's ``@latest/``)."""
    m = _ROOT_RE.match(rel or "")
    return int(m.group(1)) if m else 0


def stored_path(library_dir: Path, latest_dir: Path | None, rel: str,
                extra_roots: dict[int, Path] | None = None) -> Path:
    """See :meth:`Settings.path`. Without a latest folder such paths fall back to ``_latest`` in the library.

    A path in a root folder that is gone from the settings falls back to ``_root<id>`` in the library,
    so nothing is ever written outside the folders ManhuaScraper was given.
    """
    if rel.startswith(LATEST_PREFIX):
        return (latest_dir or library_dir / "_latest") / rel[len(LATEST_PREFIX):]
    m = _ROOT_RE.match(rel)
    if m:
        rid = int(m.group(1))
        root = (extra_roots or {}).get(rid) or library_dir / f"_root{rid}"
        return root / rel[m.end():]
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
    #: More folders series can be kept in, by id (4.7.0, Settings › Root folders). Kept in
    #: settings.json and filled in by the Library; this dict is shared with the downloader.
    extra_roots: dict[int, Path] = field(default_factory=dict)

    def path(self, rel: str) -> Path:
        """A stored folder or file path (relative to the library, ``@latest/...`` or ``@root<id>/...``) as a real path."""
        return stored_path(self.library_dir, self.latest_dir, rel, self.extra_roots)

    def rel(self, path: Path) -> str:
        """The stored form of a path inside the library, the latest releases folder or a root folder."""
        path = Path(path)
        # the innermost folder wins, should one ever sit inside another
        tried: list[tuple[str, Path]] = [(root_prefix(i), r) for i, r in self.extra_roots.items()]
        if self.latest_dir is not None:
            tried.append((LATEST_PREFIX, self.latest_dir))
        for prefix, root in sorted(tried, key=lambda t: len(str(t[1])), reverse=True):
            try:
                return prefix + path.relative_to(root).as_posix()
            except ValueError:
                pass
        return str(path.relative_to(self.library_dir))

    def roots(self) -> list[Path]:
        return ([self.library_dir] + ([self.latest_dir] if self.latest_dir is not None else [])
                + list(self.extra_roots.values()))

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
