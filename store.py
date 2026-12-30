"""Everything private is a file in data/, which git ignores."""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import tempfile
import threading
from datetime import date
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None

DATA = Path(__file__).parent / "data"
_mine = threading.RLock()


def load(name: str, default):
    try:
        return json.loads((DATA / name).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except ValueError:  # never go on with an empty list: the next save would wipe the file
        raise RuntimeError(f"data/{name} is damaged. Repair it, or put back a copy from data/backup.") from None


def save(name: str, value) -> None:
    DATA.mkdir(mode=0o700, exist_ok=True)
    file, tmp = tempfile.mkstemp(".tmp", name, DATA)  # a name of its own, because two parts of the app may save at the same moment
    with os.fdopen(file, "w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=1)
    os.replace(tmp, DATA / name)


@contextlib.contextmanager
def changing(name: str, default):
    """The content of a file, saved again afterwards. One change at a time, also when a second Job Finder is running."""
    DATA.mkdir(mode=0o700, exist_ok=True)
    with _mine, open(DATA / f"{name}.lock", "w") as lock:
        if fcntl:
            fcntl.flock(lock, fcntl.LOCK_EX)
        value = load(name, default)
        _back_up(name)
        yield value
        save(name, value)


def _back_up(name: str) -> None:
    """The first change of a day keeps a copy of how the file was: one for each day of the week."""
    today, now = date.today(), DATA / name
    copy = DATA / "backup" / f"{today:%A}-{name}"
    if now.exists() and not (copy.exists() and date.fromtimestamp(copy.stat().st_mtime) == today):
        copy.parent.mkdir(mode=0o700, exist_ok=True)
        shutil.copyfile(now, copy)
        copy.chmod(0o600)
