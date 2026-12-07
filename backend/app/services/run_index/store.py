"""Where each run's index lives, when it is rebuilt, and how readers open it.

Storage: one SQLite file per run in a cache folder (``MM_RUN_INDEX_DIR``, else ``<MIROFISH_UPLOAD_DIR or
backend/uploads>/run_index/<run>-<hash of the run path>.run_index.sqlite``), never inside the run folder. Writing a file
into ``mirofish_runs/<run>/`` would change the folder's mtime, which the run list sorts by and the overview cache keys
on, and run folders may sit on read-only or shared storage. A separate file per run (rather than one shared database)
means a rebuild never blocks readers of another run, and no migration under ``app/db/`` is needed: the schema version
is part of the fingerprint, so a new version simply rebuilds.

Privacy: the index holds copies of what the simulated people said, including verbatim quotes from intake material.
The folder is created 0700 and every file 0600. Each index has a ``.json`` sidecar naming its run folder; ``prune()``
(run before each build, at most every few minutes) deletes the index of a run folder that no longer exists, so a
deleted run does not live on in the cache.

Freshness: the fingerprint is the schema version plus the name, size and mtime of every .json/.csv/.md file directly
in the run folder (not progress.log, which a live run rewrites every few seconds). Every reader accepts an index up to
``STALE_S`` seconds old (``MM_RUN_INDEX_STALE_S``, default 10) even when files moved on, so a live run is rebuilt at
most that often.

Builds: one background worker per index path builds into a temporary file and renames it over the old index (atomic on
POSIX and Windows). A reader waits up to ``BUILD_TIMEOUT_S`` (``MM_RUN_INDEX_BUILD_TIMEOUT_S``, default 60) and then
gets ``IndexBusy`` while the build carries on; the advisory file lock across processes is taken with a deadline, never
an unbounded wait. A build that fails is remembered by fingerprint (in memory and in a ``.failed`` sidecar), so the
same broken files raise ``IndexBuildFailed`` at once instead of being rebuilt on every request; changing any file
retries. A published index is never written again, so readers open it read-only and immutable.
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
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

from .schema import SCHEMA_VERSION

SOURCE_EXT = (".json", ".csv", ".md")
SUFFIX = ".run_index.sqlite"
PRUNE_EVERY_S = 300.0
_SAFE = re.compile(r"[^A-Za-z0-9._-]+")
_GUARD = threading.Lock()
_BUILDS: Dict[str, "_Build"] = {}
_FAILED: Dict[str, Tuple[str, str]] = {}          # index path -> (fingerprint, error)
_LAST_PRUNE = [0.0]


class IndexBusy(RuntimeError):
    """The index is still being built; ask again in a moment."""


class IndexBuildFailed(RuntimeError):
    """The run's files could not be indexed (the reason is in the message); fixed or changed files retry."""


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return default


def stale_s() -> float:
    return max(0.0, _env_float("MM_RUN_INDEX_STALE_S", 10.0))


def build_timeout_s() -> float:
    return max(0.1, _env_float("MM_RUN_INDEX_BUILD_TIMEOUT_S", 60.0))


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
    return index_dir() / f"{_SAFE.sub('_', run_dir.name)[:80]}-{digest}{SUFFIX}"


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


def _private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass


def _write_private(path: Path, text: str) -> None:
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)


