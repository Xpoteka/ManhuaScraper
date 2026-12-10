"""Per-series chapter counts and the library filters built on them.

Every number the library shows (progress bars, filters, sorts, footer totals,
statistics) comes from :func:`chapter_counts`, so they all agree on what
"missing" means:

* **missing**: not downloaded, not queued, not failed, and at least one site
  offers it for free right now, so it can be downloaded. Chapters waiting in
  the download queue are *queued*, not missing.
* **unavailable**: known, but no site offers it any more (the site entry was
  unlinked, or its copy blocked). It cannot be downloaded, so it never counts
  as missing and is left out of the progress total.
* **queued**: waiting in the download queue (or downloading right now).
  **retrying** is the part of it that failed once and waits for another try;
  those series show under "Has failures" too.
* **locked** / **ignored**: early access on every site, or skipped by the user.
* **available**: what a complete series has on disk: everything except locked,
  ignored and unavailable chapters.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Iterable

from sqlalchemy import case, exists, func, select

from .db import Chapter, ChapterRelease, DownloadState


def chapter_counts(session, series_id: int | None = None) -> dict[int, dict[str, int]]:
    """Chapter counts per series id. Series without chapters are absent."""
    return chapter_counts_and_latest(session, series_id)[0]


def chapter_counts_and_latest(session, series_id: int | None = None
                              ) -> tuple[dict[int, dict[str, int]], dict[int, datetime | None]]:
    """:func:`chapter_counts`, and when each series' newest chapter came out, from one pass over the chapters.

    The library asks for both for every series, so this is the query a big library waits on. A downloaded
    chapter counts the same whether a site still offers it, so only the others are looked up in the releases
    (through the ``ix_chapter_releases_usable`` index, without reading the release rows).
    """
    on_site = exists().where(ChapterRelease.chapter_id == Chapter.id, ChapterRelease.blocked.is_(False))
    has_release = case(
        (Chapter.state == DownloadState.DOWNLOADED, 1),
        (Chapter.ignored.is_(True), 1),
        (Chapter.locked.is_(True), 1),
        (Chapter.state == DownloadState.SKIPPED, 1),
        (on_site, 1),
        else_=0,
    )
    had_error = case((Chapter.error.is_not(None), 1), else_=0)
    keys = (Chapter.series_id, Chapter.state, Chapter.locked, Chapter.ignored, has_release, had_error)
    q = select(*keys, func.count(), func.max(Chapter.published_at)).group_by(*keys)
    if series_id is not None:
        q = q.where(Chapter.series_id == series_id)
    out: dict[int, dict[str, int]] = {}
    latest: dict[int, datetime | None] = {}
    for sid, state, locked, ignored, released, error, n, newest in session.execute(q):
        c = out.setdefault(sid, dict.fromkeys(COUNT_KEYS, 0))
        if newest is not None and (latest.get(sid) is None or newest > latest[sid]):
            latest[sid] = newest
        c["chapter_count"] += n
        if state == DownloadState.DOWNLOADED:
            c["downloaded_count"] += n
        elif ignored:
            c["ignored_count"] += n
        elif locked or state == DownloadState.SKIPPED:
            c["locked_count"] += n
        elif not released:
            c["unavailable_count"] += n
        elif state == DownloadState.MISSING:
            c["missing_count"] += n
        if state in (DownloadState.QUEUED, DownloadState.DOWNLOADING):
            c["queued_count"] += n
            if error and state == DownloadState.QUEUED:
                c["retrying_count"] += n  # failed, and queued again for another try
        elif state == DownloadState.FAILED:
            c["failed_count"] += n
    for c in out.values():
        c["available_count"] = c["chapter_count"] - c["ignored_count"] - c["locked_count"] - c["unavailable_count"]
    return out, latest


COUNT_KEYS = ("chapter_count", "downloaded_count", "missing_count", "queued_count", "retrying_count", "failed_count",
              "locked_count", "ignored_count", "unavailable_count", "available_count")
EMPTY_COUNTS = dict.fromkeys(COUNT_KEYS, 0)


def all_downloaded(s: dict) -> bool:
    """Every chapter that can be downloaded is on disk (and there is at least one)."""
    return s["available_count"] > 0 and s["downloaded_count"] >= s["available_count"]




# ================================================================== filters, the Sonarr way
#
# A filter is a list of conditions, all of which must hold (AND). A condition is
# ``{"key": field, "type": operator, "value": ...}``. When the value is a list,
# the condition holds if *any* value matches, except for the negative operators
# (``notEqual``, ``notContains``), which need *every* value to match: "status is
# not Completed or Cancelled" leaves out both. This is how Sonarr's library
# filters and custom filters work, field types and operator names included, so
# a custom filter reads the same as it would there.
#
# The predefined filters (All, Monitored, ...) are built from the same fields,
# and custom filters are stored in the ``custom_filters`` table. Both are tested
# here, on the server, so the library, the API (``/api/series?filter=``) and the
# tests agree on which series a filter shows.

#: Operators each field type offers, in the order the filter builder lists them.
OPERATORS: dict[str, list[tuple[str, str]]] = {
    "bool": [("equal", "is"), ("notEqual", "is not")],
    "exact": [("equal", "is"), ("notEqual", "is not")],
    "array": [("contains", "contains"), ("notContains", "does not contain")],
    "string": [("contains", "contains"), ("notContains", "does not contain"), ("equal", "equals"),
               ("notEqual", "does not equal"), ("startsWith", "starts with"), ("notStartsWith", "does not start with"),
               ("endsWith", "ends with"), ("notEndsWith", "does not end with")],
    "number": [("equal", "equals"), ("greaterThan", "greater than"), ("greaterThanOrEqual", "greater than or equal"),
               ("lessThan", "less than"), ("lessThanOrEqual", "less than or equal"), ("notEqual", "not equal")],
    "date": [("lessThan", "is before"), ("greaterThan", "is after"), ("inLast", "in the last"),
             ("notInLast", "not in the last"), ("inNext", "in the next"), ("notInNext", "not in the next")],
}
NEGATIVE = {"notEqual", "notContains"}
#: Units for the relative date operators ("in the last 2 weeks").
TIME_UNITS = {"hours": timedelta(hours=1), "days": timedelta(days=1), "weeks": timedelta(weeks=1),
              "months": timedelta(days=30), "years": timedelta(days=365)}


def _progress(s: dict) -> int:
    """Downloaded share of what can be downloaded, in whole percent, rounded down so only a complete series is
    at 100 (99.6% is 99). Nothing to download counts as 100, like Sonarr."""
    avail = s["available_count"]
    return 100 * min(s["downloaded_count"], avail) // avail if avail else 100


def _year(s: dict) -> int | None:
    try:
        return int(str(s.get("year") or "")[:4])
    except ValueError:
        return None


@dataclass(frozen=True)
class Field:
    label: str
    type: str  # a key of OPERATORS
    get: Callable[[dict], Any]
    #: Fixed choices for "exact" and "array" fields: value -> label. Fields without
    #: them take their choices from the library (see :func:`field_options`).
    options: dict[str, str] | None = None


STATUS_OPTIONS = {"ongoing": "Ongoing", "completed": "Completed", "hiatus": "On hiatus", "cancelled": "Cancelled",
                  "unknown": "Unknown"}
MATCH_OPTIONS = {"linked": "Matched", "pending": "Matching", "review": "Needs a match", "none": "Site details only"}

#: Everything a filter can test, by key: what the filter builder offers.
FIELDS: dict[str, Field] = {
    "monitored": Field("Monitored", "bool", lambda s: bool(s["monitored"])),
    "status": Field("Status", "exact", lambda s: s["status"], STATUS_OPTIONS),
    "type": Field("Type", "exact", lambda s: (s.get("type") or "").lower() or None),
    "title": Field("Title", "string", lambda s: s["title"]),
    "genres": Field("Genres", "array", lambda s: s.get("genres") or []),
    "authors": Field("Authors", "array", lambda s: s.get("authors") or []),
    "artists": Field("Artists", "array", lambda s: s.get("artists") or []),
    "sources": Field("Sites", "array", lambda s: s.get("sources") or []),
    "site_count": Field("Number of sites", "number", lambda s: len(s.get("sources") or [])),
    "index_state": Field("Metadata", "exact", lambda s: s["index_state"], MATCH_OPTIONS),
    "adult": Field("Adult (18+)", "bool", lambda s: bool(s.get("adult"))),
    "year": Field("Year", "number", _year),
    "added": Field("Added", "date", lambda s: s.get("added_at")),
    "latest_chapter_at": Field("Latest chapter out", "date", lambda s: s.get("latest_chapter_at")),
    "last_checked": Field("Last checked", "date", lambda s: s.get("last_checked_at")),
    "progress": Field("Chapter progress (%)", "number", _progress),
    "chapter_count": Field("Chapters", "number", lambda s: s["chapter_count"]),
    "downloaded_count": Field("Downloaded chapters", "number", lambda s: s["downloaded_count"]),
    "missing_count": Field("Missing chapters", "number", lambda s: s["missing_count"]),
    "queued_count": Field("Queued chapters", "number", lambda s: s["queued_count"]),
    "failed_count": Field("Failed chapters", "number", lambda s: s["failed_count"] + s["retrying_count"]),
    "locked_count": Field("Locked chapters", "number", lambda s: s["locked_count"]),
    "ignored_count": Field("Ignored chapters", "number", lambda s: s["ignored_count"]),
    "unavailable_count": Field("Chapters on no site", "number", lambda s: s["unavailable_count"]),
    "missing": Field("Missing chapters (monitored)", "bool", lambda s: bool(s["monitored"] and s["missing_count"] > 0)),
    "downloading": Field("Downloading", "bool", lambda s: s["queued_count"] > 0),
    "has_failures": Field("Has failures", "bool", lambda s: s["failed_count"] + s["retrying_count"] > 0),
    "complete": Field("All downloaded", "bool", all_downloaded),
}


def _cond(key: str, value: Any, type_: str = "equal") -> dict:
    return {"key": key, "type": type_, "value": value}


#: The predefined library filters, in menu order: key -> (label, conditions).
PREDEFINED: dict[str, tuple[str, list[dict]]] = {
    "all": ("All", []),
    "monitored": ("Monitored", [_cond("monitored", [True])]),
    "unmonitored": ("Unmonitored", [_cond("monitored", [False])]),
    "ongoing": ("Ongoing", [_cond("status", ["ongoing"])]),
    "completed": ("Completed", [_cond("status", ["completed"])]),
    "hiatus": ("On hiatus", [_cond("status", ["hiatus"])]),
    "cancelled": ("Cancelled", [_cond("status", ["cancelled"])]),
    "missing": ("Missing chapters", [_cond("missing", [True])]),
    "queued": ("Downloading", [_cond("downloading", [True])]),
    "failed": ("Has failures", [_cond("has_failures", [True])]),
    "downloaded": ("All downloaded", [_cond("complete", [True])]),
    "review": ("Needs a metadata match", [_cond("index_state", ["review"])]),
    "nosite": ("Not on any site", [_cond("site_count", 0)]),
}


class FilterError(ValueError):
    """A custom filter that cannot be saved; the message says why."""


def _as_utc(d: Any) -> datetime | None:
    if d is None or d == "":
        return None
    if isinstance(d, str):
        try:
            d = datetime.fromisoformat(d.replace("Z", "+00:00"))
        except ValueError:
            return None
    if isinstance(d, date) and not isinstance(d, datetime):
        d = datetime.combine(d, datetime.min.time())
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _test_date(item: Any, value: Any, op: str, now: datetime) -> bool:
    when = _as_utc(item)
    if when is None:
        return False  # a series that never had the date never matches, as in Sonarr
    if op in ("lessThan", "greaterThan"):
        edge = _as_utc(value)
        if edge is None:
            return False
        return when < edge if op == "lessThan" else when >= edge + timedelta(days=1) if len(str(value)) == 10 \
            else when > edge
    span = TIME_UNITS[value["time"]] * float(value["value"])
    if op == "inLast":
        return now - span <= when <= now
    if op == "notInLast":
        return when < now - span
    if op == "inNext":
        return now <= when <= now + span
    if op == "notInNext":
        return when > now + span
    return False


def _test(ftype: str, item: Any, value: Any, op: str, now: datetime) -> bool:
    """One value against one operator."""
    if ftype == "date":
        return _test_date(item, value, op, now)
    if ftype == "array":
        has = any(str(v).lower() == str(value).lower() for v in item)
        return has if op == "contains" else not has
    if item is None:
        return op in NEGATIVE or op.startswith("not")  # an unknown year is not 2020, and does not equal it
    if ftype == "string":
        a, b = str(item).lower(), str(value).lower()
        base = op[3].lower() + op[4:] if op.startswith("not") else op
        hit = {"contains": b in a, "equal": a == b, "startsWith": a.startswith(b), "endsWith": a.endswith(b)}[base]
        return not hit if op.startswith("not") else hit
    if ftype == "number":
        a, b = float(item), float(value)
        return {"equal": a == b, "notEqual": a != b, "greaterThan": a > b, "greaterThanOrEqual": a >= b,
                "lessThan": a < b, "lessThanOrEqual": a <= b}[op]
    # bool and exact
    if ftype == "exact":
        item, value = str(item).lower(), str(value).lower()
    return (item == value) if op == "equal" else (item != value)


def condition_matches(cond: dict, s: dict, now: datetime | None = None) -> bool:
    field = FIELDS.get(cond.get("key"))
    if field is None:
        return False  # Sonarr: a filter that cannot be tested shows nothing
    op = cond.get("type") or "equal"
    item, value, now = field.get(s), cond.get("value"), now or datetime.now(timezone.utc)
    if isinstance(value, list):
        if not value:
            return True  # nothing picked yet: the condition does not narrow anything
        tests = (_test(field.type, item, v, op, now) for v in value)
        return all(tests) if op in NEGATIVE else any(tests)
    return _test(field.type, item, value, op, now)


def matches(conditions: list[dict], s: dict, now: datetime | None = None) -> bool:
    """Does a series (as /api/series returns it) pass every condition of a filter?"""
    now = now or datetime.now(timezone.utc)
    return all(condition_matches(c, s, now) for c in conditions)


def matching_filters(s: dict, custom: Iterable[tuple[int, list[dict]]] = (),
                     now: datetime | None = None) -> list[str | int]:
    """Keys of the predefined filters, and ids of the custom filters, a series shows up in."""
    now = now or datetime.now(timezone.utc)
    return [k for k, (_, conds) in PREDEFINED.items() if matches(conds, s, now)] + \
        [fid for fid, conds in custom if matches(conds, s, now)]


def _check_value(field: Field, key: str, op: str, v: Any) -> Any:
    if field.type == "bool":
        if not isinstance(v, bool):
            raise FilterError(f"{field.label}: pick yes or no")
        return v
    if field.type == "number":
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            try:
                v = float(v)
            except (TypeError, ValueError):
                raise FilterError(f"{field.label}: enter a number") from None
        return int(v) if float(v).is_integer() else float(v)
    if field.type == "date":
        if op in ("lessThan", "greaterThan"):
            if _as_utc(v) is None:
                raise FilterError(f"{field.label}: enter a date (YYYY-MM-DD)")
            return str(v)
        if not isinstance(v, dict) or v.get("time") not in TIME_UNITS:
            raise FilterError(f"{field.label}: pick a number of {', '.join(TIME_UNITS)}")
        try:
            n = float(v.get("value"))
        except (TypeError, ValueError):
            raise FilterError(f"{field.label}: enter how many {v['time']}") from None
        if n < 0:
            raise FilterError(f"{field.label}: enter a positive number")
        return {"time": v["time"], "value": int(n) if n.is_integer() else n}
    if not isinstance(v, str) or not v.strip():
        raise FilterError(f"{field.label}: enter a value")
    v = v.strip()
    if field.options and v.lower() not in field.options:
        raise FilterError(f"{field.label}: {v!r} is not one of {', '.join(field.options.values())}")
    return v


def clean_conditions(conditions: Any) -> list[dict]:
    """Check the conditions of a custom filter before saving it. Raises FilterError."""
    if not isinstance(conditions, list) or not conditions:
        raise FilterError("Add at least one condition")
    out = []
    for c in conditions:
        if not isinstance(c, dict):
            raise FilterError("Each condition needs a field, a test and a value")
        key, op, value = c.get("key"), c.get("type") or "equal", c.get("value")
        field = FIELDS.get(key)
        if field is None:
            raise FilterError(f"Unknown field {key!r}")
        if op not in dict(OPERATORS[field.type]):
            raise FilterError(f"{field.label} cannot use {op!r}")
        values = value if isinstance(value, list) else [value]
        if field.type == "date" and isinstance(value, dict):
            values = [value]
        if not values:
            raise FilterError(f"{field.label}: pick at least one value")
        values = [_check_value(field, key, op, v) for v in values]
        multi = field.type in ("bool", "exact", "array", "string")
        out.append({"key": key, "type": op, "value": values if multi else values[0]})
    return out


def field_options(series: list[dict]) -> dict[str, list[dict]]:
    """The choices the filter builder offers for each exact and array field, taken from the library."""
    out: dict[str, list[dict]] = {}
    for key, f in FIELDS.items():
        if f.type not in ("exact", "array"):
            continue
        if f.options:
            out[key] = [{"id": k, "name": v} for k, v in f.options.items()]
            continue
        seen: dict[str, str] = {}
        for s in series:
            got = f.get(s)
            for v in (got if isinstance(got, list) else [got]):
                if v not in (None, ""):
                    seen.setdefault(str(v).lower(), str(v))
        out[key] = [{"id": v, "name": v} for _, v in sorted(seen.items())]
    return out


def describe() -> dict:
    """Fields, operators and predefined filters, for the filter menu and builder."""
    return {
        "fields": [{"key": k, "label": f.label, "type": f.type} for k, f in FIELDS.items()],
        "operators": {t: [{"key": k, "label": label} for k, label in ops] for t, ops in OPERATORS.items()},
        "time_units": list(TIME_UNITS),
        "predefined": [{"key": k, "label": label, "filters": conds} for k, (label, conds) in PREDEFINED.items()],
    }
