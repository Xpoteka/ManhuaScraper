"""Small copies of the covers, for lists.

A saved cover is whatever size the indexer or site had: often several times
what a poster in the library or a row in a table shows. The web UI asks for a
width (``/api/series/{id}/cover?w=240``) and gets a copy that size, made once
and kept under ``<data>/cache/covers``. Deleting that folder is harmless: the
copies are made again when asked for.
"""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path

from PIL import Image

log = logging.getLogger(__name__)

#: The widths a cover is kept in (pixels). A request gets the smallest one that is wide enough.
WIDTHS = (96, 240, 480)


def pick_width(wanted: int) -> int:
    return next((w for w in WIDTHS if w >= wanted), WIDTHS[-1])


def thumbnail(cache_dir: Path, series_id: int, cover: Path, width: int) -> Path:
    """The ``width`` pixel wide copy of ``cover`` (never enlarged). The cover itself if it cannot be read."""
    width = pick_width(width)
    out = cache_dir / str(width) / f"{series_id}.jpg"
    try:
        made = out.stat().st_mtime_ns
    except OSError:
        made = -1
    tmp = None
    try:
        if made >= cover.stat().st_mtime_ns:
            return out  # made after the cover was saved: still right
        out.parent.mkdir(parents=True, exist_ok=True)
        with Image.open(cover) as img:
            img.draft("RGB", (width, width * 3))  # JPEG: decode at a smaller size straight away
            if img.mode not in ("RGB", "L"):
                rgba = img.convert("RGBA")
                img = Image.new("RGB", rgba.size, (22, 24, 29))
                img.paste(rgba, mask=rgba.getchannel("A"))
            if img.width > width:
                img = img.resize((width, max(1, round(img.height * width / img.width))), Image.LANCZOS)
            fd, tmp = tempfile.mkstemp(dir=out.parent, suffix=".tmp")
            with os.fdopen(fd, "wb") as fh:
                img.save(fh, "JPEG", quality=84, optimize=True, progressive=True)
        os.replace(tmp, out)  # never a half-written file under the final name
        return out
    except Exception as exc:  # an odd image must not cost the cover: send it as it is
        log.debug("No %d px copy of %s: %s", width, cover, exc)
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return cover


def forget(cache_dir: Path, series_id: int) -> None:
    """Drop the copies of a series' cover (the series was deleted)."""
    for width in WIDTHS:
        try:
            (cache_dir / str(width) / f"{series_id}.jpg").unlink()
        except OSError:
            pass
