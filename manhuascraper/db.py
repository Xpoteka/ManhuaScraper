"""Database models (SQLite through SQLAlchemy)."""

from __future__ import annotations

import enum
import json
from datetime import datetime, timezone

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

from .sources.base import ChapterInfo, SeriesStatus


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
    status: Mapped[SeriesStatus] = mapped_column(Enum(SeriesStatus), default=SeriesStatus.UNKNOWN)
    series_type: Mapped[str | None] = mapped_column(String(32))
    year: Mapped[str | None] = mapped_column(String(16))
    latest_chapter: Mapped[float | None] = mapped_column(Float)  # according to the indexer
    monitored: Mapped[bool] = mapped_column(Boolean, default=True)
    folder: Mapped[str | None] = mapped_column(String(1000))  # relative to the library root
    preferred_source: Mapped[str | None] = mapped_column(String(64))  # overrides the global order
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

    series: Mapped[Series] = relationship(back_populates="links")


class Chapter(Base):
    """One chapter of a series, whatever site it comes from."""

    __tablename__ = "chapters"
    __table_args__ = (UniqueConstraint("series_id", "number"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    series_id: Mapped[int] = mapped_column(ForeignKey("series.id", ondelete="CASCADE"), index=True)
    number: Mapped[float] = mapped_column(Float, index=True)
    title: Mapped[str | None] = mapped_column(String(500))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked: Mapped[bool] = mapped_column(Boolean, default=False)  # no site offers it for free (yet)
    ignored: Mapped[bool] = mapped_column(Boolean, default=False)  # the user does not want it
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    state: Mapped[DownloadState] = mapped_column(Enum(DownloadState), default=DownloadState.MISSING, index=True)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    file_path: Mapped[str | None] = mapped_column(String(1000))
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
    __table_args__ = (UniqueConstraint("chapter_id", "source"),)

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

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    level: Mapped[str] = mapped_column(String(16), default="info")  # info, success, warning, error
    kind: Mapped[str] = mapped_column(String(32))  # added, refreshed, grabbed, downloaded, failed, deleted
    series_id: Mapped[int | None] = mapped_column(ForeignKey("series.id", ondelete="SET NULL"), index=True)
    chapter_id: Mapped[int | None] = mapped_column(ForeignKey("chapters.id", ondelete="SET NULL"))
    message: Mapped[str] = mapped_column(Text)


#: Bumped whenever the tables change; see :mod:`manhuascraper.migrations`.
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
    with engine.begin() as conn:
        conn.exec_driver_sql(f"PRAGMA user_version={SCHEMA_VERSION}")
    return engine


def make_sessionmaker(db_path: str) -> sessionmaker[Session]:
    return sessionmaker(make_engine(db_path), expire_on_commit=False)
