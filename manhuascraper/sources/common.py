"""Small helpers shared by the HTML-scraping sources."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

_NUMBER = re.compile(r"(?:chapter|chap|ch\.?|episode|ep\.?)\s*[:.#-]?\s*(\d+(?:[.,]\d+)?)", re.I)
_SLUG_NUMBER = re.compile(r"(?:chapter|chap|ch|episode|ep)-(\d+)(?:[-.](\d+))?(?:$|-)", re.I)
_AGO = re.compile(r"(\d+|an?|one)\s+(second|sec|minute|min|hour|hr|day|week|month|year)s?\s+ago", re.I)
_AGO_UNITS = {"second": 1, "sec": 1, "minute": 60, "min": 60, "hour": 3600, "hr": 3600, "day": 86400,
              "week": 7 * 86400, "month": 30 * 86400, "year": 365 * 86400}
_FORMATS = ("%d %b %y", "%d %b %Y", "%B %d, %Y", "%b %d, %Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%m/%d/%Y")


def chapter_number(text: str | None, slug: str | None = None) -> float | None:
    """``Chapter 12.5`` / ``chap 04`` / ``Ch. 7`` -> number; else from a ``chapter-12-5`` slug. None if neither."""
    m = _NUMBER.search(text or "")
    if m:
        return float(m.group(1).replace(",", "."))
    m = _SLUG_NUMBER.search(slug or "")
    if m:
        return float(f"{m.group(1)}.{m.group(2)}" if m.group(2) else m.group(1))
    return None


def chapter_title(text: str | None) -> str | None:
    """``Chapter 12 - The Return`` -> ``The Return``; a bare ``Chapter 12`` has no title."""
    rest = _NUMBER.sub("", text or "", count=1).strip(" :-–|")
    return rest or None


def parse_date(text: str | None, now: datetime | None = None) -> datetime | None:
    """Dates as sites print them: ``26 Nov 26``, ``November 26, 2026``, ``26/11/2026``, ``3 hours ago``, ISO."""
    text = " ".join((text or "").split())
    if not text:
        return None
    now = now or datetime.now(timezone.utc)
    m = _AGO.search(text)
    if m:
        n = 1 if m.group(1).lower() in ("a", "an", "one") else int(m.group(1))
        return now - timedelta(seconds=n * _AGO_UNITS[m.group(2).lower()])
    low = text.lower()
    if low in ("today", "just now", "new"):
        return now
    if low == "yesterday":
        return now - timedelta(days=1)
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        pass
    for fmt in _FORMATS:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def is_raw(title: str | None, slug: str | None = None) -> bool:
    """Untranslated (Korean) uploads, which an English library has no use for."""
    return bool(re.search(r"\braw\b", title or "", re.I) or re.search(r"(?:^|-)raw(?:-|$)", slug or ""))
