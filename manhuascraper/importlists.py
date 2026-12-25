"""Import lists: add the series of a reading list on another site, and keep doing it on a schedule.

Like Sonarr's import lists. A list is read by a *provider*
(:mod:`manhuascraper.lists`: AniList, MyAnimeList, MangaUpdates, Kitsu,
MangaDex). Each entry is then, in this order:

1. recognised as already in the library (same indexer id, or same title);
2. added by its indexer id when the list knows it (MangaUpdates lists, and
   MangaDex lists that link to MangaUpdates);
3. matched by title on the main indexer, then on the fallback indexers,
   with the same rules as the library's own matching;
4. otherwise left *unmatched*: it is tried again after
   ``metadata_refresh_hours``, and the user can pick the right entry by hand.

What happened to every entry is kept (``import_list_items``), so a series the
user deleted from the library is not added again by the next sync, and an
entry is only looked up once.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete, select

from . import lists
from .db import ImportItemState, ImportList, ImportListItem, Series, utcnow
from .lists.base import ListEntry, ListProvider
from .matching import AUTO_LINK, normalize

if TYPE_CHECKING:
    from .service import Library

log = logging.getLogger(__name__)

#: Types a list can be limited to. Anything else (Doujinshi, OEL, Comic ...) is "other".
KINDS = ["manga", "manhwa", "manhua", "one-shot", "other"]
#: How long after start-up the first scheduled sync may run.
START_DELAY = 90.0
MIN_INTERVAL_HOURS = 1


def kind_bucket(kind: str | None) -> str | None:
    """Manga, Manhwa, Manhua, One-shot or other, for the type filter. ``None`` when unknown."""
    k = (kind or "").strip().lower().replace("_", "-").replace(" ", "-")
    if not k:
        return None
    if k in ("oneshot", "one-shot"):
        return "one-shot"
    return k if k in KINDS else "other"


def _aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


class ImportLists:
    """Import list operations and the background sync. One instance per :class:`Library`."""

    def __init__(self, library: "Library") -> None:
        self.lib = library
        self._providers: dict[str, ListProvider] = {}
        self._providers_lock = threading.Lock()
        self._sync_lock = threading.Lock()
        self._wake = threading.Event()
        self._started_at: datetime | None = None
        #: What the running sync is doing: list id and name, entries done and total.
        self.progress: dict[str, Any] | None = None
        self.last_run: datetime | None = None
        self.next_run: datetime | None = None

    # ------------------------------------------------------------ providers

    def provider(self, key: str) -> ListProvider:
        """One shared instance per provider, so its rate limit applies to everything."""
        with self._providers_lock:
            if key not in self._providers:
                self._providers[key] = lists.get(key)
            return self._providers[key]

    @property
    def interval(self) -> timedelta:
        return timedelta(hours=max(MIN_INTERVAL_HOURS, self.lib.app_settings.import_lists_interval_hours))

    # ------------------------------------------------------------ lists

    def _clean(self, provider: str, settings: dict | None, statuses: list[str] | None, monitor: str | None,
               kinds: list[str] | None) -> dict[str, Any]:
        from .service import MonitorMode

        if provider not in lists.available():
            raise ValueError(f"Unknown import list type: {provider}")
        out: dict[str, Any] = {}
        if settings is not None:
            out["settings"] = self.provider(provider).check_settings(settings)
        if statuses is not None:
            bad = [s for s in statuses if s not in lists.STATUSES]
            if bad:
                raise ValueError(f"Unknown reading state(s): {', '.join(bad)}")
            out["statuses"] = [s for s in lists.STATUSES if s in statuses]
        if monitor is not None:
            if monitor not in (MonitorMode.ALL, MonitorMode.FUTURE, MonitorMode.NONE):
                raise ValueError("monitor must be all, future or none")
            out["monitor"] = monitor
        if kinds is not None:
            bad = [k for k in kinds if k not in KINDS]
            if bad:
                raise ValueError(f"Unknown type(s): {', '.join(bad)}")
            out["kinds"] = [k for k in KINDS if k in kinds]
        return out

    def create(self, provider: str, settings: dict, name: str | None = None, statuses: list[str] | None = None,
               monitor: str = "all", kinds: list[str] | None = None, enabled: bool = True) -> int:
        clean = self._clean(provider, settings, statuses if statuses is not None else lists.DEFAULT_STATUSES,
                            monitor, kinds or [])
        prov = self.provider(provider)
        with self.lib.Session.begin() as session:
            dup = session.scalars(select(ImportList).where(ImportList.provider == provider)).all()
            if any(d.settings == clean["settings"] for d in dup):
                raise ValueError("This list is already set up")
            il = ImportList(name=(name or "").strip() or prov.describe(clean["settings"]), provider=provider,
                            enabled=enabled, **clean)
            session.add(il)
            session.flush()
            list_id = il.id
            self.lib._event(session, "import", f"Added the import list {il.name}")
        self._wake.set()  # sync it soon
        return list_id

    def update(self, list_id: int, name: str | None = None, settings: dict | None = None,
               statuses: list[str] | None = None, monitor: str | None = None, kinds: list[str] | None = None,
               enabled: bool | None = None) -> None:
        with self.lib.Session.begin() as session:
            il = session.get(ImportList, list_id)
            if il is None:
                raise KeyError(list_id)
            clean = self._clean(il.provider, settings, statuses, monitor, kinds)
            refilter = "statuses" in clean or "kinds" in clean
            if "settings" in clean and clean["settings"] != il.settings:
                # Another user or list: start over.
                session.execute(delete(ImportListItem).where(ImportListItem.list_id == list_id))
                il.last_sync_at = None
                il.last_error = None
            for k, v in clean.items():
                setattr(il, k, v)
            if name is not None and name.strip():
                il.name = name.strip()
            if enabled is not None:
                il.enabled = enabled
                if enabled:
                    il.last_error = None
            if refilter:
                # Entries left out by the old filters get another look at the next sync.
                for item in il.items:
                    if item.state == ImportItemState.FILTERED:
                        item.state = ImportItemState.NEW
        self._wake.set()

    def delete(self, list_id: int) -> None:
        """Remove a list. Series it added stay in the library."""
        with self.lib.Session.begin() as session:
            il = session.get(ImportList, list_id)
            if il is None:
                raise KeyError(list_id)
            name = il.name
            session.delete(il)
            self.lib._event(session, "import", f"Removed the import list {name}; its series stay in the library")

    def test(self, provider: str, settings: dict) -> dict[str, Any]:
        """Read a list without saving anything: how many entries, and a few titles."""
        clean = self._clean(provider, settings, None, None, None)
        entries = self.provider(provider).fetch(clean["settings"])
        counts: dict[str, int] = {}
        for e in entries:
            if e.status:
                counts[e.status] = counts.get(e.status, 0) + 1
        return {"count": len(entries), "statuses": counts, "sample": [e.title for e in entries[:8]],
                "settings": clean["settings"]}

    # ------------------------------------------------------------ syncing

    def _passes(self, il: ImportList, item: ImportListItem) -> str | None:
        """Why an entry is left out by the list's filters (None: it is imported)."""
        if (item.kind or "").strip().lower() in lists.base.NOVEL_KINDS:
            return "a novel, not a comic"
        if item.status and item.status not in (il.statuses or []):
            return f"{lists.STATUS_NAMES.get(item.status, item.status)} is not imported by this list"
        bucket = kind_bucket(item.kind)
        if il.kinds and bucket and bucket not in il.kinds:
            return f"{item.kind} is not imported by this list"
        return None

    def sync(self, list_id: int) -> dict[str, int]:
        """Read one list and add what is new. Returns counts by outcome."""
        with self._sync_lock:
            return self._sync(list_id)

    def _sync(self, list_id: int) -> dict[str, int]:
        with self.lib.Session() as session:
            il = session.get(ImportList, list_id)
            if il is None:
                raise KeyError(list_id)
            provider, settings, name = il.provider, dict(il.settings or {}), il.name
        self.progress = {"list_id": list_id, "name": name, "done": 0, "total": 0, "step": "reading"}
        try:
            entries = self.provider(provider).fetch(settings)
        except Exception as exc:
            msg = str(exc) or exc.__class__.__name__
            log.warning("Import list %s could not be read: %s", name, msg)
            with self.lib.Session.begin() as session:
                il = session.get(ImportList, list_id)
                if il is not None:
                    first = il.last_error != msg
                    il.last_error, il.last_sync_at = msg, utcnow()
                    if first:
                        self.lib._event(session, "import", f"Import list {name} could not be read: {msg}", "warning")
            self.progress = None
            raise

        todo = self._store(list_id, entries)
        counts = {"entries": len(entries), "added": 0, "existing": 0, "unmatched": 0, "filtered": 0, "failed": 0}
        self.progress.update(step="adding", total=len(todo))
        for i, item_id in enumerate(todo):
            if self.lib._stop.is_set():
                break
            self.progress["done"] = i
            state = self._process(item_id)
            key = state.value if state is not None else "failed"
            counts[key] = counts.get(key, 0) + 1

        with self.lib.Session.begin() as session:
            il = session.get(ImportList, list_id)
            if il is not None:
                il.last_sync_at, il.last_error = utcnow(), None
                done = [f"{counts['added']} added"] if counts["added"] else []
                if counts["unmatched"]:
                    done.append(f"{counts['unmatched']} not found")
                if counts["failed"]:
                    done.append(f"{counts['failed']} failed, tried again next time")
                if done:
                    self.lib._event(session, "import", f"Import list {il.name}: " + ", ".join(done),
                                    "success" if counts["added"] and not counts["failed"] else "info")
        self.progress = None
        return counts

    def _store(self, list_id: int, entries: list[ListEntry]) -> list[int]:
        """Save the entries; drop the ones no longer on the list. Returns the ids of items to look up now."""
        now = utcnow()
        retry_before = now - timedelta(hours=max(1, self.lib.app_settings.metadata_refresh_hours))
        todo: list[int] = []
        with self.lib.Session.begin() as session:
            il = session.get(ImportList, list_id)
            have = {it.external_id: it for it in il.items}
            seen = set()
            for e in entries:
                if e.external_id in seen:
                    continue
                seen.add(e.external_id)
                item = have.get(e.external_id)
                if item is None:
                    item = ImportListItem(external_id=e.external_id, first_seen_at=now)
                    il.items.append(item)
                item.title, item.alt_titles, item.status = e.title, e.alt_titles, e.status
                item.kind = e.kind or item.kind  # keep a type learnt from the indexer
                item.url = e.url
                item.cover_url = e.cover_url or item.cover_url
                item.ids = {**(item.ids or {}), **e.ids}
                item.last_seen_at = now
            for ext, item in have.items():
                if ext not in seen:
                    session.delete(item)
            session.flush()
            for item in il.items:
                if item.external_id not in seen:
                    continue
                if item.state in (ImportItemState.NEW, ImportItemState.FILTERED):
                    why = self._passes(il, item)
                    item.state = ImportItemState.FILTERED if why else ImportItemState.NEW
                    item.note = why
                if item.state == ImportItemState.NEW or (
                        item.state == ImportItemState.UNMATCHED and
                        (item.checked_at is None or _aware(item.checked_at) < retry_before)):
                    todo.append(item.id)
        return todo

    def _existing(self, session, keys: list[str], ids: dict[str, str], names: list[str]) -> Series | None:
        for key in keys:
            if ids.get(key):
                s = session.scalar(select(Series).where(Series.indexer == key, Series.indexer_id == str(ids[key])))
                if s is not None:
                    return s
        wanted = {normalize(n) for n in names if n}
        wanted.discard("")
        if not wanted:
            return None
        for sid, title, lib_title in session.execute(select(Series.id, Series.title, Series.library_title)):
            if normalize(title) in wanted or normalize(lib_title or title) in wanted:
                return session.get(Series, sid)
        return None

    def _process(self, item_id: int) -> ImportItemState | None:
        """Find one entry and add it. Returns its new state (None when it failed and will be retried)."""
        lib = self.lib
        with lib.Session() as session:
            item = session.get(ImportListItem, item_id)
            il = item.import_list
            title, alts, ids = item.title, list(item.alt_titles or []), dict(item.ids or {})
            monitor, list_name = il.monitor, il.name
            kinds = list(il.kinds or [])
        keys = lib.indexer_keys()
        names = [title, *alts]
        state, series_id, note, kind = ImportItemState.UNMATCHED, None, None, None
        try:
            with lib.Session() as session:
                s = self._existing(session, keys, ids, [title])
                if s is not None:
                    state, series_id = ImportItemState.EXISTING, s.id
            if series_id is None:
                found = self._find(title, alts, ids, keys)
                if found is None:
                    note = "Not found on " + " or ".join(lib.indexer_for(k).name for k in keys)
                else:
                    key, indexer_id, kind, why = found
                    with lib.Session() as session:
                        s = session.scalar(select(Series).where(Series.indexer == key,
                                                                Series.indexer_id == indexer_id))
                        if s is None:
                            s = self._existing(session, [], {}, names)
                    bucket = kind_bucket(kind)
                    if s is not None:
                        state, series_id = ImportItemState.EXISTING, s.id
                    elif kinds and bucket and bucket not in kinds:
                        state, note = ImportItemState.FILTERED, f"{kind} is not imported by this list"
                    elif (kind or "").strip().lower() in lists.base.NOVEL_KINDS:
                        state, note = ImportItemState.FILTERED, "a novel, not a comic"
                    else:
                        series_id = lib.add_series(indexer_id, monitor=monitor, indexer_key=key)
                        state, note = ImportItemState.ADDED, why
                        with lib.Session.begin() as session:
                            s = session.get(Series, series_id)
                            lib._event(session, "import", f"Added {s.title} from the import list {list_name}",
                                       "info", s)
        except Exception as exc:
            log.warning("Import list entry %s (%s) failed: %s", item_id, title, exc)
            with lib.Session.begin() as session:
                item = session.get(ImportListItem, item_id)
                if item is not None:
                    item.note = f"Failed, will try again: {exc}"
            return None
        with lib.Session.begin() as session:
            item = session.get(ImportListItem, item_id)
            if item is None:
                return state
            item.state, item.series_id, item.note = state, series_id, note
            item.checked_at = utcnow()
            if kind and not item.kind:
                item.kind = kind
        return state

    def _find(self, title: str, alts: list[str], ids: dict[str, str], keys: list[str]
              ) -> tuple[str, str, str | None, str] | None:
        """(indexer key, indexer id, type, how) for an entry, or None."""
        lib = self.lib
        # An id the list already knows needs no guessing; the main indexer first.
        for key in keys[:1]:
            if ids.get(key):
                meta = lib.indexer_for(key).get_series(str(ids[key]))
                return key, meta.indexer_id, meta.type, "same id"
        best, score, confident = lib.match_indexer(title, alts)
        if best is not None and confident:
            return keys[0], best.indexer_id, best.type, f"matched by title ({score:.0%})"
        for key in keys[1:]:
            if ids.get(key):
                meta = lib.indexer_for(key).get_series(str(ids[key]))
                return key, meta.indexer_id, meta.type, "same id"
        for key in keys[1:]:
            try:
                hit, sc, conf = lib.match_indexer(title, alts, key)
            except Exception as exc:
                log.warning("%s search failed for %s: %s", key, title, exc)
                continue
            if hit is not None and conf:
                return key, hit.indexer_id, hit.type, f"matched by title on {lib.indexer_for(key).name} ({sc:.0%})"
        if best is not None and score >= AUTO_LINK * 0.8:
            log.info("Import: %s is unsure (best guess %s, %.0f%%)", title, best.title, score * 100)
        return None

    # ------------------------------------------------------------ entries

    def _item(self, session, item_id: int) -> ImportListItem:
        item = session.get(ImportListItem, item_id)
        if item is None:
            raise KeyError(item_id)
        return item

    def ignore_item(self, item_id: int, ignored: bool = True) -> None:
        with self.lib.Session.begin() as session:
            item = self._item(session, item_id)
            if ignored:
                item.state, item.note = ImportItemState.IGNORED, "Ignored by you"
            elif item.state == ImportItemState.IGNORED:
                item.state, item.note = ImportItemState.NEW, None

    def retry_item(self, item_id: int) -> ImportItemState | None:
        """Look an entry up again now (also adds back a series that was deleted from the library)."""
        with self.lib.Session.begin() as session:
            item = self._item(session, item_id)
            item.state, item.series_id, item.note = ImportItemState.NEW, None, None
        return self._process(item_id)

    def match_item(self, item_id: int, indexer_id: str, indexer_key: str | None = None) -> int:
        """Add an entry as the indexer entry the user picked. Returns the library id."""
        with self.lib.Session() as session:
            item = self._item(session, item_id)
            monitor, list_name = item.import_list.monitor, item.import_list.name
        key = indexer_key or self.lib.indexer_key
        with self.lib.Session() as session:
            existing = session.scalar(select(Series.id).where(Series.indexer == key,
                                                              Series.indexer_id == str(indexer_id)))
        sid = existing or self.lib.add_series(str(indexer_id), monitor=monitor, indexer_key=key)
        with self.lib.Session.begin() as session:
            item = self._item(session, item_id)
            item.state = ImportItemState.EXISTING if existing else ImportItemState.ADDED
            item.series_id, item.note, item.checked_at = sid, "Picked by you", utcnow()
            if not existing:
                s = session.get(Series, sid)
                self.lib._event(session, "import", f"Added {s.title} from the import list {list_name}", "info", s)
        return sid

    # ------------------------------------------------------------ schedule

    def due(self, now: datetime | None = None) -> list[int]:
        now = now or utcnow()
        with self.lib.Session() as session:
            rows = session.execute(select(ImportList.id, ImportList.last_sync_at)
                                   .where(ImportList.enabled.is_(True)).order_by(ImportList.id)).all()
        return [i for i, last in rows if last is None or _aware(last) + self.interval <= now]

    def _next_due(self) -> datetime | None:
        with self.lib.Session() as session:
            rows = session.execute(select(ImportList.last_sync_at).where(ImportList.enabled.is_(True))).all()
        if not rows:
            return None
        return min(utcnow() if last is None else _aware(last) + self.interval for (last,) in rows)

    def sync_due(self, force: bool = False) -> int:
        """Sync every enabled list that is due (all of them with ``force``). Returns how many were synced."""
        with self._sync_lock:
            ids = self.due(utcnow() + timedelta(days=36500)) if force else self.due()
            n = 0
            for list_id in ids:
                if self.lib._stop.is_set():
                    break
                try:
                    self._sync(list_id)
                except Exception:
                    pass  # recorded on the list
                n += 1
            self.last_run = utcnow()
            return n

    def sync_in_background(self, list_id: int | None = None) -> bool:
        """Start a sync now, without waiting. False when one is already running."""
        if self._sync_lock.locked():
            return False

        def run() -> None:
            try:
                if list_id is None:
                    self.sync_due(force=True)
                else:
                    self.sync(list_id)
            except Exception as exc:
                log.warning("Import list sync failed: %s", exc)

        threading.Thread(target=run, name="import-lists-now", daemon=True).start()
        return True

    @property
    def running(self) -> bool:
        return self._sync_lock.locked()

    def wake(self) -> None:
        self._wake.set()

    def loop(self) -> None:
        """Background thread: sync each enabled list every ``import_lists_interval_hours``."""
        self._started_at = utcnow()
        stop = self.lib._stop
        if self._wake.wait(timeout=START_DELAY):
            self._wake.clear()
        while not stop.is_set():
            nxt = self._next_due()
            self.next_run = nxt
            wait = 3600.0 if nxt is None else (nxt - utcnow()).total_seconds()
            if wait > 0:
                if self._wake.wait(timeout=min(wait, 3600.0)):
                    self._wake.clear()
                continue  # recompute: lists or settings may have changed
            if stop.is_set():
                break
            try:
                self.sync_due()
            except Exception:
                log.exception("Import list sync error")

    def prune_idle(self, max_idle: float | None = None) -> int:
        closed = 0
        with self._providers_lock:
            providers = list(self._providers.values())
        for p in providers:
            if hasattr(p.http, "prune_idle"):
                closed += p.http.prune_idle(max_idle)
        return closed

    def close(self) -> None:
        self._wake.set()
        for p in self._providers.values():
            p.close()
