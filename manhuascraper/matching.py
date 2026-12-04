"""Fuzzy title matching between the indexer and the download sites."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Iterable

#: Scores at or above this are linked without asking.
AUTO_LINK = 0.9

_SUFFIXES = re.compile(r"\s*[\(\[](?:manhua|manhwa|manga|webtoon|official|remake|colou?red)[\)\]]\s*$", re.I)


# "[All Chapters]", "(2021)" and the like at the end of a title.
_TAGS = re.compile(r"\s*(?:\[[^\]]*\]|\((?:19|20)\d\d\))\s*$")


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


def search_terms(title: str, alt_titles: Iterable[str], limit: int = 3) -> list[str]:
    """The title plus a few alternative titles worth searching a site for.

    Sites mostly use English or romanized names, so titles in Latin script
    come first.
    """
    terms = [title]
    for alt in alt_titles:
        if len(terms) > limit:
            break
        if alt and alt.isascii() and normalize(alt) not in {normalize(t) for t in terms}:
            terms.append(alt)
    return terms
