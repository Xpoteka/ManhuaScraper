"""Database upgrades between versions.

``PRAGMA user_version`` holds the schema version (see ``db.SCHEMA_VERSION``).
A database from 0.3.x or older has version 0: one site per series, chapters
keyed by that site's chapter id.

Version 1 (0.4.0) splits that into:

* ``series``: what the metadata indexer says about a series,
* ``series_sources``: where the series lives on each download site,
* ``chapters``: one row per chapter number,
* ``chapter_releases``: what to fetch to download a chapter from each site.

The upgrade keeps every series id, chapter id, folder, file path and
download state, so history, the queue and files on disk stay as they are.
A copy of the old database is saved next to it first.
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

log = logging.getLogger(__name__)

# Best row first, when a site listed the same chapter number twice.
_STATE_RANK = {"DOWNLOADED": 6, "DOWNLOADING": 5, "QUEUED": 4, "FAILED": 3, "MISSING": 2, "SKIPPED": 1}


def schema_version(con: sqlite3.Connection) -> int:
    return con.execute("PRAGMA user_version").fetchone()[0]


def _columns(con: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in con.execute(f"PRAGMA table_info({table})")]


def migrate(db_path: str | Path) -> bool:
    """Upgrade the database in place if needed. Returns True if it changed."""
    path = Path(db_path)
    if not path.exists():
        return False
    con = sqlite3.connect(path)
    try:
        if schema_version(con) >= 1 or "source" not in _columns(con, "series"):
            changed = _progress_per_user(con)
            return _add_new_columns(con) or changed
        backup = path.with_name(path.name + ".pre-0.4.bak")
        if not backup.exists():
            dst = sqlite3.connect(backup)
            try:
                con.backup(dst)
            finally:
                dst.close()
            log.info("Saved a copy of the old database as %s", backup)
        _v0_to_v1(con)
        log.info("Database upgraded to schema 1 (metadata indexer + several sites per series)")
        return True
    finally:
        con.close()


def _keep_queue_place_on_retry(con: sqlite3.Connection) -> None:
    """1.0.1: a chapter waiting for a retry used to get a queued_at in the future,
    which sent it to the back of the queue. Move that time to retry_at, and give
    the chapter back an early place in the queue (when it was found)."""
    n = con.execute(
        "UPDATE chapters SET retry_at = queued_at, queued_at = discovered_at "
        "WHERE upper(state) = 'QUEUED' AND error IS NOT NULL"
    ).rowcount
    if n:
        log.info("Database: %d chapter(s) waiting for a retry keep their place in the queue", n)


def _mark_adult_series(con: sqlite3.Connection) -> None:
    """2.0.0: tag the series that are 18+ by their genres. Series from MangaDex
    get their content rating at the next metadata refresh."""
    import json

    from .adult import adult_genres

    rows = con.execute("SELECT id, genres FROM series").fetchall()
    ids = []
    for sid, genres in rows:
        try:
            if adult_genres(json.loads(genres or "[]")):
                ids.append(sid)
        except (TypeError, ValueError):
            continue
    con.execute("UPDATE series SET adult = 0")
    con.executemany("UPDATE series SET adult = 1 WHERE id = ?", [(i,) for i in ids])
    if ids:
        log.info("Database: %d series tagged as 18+", len(ids))


def _progress_per_user(con: sqlite3.Connection) -> bool:
    """2.3.0: reading progress per user. The table gets a ``user_id`` in its primary key, so it is
    rebuilt; every row of the one user of 2.1.0/2.2.0 goes to user 1 (the first admin)."""
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "read_progress" not in tables or "user_id" in _columns(con, "read_progress"):
        return False
    from sqlalchemy.dialects import sqlite
    from sqlalchemy.schema import CreateIndex, CreateTable

    from .db import Base

    table = Base.metadata.tables["read_progress"]
    dialect = sqlite.dialect()
    old = [c for c in _columns(con, "read_progress") if c in table.columns]
    cols = ", ".join(f'"{c}"' for c in old)
    level, con.isolation_level = con.isolation_level, None  # one transaction for all of it
    con.execute("BEGIN")
    con.execute("ALTER TABLE read_progress RENAME TO read_progress_old")
    for (index,) in con.execute("SELECT name FROM sqlite_master WHERE type='index' AND tbl_name='read_progress_old' "
                                "AND sql IS NOT NULL").fetchall():
        con.execute(f'DROP INDEX "{index}"')
    con.execute(str(CreateTable(table).compile(dialect=dialect)))
    for index in table.indexes:
        con.execute(str(CreateIndex(index).compile(dialect=dialect)))
    con.execute(f"INSERT INTO read_progress (user_id, {cols}) SELECT 1, {cols} FROM read_progress_old")
    count = con.execute("SELECT COUNT(*) FROM read_progress").fetchone()[0]
    con.execute("DROP TABLE read_progress_old")
    con.execute("COMMIT")
    con.isolation_level = level
    log.info("Database: reading progress is now per user (%d rows kept for the first admin)", count)
    return True


def _add_new_columns(con: sqlite3.Connection) -> bool:
    """Add columns that newer versions added to an existing table.

    Only for new nullable columns (such as ``chapter_releases.free_at`` in
    0.9.0): SQLite adds those in place, and older versions simply ignore them.
    """
    from sqlalchemy.dialects import sqlite

    from .db import Base

    dialect = sqlite.dialect()
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    changed = False
    for name, table in Base.metadata.tables.items():
        if name not in tables:
            continue  # created by create_all
        have = set(_columns(con, name))
        for col in table.columns:
            if col.name in have:
                continue
            if not col.nullable or col.primary_key:
                raise RuntimeError(f"Can't add the required column {name}.{col.name} in place")
            con.execute(f'ALTER TABLE "{name}" ADD COLUMN "{col.name}" {col.type.compile(dialect=dialect)}')
            log.info("Database: added column %s.%s", name, col.name)
            changed = True
            if (name, col.name) == ("chapters", "retry_at"):
                _keep_queue_place_on_retry(con)
            if (name, col.name) == ("series", "adult"):
                _mark_adult_series(con)
    con.commit()
    return changed


def _create_new_tables(con: sqlite3.Connection) -> None:
    from sqlalchemy.dialects import sqlite
    from sqlalchemy.schema import CreateIndex, CreateTable

    from .db import Base

    dialect = sqlite.dialect()
    for name in ("series", "series_sources", "chapters", "chapter_releases"):
        table = Base.metadata.tables[name]
        con.execute(str(CreateTable(table).compile(dialect=dialect)))
        for index in table.indexes:
            con.execute(str(CreateIndex(index).compile(dialect=dialect)))


def _v0_to_v1(con: sqlite3.Connection) -> None:
    con.isolation_level = None  # manage the transaction ourselves
    con.execute("PRAGMA foreign_keys=OFF")
    # Keep "REFERENCES series" in the events table pointing at the *new* table.
    con.execute("PRAGMA legacy_alter_table=ON")
    con.execute("BEGIN")
    try:
        con.execute("ALTER TABLE series RENAME TO _v0_series")
        con.execute("ALTER TABLE chapters RENAME TO _v0_chapters")
        for (name,) in con.execute(
            "SELECT name FROM sqlite_master WHERE type='index' AND tbl_name IN ('_v0_series','_v0_chapters') "
            "AND name NOT LIKE 'sqlite_autoindex%'"
        ).fetchall():
            con.execute(f'DROP INDEX "{name}"')
        _create_new_tables(con)

        con.execute(
            """INSERT INTO series (id, indexer, indexer_id, index_state, title, library_title, url, cover_url,
                   description, authors, artists, genres, alt_titles, status, monitored, folder, added_at,
                   last_checked_at)
               SELECT id, NULL, NULL, 'PENDING', title, title, NULL, cover_url, description, authors, artists,
                   genres, alt_titles, status, monitored, folder, added_at, last_checked_at
               FROM _v0_series"""
        )
        # The site each series was added from becomes its first, hand-picked link.
        con.execute(
            """INSERT INTO series_sources (series_id, source, source_series_id, title, url, cover_url, manual,
                   last_searched_at, last_checked_at)
               SELECT id, source, source_id, title, url, cover_url, 1, last_checked_at, last_checked_at
               FROM _v0_series"""
        )

        rows = con.execute(
            """SELECT c.id, c.series_id, c.source_chapter_id, c.number, c.title, c.url, c.published_at, c.locked,
                      c.discovered_at, c.state, c.queued_at, c.file_path, c.page_count, c.error,
                      s.source, s.source_id
               FROM _v0_chapters c JOIN _v0_series s ON s.id = c.series_id
               ORDER BY c.id"""
        ).fetchall()
        keep: dict[tuple[int, float], tuple] = {}
        for r in rows:
            key = (r[1], r[3])
            best = keep.get(key)
            if best is None or _STATE_RANK.get(r[9], 0) > _STATE_RANK.get(best[9], 0):
                keep[key] = r
        kept_ids = {r[0] for r in keep.values()}
        dropped = [r[0] for r in rows if r[0] not in kept_ids]

        con.executemany(
            """INSERT INTO chapters (id, series_id, number, title, published_at, locked, ignored, discovered_at,
                   state, queued_at, file_path, page_count, error, downloaded_from)
               VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?)""",
            [
                (r[0], r[1], r[3], r[4], r[6], r[7], r[8], "QUEUED" if r[9] == "DOWNLOADING" else r[9], r[10],
                 r[11], r[12], r[13], r[14] if r[9] == "DOWNLOADED" else None)
                for r in keep.values()
            ],
        )
        con.executemany(
            """INSERT INTO chapter_releases (chapter_id, source, source_series_id, source_chapter_id, number, title,
                   url, published_at, locked, manual, blocked, discovered_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?)""",
            [(r[0], r[14], r[15], r[2], r[3], r[4], r[5], r[6], r[7], r[8]) for r in keep.values()],
        )
        if dropped:
            con.executemany("UPDATE events SET chapter_id = NULL WHERE chapter_id = ?", [(i,) for i in dropped])
        con.execute("DROP TABLE _v0_chapters")
        con.execute("DROP TABLE _v0_series")
        con.execute("PRAGMA user_version=1")
        con.execute("COMMIT")
    except Exception:
        con.execute("ROLLBACK")
        raise
    finally:
        con.execute("PRAGMA legacy_alter_table=OFF")
        con.execute("PRAGMA foreign_keys=ON")
