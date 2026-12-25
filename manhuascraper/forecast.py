"""Release calendar: when the next chapter of each series is likely to come out.

Sites rarely say when the next chapter drops, so ManhuaScraper works it out:

* **Known dates.** A chapter that is out but locked (early access or premium)
  and whose site says when it turns free (Asura Scans' ``early_access_until``)
  has a known date. So does a chapter a site lists with a future date.
* **Estimates.** Otherwise the next chapter is estimated from the series' own
  release history. Chapters that came out within a few hours of each other
  count as one release (sites often post two or three at once, or upload a
  whole back catalogue in one go). The usual gap between releases is the
  median of the last few gaps; a gap close to a whole number of weeks is
  rounded to it, so a weekly series stays on its weekday.
* **Confidence.** High when there are many releases at a steady rhythm, low
  when there are few or they are irregular. Estimates further ahead lose
  confidence.
* **Hiatus and delays.** The indexer (MangaUpdates, MangaDex) can say a
  series is on hiatus. Independently of that, a series whose next chapter is
  well past its usual rhythm is *delayed*, and one that has been quiet for
  several times its usual gap is *probably on hiatus*. When the indexer says
  hiatus but chapters still come out on time, the chapters win.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from collections.abc import Collection
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from .db import Chapter, ChapterRelease, DownloadState, Series
from .sources.base import SeriesStatus

#: Chapters published closer together than this form one release.
BATCH_GAP = timedelta(hours=20)
#: Only this much history counts towards the rhythm.
HISTORY = timedelta(days=400)
#: At most this many gaps (the most recent ones) count towards the rhythm.
MAX_GAPS = 12
#: A series needs this many releases before ManhuaScraper estimates anything.
MIN_RELEASES = 3
#: Without a usable rhythm, a series this quiet is probably on hiatus.
QUIET = timedelta(days=90)

CONFIDENCE = ("low", "medium", "high")

# Status of a series in the calendar.
ON_SCHEDULE = "on_schedule"
DELAYED = "delayed"
HIATUS = "hiatus"
ENDED = "ended"
UNKNOWN = "unknown"


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


@dataclass
class Release:
    """One or more chapters that came out together."""

    at: datetime  # when the first chapter of the batch came out
    numbers: list[float]
    last_at: datetime  # when the last one did


def group_releases(chapters: list[tuple[float, datetime]], gap: timedelta = BATCH_GAP) -> list[Release]:
    """Group (number, published_at) pairs into releases, oldest first."""
    out: list[Release] = []
    for number, at in sorted(chapters, key=lambda c: c[1]):
        # A batch never spans more than two gaps, so a fast series never chains into one release.
        if out and at - out[-1].last_at <= gap and at - out[-1].at <= 2 * gap:
            out[-1].numbers.append(number)
            out[-1].last_at = at
        else:
            out.append(Release(at=at, numbers=[number], last_at=at))
    return out


@dataclass
class Cadence:
    interval_days: float  # usual gap between releases
    weekly: bool  # rounded to a whole number of weeks
    releases: int  # releases the rhythm is based on
    spread: float  # how irregular the gaps are (0 = perfectly regular)
    confidence: str
    chapters_per_release: int

    @property
    def interval(self) -> timedelta:
        return timedelta(days=self.interval_days)

    def describe(self) -> str:
        d = self.interval_days
        if self.weekly:
            weeks = round(d / 7)
            return "every week" if weeks == 1 else f"every {weeks} weeks"
        if abs(d - 1) < 0.25:
            return "every day"
        if d < 1:
            return f"every {round(d * 24)} hours"
        return f"every {d:.0f} days" if d >= 2 else f"every {d:.1f} days"


def _snap(days: float) -> tuple[float, bool]:
    """Round to a whole number of weeks (or to a day) when the gap is close to it."""
    for weeks in (1, 2, 3, 4):
        target = 7 * weeks
        if abs(days - target) <= 0.15 * target:
            return float(target), True
    if 0.75 <= days <= 1.3:
        return 1.0, False
    return days, False


def estimate_cadence(releases: list[Release], now: datetime | None = None) -> Cadence | None:
    """The usual rhythm of a series, or None with too little history."""
    now = now or datetime.now(timezone.utc)
    recent = [r for r in releases if r.at >= now - HISTORY]
    if len(recent) < MIN_RELEASES:
        return None
    recent = recent[-(MAX_GAPS + 1):]
    gaps = [(b.at - a.at).total_seconds() / 86400 for a, b in zip(recent, recent[1:])]
    median = statistics.median(gaps)
    if median <= 0:
        return None
    spread = statistics.median(abs(g - median) for g in gaps) / median
    interval, weekly = _snap(median)
    n = len(gaps)
    if n >= 6 and spread <= 0.15:
        confidence = "high"
    elif n >= 3 and spread <= 0.35:
        confidence = "medium"
    else:
        confidence = "low"
    # The first release in the window may be a back catalogue upload: skip it.
    sizes = [len(r.numbers) for r in recent[1:]] or [1]
    per_release = max(1, round(statistics.median(sizes)))
    return Cadence(interval_days=interval, weekly=weekly, releases=len(recent), spread=round(spread, 3),
                   confidence=confidence, chapters_per_release=per_release)


def _lower(conf: str, steps: int) -> str:
    return CONFIDENCE[max(0, CONFIDENCE.index(conf) - steps)]


def _tolerance(c: Cadence) -> timedelta:
    """How late a release can be before the series counts as delayed."""
    share = 0.5 if c.confidence == "low" else 0.3
    return max(timedelta(days=1), timedelta(days=c.interval_days * share))


def _quiet_limit(c: Cadence) -> timedelta:
    """How long without a release before the series is probably on hiatus."""
    return max(timedelta(days=c.interval_days * 4), c.interval + timedelta(days=28))


@dataclass
class Forecast:
    series_id: int
    title: str
    monitored: bool
    status: str  # on_schedule, delayed, hiatus, ended, unknown
    #: Who says it is on hiatus: "indexer" or "detected" (from the dates).
    hiatus_source: str | None = None
    indexer_status: str | None = None
    note: str | None = None
    last_release_at: datetime | None = None
    last_chapter: float | None = None
    next_chapter: float | None = None
    next_at: datetime | None = None
    next_kind: str | None = None  # known or estimate
    next_source: str | None = None  # site, for a known date
    confidence: str | None = None
    interval_days: float | None = None
    rhythm: str | None = None
    releases: int = 0
    overdue_days: float | None = None
    cadence: Cadence | None = field(default=None, repr=False)
    expected_at: datetime | None = None  # first estimate (may be in the past when late)
    known: list[dict] = field(default_factory=list, repr=False)

    def json(self) -> dict:
        d = asdict(self)
        d.pop("cadence")
        d.pop("known")
        for k in ("last_release_at", "next_at", "expected_at"):
            d[k] = _iso(d[k])
        if d["overdue_days"] is not None:
            d["overdue_days"] = round(d["overdue_days"], 1)
        if d["interval_days"] is not None:
            d["interval_days"] = round(d["interval_days"], 2)
        return d


def _next_number(last: float | None) -> float:
    return math.floor(last) + 1 if last is not None else 1.0


def build_forecast(series_id: int, title: str, monitored: bool, status: SeriesStatus | None,
                   chapters: list[tuple[float, datetime | None]], known: list[dict],
                   now: datetime | None = None, *, last_chapter: float | None = None) -> Forecast:
    """Work out one series' forecast from its chapters.

    ``chapters``: (number, published_at) of every chapter the sites list.
    ``known``: locked chapters with a known free date: dicts with
    ``number``, ``at`` and ``source``.
    """
    now = now or datetime.now(timezone.utc)
    status = status or SeriesStatus.UNKNOWN
    dated = [(n, _aware(at)) for n, at in chapters if at is not None]
    past = [(n, at) for n, at in dated if at <= now]
    future = [{"number": n, "at": at, "source": None} for n, at in dated if at > now]
    releases = group_releases(past)
    last = releases[-1] if releases else None
    numbers = [n for n, _ in chapters]
    highest = max(numbers) if numbers else None
    if last_chapter is not None:
        highest = max(highest, last_chapter) if highest is not None else last_chapter
    f = Forecast(series_id=series_id, title=title, monitored=monitored, status=UNKNOWN,
                 indexer_status=status.value if status else None,
                 last_release_at=last.at if last else None,
                 last_chapter=highest, releases=len(releases))
    f.known = sorted([k for k in known if _aware(k["at"]) > now] + future, key=lambda k: _aware(k["at"]))
    if f.known:
        first = f.known[0]
        f.next_at, f.next_kind, f.next_source = _aware(first["at"]), "known", first.get("source")
        f.next_chapter, f.confidence = first["number"], "high"

    if status in (SeriesStatus.COMPLETED, SeriesStatus.CANCELLED):
        f.status = ENDED
        f.note = "Completed" if status == SeriesStatus.COMPLETED else "Cancelled"
        return f

    cadence = estimate_cadence(releases, now)
    f.cadence = cadence
    if cadence is None:
        if status == SeriesStatus.HIATUS:
            f.status, f.hiatus_source = HIATUS, "indexer"
        elif last and now - last.at > QUIET:
            f.status, f.hiatus_source = HIATUS, "detected"
            f.note = f"No new chapter for {(now - last.at).days} days"
        if f.status == UNKNOWN and not f.known:
            f.note = "Not enough releases yet to estimate the next one"
        return f

    f.interval_days = cadence.interval_days
    f.rhythm = cadence.describe()
    assert last is not None
    expected = last.at + cadence.interval
    f.expected_at = expected
    since = now - last.at
    late = now - expected
    on_time = late <= _tolerance(cadence)

    if since > _quiet_limit(cadence):
        f.status, f.hiatus_source = HIATUS, ("indexer" if status == SeriesStatus.HIATUS else "detected")
        f.overdue_days = late.total_seconds() / 86400
        f.note = (f"No new chapter for {since.days} days; it usually comes out {f.rhythm}")
        return f
    if status == SeriesStatus.HIATUS and not on_time:
        f.status, f.hiatus_source = HIATUS, "indexer"
        f.overdue_days = max(0.0, late.total_seconds() / 86400)
        return f
    if status == SeriesStatus.HIATUS:
        f.note = "Listed as on hiatus, but chapters still come out on time"

    if on_time:
        f.status = ON_SCHEDULE
    else:
        f.status = DELAYED
        f.overdue_days = late.total_seconds() / 86400
        f.note = f"Expected {late.days or 1} day{'s' if late.days != 1 else ''} ago; it usually comes out {f.rhythm}"

    if f.next_kind != "known":
        f.next_kind = "estimate"
        f.next_chapter = _next_number(f.last_chapter)
        f.confidence = cadence.confidence
        # When late, the next chapter could come any day now.
        f.next_at = expected if on_time else now
        if not on_time:
            f.confidence = _lower(cadence.confidence, 1)
    return f


def projections(f: Forecast, start: datetime, end: datetime, now: datetime | None = None) -> list[dict]:
    """Calendar entries from a forecast, between start and end: known dates and estimates.

    Estimates follow the series' rhythm from its last release. The first one
    can lie in the past: then it is shown on its date as ``late`` (or as a
    ``due`` estimate while it is still within the usual margin). A late
    series gets no further estimates until its next chapter is out.
    """
    now = now or datetime.now(timezone.utc)
    out: list[dict] = []
    for k in f.known:
        at = _aware(k["at"])
        if start <= at < end:
            out.append({"kind": "known", "at": at, "numbers": [k["number"]], "source": k.get("source"),
                        "confidence": "high"})
    c = f.cadence
    if c is None or f.status not in (ON_SCHEDULE, DELAYED) or f.expected_at is None:
        return out
    highest = [x for x in (f.last_chapter, *(k["number"] for k in f.known)) if x is not None]
    number = _next_number(max(highest) if highest else None)
    per = c.chapters_per_release
    at, k, nth = f.expected_at, 0, 0
    while at < end and k < 1000:
        if at < now:
            # Only the release that should have come out last can be missing:
            # the ones before it came out (or this would be a hiatus).
            if k == 0:
                if start <= at:
                    entry = {"at": at, "numbers": _span(number, per), "confidence": _lower(c.confidence, 1)}
                    if f.status == DELAYED:
                        entry.update(kind="late", overdue_days=round(f.overdue_days or 0, 1))
                    else:
                        entry.update(kind="estimate", due=True, confidence=c.confidence)
                    out.append(entry)
                number += per
        elif f.status == DELAYED:
            break  # a late series: no guesses past the chapter it owes
        else:
            if at >= start:
                conf = c.confidence
                if nth >= 2:
                    conf = _lower(conf, 1)
                if nth >= 6:
                    conf = "low"
                out.append({"kind": "estimate", "at": at, "numbers": _span(number, per), "confidence": conf})
            nth += 1
            number += per
        k += 1
        at = f.expected_at + k * c.interval
    return out


def _span(first: float, count: int) -> list[float]:
    return [first + i for i in range(count)]


# ---------------------------------------------------------------- database


def _load_one(lib, series_id: int):
    with lib.Session() as session:
        series = session.execute(
            select(Series.id, Series.title, Series.monitored, Series.status).where(Series.id == series_id)
        ).all()
        chapters = session.execute(
            select(Chapter.number, Chapter.published_at).where(Chapter.series_id == series_id)
        ).all()
        known_rows = session.execute(
            select(Chapter.number, ChapterRelease.free_at, ChapterRelease.source)
            .join(ChapterRelease, ChapterRelease.chapter_id == Chapter.id)
            .where(Chapter.series_id == series_id, ChapterRelease.free_at.is_not(None),
                   ChapterRelease.blocked.is_(False), Chapter.locked.is_(True))
        ).all()
    known: dict[float, dict] = {}
    for number, at, source in known_rows:
        at = _aware(at)
        cur = known.get(number)
        if cur is None or at < cur["at"]:
            known[number] = {"number": number, "at": at, "source": source}
    return series, chapters, known


def _load_window(lib, now: datetime, start: datetime | None = None, end: datetime | None = None,
                 hidden: Collection[int] = ()):
    """Load only the chapters needed for forecasts and (optionally) a calendar range.

    Avoids loading the entire ``chapters`` table into RAM: ``estimate_cadence`` only
    inspects releases within ``HISTORY`` (400 days), and ``calendar`` only needs
    chapters inside ``[start - BATCH_GAP, end)``. Per-series highest chapter numbers
    and long-quiet series' last dates come from covering indexes.
    """
    from sqlalchemy import func

    hidden_set = set(hidden) if hidden else set()
    # Extra 3-day margin covers BATCH_GAP grouping at boundaries and ISO string/TZ edges.
    cadence_cutoff = now - HISTORY - timedelta(days=3)
    window_cutoff = (start - timedelta(days=3)) if start is not None else cadence_cutoff
    sql_cutoff = min(cadence_cutoff, window_cutoff)
    range_lo = (start - BATCH_GAP) if start is not None else None
    all_states = list(DownloadState)

    cadence_chapters: dict[int, list[tuple[float, datetime]]] = defaultdict(list)
    range_rows: dict[int, list[tuple[float, datetime, DownloadState, bool, bool]]] = defaultdict(list)
    known: dict[int, dict[float, dict]] = defaultdict(dict)

    with lib.Session() as session:
        series = [row for row in session.execute(
            select(Series.id, Series.title, Series.monitored, Series.status)
        ) if row.id not in hidden_set]
        if not series:
            return [], {}, cadence_chapters, range_rows, known

        wanted_ids = {row.id for row in series}
        ended_ids = {row.id for row in series if row.status in (SeriesStatus.COMPLETED, SeriesStatus.CANCELLED)}

        # Covering index scan on (series_id, number) -> 1 row per series.
        max_num = {sid: num for sid, num in session.execute(
            select(Chapter.series_id, func.max(Chapter.number)).group_by(Chapter.series_id)
        ) if sid in wanted_ids and num is not None}

        # Index range scan on ix_chapters_newest(state, published_at, number), streamed without .all().
        cq = (select(Chapter.series_id, Chapter.number, Chapter.published_at, Chapter.state, Chapter.locked,
                     Chapter.ignored)
              .where(Chapter.state.in_(all_states), Chapter.published_at >= sql_cutoff))
        for sid, number, pub, state, locked, ignored in session.execute(cq):
            if sid not in wanted_ids or pub is None:
                continue
            at = _aware(pub)
            if sid not in ended_ids and at >= cadence_cutoff:
                cadence_chapters[sid].append((number, at))
            elif sid in ended_ids and at > now:
                cadence_chapters[sid].append((number, at))
            if range_lo is not None and end is not None and range_lo <= at < end and at <= now:
                range_rows[sid].append((number, at, state, bool(locked), bool(ignored)))

        # Active series with no chapters in the last ~403 days only need their single most recent
        # past release date to tell detected hiatus from unknown (covering index on series_id, published_at).
        quiet_ids = [row.id for row in series if row.id not in ended_ids and row.id not in cadence_chapters]
        for i in range(0, len(quiet_ids), 500):
            batch = quiet_ids[i:i + 500]
            for sid, last_pub in session.execute(
                select(Chapter.series_id, func.max(Chapter.published_at))
                .where(Chapter.series_id.in_(batch), Chapter.published_at.is_not(None))
                .group_by(Chapter.series_id)
            ):
                if last_pub is not None:
                    cadence_chapters[sid].append((max_num.get(sid, 0.0), _aware(last_pub)))

        kq = (select(Chapter.series_id, Chapter.number, ChapterRelease.free_at, ChapterRelease.source)
              .join(ChapterRelease, ChapterRelease.chapter_id == Chapter.id)
              .where(ChapterRelease.free_at.is_not(None), ChapterRelease.blocked.is_(False),
                     Chapter.locked.is_(True)))
        for sid, number, at, source in session.execute(kq):
            if sid not in wanted_ids:
                continue
            at = _aware(at)
            cur = known[sid].get(number)
            if cur is None or at < cur["at"]:
                known[sid][number] = {"number": number, "at": at, "source": source}

    return series, max_num, cadence_chapters, range_rows, known


def forecasts(lib, now: datetime | None = None, series_id: int | None = None) -> tuple[list[Forecast], dict]:
    now = now or datetime.now(timezone.utc)
    if series_id is not None:
        series, chapters, known = _load_one(lib, series_id)
        out = [build_forecast(sid, title, monitored, status, [(n, pub) for n, pub in chapters],
                              list(known.values()), now)
               for sid, title, monitored, status in series]
        return out, {series_id: chapters} if series else {}
    series, max_num, cadence_chapters, _range_rows, known = _load_window(lib, now)
    out = []
    for sid, title, monitored, status in series:
        out.append(build_forecast(sid, title, monitored, status, cadence_chapters.get(sid, []),
                                  list(known.get(sid, {}).values()), now, last_chapter=max_num.get(sid)))
    return out, cadence_chapters


def series_forecast(lib, series_id: int, now: datetime | None = None) -> dict | None:
    found, _ = forecasts(lib, now, series_id)
    return found[0].json() if found else None


def calendar(lib, start: datetime, end: datetime, now: datetime | None = None,
             hidden: Collection[int] = ()) -> dict:
    """Everything the Calendar page shows between start and end, leaving out the ``hidden`` series."""
    now = now or datetime.now(timezone.utc)
    series, max_num, cadence_chapters, range_rows, known = _load_window(lib, now, start, end, hidden)
    entries: list[dict] = []
    watch: list[dict] = []
    counts: dict[str, int] = defaultdict(int)
    for sid, title, monitored, status in series:
        ch_dates = cadence_chapters.pop(sid, [])
        f = build_forecast(sid, title, monitored, status, ch_dates,
                           list(known.pop(sid, {}).values()), now, last_chapter=max_num.get(sid))
        counts[f.status] += 1
        if f.status in (DELAYED, HIATUS):
            watch.append(f.json())
        base = {"series_id": f.series_id, "title": f.title, "monitored": f.monitored, "status": f.status}
        # What came out: one entry per release, with how much of it is downloaded.
        rows = range_rows.pop(sid, [])
        if rows:
            in_range = [(n, at) for n, at, _st, _lk, _ig in rows]
            state = {n: (st, lk, ig) for n, _at, st, lk, ig in rows}
            for rel in group_releases(in_range):
                if not start <= rel.at < end:
                    continue
                got = [state[n] for n in rel.numbers]
                entries.append({**base, "kind": "released", "at": rel.at, "numbers": sorted(rel.numbers),
                                "downloaded": sum(1 for st, _lk, _ig in got if st == DownloadState.DOWNLOADED),
                                "locked": sum(1 for _st, lk, _ig in got if lk),
                                "ignored": sum(1 for _st, _lk, ig in got if ig)})
        for p in projections(f, start, end, now):
            entries.append({**base, **p})
    entries.sort(key=lambda e: (e["at"], e["title"].lower()))
    for e in entries:
        e["at"] = _iso(e["at"])
    watch.sort(key=lambda f: (f["status"] != DELAYED, -(f["overdue_days"] or 0), f["title"].lower()))
    return {
        "start": _iso(start), "end": _iso(end), "now": _iso(now),
        "entries": entries,
        "watch": watch,
        "counts": dict(counts),
    }


def upcoming(lib, days: int = 30, now: datetime | None = None, hidden: Collection[int] = ()) -> list[dict]:
    """Known and estimated releases from now on (for the iCal feed)."""
    now = now or datetime.now(timezone.utc)
    data = calendar(lib, now, now + timedelta(days=days), now, hidden)
    return [e for e in data["entries"] if e["kind"] in ("known", "estimate", "late")]
