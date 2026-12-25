"""Connections: a webhook called after each download (4.0.0).

Generic on purpose, like Sonarr's "Connect": ManhuaReader can use it to scan a
new chapter at once, but so can Komga, a Discord bridge or a script. ManhuaScraper
knows nothing about who listens. The body is JSON::

    {"event": "chapter.downloaded", "app": "ManhuaScraper", "version": "4.0.0",
     "series": {"id": 42, "title": "...", "folder": "Solo Leveling"},
     "chapter": {"id": 901, "number": 1, "file": "Solo Leveling/Solo Leveling - Ch. 0001.cbz"}}

``event`` is ``test`` for the Settings button. With a secret set, it goes in
``Authorization: Bearer <secret>``. Calls run in a background thread, time out
after 10 seconds and are never retried: a listener that misses one still finds
the file at its next scan.
"""

from __future__ import annotations

import json
import logging
import threading
import urllib.error
import urllib.request
from urllib.parse import urlparse

from . import __version__

log = logging.getLogger(__name__)

TIMEOUT = 10
#: Limit concurrent webhook deliveries without keeping idle threads alive.
_SEND_SEM = threading.Semaphore(2)


def check_url(url: str) -> str:
    """The address, trimmed; ValueError when it is not http(s)."""
    url = (url or "").strip()
    if not url:
        return ""
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.netloc:
        raise ValueError("The webhook address must start with http:// or https://")
    return url


def send(url: str, secret: str, body: dict) -> tuple[bool, str]:
    """POST ``body`` now. Returns (ok, message)."""
    data = json.dumps({"app": "ManhuaScraper", "version": __version__, **body}).encode()
    headers = {"Content-Type": "application/json", "User-Agent": f"ManhuaScraper/{__version__}"}
    if secret:
        headers["Authorization"] = f"Bearer {secret}"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:  # noqa: S310 (the admin's own address)
            return True, f"Answered {resp.status}"
    except urllib.error.HTTPError as exc:
        return False, f"Answered {exc.code}"
    except (urllib.error.URLError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        return False, f"Could not reach it: {reason}"


def send_async(url: str, secret: str, body: dict) -> None:
    if not url:
        return

    def run() -> None:
        with _SEND_SEM:
            ok, msg = send(url, secret, body)
            if not ok:
                log.warning("Webhook %s: %s", body.get("event"), msg)

    threading.Thread(target=run, name="webhook", daemon=True).start()
