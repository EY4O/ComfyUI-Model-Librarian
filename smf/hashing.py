"""SHA256 hashing with an on-disk cache (path + size + mtime).

The cache may live in the shared data folder and be used by several ComfyUI
processes, so:
  * entries are keyed by the file's real path, so a model reached through a
    symlink-mode package and through a yaml-configured one shares one entry;
  * new entries are buffered and merged into the file under a lock (one write
    per batch instead of one rewrite per hash);
  * the in-memory copy is reloaded when another process changed the file.
"""
from __future__ import annotations

import asyncio
import atexit
import functools
import hashlib
import os
import threading
import time

from . import config

_FILE = "hash_cache.json"
_VERSION = 2
_FLUSH_DELAY = 2.0
_RELOAD_EVERY = 3.0

_lock = threading.RLock()
_mem: dict | None = None             # key -> {"size", "mtime", "sha256", "read": see store()}
_mem_dir: str | None = None          # data dir _mem was loaded from
_mem_mtime: tuple | None = None
_checked = 0.0
_pending: dict[str, dict | None] = {}  # key -> entry, or None = delete
_timer: threading.Timer | None = None


@functools.lru_cache(maxsize=50000)
def _key(path: str) -> str:
    return os.path.normcase(os.path.realpath(path))


def _entries(data) -> dict:
    """Entries from a cache file, upgrading the v1 format (flat dict keyed by abspath)."""
    if not isinstance(data, dict):
        return {}
    if data.get("version") == _VERSION:
        return data.get("entries") or {}
    out = {}
    for p, e in data.items():
        if isinstance(e, dict) and e.get("sha256"):
            out[_key(p)] = e
    return out


def _merge(shared, local) -> dict:
    out = _entries(shared)
    for k, e in _entries(local).items():
        out.setdefault(k, e)
    return {"version": _VERSION, "entries": out}


config.register_merger(_FILE, _merge)


def _file_mtime() -> tuple | None:
    """Modified time and size: two writes inside one clock tick (~16 ms on Windows) share a time."""
    try:
        st = os.stat(config.data_path(_FILE))
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def _get_cache() -> dict:
    global _mem, _mem_dir, _mem_mtime, _checked
    with _lock:
        now = time.time()
        d = config.data_dir()
        if _mem is not None and d == _mem_dir and now - _checked < _RELOAD_EVERY:
            return _mem
        _checked = now
        m = _file_mtime()
        if _mem is None or d != _mem_dir or m != _mem_mtime:
            _mem = _entries(config.read_json(_FILE, {}))
            _mem_dir, _mem_mtime = d, m
            for k, e in _pending.items():  # not flushed yet: keep our view
                if e is None:
                    _mem.pop(k, None)
                else:
                    _mem[k] = e
        return _mem


def flush() -> None:
    global _timer, _mem, _mem_mtime, _checked
    with _lock:
        _timer = None
        if not _pending:
            return
        pend = dict(_pending)
        _pending.clear()

        def mut(data):
            entries = _entries(data)
            for k, e in pend.items():
                if e is None:
                    entries.pop(k, None)
                else:
                    entries[k] = e
            data.clear()
            data.update(version=_VERSION, entries=entries)

        try:
            data = config.update_json(_FILE, {}, mut)
        except OSError:
            for k, e in pend.items():  # retry on the next store
                _pending.setdefault(k, e)
            return
        _mem = data["entries"]
        _mem_mtime, _checked = _file_mtime(), time.time()


def _schedule() -> None:
    global _timer
    if len(_pending) >= 200:
        flush()
    elif _timer is None:
        _timer = threading.Timer(_FLUSH_DELAY, flush)
        _timer.daemon = True
        _timer.start()


atexit.register(flush)


def cached(path: str) -> str | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    e = _get_cache().get(_key(path))
    if e and e.get("size") == st.st_size and abs(e.get("mtime", 0) - st.st_mtime) < 1:
        return e["sha256"]
    return None


