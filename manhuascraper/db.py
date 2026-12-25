"""Database models (SQLite through SQLAlchemy)."""

from __future__ import annotations

import enum
import json
import logging
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

from .sources.base import ChapterInfo, SeriesStatus

log = logging.getLogger(__name__)

def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class DownloadState(str, enum.Enum):
    MISSING = "missing"  # known, not downloaded, not queued
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    DOWNLOADED = "downloaded"
    FAILED = "failed"
    SKIPPED = "skipped"  # locked or ignored by the user


class IndexState(str, enum.Enum):
    LINKED = "linked"  # metadata comes from the indexer
    PENDING = "pending"  # not linked yet; the monitor will try to match it
    REVIEW = "review"  # no confident match; the user picks one
    NONE = "none"  # the user chose not to link it; metadata comes from a site


class Series(Base):
    __tablename__ = "series"
    __table_args__ = (UniqueConstraint("indexer", "indexer_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    indexer: Mapped[str | None] = mapped_column(String(64))
    indexer_id: Mapped[str | None] = mapped_column(String(255))
    index_state: Mapped[IndexState] = mapped_column(Enum(IndexState), default=IndexState.PENDING)
    title: Mapped[str] = mapped_column(String(500))
    #: Name used in CBZ file names and ComicInfo. Fixed when the series is
    #: added, so a title change at the indexer never splits a series in
    #: Komga or Kavita.
    library_title: Mapped[str | None] = mapped_column(String(500))
    url: Mapped[str | None] = mapped_column(String(1000))  # indexer page
    cover_url: Mapped[str | None] = mapped_column(String(1000))
    description: Mapped[str | None] = mapped_column(Text)
    authors: Mapped[list[str]] = mapped_column(JSON, default=list)
    artists: Mapped[list[str]] = mapped_column(JSON, default=list)
    genres: Mapped[list[str]] = mapped_column(JSON, default=list)
    alt_titles: Mapped[list[str]] = mapped_column(JSON, default=list)
    #: Finer tags than genres ("Strong Male Lead", "Long Strip" ...), best voted first (2.2.0).
    tags: Mapped[list[str] | None] = mapped_column(JSON, default=list)
    #: The indexer's average rating out of 10 (MangaUpdates' Bayesian rating).
    rating: Mapped[float | None] = mapped_column(Float)
    #: Publishers: ``[{"name": "Daum", "type": "Original"}]``.
    publishers: Mapped[list[dict] | None] = mapped_column(JSON, default=list)
    #: Related series at the indexer: ``[{"relation": "Sequel", "indexer_id": "...", "title": "...", "url": ...}]``.
    related: Mapped[list[dict] | None] = mapped_column(JSON, default=list)
    status: Mapped[SeriesStatus] = mapped_column(Enum(SeriesStatus), default=SeriesStatus.UNKNOWN)
    series_type: Mapped[str | None] = mapped_column(String(32))
    year: Mapped[str | None] = mapped_column(String(16))
    latest_chapter: Mapped[float | None] = mapped_column(Float)  # according to the indexer
    monitored: Mapped[bool] = mapped_column(Boolean, default=True)
    folder: Mapped[str | None] = mapped_column(String(1000))  # relative to the library root
    preferred_source: Mapped[str | None] = mapped_column(String(64))  # overrides the global order
    #: 18+ (see manhuascraper.adult). Set from the indexer unless ``adult_manual``.
    adult: Mapped[bool | None] = mapped_column(Boolean, default=False)
    #: The user set ``adult`` by hand: metadata refreshes leave it alone.
    adult_manual: Mapped[bool | None] = mapped_column(Boolean, default=False)
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    metadata_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    chapters: Mapped[list["Chapter"]] = relationship(
        back_populates="series", cascade="all, delete-orphan", order_by="Chapter.number"
    )
    links: Mapped[list["SeriesSource"]] = relationship(
        back_populates="series", cascade="all, delete-orphan", order_by="SeriesSource.source"
    )

    @property
    def file_title(self) -> str:
        return self.library_title or self.title

    @property
    def in_latest(self) -> bool:
        """Added from the sites' latest releases and kept in that folder (4.4.0)."""
        return (self.folder or "").startswith("@latest/")


class SeriesExtra(Base):
    """Artwork, cast, tags and chapter names from AniList and MangaDex (see :mod:`manhuascraper.extras`).

    One row per series, filled in the background. The lists are stored as the
    API serves them (see ``extras.parse_anilist``); image URLs point at the
    other sites and are fetched and cached by the reader API.
    """

    __tablename__ = "series_extras"

    series_id: Mapped[int] = mapped_column(ForeignKey("series.id", ondelete="CASCADE"), primary_key=True)
    anilist_id: Mapped[str | None] = mapped_column(String(32))
    mal_id: Mapped[str | None] = mapped_column(String(32))
    mangadex_id: Mapped[str | None] = mapped_column(String(64))
    #: The user picked the AniList / MangaDex entry (or "none"): never matched again automatically.
    manual: Mapped[bool] = mapped_column(Boolean, default=False)
    banner_url: Mapped[str | None] = mapped_column(String(1000))
    poster_url: Mapped[str | None] = mapped_column(String(1000))  # a sharper cover than the indexer's
    color: Mapped[str | None] = mapped_column(String(16))  # main colour of the cover, "#e4a15d"
    score: Mapped[int | None] = mapped_column(Integer)  # AniList average score, 0 to 100
    popularity: Mapped[int | None] = mapped_column(Integer)  # AniList users with it on their list
    favourites: Mapped[int | None] = mapped_column(Integer)
    start_date: Mapped[str | None] = mapped_column(String(16))  # "2018-03-04", "2018-03" or "2018"
    end_date: Mapped[str | None] = mapped_column(String(16))
    volumes: Mapped[int | None] = mapped_column(Integer)
    tags: Mapped[list] = mapped_column(JSON, default=list)
    characters: Mapped[list] = mapped_column(JSON, default=list)
    staff: Mapped[list] = mapped_column(JSON, default=list)
    relations: Mapped[list] = mapped_column(JSON, default=list)
    links: Mapped[list] = mapped_column(JSON, default=list)
    #: Chapter names and volumes from MangaDex, by chapter number: ``{"12": {"title": "...", "volume": "3"}}``.
    chapter_names: Mapped[dict] = mapped_column(JSON, default=dict)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    chapters_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)


class SeriesSource(Base):
    """Where a series lives on one download site.

    A row with ``source_series_id = None`` means "not on this site" (searched
    and not found, or unlinked by the user when ``manual`` is set).
    """

    __tablename__ = "series_sources"
    __table_args__ = (UniqueConstraint("series_id", "source"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    series_id: Mapped[int] = mapped_column(ForeignKey("series.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(64))
    source_series_id: Mapped[str | None] = mapped_column(String(255))
    title: Mapped[str | None] = mapped_column(String(500))
    url: Mapped[str | None] = mapped_column(String(1000))
    cover_url: Mapped[str | None] = mapped_column(String(1000))
    manual: Mapped[bool] = mapped_column(Boolean, default=False)  # set by the user: never re-matched
    score: Mapped[float | None] = mapped_column(Float)  # title match score when found automatically
    last_searched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    #: The user vouches for this site's chapter list: never cut by the chapter check (3.2.0).
    trusted: Mapped[bool | None] = mapped_column(Boolean, default=False)
    #: Set while the chapter check leaves out chapters only this site lists (3.2.0, see chaptercheck).
    warning: Mapped[str | None] = mapped_column(Text)

    series: Mapped[Series] = relationship(back_populates="links")


def queue_order():
    """The download queue's order: newest release first, so new chapters are readable even behind a
    big backlog (4.7.0). Chapters without a release date come after those with one, newest queued first."""
    return (Chapter.published_at.desc().nulls_last(), Chapter.queued_at.desc(), Chapter.number.desc(), Chapter.id)


class Chapter(Base):
    """One chapter of a series, whatever site it comes from."""

    __tablename__ = "chapters"
    __table_args__ = (
        UniqueConstraint("series_id", "number"),
        # The download queue in its order (4.2.0): the worker reads the head of it for every chapter it
        # starts, which meant sorting the whole queue each time.
        Index("ix_chapters_queue", "state", "queued_at", "series_id", "number"),
        # The download queue goes newest release first (4.7.0).
        Index("ix_chapters_newest", "state", "published_at", "number"),
        # Calendar/forecast queries: per-series latest release date without full table scan.
        Index("ix_chapters_series_published", "series_id", "published_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    series_id: Mapped[int] = mapped_column(ForeignKey("series.id", ondelete="CASCADE"), index=True)
    number: Mapped[float] = mapped_column(Float, index=True)
    title: Mapped[str | None] = mapped_column(String(500))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked: Mapped[bool] = mapped_column(Boolean, default=False)  # no site offers it for free (yet)
    ignored: Mapped[bool] = mapped_column(Boolean, default=False)  # the user does not want it
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    state: Mapped[DownloadState] = mapped_column(Enum(DownloadState), default=DownloadState.MISSING, index=True)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # place in the download queue
    #: A failed download waits until then before its next try, but keeps its place in the queue.
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    file_path: Mapped[str | None] = mapped_column(String(1000))
    #: Size of the downloaded CBZ in bytes (``-1`` when checked on disk and gone; ``None`` until measured).
    file_size: Mapped[int | None] = mapped_column(Integer)
    page_count: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    downloaded_from: Mapped[str | None] = mapped_column(String(64))
    pinned_source: Mapped[str | None] = mapped_column(String(64))  # try this site first

    series: Mapped[Series] = relationship(back_populates="chapters")
    releases: Mapped[list["ChapterRelease"]] = relationship(
        back_populates="chapter", cascade="all, delete-orphan", order_by="ChapterRelease.source"
    )


class ChapterRelease(Base):
    """A chapter as one site offers it: what to fetch to download it from there."""

    __tablename__ = "chapter_releases"
    __table_args__ = (
        UniqueConstraint("chapter_id", "source"),
        # "Does any site still offer this chapter?" answered from the index alone (4.2.0): the library
        # asks it for every chapter that is not downloaded.
        Index("ix_chapter_releases_usable", "chapter_id", "blocked"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    chapter_id: Mapped[int] = mapped_column(ForeignKey("chapters.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(64))
    source_series_id: Mapped[str] = mapped_column(String(255))
    source_chapter_id: Mapped[str] = mapped_column(String(255))
    number: Mapped[float] = mapped_column(Float)  # the number on the site (can differ when fixed by hand)
    title: Mapped[str | None] = mapped_column(String(500))
    url: Mapped[str | None] = mapped_column(String(1000))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    #: When a locked release turns free, if the site says (shown in the calendar).
    free_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    manual: Mapped[bool] = mapped_column(Boolean, default=False)  # chosen by the user: refresh keeps it
    blocked: Mapped[bool] = mapped_column(Boolean, default=False)  # wrong chapter: never use this site's copy
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    chapter: Mapped[Chapter] = relationship(back_populates="releases")

    def info(self) -> ChapterInfo:
        return ChapterInfo(
            source=self.source, series_id=self.source_series_id, chapter_id=self.source_chapter_id,
            number=self.number, title=self.title, published_at=self.published_at, url=self.url, locked=self.locked,
            free_at=self.free_at,
        )


class Event(Base):
    """Activity history shown in the UI."""

    __tablename__ = "events"
    __table_args__ = (
        # Daily download/failure counts on the Statistics page, answered from the index alone.
        Index("ix_events_kind_at", "kind", "at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    level: Mapped[str] = mapped_column(String(16), default="info")  # info, success, warning, error
    kind: Mapped[str] = mapped_column(String(32))  # added, refreshed, grabbed, downloaded, failed, deleted
    series_id: Mapped[int | None] = mapped_column(ForeignKey("series.id", ondelete="SET NULL"), index=True)
    chapter_id: Mapped[int | None] = mapped_column(ForeignKey("chapters.id", ondelete="SET NULL"))
    message: Mapped[str] = mapped_column(Text)


class CustomFilter(Base):
    """A filter the user saved from the filter builder (Sonarr's custom filters).

    ``filters`` is a list of conditions, see :mod:`manhuascraper.filters`.
    ``type`` says which list it filters; only the library ("series") has them so far.
    """

    __tablename__ = "custom_filters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    type: Mapped[str] = mapped_column(String(32), default="series", index=True)
    label: Mapped[str] = mapped_column(String(200))
    filters: Mapped[list] = mapped_column(JSON, default=list)


class ImportItemState(str, enum.Enum):
    NEW = "new"  # not handled yet
    ADDED = "added"  # added to the library by this list
    EXISTING = "existing"  # was already in the library
    UNMATCHED = "unmatched"  # not found on the indexer; tried again later, or the user picks a match
    FILTERED = "filtered"  # its reading state or type is not imported by this list
    IGNORED = "ignored"  # the user chose not to import it


class ImportList(Base):
    """A reading list on another site (AniList, MyAnimeList ...) whose series are added to the library."""

    __tablename__ = "import_lists"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    provider: Mapped[str] = mapped_column(String(64))
    #: What the provider needs to read the list (user name, list link ...). Never a password.
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    #: Reading states to import (see ``lists.STATUSES``).
    statuses: Mapped[list[str]] = mapped_column(JSON, default=list)
    #: How new series are added: all, future or none (``service.MonitorMode``).
    monitor: Mapped[str] = mapped_column(String(16), default="all")
    #: Import only these types (Manga, Manhwa, Manhua ...); empty = every comic.
    kinds: Mapped[list[str]] = mapped_column(JSON, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)

    items: Mapped[list["ImportListItem"]] = relationship(
        back_populates="import_list", cascade="all, delete-orphan", passive_deletes=True)


class ImportListItem(Base):
    """One series on an import list, and what ManhuaScraper did with it.

    An item stays ``added`` after the user deletes its series from the
    library (``series_id`` becomes NULL), so the next sync does not add it
    again, like Sonarr's import list exclusions.
    """

    __tablename__ = "import_list_items"
    __table_args__ = (UniqueConstraint("list_id", "external_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    list_id: Mapped[int] = mapped_column(ForeignKey("import_lists.id", ondelete="CASCADE"), index=True)
    external_id: Mapped[str] = mapped_column(String(255))
    title: Mapped[str] = mapped_column(String(500))
    alt_titles: Mapped[list[str]] = mapped_column(JSON, default=list)
    status: Mapped[str | None] = mapped_column(String(32))
    kind: Mapped[str | None] = mapped_column(String(64))
    url: Mapped[str | None] = mapped_column(String(1000))
    cover_url: Mapped[str | None] = mapped_column(String(1000))
    ids: Mapped[dict] = mapped_column(JSON, default=dict)
    state: Mapped[ImportItemState] = mapped_column(Enum(ImportItemState), default=ImportItemState.NEW, index=True)
    series_id: Mapped[int | None] = mapped_column(ForeignKey("series.id", ondelete="SET NULL"), index=True)
    note: Mapped[str | None] = mapped_column(Text)  # why it is unmatched, best guess ...
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    import_list: Mapped[ImportList] = relationship(back_populates="items")


class LatestState(str, enum.Enum):
    ADDED = "added"  # added to the latest releases folder
    EXISTING = "existing"  # already in the library (or the latest folder) under another site
    UNMATCHED = "unmatched"  # not found on a metadata indexer: not downloaded; looked up again later
    SKIPPED = "skipped"  # bulk upload, novel, raw ...: see ``note``
    FAILED = "failed"  # an error; tried again at the next check


class LatestFeed(Base):
    """One site's latest-updates feed: when it was read and how that went (4.4.0)."""

    __tablename__ = "latest_feeds"

    source: Mapped[str] = mapped_column(String(64), primary_key=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: Newest update seen; the next read starts a little before it.
    checked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_count: Mapped[int | None] = mapped_column(Integer)


class LatestSeries(Base):
    """A series one site's latest-updates feed listed, and what was done with it (4.4.0)."""

    __tablename__ = "latest_series"
    __table_args__ = (UniqueConstraint("source", "source_series_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(64))
    source_series_id: Mapped[str] = mapped_column(String(255))
    title: Mapped[str] = mapped_column(String(500))
    url: Mapped[str | None] = mapped_column(String(1000))
    cover_url: Mapped[str | None] = mapped_column(String(1000))
    state: Mapped[LatestState] = mapped_column(Enum(LatestState), index=True)
    series_id: Mapped[int | None] = mapped_column(ForeignKey("series.id", ondelete="SET NULL"), index=True)
    note: Mapped[str | None] = mapped_column(Text)
    #: Highest chapter number the feed showed, so feeds without dates tell new chapters from seen ones.
    max_number: Mapped[float | None] = mapped_column(Float)
    adult: Mapped[bool | None] = mapped_column(Boolean)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


#: Bumped whenever existing tables change; see :mod:`manhuascraper.migrations`.
#: New tables (import lists in 0.8.0, series extras in 2.2.0) are created at start-up and need no bump.
#: The reading progress and reader shelf of 2.1.0 to 2.4.x became ``legacy_*`` tables in 3.0.0
#: (ManhuaReader keeps reading state now; see :mod:`manhuascraper.content`).
SCHEMA_VERSION = 1


def make_engine(db_path: str):
    from .migrations import migrate

    migrate(db_path)
    engine = create_engine(f"sqlite:///{db_path}", json_serializer=json.dumps,
                           # several download workers write at the same time: wait for the lock
                           connect_args={"timeout": 30})

    @event.listens_for(engine, "connect")
    def _pragmas(conn, _record):  # noqa: ANN001
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()

    Base.metadata.create_all(engine)
    _create_missing_indexes(engine)
    with engine.begin() as conn:
        conn.exec_driver_sql(f"PRAGMA user_version={SCHEMA_VERSION}")
    return engine


def _create_missing_indexes(engine) -> list[str]:
    """Add the indexes newer versions define on tables that already exist.

    ``create_all`` only makes the indexes of the tables it creates, so a database from an older version
    would never get them. Building one reads the whole table once (a second or two on a big library).
    """
    made = []
    with engine.begin() as conn:
        have = {r[0] for r in conn.exec_driver_sql("SELECT name FROM sqlite_master WHERE type='index'")}
        for table in Base.metadata.tables.values():
            for index in table.indexes:
                if index.name not in have:
                    index.create(conn)
                    made.append(index.name)
    if made:
        log.info("Database: added index %s", ", ".join(made))
    return made


def make_sessionmaker(db_path: str) -> sessionmaker[Session]:
    return sessionmaker(make_engine(db_path), expire_on_commit=False)
