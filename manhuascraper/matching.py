"""Fuzzy title matching between the indexer and the download sites."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Iterable

#: Scores at or above this are linked without asking.
AUTO_LINK = 0.9

_SUFFIXES = re.compile(r"\s*[\(\[](?:manhua|manhwa|manga|webtoon|official|remake|colou?red)[\)\]]\s*$", re.I)


# "[All Chapters]", "(2021)", "(Team Argo)" and the like at the end of a title.
_TAGS = re.compile(r"\s*(?:\[[^\]]*\]|\([^)]*\))\s*$")


def normalize(title: str) -> str:
    t = unicodedata.normalize("NFKD", title or "")
    t = "".join(ch for ch in t if not unicodedata.combining(ch)).lower()
    t = _SUFFIXES.sub("", t)
    t = _TAGS.sub("", t)
    t = t.replace("&", " and ").replace("’", "'")
    t = re.sub(r"'s\b", "s", t)
    t = re.sub(r"[^0-9a-z぀-ヿ㐀-鿿가-힯]+", " ", t).strip()
    t = re.sub(r"^the\s+", "", t)
    return t


def similarity(a: str, b: str) -> float:
    na, nb = normalize(a), normalize(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    if na.replace(" ", "") == nb.replace(" ", ""):
        return 0.99
    return SequenceMatcher(None, na, nb).ratio()


def best_score(names: Iterable[str], candidates: Iterable[str]) -> float:
    names = [n for n in names if n]
    return max((similarity(n, c) for n in names for c in candidates if c), default=0.0)


def raw_score(names: Iterable[str], candidates: Iterable[str]) -> float:
    """Like best_score, but only case and spacing are ignored: breaks ties between near-identical names."""
    def squash(t: str) -> str:
        return " ".join(unicodedata.normalize("NFKC", t).casefold().split())
    return max((SequenceMatcher(None, squash(n), squash(c)).ratio() for n in names if n for c in candidates if c),
               default=0.0)


def search_terms(title: str, alt_titles: Iterable[str], limit: int = 3) -> list[str]:
    """The title plus a few alternative titles worth searching a site for.

    Sites mostly use English or romanized names, so titles in Latin script
    come first.
    """
    terms = [title]
    bare = _TAGS.sub("", _SUFFIXES.sub("", title or "")).strip()
    if bare and bare != title:
        terms.append(bare)  # "Overgeared (Team Argo)" -> also "Overgeared"
    for alt in alt_titles:
        if len(terms) > limit:
            break
        if alt and alt.isascii() and normalize(alt) not in {normalize(t) for t in terms}:
            terms.append(alt)
    return terms


# "Chapter 12", "Ch. 12.5", "Episode 3", "Ep.3", "#12", "Vol. 2 Ch. 12", "Season 2 Episode 3", "第12话" ...
_CHAPTER_PREFIX = re.compile(
    r"^\s*(?:(?:vol(?:ume)?\.?|v\.?)\s*\d+[\s,.:\-–—]*)?(?:(?:season|s)\s*\d+[\s,.:\-–—]*)?"
    r"(?:(?:chapter|chap|ch|episode|ep|eps|#|第)\.?\s*)?(\d+(?:[.,]\d+)?)\s*(?:话|話|화|회|章)?"
    r"(?:\s*(?:\(end\)|\[end\]))?\s*(?:[:\-–—.|/]\s*|\s+|$)",
    re.I,
)
_BARE_LABEL = re.compile(r"^\s*(?:chapter|chap|ch|episode|ep)\.?\s*$", re.I)


def chapter_name(title: str | None, number: float | None = None) -> str | None:
    """The name of a chapter without its number: "Chapter 12 - The Return" -> "The Return".

    ``None`` when nothing but the number is left ("Chapter 12", "Ep. 12", "12").
    The number is only cut when it is the chapter's own number, so a name such
    as "100 Days Later" survives.
    """
    if not title:
        return None
    text = " ".join(str(title).split())
    m = _CHAPTER_PREFIX.match(text)
    if m:
        try:
            n = float(m.group(1).replace(",", "."))
        except ValueError:
            n = None
        has_word = bool(re.match(r"^\s*(?:vol|v\.|season|s\s*\d|chapter|chap|ch|episode|ep|#|第)", text, re.I))
        # A bare number only counts when punctuation or nothing follows: "12 - Name", not "2 Years Later".
        bare_ok = not has_word and re.match(r"[\d.,\s]*(?:[:\-–—.|/]|$)", text[m.start(1):]) is not None
        if (has_word and (number is None or n is not None)) or (bare_ok and (number is None or n == number)):
            text = text[m.end():]
    text = text.strip(" :-–—.|/")
    if not text or _BARE_LABEL.match(text) or re.fullmatch(r"[\d.,\s]+", text):
        return None
    return text
