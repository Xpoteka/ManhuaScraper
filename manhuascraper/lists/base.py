"""The plugin interface for import lists.

An import list is a reading list kept on another site (AniList, MyAnimeList,
MangaUpdates ...). ManhuaScraper reads it on a schedule, finds each entry on
the metadata indexer and adds it to the library, like Sonarr's import lists.

A provider only *reads* a list: it turns the site's answer into
:class:`ListEntry` objects. Matching and adding is done by
:mod:`manhuascraper.importlists`, the same for every provider.

Providers never ask for a password. They read public lists by user name or
list link, or use an API key the user creates on that site.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Any

from ..sources.http import HttpClient, HttpError

#: Reading states every provider maps its own states onto.
READING = "reading"
PLANNING = "planning"
COMPLETED = "completed"
PAUSED = "paused"
DROPPED = "dropped"
STATUSES = [READING, PLANNING, COMPLETED, PAUSED, DROPPED]
STATUS_NAMES = {READING: "Reading", PLANNING: "Plan to read", COMPLETED: "Completed", PAUSED: "Paused",
                DROPPED: "Dropped"}
#: Imported unless the user changes it.
DEFAULT_STATUSES = [READING, PLANNING, COMPLETED, PAUSED]

#: Formats that are not comics; entries of these kinds are never imported.
NOVEL_KINDS = ("novel", "light novel", "light_novel", "web novel")


class ListError(Exception):
    """The list could not be read (wrong user name, private list, site down ...)."""


@dataclass
class ListField:
    """A setting the user fills in when adding a list (shown in the UI)."""

    name: str
    label: str
    help: str = ""
    placeholder: str = ""
    required: bool = True


@dataclass
class ListEntry:
    """One series on a list."""

    #: Id of the series on the list's site; stable between syncs.
    external_id: str
    title: str
    alt_titles: list[str] = field(default_factory=list)
    #: One of :data:`STATUSES`, or ``None`` when the list has no reading states (always imported).
    status: str | None = None
    #: Manga, Manhwa, Manhua, One-shot, Novel ... as the site names it.
    kind: str | None = None
    url: str | None = None
    cover_url: str | None = None
    #: Ids on metadata indexers when the site knows them, e.g. ``{"mangaupdates": "123", "mangadex": "uuid"}``.
    #: A known id is used as is instead of matching by title.
    ids: dict[str, str] = field(default_factory=dict)

    @property
    def is_novel(self) -> bool:
        return (self.kind or "").strip().lower() in NOVEL_KINDS


class ListProvider(abc.ABC):
    key: str
    name: str
    base_url: str
    description: str = ""
    fields: list[ListField] = []
    rate_limit: float = 1.0
    #: True when entries carry reading states (the UI then offers the status filter).
    has_statuses: bool = True

    def __init__(self, http: HttpClient | None = None) -> None:
        self.http = http or HttpClient(rate_limit=self.rate_limit)

    @abc.abstractmethod
    def fetch(self, settings: dict[str, Any]) -> list[ListEntry]:
        """Read the whole list. Raise :class:`ListError` with a helpful message when that is not possible."""

    def describe(self, settings: dict[str, Any]) -> str:
        """Short text for the UI, such as "AniList user Kenny"."""
        first = next((str(settings.get(f.name) or "") for f in self.fields if settings.get(f.name)), "")
        return f"{self.name} {first}".strip()

    def check_settings(self, settings: dict[str, Any]) -> dict[str, str]:
        """Clean up and validate settings. Returns only known fields; raises ValueError when one is missing."""
        out = {}
        for f in self.fields:
            value = str(settings.get(f.name) or "").strip()
            if f.required and not value:
                raise ValueError(f"{f.label} is required")
            if value:
                out[f.name] = value
        return out

    def _json(self, method: str, url: str, what: str, **kw: Any) -> Any:
        """Request JSON, turning HTTP errors into a readable :class:`ListError`."""
        try:
            resp = self.http.request(method, url, **kw)
        except HttpError as exc:
            if exc.status == 404:
                raise ListError(f"{self.name} does not know {what}") from exc
            if exc.blocked:
                raise ListError(f"{self.name} is blocking us for now (bot protection); try again later") from exc
            if exc.status in (401, 403):
                raise ListError(f"{self.name} refused to show {what} (is it private?)") from exc
            raise ListError(f"{self.name} could not be reached: {exc}") from exc
        try:
            return resp.json()
        except Exception as exc:
            raise ListError(f"{self.name} answered with something that is not JSON") from exc

    def close(self) -> None:
        self.http.close()


def dedupe(values: list[str | None], skip: str | None = None) -> list[str]:
    """Non-empty values, once each, in order, without ``skip``."""
    return [v for v in dict.fromkeys(v.strip() for v in values if v and v.strip()) if v != skip]
