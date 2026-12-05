"""Import list registry (reading lists on other sites, like Sonarr's import lists).

Extra providers can be shipped as packages that declare an entry point in the
``manhuascraper.lists`` group.
"""

from __future__ import annotations

import logging
from importlib.metadata import entry_points

from .base import (
    DEFAULT_STATUSES,
    STATUS_NAMES,
    STATUSES,
    ListEntry,
    ListError,
    ListField,
    ListProvider,
)

log = logging.getLogger(__name__)

_registry: dict[str, type[ListProvider]] = {}
_loaded = False


def register(cls: type[ListProvider]) -> type[ListProvider]:
    _registry[cls.key] = cls
    return cls


def available() -> dict[str, type[ListProvider]]:
    global _loaded
    if not _loaded:
        _loaded = True
        from .anilist import AniList
        from .kitsu import Kitsu
        from .mangadex import MangaDexList
        from .mangaupdates import MangaUpdatesList
        from .myanimelist import MyAnimeList

        for cls in (AniList, MyAnimeList, MangaUpdatesList, Kitsu, MangaDexList):
            register(cls)
        for ep in entry_points(group="manhuascraper.lists"):
            try:
                register(ep.load())
            except Exception:
                log.exception("Failed to load import list plugin %s", ep.name)
    return dict(_registry)


def get(key: str) -> ListProvider:
    reg = available()
    if key not in reg:
        raise KeyError(f"Unknown import list type '{key}'. Available: {', '.join(sorted(reg))}")
    return reg[key]()


__all__ = ["DEFAULT_STATUSES", "STATUSES", "STATUS_NAMES", "ListEntry", "ListError", "ListField", "ListProvider",
           "available", "get", "register"]
