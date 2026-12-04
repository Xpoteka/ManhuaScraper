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
    select,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship, sessionmaker

from .sources.base import SeriesDetails, SeriesStatus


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


class Series(Base):
    __tablename__ = "series"
    __table_args__ = (UniqueConstraint("source", "source_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(64), index=True)
    source_id: Mapped[str] = mapped_column(String(255))
    title: Mapped[str] = mapped_column(String(500))
    url: Mapped[str | None] = mapped_column(String(1000))
    cover_url: Mapped[str | None] = mapped_column(String(1000))
    description: Mapped[str | None] = mapped_column(Text)
    authors: Mapped[list[str]] = mapped_column(JSON, default=list)
    artists: Mapped[list[str]] = mapped_column(JSON, default=list)
    genres: Mapped[list[str]] = mapped_column(JSON, default=list)
    alt_titles: Mapped[list[str]] = mapped_column(JSON, default=list)
    status: Mapped[SeriesStatus] = mapped_column(Enum(SeriesStatus), default=SeriesStatus.UNKNOWN)
    monitored: Mapped[bool] = mapped_column(Boolean, default=True)
    folder: Mapped[str | None] = mapped_column(String(1000))  # relative to the library root
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    chapters: Mapped[list["Chapter"]] = relationship(
        back_populates="series", cascade="all, delete-orphan", order_by="Chapter.number"
    )


class Chapter(Base):
    __tablename__ = "chapters"
    __table_args__ = (UniqueConstraint("series_id", "source_chapter_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    series_id: Mapped[int] = mapped_column(ForeignKey("series.id", ondelete="CASCADE"), index=True)
    source_chapter_id: Mapped[str] = mapped_column(String(255))
    number: Mapped[float] = mapped_column(Float, index=True)
    title: Mapped[str | None] = mapped_column(String(500))
    url: Mapped[str | None] = mapped_column(String(1000))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    discovered_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    state: Mapped[DownloadState] = mapped_column(Enum(DownloadState), default=DownloadState.MISSING, index=True)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    file_path: Mapped[str | None] = mapped_column(String(1000))
    page_count: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)

    series: Mapped[Series] = relationship(back_populates="chapters")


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


def make_engine(db_path: str):
    engine = create_engine(f"sqlite:///{db_path}", json_serializer=json.dumps)

    @event.listens_for(engine, "connect")
    def _pragmas(conn, _record):  # noqa: ANN001
        cur = conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()

    Base.metadata.create_all(engine)
    return engine


def make_sessionmaker(db_path: str) -> sessionmaker[Session]:
    return sessionmaker(make_engine(db_path), expire_on_commit=False)


def upsert_series(
    session: Session, details: SeriesDetails, unlocked: list[Chapter] | None = None
) -> tuple[Series, list[Chapter]]:
    """Insert or update a series and its chapters. Returns (series, new_chapters).

    Chapters whose premium / early-access lock ended are appended to
    ``unlocked`` when a list is given.
    """
    series = session.scalar(
        select(Series).where(Series.source == details.source, Series.source_id == details.series_id)
    )
    if series is None:
        series = Series(source=details.source, source_id=details.series_id, title=details.title)
        session.add(series)

    series.title = details.title
    series.url = details.url
    series.cover_url = details.cover_url
    series.description = details.description
    series.authors = details.authors
    series.artists = details.artists
    series.genres = details.genres
    series.alt_titles = details.alt_titles
    series.status = details.status
    series.last_checked_at = utcnow()

    existing = {c.source_chapter_id: c for c in series.chapters}
    new: list[Chapter] = []
    for info in details.chapters:
        ch = existing.get(info.chapter_id)
        if ch is None:
            ch = Chapter(source_chapter_id=info.chapter_id, number=info.number, state=DownloadState.MISSING, locked=False)
            series.chapters.append(ch)
            new.append(ch)
            # Sites sometimes list the same chapter twice; keep one row.
            existing[info.chapter_id] = ch
        ch.number = info.number
        ch.title = info.title
        ch.url = info.url
        ch.published_at = info.published_at
        was_locked = ch.locked
        ch.locked = info.locked
        if info.locked and ch.state == DownloadState.MISSING:
            ch.state = DownloadState.SKIPPED
        elif was_locked and not info.locked and ch.state == DownloadState.SKIPPED:
            ch.state = DownloadState.MISSING  # early access ended
            if unlocked is not None:
                unlocked.append(ch)
    session.flush()
    return series, new
