"""18+ content: which series count as adult, and hiding them when the user wants.

A series is adult when its indexer says so: MangaUpdates through the
"Adult", "Hentai" or "Smut" genres, MangaDex through the "erotica" or
"pornographic" content rating. Series without an indexer use the genres of
their download site. The user can override this per series.

The global "Show 18+ content" setting (``AppSettings.show_adult``) hides
adult series everywhere in the UI and API: library, search results, covers,
calendar, queue, wanted, history and the 18+ download sites. Hiding is only
about what is shown; monitoring and downloads keep running.
"""

from __future__ import annotations

from typing import Iterable

#: Genres (lower case) that make a series adult. "Mature" and "Ecchi" alone do not.
ADULT_GENRES = frozenset({"adult", "hentai", "smut", "pornographic", "erotica", "18+", "r18", "r-18"})

#: MangaDex content ratings that count as adult.
ADULT_RATINGS = frozenset({"erotica", "pornographic"})


def adult_genres(genres: Iterable[str] | None) -> bool:
    return any((g or "").strip().lower() in ADULT_GENRES for g in genres or [])


def is_adult(genres: Iterable[str] | None = None, flag: bool | None = None) -> bool:
    """Adult when the indexer or site said so, or a genre says so."""
    return bool(flag) or adult_genres(genres)
