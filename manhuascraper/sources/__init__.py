"""Source registry.

Built-in sources live in this package. Extra sources can be shipped as
separate Python packages that declare an entry point in the
``manhuascraper.sources`` group, so new sites can be added without touching
this repository.
"""

from __future__ import annotations

import logging
from importlib.metadata import entry_points

from .base import (
    ChapterInfo,
    LatestUpdate,
    PageInfo,
    SeriesDetails,
    SeriesStatus,
    SeriesSummary,
    Source,
    SourceError,
    TileLayout,
)

log = logging.getLogger(__name__)

_registry: dict[str, type[Source]] = {}
_loaded = False


def register(cls: type[Source]) -> type[Source]:
    """Class decorator that makes a source available by its ``key``."""
    if cls.key in _registry and _registry[cls.key] is not cls:
        raise ValueError(f"Duplicate source key: {cls.key}")
    _registry[cls.key] = cls
    return cls


def _load() -> None:
    global _loaded
    if _loaded:
        return
    _loaded = True
    # Built-in sources: importing them runs @register.
    from . import (  # noqa: F401
        asurascans, comizy, hentai20, hentara, manga18, mangadex, mangahub, manhwa18com, pornhwareader, webtoons,
    )

    for ep in entry_points(group="manhuascraper.sources"):
        try:
            register(ep.load())
        except Exception:  # a broken plugin must not take the app down
            log.exception("Failed to load source plugin %s", ep.name)


def available() -> dict[str, type[Source]]:
    _load()
    return dict(_registry)


def get(key: str) -> Source:
    sources = available()
    if key not in sources:
        raise KeyError(f"Unknown source '{key}'. Available: {', '.join(sorted(sources))}")
    return sources[key]()


def find_for_url(url: str) -> tuple[Source, str] | None:
    """Return (source, series_id) for a pasted link, if any source recognises it."""
    for cls in available().values():
        src = cls()
        series_id = src.series_id_from_url(url)
        if series_id:
            return src, series_id
        src.close()
    return None


__all__ = [
    "ChapterInfo",
    "LatestUpdate",
    "PageInfo",
    "SeriesDetails",
    "SeriesStatus",
    "SeriesSummary",
    "Source",
    "SourceError",
    "TileLayout",
    "available",
    "find_for_url",
    "get",
    "register",
]