def cached_strict(path: str) -> str | None:
    """Like cached(), but only when size and mtime are exactly what was hashed, and only a hash known to
    have been read from this very file (for decisions such as deleting it, or another because of it)."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    e = _get_cache().get(_key(path))
    if e and e.get("size") == st.st_size and e.get("mtime") == st.st_mtime == e.get("read"):
        return e["sha256"]
    return None


def find_by_sha(sha256: str) -> str | None:
    """An existing, unchanged file with this SHA256 (full hash or a short prefix
    like CivitAI's AutoV2), from the cache only — nothing is hashed."""
    return next(all_by_sha(sha256), None)


def all_by_sha(sha256: str):
    """Every file find_by_sha could answer with, one after the other."""
    sha = (sha256 or "").lower()
    if len(sha) < 10:
        return
    for k, e in list(_get_cache().items()):
        h = (e.get("sha256") or "").lower()
        if h == sha or (len(sha) < 64 and h.startswith(sha)):
            if cached(k) == e.get("sha256"):  # keys are real paths, so they're openable
                yield k


def store(path: str, sha256: str, st: os.stat_result | None = None) -> None:
    """Remember the SHA256 just read from this file (st: how the file was when the reading began).
    "read" is the modified time it had then. Versions before 1.30.10 took a hash along to a file that had
    been written over and gave it that file's time: such an entry has no "read", or another time in it."""
    now = os.stat(path)
    if st and (st.st_size, st.st_mtime) != (now.st_size, now.st_mtime):
        return  # written to meanwhile: that hash is of neither
    st = now
    e = {"size": st.st_size, "mtime": st.st_mtime, "sha256": sha256, "read": st.st_mtime}
    with _lock:
        k = _key(path)
        _get_cache()[k] = e
        _pending[k] = e
        _schedule()


def rename(old: str, new: str) -> None:
    """A file was moved: its hash goes with it, but only when it is still the file that was hashed.
    A file written over since (a model trained again under its name, often of the very same size)
    would otherwise carry the hash of what was there before, and pass for it."""
    with _lock:
        c = _get_cache()
        ko = _key(old)
        _key.cache_clear()  # the old path no longer exists; don't keep resolving it
        kn = _key(new)
        e = c.pop(ko, None)
        if not e:
            return
        try:
            st = os.stat(new)
            same = e.get("size") == st.st_size and abs(e.get("mtime", 0) - st.st_mtime) < 1  # (as cached() asks)
        except OSError:
            same = False
        _pending[ko] = None
        if same:
            c[kn] = _pending[kn] = dict(e)
        else:
            c.pop(kn, None)
            _pending[kn] = None
        _schedule()


def _sha256_sync(path: str, progress=None) -> str:
    h = hashlib.sha256()
    done = 0
    with open(path, "rb") as f:
        while True:
            b = f.read(8 * 1024 * 1024)
            if not b:
                break
            h.update(b)
            done += len(b)
            if progress:
                progress(done)
    return h.hexdigest()


def sure(path: str, progress=None) -> str:
    """This file's SHA256: the one on record when it was read from this very file, else read now. Reads the
    whole file, so never on ComfyUI's own thread. progress is told after every part, and stops it by raising."""
    sha = cached_strict(path)
    if not sha:
        st = os.stat(path)
        sha = _sha256_sync(path, progress)
        store(path, sha, st)
    return sha


async def sha256_file(path: str, progress=None, strict: bool = False) -> str:
    """strict: a hash on record counts only when it was read from this very file (cached_strict)."""
    def work() -> str:
        hit = cached_strict(path) if strict else cached(path)
        if hit:
            return hit
        st = os.stat(path)
        digest = _sha256_sync(path, progress)
        store(path, digest, st)
        return digest
    return await asyncio.to_thread(work)  # (looking up a known hash asks the drive too)
