"""Indexer registry (metadata providers, like TVDB for Sonarr).

Built in: MangaUpdates (the main one), MangaDex (for series MangaUpdates does
not list) and PornhwaDB (18+ manhwa, with the user's own API key).

Extra indexers can be shipped as packages that declare an entry point in the
``manhuascraper.indexers`` group.
"""

from __future__ import annotations

import logging
from importlib.metadata import entry_points

from .base import Indexer, IndexerSeries, IndexerSummary

log = logging.getLogger(__name__)

DEFAULT = "mangaupdates"
#: Tried, in this order, for series the main indexer does not list. PornhwaDB
#: (18+ series only) joins in once the user has added an API key for it.
DEFAULT_FALLBACKS = ["mangadex", "pornhwadb"]
_registry: dict[str, type[Indexer]] = {}
_loaded = False


def register(cls: type[Indexer]) -> type[Indexer]:
    _registry[cls.key] = cls
    return cls


def available() -> dict[str, type[Indexer]]:
    global _loaded
    if not _loaded:
        _loaded = True
        from .mangadex import MangaDex
        from .mangaupdates import MangaUpdates
        from .pornhwadb import PornhwaDB

        register(MangaUpdates)
        register(MangaDex)
        register(PornhwaDB)
        for ep in entry_points(group="manhuascraper.indexers"):
            try:
                register(ep.load())
            except Exception:
                log.exception("Failed to load indexer plugin %s", ep.name)
    return dict(_registry)


def get(key: str = DEFAULT) -> Indexer:
    reg = available()
    if key not in reg:
        raise KeyError(f"Unknown indexer '{key}'. Available: {', '.join(sorted(reg))}")
    return reg[key]()


__all__ = ["DEFAULT", "DEFAULT_FALLBACKS", "Indexer", "IndexerSeries", "IndexerSummary", "available", "get", "register"]