@contextmanager
def _file_lock(path: Path, deadline: float) -> Iterator[None]:
    """An advisory lock across processes (gunicorn workers, the CLI), taken before `deadline` or IndexBusy."""
    try:
        import fcntl
    except ImportError:  # pragma: no cover - Windows: the per-path worker is the only guard
        yield
        return
    fd = os.open(str(path) + ".lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise IndexBusy("another process is building this run's index") from None
                time.sleep(0.1)
        try:
            yield
        finally:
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


class _Build:
    """One background build of one index; readers wait on `done` with their own deadline."""

    def __init__(self, run_dir: Path, path: Path, fp: str):
        self.run_dir, self.path, self.fp = run_dir, path, fp
        self.done = threading.Event()
        self.error: Optional[BaseException] = None
        self.build_ms: Optional[float] = None
        self.thread = threading.Thread(target=self.run, name=f"run-index-{run_dir.name}"[:60], daemon=True)

    def run(self) -> None:
        from .build import build_index
        started = time.perf_counter()
        tmp = self.path.with_name(f"{self.path.name}.tmp-{os.getpid()}-{threading.get_ident()}")
        try:
            with _file_lock(self.path, time.monotonic() + build_timeout_s()):
                if saved_meta(self.path).get("fingerprint") != self.fp:      # another process may have built it
                    if tmp.exists():
                        tmp.unlink()
                    os.close(os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
                    build_index(self.run_dir, tmp, self.fp)
                    os.chmod(tmp, 0o600)
                    os.replace(tmp, self.path)
                    _write_private(self.path.with_name(self.path.name + ".json"),
                                   json.dumps({"run_dir": str(self.run_dir), "fingerprint": self.fp}))
                    self.build_ms = round((time.perf_counter() - started) * 1000, 1)
            _clear_failed(self.path)
        except IndexBusy as e:
            self.error = e
        except Exception as e:  # noqa: BLE001 - remembered below, reported to every reader
            self.error = IndexBuildFailed(f"{type(e).__name__}: {str(e)[:300]}")
            _remember_failed(self.path, self.fp, str(self.error))
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
            with _GUARD:
                if _BUILDS.get(str(self.path)) is self:
                    del _BUILDS[str(self.path)]
            self.done.set()


def _remember_failed(path: Path, fp: str, error: str) -> None:
    with _GUARD:
        _FAILED[str(path)] = (fp, error)
    try:
        _write_private(path.with_name(path.name + ".failed"), json.dumps({"fingerprint": fp, "error": error}))
    except OSError:
        pass


def _clear_failed(path: Path) -> None:
    with _GUARD:
        _FAILED.pop(str(path), None)
    try:
        path.with_name(path.name + ".failed").unlink()
    except OSError:
        pass


def _failed(path: Path, fp: str) -> Optional[str]:
    with _GUARD:
        hit = _FAILED.get(str(path))
    if hit and hit[0] == fp:
        return hit[1]
    try:
        data = json.loads(path.with_name(path.name + ".failed").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return str(data.get("error") or "the build failed") if data.get("fingerprint") == fp else None


def prune(folder: Optional[Path] = None, *, exists: Callable[[str], bool] = os.path.isdir) -> List[str]:
    """Delete the index (and its lock, sidecar and failure marker) of every run folder that no longer exists, and
    stale temporary files. Returns the run folders whose index was removed."""
    folder = Path(folder) if folder else index_dir()
    removed: List[str] = []
    try:
        entries = list(folder.iterdir())
    except OSError:
        return removed
    now = time.time()
    for p in entries:
        name = p.name
        if ".tmp-" in name and SUFFIX in name:
            try:
                if now - p.stat().st_mtime > 3600:
                    p.unlink()
            except OSError:
                pass
            continue
        if not name.endswith(SUFFIX + ".json"):
            continue
        try:
            run_dir = json.loads(p.read_text(encoding="utf-8")).get("run_dir")
        except (OSError, ValueError, AttributeError):
            continue
        if not run_dir or exists(run_dir):
            continue
        base = p.with_name(name[: -len(".json")])
        if str(base) in _BUILDS:
            continue
        for extra in ("", ".json", ".lock", ".failed"):
            try:
                base.with_name(base.name + extra).unlink()
            except OSError:
                pass
        removed.append(run_dir)
    return removed


def _maybe_prune() -> None:
    if time.monotonic() - _LAST_PRUNE[0] < PRUNE_EVERY_S:
        return
    _LAST_PRUNE[0] = time.monotonic()
    try:
        prune()
    except Exception:  # noqa: BLE001 - cleanup never blocks a read
        pass


def open_index(run_dir: Path, *, max_stale_s: Optional[float] = None, timeout_s: Optional[float] = None) -> RunIndex:
    """The run's index, rebuilt first when its files changed. An index built less than `max_stale_s` seconds ago
    (default STALE_S) is served even when files moved on. Raises IndexBusy after `timeout_s` while a build runs on,
    and IndexBuildFailed when these exact files failed to build before."""
    run_dir = Path(run_dir).resolve()
    if not run_dir.is_dir():
        raise LookupError("unknown run")
    path = index_path(run_dir)
    want = fingerprint(run_dir)
    have = saved_meta(path)
    if have.get("fingerprint") == want:
        return RunIndex(run_dir, path, False, None)
    window = stale_s() if max_stale_s is None else max_stale_s
    if have and window > 0 and time.time() - float(have.get("built_at") or 0) < window:
        return RunIndex(run_dir, path, False, None, stale=True)
    failed = _failed(path, want)
    if failed:
        raise IndexBuildFailed(f"This run's files could not be indexed ({failed}). Fix or replace the file to retry.")
    _private_dir(path.parent)
    _maybe_prune()
    created = False
    with _GUARD:
        job = _BUILDS.get(str(path))
        if job is None or job.fp != want:
            created = True
            job = _Build(run_dir, path, want)
            _BUILDS[str(path)] = job
            job.thread.start()
    if not job.done.wait(build_timeout_s() if timeout_s is None else timeout_s):
        raise IndexBusy("This run is still being indexed. Try again in a moment.")
    if job.error is not None:
        raise job.error
    return RunIndex(run_dir, path, created and job.build_ms is not None, job.build_ms)
