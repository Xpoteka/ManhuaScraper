"""MyAnimeList: a user's manga list.

Two ways to read it:

* without a key, from the JSON behind the public list page
  (``/mangalist/<user>/load.json``), 300 entries per request;
* with a *Client ID* from https://myanimelist.net/apiconfig, through the
  official API v2 (``/v2/users/<user>/mangalist``). Use this if MyAnimeList
  ever blocks the first way.

Either way the list must be public.
"""

from __future__ import annotations

import re
from typing import Any

from .base import COMPLETED, DROPPED, PAUSED, PLANNING, READING, ListEntry, ListError, ListField, ListProvider, dedupe

SITE = "https://myanimelist.net"
API = "https://api.myanimelist.net/v2"

_STATUS_NUM = {1: READING, 2: COMPLETED, 3: PAUSED, 4: DROPPED, 6: PLANNING}
_STATUS_API = {"reading": READING, "completed": COMPLETED, "on_hold": PAUSED, "dropped": DROPPED,
               "plan_to_read": PLANNING}
_KINDS_API = {"manga": "Manga", "manhwa": "Manhwa", "manhua": "Manhua", "one_shot": "One-shot",
              "doujinshi": "Doujinshi", "light_novel": "Light Novel", "novel": "Novel", "oel": "OEL"}
PAGE = 300


def user_from(value: str) -> str:
    """A user name, or the name in a link such as https://myanimelist.net/mangalist/Xinil or /profile/Xinil."""
    m = re.search(r"myanimelist\.net/(?:mangalist|profile|animelist)/([^/?#]+)", value)
    return m.group(1) if m else value.strip().strip("/")


class MyAnimeList(ListProvider):
    key = "myanimelist"
    name = "MyAnimeList"
    base_url = SITE
    description = "The manga list of a MyAnimeList user. The list must be public (the default)."
    fields = [
        ListField("username", "MyAnimeList user name", "Or paste the link to the list or the profile.", "e.g. Xinil"),
        ListField("client_id", "Client ID (optional)",
                  "Only needed if reading the list without one stops working. Create one at "
                  "myanimelist.net/apiconfig (App Type: other). This is not your password.", required=False),
    ]
    rate_limit = 1.0

    def check_settings(self, settings: dict[str, Any]) -> dict[str, str]:
        out = super().check_settings(settings)
        out["username"] = user_from(out["username"])
        return out

    def describe(self, settings: dict[str, Any]) -> str:
        return f"{self.name} {settings.get('username', '')}".strip()

    def fetch(self, settings: dict[str, Any]) -> list[ListEntry]:
        user = user_from(str(settings.get("username") or ""))
        if not user:
            raise ListError("No MyAnimeList user name")
        if settings.get("client_id"):
            return self._fetch_api(user, str(settings["client_id"]))
        return self._fetch_public(user)

    # ------------------------------------------------------------ without a key

    def _fetch_public(self, user: str) -> list[ListEntry]:
        out: list[ListEntry] = []
        offset = 0
        while True:
            resp = self.http.request("GET", f"{SITE}/mangalist/{user}/load.json", check=False,
                                     params={"status": "7", "offset": str(offset)},
                                     headers={"Accept": "application/json"})
            if resp.status_code in (400, 404):
                raise ListError(f"MyAnimeList has no public manga list for {user} (wrong name, or the list is private)")
            if resp.status_code >= 400:
                raise ListError(f"MyAnimeList answered HTTP {resp.status_code}; try again later, "
                                "or add a Client ID to the list")
            try:
                rows = resp.json()
            except Exception as exc:
                raise ListError("MyAnimeList answered with something that is not JSON; add a Client ID "
                                "to the list to use the official API") from exc
            if not isinstance(rows, list):
                raise ListError("MyAnimeList did not return a list")
            out.extend(self.parse_public(r) for r in rows if r.get("manga_id"))
            if len(rows) < PAGE:
                return out
            offset += len(rows)

    @staticmethod
    def parse_public(r: dict[str, Any]) -> ListEntry:
        title = str(r.get("manga_english") or r.get("manga_title") or r["manga_id"])
        url = r.get("manga_url")
        return ListEntry(
            external_id=str(r["manga_id"]),
            title=title,
            alt_titles=dedupe([r.get("manga_title"), r.get("title_localized")], skip=title),
            status=_STATUS_NUM.get(int(r.get("status") or 0), READING),
            kind=r.get("manga_media_type_string") or None,
            url=f"{SITE}{url}" if url and url.startswith("/") else url,
            cover_url=r.get("manga_image_path") or None,
            ids={"myanimelist": str(r["manga_id"])},
        )

    # ------------------------------------------------------------ official API

    def _fetch_api(self, user: str, client_id: str) -> list[ListEntry]:
        out: list[ListEntry] = []
        url: str | None = f"{API}/users/{user}/mangalist"
        params: dict[str, str] | None = {"fields": "list_status,alternative_titles,media_type", "limit": "1000",
                                         "nsfw": "true"}
        while url:
            data = self._json("GET", url, f"the user {user}", params=params,
                              headers={"X-MAL-CLIENT-ID": client_id, "Accept": "application/json"})
            out.extend(self.parse_api(d) for d in data.get("data") or [] if (d.get("node") or {}).get("id"))
            url, params = (data.get("paging") or {}).get("next"), None
        return out

    @staticmethod
    def parse_api(d: dict[str, Any]) -> ListEntry:
        node = d["node"]
        alts = node.get("alternative_titles") or {}
        title = alts.get("en") or node.get("title") or str(node["id"])
        status = (d.get("list_status") or {}).get("status") or node.get("my_list_status", {}).get("status")
        return ListEntry(
            external_id=str(node["id"]),
            title=title,
            alt_titles=dedupe([node.get("title"), *(alts.get("synonyms") or []), alts.get("ja")], skip=title),
            status=_STATUS_API.get(status or "", READING),
            kind=_KINDS_API.get(node.get("media_type") or "", node.get("media_type")),
            url=f"{SITE}/manga/{node['id']}",
            cover_url=(node.get("main_picture") or {}).get("large") or (node.get("main_picture") or {}).get("medium"),
            ids={"myanimelist": str(node["id"])},
        )
