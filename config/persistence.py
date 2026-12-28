"""
config/persistence.py
─────────────────────
Phase O — optional persistent storage for the SMALL files that must survive a
Railway redeploy (admin content + push-device list).

How the data directory is chosen (first match wins):
  1. PERSISTENT_DATA_DIR   — explicit override (Railway → Variables)
  2. RAILWAY_VOLUME_MOUNT_PATH — set automatically by Railway when a Volume is
                                 attached to the service
  3. neither set           — behaviour is exactly as before: files live at
                             their old relative paths on the normal disk

If the chosen directory cannot be created or written to, we log a warning and
fall back to the old relative paths, so a bad volume never takes the backend
down.

Files passed to `resolve()` use this directory. Other stores may use
`data_dir()` directly for their own subdirectories.

One-time safe first deploy: the first time a file is resolved on an empty
volume, an existing legacy file on the normal disk is COPIED in (never moved,
never overwriting a file already on the volume).
"""

from __future__ import annotations

from copy import deepcopy
from functools import wraps
import json
import os
import shutil
import tempfile
from threading import RLock


def _configured_dir() -> str:
    for name in ("PERSISTENT_DATA_DIR", "RAILWAY_VOLUME_MOUNT_PATH"):
        value = str(os.getenv(name, "") or "").strip()
        if value:
            return value
    return ""


def _usable(path: str) -> bool:
    """True if `path` exists (or can be created) and a file can be written there."""
    try:
        os.makedirs(path, exist_ok=True)
        fd, probe = tempfile.mkstemp(prefix=".write_probe_", dir=path)
        os.close(fd)
        os.remove(probe)
        return True
    except Exception as exc:  # pragma: no cover - environment dependent
        print(f"[persistence] WARNING: data dir {path!r} is not writable ({exc}); "
              f"using local disk instead.")
        return False


_DATA_DIR: str = ""
_configured = _configured_dir()
if _configured and _usable(_configured):
    _DATA_DIR = _configured
    print(f"[persistence] Using persistent data dir: {_DATA_DIR}")


def data_dir() -> str:
    """The active persistent directory, or '' when persistence is off."""
    return _DATA_DIR


def resolve(filename: str) -> str:
    """
    Return the path a small persistent file should use.

    Persistence off  → `filename` unchanged (same relative path as today).
    Persistence on   → <data dir>/<filename>, copying the legacy file in once
                       if the volume does not have it yet.
    """
    if not _DATA_DIR:
        return filename

    target = os.path.join(_DATA_DIR, os.path.basename(filename))
    try:
        if not os.path.exists(target) and os.path.isfile(filename):
            shutil.copy2(filename, target)
            print(f"[persistence] Copied existing {filename} -> {target}")
    except Exception as exc:  # pragma: no cover - environment dependent
        print(f"[persistence] WARNING: could not copy {filename} to volume ({exc}).")
    return target


def atomic_write_json(path: str, obj, indent: int | None = 2) -> None:
    """
    Publish a complete file in one replacement. Callers serialize mutations.
    The temp file sits beside the target so the replace stays on one filesystem.
    """
    tmp = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=os.path.dirname(os.path.abspath(path)),
        prefix=f".{os.path.basename(path)}.", suffix=".tmp", delete=False,
    )
    try:
        with tmp:
            json.dump(obj, tmp, indent=indent)
        os.replace(tmp.name, path)
    except BaseException:
        try:
            os.unlink(tmp.name)
        except FileNotFoundError:
            pass
        raise


class StoreReadError(RuntimeError):
    """A broken store must not become an authoritative empty feed or a new save."""


def read_record_map(path: str) -> dict:
    """Read a symbol-to-record map. Only a missing file means first use."""
    try:
        with open(path, encoding="utf-8") as f:
            records = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as exc:
        raise StoreReadError(path) from exc
    if not isinstance(records, dict) or any(not isinstance(v, dict) for v in records.values()):
        raise StoreReadError(path)
    return records


class ContentStore:
    """One normalized, sorted snapshot per content file in the single app worker.

    Each store has its own reentrant lock. A mutation holds it across the
    complete load/edit/save sequence. Never hold it across network calls.
    """

    def __init__(self):
        self._lock = RLock()
        self._version = None
        self._rows = []

    def transaction(self, fn):
        @wraps(fn)
        def locked(*args, **kwargs):
            with self._lock:
                return fn(*args, **kwargs)
        return locked

    @staticmethod
    def file_version(path):
        try:
            info = os.stat(path)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise StoreReadError(path) from exc
        return (path, info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)

    def load(self, path, normalize, order, *, reverse=False, visible=None) -> list[dict]:
        with self._lock:
            version = self.file_version(path)
            if version is None:
                self._version = None
                self._rows = []
                return []
            if version != self._version:
                try:
                    with open(path, encoding="utf-8") as f:
                        raw = json.load(f)
                    if not isinstance(raw, list) or any(not isinstance(row, dict) for row in raw):
                        raise StoreReadError(path)
                    self._rows = sorted(map(normalize, raw), key=order, reverse=reverse)
                except (OSError, ValueError, TypeError, AttributeError, OverflowError, RecursionError) as exc:
                    raise StoreReadError(path) from exc
                self._version = version
            rows = self._rows

        # Time windows can change even if the file hasn't. Filter on every
        # request and keep the private snapshot isolated from mutable callers.
        if visible is not None:
            rows = [row for row in rows if visible(row)]
        return deepcopy(rows)

    def save(self, path: str, rows: list[dict]) -> None:
        with self._lock:
            atomic_write_json(path, rows)
            self._version = None
            self._rows = []
