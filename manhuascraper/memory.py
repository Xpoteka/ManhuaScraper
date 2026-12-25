"""Linux glibc memory hygiene helpers.

ManhuaScraper allocates and frees many multi-megabyte image buffers across
multiple worker threads (Python bytes, Pillow bitmaps, libcurl/BoringSSL C
buffers, SQLite result rows). On Linux with glibc, the default allocator raises
its dynamic ``M_MMAP_THRESHOLD`` up to 32 MiB after the first large ``free()``
and distributes allocations across up to ``8 * CPU_cores`` heap arenas that
rarely return freed pages to the OS on their own.

Setting ``M_MMAP_THRESHOLD`` and ``M_TRIM_THRESHOLD`` to 128 KiB (plus
``MALLOC_ARENA_MAX=2`` in the container environment) keeps large transient
buffers on ``mmap`` (returned immediately on ``free``) and lets
:func:`trim` give unused heap pages back to the OS.
"""

from __future__ import annotations

import ctypes
import gc
import sys

_M_TRIM_THRESHOLD = -1
_M_MMAP_THRESHOLD = -3
_THRESHOLD_BYTES = 131_072  # 128 KiB

_libc = None
_libc_checked = False


def _get_libc():
    global _libc, _libc_checked
    if _libc_checked:
        return _libc
    _libc_checked = True
    if sys.platform != "linux":
        return None
    try:
        _libc = ctypes.CDLL("libc.so.6")
    except OSError:
        _libc = None
    return _libc


def configure_allocator() -> bool:
    """Fix glibc's mmap/trim thresholds so large image buffers are unmapped on free.

    No-op on non-Linux or non-glibc platforms. Returns True if applied.
    """
    libc = _get_libc()
    if libc is None:
        return False
    try:
        mallopt = libc.mallopt
        mallopt.argtypes = [ctypes.c_int, ctypes.c_int]
        mallopt.restype = ctypes.c_int
        ok1 = mallopt(_M_MMAP_THRESHOLD, _THRESHOLD_BYTES)
        ok2 = mallopt(_M_TRIM_THRESHOLD, _THRESHOLD_BYTES)
        return bool(ok1 and ok2)
    except (AttributeError, OSError):
        return False


def trim(collect: bool = True) -> bool:
    """Run Python GC (optional) and ask glibc to return free heap pages to the OS."""
    if collect:
        gc.collect()
    libc = _get_libc()
    if libc is None:
        return False
    try:
        malloc_trim = libc.malloc_trim
        malloc_trim.argtypes = [ctypes.c_size_t]
        malloc_trim.restype = ctypes.c_int
        return bool(malloc_trim(0))
    except (AttributeError, OSError):
        return False
