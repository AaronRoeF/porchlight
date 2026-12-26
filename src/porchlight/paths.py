"""Where porchlight keeps its state. Never inside a git tree or a synced folder."""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path


def home() -> Path:
    override = os.environ.get("PORCHLIGHT_HOME")
    if override:
        path = Path(override).expanduser()
    elif sys.platform == "darwin":
        path = Path.home() / "Library" / "Application Support" / "porchlight"
    else:
        base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
        path = Path(base) / "porchlight"
    return path


def ensure(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.stat().st_mode & 0o077:  # an older or hand-made folder: close it
        path.chmod(0o700)
    return path


def write_private(path: Path, text: str | bytes) -> None:
    """Write a file only its owner can read, replacing it in one step."""
    tmp = path.with_name(f"{path.name}.{secrets.token_hex(8)}.tmp")
    # a new file of our own: never reuse or follow something already there
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb" if isinstance(text, bytes) else "w") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def open_lock(path: Path):
    """Open a lock file only its owner can read."""
    return os.fdopen(os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), "r+")
