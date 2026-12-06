"""Which chapters exist: the indexer and the sites together decide, no single site does.

A download site only supplies files. When one site lists far more chapters
than the indexer knows and than any other site has, the extra ones are not
real chapters of this series: a site that dumped another title's chapters
into the series (Manhwa18.com listed 145 chapters for a 16-chapter manhwa),
or a link to the wrong series altogether. Its chapters past the confirmed
ones are then left out, and the site is flagged on the series page.

* **Confirmed** is the highest of: the indexer's latest chapter, and the
  highest chapter that at least two independent sites list (sister sites
  that share their software and uploads count as one).
* A site may run a little ahead of that, it often has a new chapter first:
  :func:`margin` chapters (5, or a fifth of the confirmed count when that is
  more).
* A site that runs further ahead is *suspect*: only its chapters up to the
  confirmed one are used.
* A site the user marked as trusted for the series or linked by hand, and
  releases picked by hand, are never left out. Without anything to compare with (no latest
  chapter on the indexer and a single site), nothing is left out either.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

#: How far a site may run ahead of the confirmed chapter: at least this many chapters...
AHEAD_MIN = 5.0
#: ... or this share of the confirmed chapter, when that is more.
AHEAD_SHARE = 0.2


def margin(confirmed: float) -> float:
    return max(AHEAD_MIN, confirmed * AHEAD_SHARE)


@dataclass
class Verdict:
    #: Highest chapter the indexer or two independent sites vouch for (None: nothing to go by).
    confirmed: float | None = None
    #: Suspect sites and the highest chapter each one lists.
    suspect: dict[str, float] = field(default_factory=dict)

    def rejects(self, source: str, number: float) -> bool:
        """True when this site's copy of this chapter number must not be used."""
        return source in self.suspect and self.confirmed is not None and number > self.confirmed

    def warning(self, source: str, indexer_name: str | None, latest: float | None) -> str | None:
        """What to tell the user about a suspect site, None when it is fine."""
        if source not in self.suspect:
            return None
        known = []
        if latest:
            known.append(f"{indexer_name or 'the indexer'} knows {latest:g}")
        known.append(f"the other sites confirm {self.confirmed:g}")
        return (f"Lists chapters up to {self.suspect[source]:g}, but {' and '.join(known)}. "
                f"Its chapters after {self.confirmed:g} were left out: they are probably another series. "
                "Trust this site if it is right.")


def check(latest: float | None, lists: Mapping[str, Iterable[float]], network: Mapping[str, str] | None = None,
          trusted: Iterable[str] = ()) -> Verdict:
    """Judge every site's chapter list for one series.

    ``latest`` is the indexer's latest chapter, ``lists`` each site's chapter
    numbers, ``network`` maps a site to its group of sister sites (sites not
    in it are their own group) and ``trusted`` names sites the user vouched for.
    """
    network = network or {}
    trusted = set(trusted)
    numbers = {k: set(v) for k, v in lists.items() if v}
    # Chapters listed by two independent groups of sites (or by a trusted one) are confirmed.
    groups_by_number: dict[float, set[str]] = {}
    for key, nums in numbers.items():
        for n in nums:
            groups_by_number.setdefault(n, set()).add(network.get(key, key))
    vouched = [n for n, groups in groups_by_number.items() if len(groups) >= 2]
    vouched += [n for key in trusted for n in numbers.get(key, ())]
    confirmed = max([latest or 0.0, *vouched]) or None
    verdict = Verdict(confirmed=confirmed)
    if confirmed is None:
        return verdict
    limit = confirmed + margin(confirmed)
    for key, nums in numbers.items():
        top = max(nums)
        if key not in trusted and top > limit:
            verdict.suspect[key] = top
    return verdict
