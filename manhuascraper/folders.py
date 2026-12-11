"""Root folders an admin picks in Settings (4.8.0): the folders mounted into the container.

In Docker, ManhuaScraper only sees the folders mounted into its container, so the folder browser
behind **Settings › Root folders** starts at those mounts (read from ``/proc/self/mountinfo``:
the volumes in the app's YAML), without the system's own file systems and the data folder. A root
folder must be a mounted folder or inside one, and writable. A folder that isn't there gets an answer
that says how to mount it, since that can't be done from the app.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

#: File systems that are never someone's media: the kernel's own, memory, the image itself.
SYSTEM_TYPES = {
    "proc", "sysfs", "tmpfs", "devtmpfs", "devpts", "mqueue", "cgroup", "cgroup2", "overlay", "securityfs",
    "debugfs", "tracefs", "bpf", "pstore", "hugetlbfs", "configfs", "fusectl", "nsfs", "autofs", "binfmt_misc",
    "rpc_pipefs", "squashfs",
}
#: Places inside the container that hold the system, never media.
SYSTEM_DIRS = ["/proc", "/sys", "/dev", "/run", "/etc", "/usr", "/bin", "/sbin", "/lib", "/lib64", "/boot", "/var",
               "/app", "/opt", "/root"]
#: Folder names a NAS or a Mac leaves around.
HIDDEN = {"@eaDir", "#recycle", "#snapshot", "lost+found", "$RECYCLE.BIN", "System Volume Information"}
#: The most folders one listing returns.
MAX_FOLDERS = 1000


def inside(path: Path, root: Path) -> bool:
    return path == root or root in path.parents


def read_mounts(file: str | os.PathLike = "/proc/self/mountinfo") -> list[Path]:
    """Mount points from a mountinfo file (Linux); none elsewhere or when it can't be read."""
    try:
        text = Path(file).read_text()
    except OSError:
        return []
    out = []
    for line in text.splitlines():
        # "36 35 98:0 /mnt1 /mnt/parent rw,noatime master:1 - ext3 /dev/root rw,errors=continue"
        left, sep, right = line.partition(" - ")
        if not sep:
            continue
        parts, fs = left.split(" "), right.split(" ")
        if len(parts) < 5 or not fs or fs[0] in SYSTEM_TYPES:
            continue
        out.append(Path(re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), parts[4])))
    return out


def places(mounts: list[Path], known: list[Path], hidden: list[Path]) -> list[Path]:
    """The folders to start browsing from: the mounts and the root folders already set, outermost only."""
    hidden = [Path(os.path.abspath(h)) for h in hidden]
    found = [Path(os.path.abspath(p)) for p in known]
    for m in mounts:
        m = Path(os.path.abspath(m))
        if str(m) == "/" or any(inside(m, Path(s)) for s in SYSTEM_DIRS):
            continue
        found.append(m)
    found = [p for p in found if not any(inside(p, h) or inside(h, p) for h in hidden) and p.is_dir()]
    unique = sorted(set(found))
    top = [p for p in unique if not any(q != p and inside(p, q) for q in unique)]
    return top or ([Path("/")] if not mounts else [])


def allowed(path: Path, starts: list[Path], hidden: list[Path]) -> bool:
    """Inside one of the places, and never in or around a hidden folder (links followed)."""
    for p in {Path(os.path.abspath(path)), Path(os.path.realpath(path))}:
        if any(inside(p, Path(os.path.abspath(h))) or inside(Path(os.path.abspath(h)), p) for h in hidden):
            return False
        if not any(inside(p, s) for s in starts):
            return False
    return True


def list_folders(path: Path) -> tuple[list[dict], bool]:
    """The folders right inside ``path``, sorted by name, without hidden ones; and whether there are more."""
    out = []
    try:
        entries = list(os.scandir(path))
    except OSError:
        raise ValueError(f"ManhuaScraper can't open {path}")
    for e in entries:
        if e.name.startswith(".") or e.name in HIDDEN:
            continue
        try:
            if e.is_dir():
                out.append({"name": e.name, "path": str(Path(path) / e.name)})
        except OSError:
            continue
    out.sort(key=lambda f: f["name"].lower())
    return out[:MAX_FOLDERS], len(out) > MAX_FOLDERS


def mount_how(typed: str) -> str:
    """How to make a folder pickable: the YAML line for a NAS path, or the general steps."""
    p = Path(os.path.abspath(typed.strip()))
    name = p.name or "manga2"
    if re.match(r"^/(mnt|volume\d*|share|srv|media|Volumes)/", str(p)) and str(p.parent) != "/":
        return (f'If {p} is a folder on the NAS, add "- {p}:/{name}" under volumes in ManhuaScraper\'s YAML, '
                f"restart the app, then pick /{name} here.")
    return ("To use another folder, mount it into ManhuaScraper (a volume in its YAML, writable), "
            "restart the app, then pick it here.")


def not_mounted(typed: str, starts: list[Path]) -> str:
    p = Path(os.path.abspath(typed.strip()))
    seen = f" It sees {', '.join(map(str, starts))}." if starts and starts != [Path("/")] else ""
    return (f"ManhuaScraper doesn't see a folder at {p}: it runs in a container and only sees the folders "
            f"mounted into it.{seen} {mount_how(typed)}")
