"""Where each run's index lives, when it is rebuilt, and how readers open it.

Storage: one SQLite file per run in a cache folder (``MM_RUN_INDEX_DIR``, else ``<MIROFISH_UPLOAD_DIR or
backend/uploads>/run_index/<run>-<hash of the run path>.run_index.sqlite``), never inside the run folder. Writing a file
into ``mirofish_runs/<run>/`` would change the folder's mtime, which the run list sorts by and the overview cache keys
on, and run folders may sit on read-only or shared storage. A separate file per run (rather than one shared database)
means a rebuild never blocks readers of another run, a deleted run leaves one small orphan file, and no migration under
``app/db/`` is needed: the schema version is part of the fingerprint, so a new version simply rebuilds.

Freshness: the fingerprint is the schema version plus the name, size and mtime of every .json/.csv/.md/.log file
directly in the run folder. A read compares it with the one saved in the index and rebuilds when they differ.

Concurrency: a build writes a temporary file and renames it over the old index (atomic on POSIX and Windows). A
published index is never written again, so readers open it read-only and immutable; a reader holding the old file
keeps reading it while the new one replaces it. A per-path thread lock plus an advisory file lock stop two builds of
the same run at once; the second waiter finds the fresh index and returns it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from .schema import SCHEMA_VERSION

SOURCE_EXT = (".json", ".csv", ".md", ".log")
_LOCKS: Dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def index_dir() -> Path:
    env = os.environ.get("MM_RUN_INDEX_DIR")
    if env:
        return Path(env)
    upload = os.environ.get("MIROFISH_UPLOAD_DIR")
    base = Path(upload) if upload else Path(__file__).resolve().parents[3] / "uploads"
    return base / "run_index"


def index_path(run_dir: Path) -> Path:
    run_dir = Path(run_dir).resolve()
    digest = hashlib.sha1(str(run_dir).encode("utf-8")).hexdigest()[:12]
    return index_dir() / f"{_SAFE.sub('_', run_dir.name)[:80]}-{digest}.run_index.sqlite"


def source_files(run_dir: Path) -> List[Tuple[str, int, int]]:
    out = []
    try:
        entries = list(os.scandir(run_dir))
    except OSError:
        return out
    for e in entries:
        if not e.name.endswith(SOURCE_EXT) or e.name.startswith("."):
            continue
        try:
            if e.is_symlink() or not e.is_file():
                continue
            st = e.stat()
        except OSError:
            continue
        out.append((e.name, st.st_size, st.st_mtime_ns))
    return sorted(out)


def fingerprint(run_dir: Path) -> str:
    payload = json.dumps([SCHEMA_VERSION, str(Path(run_dir).resolve()), source_files(run_dir)])
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _lock_for(path: Path) -> threading.Lock:
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(str(path), threading.Lock())


@contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    """An advisory lock across processes (gunicorn workers, the CLI). Where fcntl is missing the thread lock is all."""
    try:
        import fcntl
    except ImportError:  # pragma: no cover - Windows
        yield
        return
    fd = os.open(str(path) + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def connect(path: Path) -> sqlite3.Connection:
    """A read-only connection to a published index (immutable: it is replaced, never changed in place)."""
    conn = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro&immutable=1", uri=True, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def saved_meta(path: Path, keys: Tuple[str, ...] = ("fingerprint", "built_at")) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        conn = connect(path)
        try:
            marks = ",".join("?" * len(keys))
            rows = conn.execute(f"SELECT key, value FROM meta WHERE key IN ({marks})", keys).fetchall()
        finally:
            conn.close()
    except sqlite3.Error:
        return {}
    out = {}
    for r in rows:
        try:
            out[r["key"]] = json.loads(r["value"])
        except ValueError:
            out[r["key"]] = r["value"]
    return out


class RunIndex:
    """A read handle on one run's published index."""

    def __init__(self, run_dir: Path, path: Path, built: bool, build_ms: Optional[float], stale: bool = False):
        self.run_dir, self.path, self.built, self.build_ms, self.stale = Path(run_dir), Path(path), built, build_ms, stale
        self.name = self.run_dir.name
        self._meta: Optional[Dict[str, Any]] = None

    @contextmanager
    def conn(self) -> Iterator[sqlite3.Connection]:
        c = connect(self.path)
        try:
            yield c
        finally:
            c.close()

    def meta(self) -> Dict[str, Any]:
        if self._meta is None:
            with self.conn() as c:
                rows = c.execute("SELECT key, value FROM meta").fetchall()
            self._meta = {}
            for r in rows:
                try:
                    self._meta[r["key"]] = json.loads(r["value"])
                except ValueError:
                    self._meta[r["key"]] = r["value"]
        return self._meta

    def rows(self, sql: str, params: Tuple[Any, ...] = ()) -> List[Dict[str, Any]]:
        with self.conn() as c:
            return [dict(r) for r in c.execute(sql, params).fetchall()]

    def one(self, sql: str, params: Tuple[Any, ...] = ()) -> Optional[Dict[str, Any]]:
        with self.conn() as c:
            r = c.execute(sql, params).fetchone()
        return dict(r) if r else None


def open_index(run_dir: Path, *, max_stale_s: float = 0.0) -> RunIndex:
    """The run's index, rebuilt first when its files changed. `max_stale_s` > 0 serves an index built less than that
    many seconds ago even when files moved on (a live run rewrites progress.log every few seconds)."""
    from .build import build_index
    run_dir = Path(run_dir).resolve()
    if not run_dir.is_dir():
        raise LookupError("unknown run")
    path = index_path(run_dir)
    want = fingerprint(run_dir)
    have = saved_meta(path)
    if have.get("fingerprint") == want:
        return RunIndex(run_dir, path, False, None)
    if have and max_stale_s > 0 and time.time() - float(have.get("built_at") or 0) < max_stale_s:
        return RunIndex(run_dir, path, False, None, stale=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock_for(path), _file_lock(path):
        if saved_meta(path).get("fingerprint") == want:      # another thread or process built it while we waited
            return RunIndex(run_dir, path, False, None)
        tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}-{threading.get_ident()}")
        started = time.perf_counter()
        try:
            if tmp.exists():
                tmp.unlink()
            build_index(run_dir, tmp, want)
            os.replace(tmp, path)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
        return RunIndex(run_dir, path, True, round((time.perf_counter() - started) * 1000, 1))
