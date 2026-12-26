"""The fast drive: verified copies of the models a workflow uses, on your fastest drive.

For a library kept on a slow drive (a portable or network drive, an HDD): the models the open workflow uses
are copied to a folder on a fast one (an NVMe SSD), and ComfyUI loads them from there.

* It's a cache. The originals stay where they are and are never changed, so taking a model off the fast
  drive is deleting its copy.
* A copy that may be the only one of its file is never deleted without being told to: one whose original is
  gone, or is another file now (replaced; or damaged, which happens to portable drives). It stops being
  loaded and is kept until you say what to do with it (put it back, verified, or delete it). A copy is
  dropped unasked only when the same file, by SHA256, is somewhere else in the library.
* Every copy is SHA256-verified: hashed as it's read, then read back from the fast drive and hashed again
  (and compared with the file's known SHA256 when there is one).
* The folder isn't one of ComfyUI's model folders, so no model is listed twice and nothing else saves into
  it. ComfyUI's `folder_paths.get_full_path` is wrapped instead: when the file it found has a copy that's
  still current (the original has the size and modified time it was copied with), the copy's path is
  returned. In every other case, and on any error, ComfyUI's own answer is. Model Librarian itself works on
  the originals (`paths.full_path`, which turns a copy's path back into its original's).
* What's on the fast drive is listed in `<folder>/fast-drive.json`. Only files listed there are ever
  replaced or deleted, so the folder can hold other things: a copy isn't made where another file is. The
  list is believed only where it stays inside the folder (its keys are checked when it's read).
"""
from __future__ import annotations

import asyncio
import functools
import hashlib
import logging
import os
import re
import shutil
import threading
import time

from . import busy, config, hashing, paths

try:
    import folder_paths
except ImportError:
    folder_paths = None

_MANIFEST = "fast-drive.json"
_TMP = ".smf-copy"
_CHUNK = 16 * 1024 * 1024
_SECTION = re.compile(r"^[A-Za-z0-9_.\-]+$")
# ComfyUI-GGUF's strip_quant_suffix: the quant tag at the end of a GGUF's name ("-Q4_K_M")
_QUANT = re.compile(r"[-_]?(?:ud-)?i?q[0-9]_[a-z0-9_\-]{1,8}$", re.I)
log = logging.getLogger("Model Librarian")

_lock = threading.RLock()
_job: dict = {"status": "idle"}
_cancel = threading.Event()
_dir_cache: tuple[float, str | None] = (0.0, None)
_idx: dict = {"at": 0.0, "dir": None, "stamp": None, "by_src": {}, "by_copy": {}}  # what the wrapper looks things up in
_unlink = os.remove  # (tests stand in for a file ComfyUI still has open)


class Cancelled(Exception):
    pass


# ---------------------------------------------------------------- the folder
def fast_dir() -> str | None:
    """The fast drive folder from Settings (a full path; cached briefly: the wrapper asks on every load)."""
    global _dir_cache
    if time.time() - _dir_cache[0] < 2:
        return _dir_cache[1]
    d = str(config.load().get("fast_dir") or "").strip().strip('"')
    d = os.path.normpath(os.path.expandvars(os.path.expanduser(d))) if d else None
    if d and not os.path.isabs(d):
        d = None
    _dir_cache = (time.time(), d)
    return d


def reset() -> None:
    """After the settings change."""
    global _dir_cache
    _dir_cache = (0.0, None)
    _idx.update(at=0.0, dir=False)


def keep_free() -> int:
    """Bytes always left free on the fast drive (Settings)."""
    try:
        return int(max(0.0, float(config.load().get("fast_keep_free_gb") or 0)) * 1024 ** 3)
    except (TypeError, ValueError):
        return 0


def connected() -> bool:
    d = fast_dir()
    if not d:
        return False
    drive = os.path.splitdrive(d)[0]
    return os.path.isdir(drive + os.sep) if drive else os.path.isdir(os.path.dirname(d) or d)


def _existing(path: str | None) -> str | None:
    """The path, or its nearest folder that exists (the fast folder is only made by the first copy)."""
    p = os.path.abspath(path) if path else None
    while p and not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            return None
        p = parent
    return p


def _device(path: str | None):
    """The drive a path is on."""
    p = _existing(path)
    try:
        return os.stat(p).st_dev if p else None
    except OSError:
        return None


def free_bytes(path: str | None) -> int | None:
    p = _existing(path)
    try:
        return shutil.disk_usage(p).free if p else None
    except OSError:
        return None


def _norm(p: str) -> str:
    return os.path.normcase(os.path.abspath(p))


def _under(p: str, root: str) -> bool:
    """p is root or inside it (root may be a drive: "D:\\\\" ends with the separator already)."""
    r = _norm(root)
    return (_norm(p) + os.sep).startswith(r if r.endswith(os.sep) else r + os.sep)


def _within(p: str, d: str) -> bool:
    """p really is inside the folder d: nothing on the way (a junction, a link) leads out of it."""
    try:
        return _under(os.path.realpath(p), os.path.realpath(d))
    except (OSError, ValueError):
        return False


def _model_folders() -> list[str]:
    """Every folder models are listed from: ComfyUI's own models folder and each folder of each type, the
    shared models folder, the archive."""
    roots: list = []

    def take(get):
        try:
            v = get()
        except Exception:
            return
        roots.extend(v if isinstance(v, (list, tuple)) else [v])

    def archive():
        from . import tiering  # late import: tiering imports the library
        return tiering.archive_dir()
    take(lambda: paths.sm_info().get("models_root"))
    take(lambda: getattr(folder_paths, "models_dir", None))
    take(archive)
    try:
        folders = paths._folders()
    except Exception:
        folders = []
    for f in folders:
        take(lambda f=f: list(folder_paths.get_folder_paths(f)))
    return [r for r in roots if isinstance(r, str) and r]


def misplaced(d: str) -> str | None:
    """Why this folder can't be the fast drive: it's inside a folder models are listed from, or one of those
    is inside it. Either way a copy can land where ComfyUI lists models: it would be listed as a second
    model, and ComfyUI would find it by itself, without asking whether its original is still the same file.
    Asked of the paths as written and of where they really lead: either one may be a link (a junction)."""
    for r in _model_folders():
        if _under(d, r):
            return f"The fast drive folder is inside a models folder ({r}): give it a folder of its own."
        if _under(r, d):
            return f"The fast drive folder has a models folder inside it ({r}): give it a folder of its own."
        if _within(d, r):
            return f"The fast drive folder is inside a models folder, through a link ({r}): give it a folder of its own."
        if _within(r, d):
            return f"The fast drive folder has a models folder inside it, through a link ({r}): give it a folder of its own."
    return None


# ---------------------------------------------------------------- the list of what's there
def _manifest(d: str) -> str:
    return os.path.join(d, _MANIFEST)


def _safe_key(key) -> bool:
    """A key as _key_for makes them: <ComfyUI folder>/<path below it>, with nothing in it that leads out of
    the fast folder."""
    if not isinstance(key, str) or "/" not in key:
        return False
    section, rel = key.split("/", 1)
    if not _SECTION.match(section) or not section.strip("."):
        return False
    try:
        return paths.safe_rel_path(rel) == rel
    except ValueError:
        return False


def _bare(name) -> bool:
    """A file name and nothing else: no folder, no drive."""
    return isinstance(name, str) and bool(name.strip(". ")) and not re.search(r'[\\/:]', name)


def _entries(data) -> dict:
    """The list as read, less what this code never writes: a key that leads out of the fast folder, an
    original without a full path, a path where a file name belongs. The file may not be this ComfyUI's own
    (a drive carried over from another PC, a hand edit), and what it names gets deleted."""
    entries = data.get("entries") if isinstance(data, dict) else None
    out = {}
    for k, e in (entries.items() if isinstance(entries, dict) else ()):
        if not (_safe_key(k) and isinstance(e, dict) and isinstance(e.get("source"), str) and os.path.isabs(e["source"])):
            continue
        extras = e.get("extras") or []
        if not (isinstance(extras, list) and all(_bare(x) for x in extras)):
            e = dict(e, extras=[x for x in extras if _bare(x)] if isinstance(extras, list) else [])
        out[k] = e
    return out


def _read(d: str) -> dict:
    """key ("checkpoints/SDXL/x.safetensors") -> {section, name, source, size, mtime, sha256, copied, extras, removing?}"""
    return _entries(config._read_path(_manifest(d), {}))


def _update(d: str, fn) -> dict:
    """Read the list, change it (fn(entries) edits in place) and write it, under its lock file: every
    ComfyUI on this PC may share the folder."""
    os.makedirs(d, exist_ok=True)
    p = _manifest(d)
    with _lock, config.file_lock(p):
        entries = _entries(config._read_path(p, {}, strict=True))
        fn(entries)
        config._write_path(p, {"version": 1, "entries": entries})
    _idx.update(at=0.0, dir=False)  # (reread, whatever the file's time stamp says)
    return entries


def _copy_path(d: str, key: str) -> str:
    return os.path.join(d, *key.split("/"))


def _listed(d: str, entries: dict) -> set[str]:
    """Every file the list names: each copy, and what was copied beside it. Only these are the fast drive's
    to replace or delete."""
    out = set()
    for k, e in entries.items():
        c = _copy_path(d, k)
        out.add(_norm(c))
        out.update(_norm(os.path.join(os.path.dirname(c), x)) for x in e.get("extras") or [])
    return out


def _same_time(a: float, b: float) -> bool:
    """The same modified time. FAT drives keep local time, so Windows reports theirs an hour off across a
    daylight-saving change: that's still the same file (its size is compared too)."""
    diff = abs(a - b)
    return diff < 2 or abs(diff - 3600) < 2


def _current(e: dict, cpath: str) -> bool:
    """The copy is there, whole, and the original is still the file it was copied from."""
    try:
        so, sc = os.stat(e["source"]), os.stat(cpath)
    except (OSError, KeyError, TypeError):
        return False
    return sc.st_size == so.st_size == e.get("size") and _same_time(so.st_mtime, e.get("mtime") or 0)


def _index() -> dict:
    """original's path -> its entry (with the copy's path), reread when the list changes."""
    now = time.time()
    if now - _idx["at"] < 2:
        return _idx["by_src"]
    d = fast_dir()
    stamp = None
    if d:
        try:
            st = os.stat(_manifest(d))
            stamp = (st.st_mtime_ns, st.st_size)
        except OSError:
            stamp = None
    if d != _idx["dir"] or stamp != _idx["stamp"]:
        by, back = {}, {}
        if d and stamp:
            for key, e in _read(d).items():
                cpath = _copy_path(d, key)
                back[_norm(cpath)] = e["source"]
                if not e.get("removing"):
                    by[_norm(e["source"])] = dict(e, path=cpath)
        _idx.update(dir=d, stamp=stamp, by_src=by, by_copy=back)
    _idx["at"] = now
    return _idx["by_src"]


# ---------------------------------------------------------------- what ComfyUI loads
def fast_path(found: str | None) -> str | None:
    """The copy on the fast drive of the file ComfyUI found, when there's a current one; else what it found.
    Never raises: a model must load whatever state the fast drive is in."""
    if not found:
        return found
    try:
        by = _index()
        e = by.get(_norm(found)) if by else None
        if e and _current(e, e["path"]):
            return e["path"]
    except Exception:
        pass
    return found


def original(path: str | None) -> str | None:
    """The original of a copy on the fast drive; any other path as it is. paths.full_path hands Model
    Librarian's own code this, whoever wrapped get_full_path and in what order."""
    if not path:
        return path
    try:
        _index()
        back = _idx.get("by_copy")
        return back.get(_norm(path), path) if back else path
    except Exception:
        return path


def install() -> bool:
    """Wrap ComfyUI's get_full_path (its get_full_path_or_raise goes through it too), once."""
    if folder_paths is None or not hasattr(folder_paths, "get_full_path"):
        return False
    found = folder_paths.get_full_path
    if not getattr(found, "_ml_fast", False):
        @functools.wraps(found)
        def get_full_path(*args, **kwargs):
            return fast_path(found(*args, **kwargs))

        get_full_path._ml_fast = True
        folder_paths.get_full_path = get_full_path
    threading.Thread(target=_sweep_quietly, name="smf-fast-sweep", daemon=True).start()
    return True


# ---------------------------------------------------------------- copying
def _sha256(path: str, cancelled=None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            if cancelled and cancelled():
                raise Cancelled()
            b = f.read(_CHUNK)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _copy_verified(src: str, dst: str, progress=None, cancelled=None, known: str | None = None,
                   replace: bool = False) -> tuple[str, os.stat_result]:
    """Copy src to dst through a temp file and verify it: hashed as it's read, then read back from the
    target drive and hashed again; `known`, the file's SHA256 from before, must match too. The modified
    time is kept. -> (sha256, src's stat). Anything wrong raises and leaves nothing behind; src is only read.
    A file that's at dst already is kept and nothing is copied, unless `replace` says it's the fast drive's
    own (a copy on its list)."""
    if not replace and os.path.lexists(dst):
        raise FileExistsError(f"{dst} is there already: nothing copied")
    st = os.stat(src)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + _TMP
    h = hashlib.sha256()
    try:
        with open(src, "rb") as fi, open(tmp, "wb") as fo:
            while True:
                if cancelled and cancelled():
                    raise Cancelled()
                b = fi.read(_CHUNK)
                if not b:
                    break
                h.update(b)
                fo.write(b)
                if progress:
                    progress(len(b))
            fo.flush()
            os.fsync(fo.fileno())
        sha = h.hexdigest()
        st2 = os.stat(src)
        if (st2.st_size, st2.st_mtime) != (st.st_size, st.st_mtime):
            raise OSError("the file changed while it was being copied")
        if known and known.lower() != sha:
            raise OSError("what was read doesn't match the file's known SHA256 (a read error on its drive?): nothing copied")
        if _sha256(tmp, cancelled) != sha:  # reread from the target drive, not the write buffer
            raise OSError("copy verification failed (SHA256 mismatch): nothing copied")
        shutil.copystat(src, tmp)
        if not replace and os.path.lexists(dst):  # (it appeared while this was copying)
            raise FileExistsError(f"{dst} is there already: nothing copied")
        os.replace(tmp, dst)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return sha, st


def companions(src: str) -> list[str]:
    """Files a loader looks for next to the model, which must sit next to its copy too: the vision projector
    ComfyUI-GGUF pairs with a Qwen text encoder (in the same folder, a .gguf with "mmproj" and the encoder's
    name, less its quant tag, in its own name)."""
    name, ext = os.path.splitext(os.path.basename(src))
    if ext.lower() != ".gguf" or "mmproj" in name.lower():
        return []
    stem = _QUANT.sub("", name.lower())
    if not stem:
        return []
    folder = os.path.dirname(src)
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    out = []
    for fn in names:
        n, e = os.path.splitext(fn)
        if e.lower() == ".gguf" and "mmproj" in n.lower() and stem in n.lower() and os.path.isfile(os.path.join(folder, fn)):
            out.append(os.path.join(folder, fn))
    return out


def _gb(n: float) -> str:
    return f"{n / 1024 ** 3:.1f} GB"


def _key_for(folder: str, name: str) -> str:
    section = paths.canonical(folder) or str(folder or "")
    if not _SECTION.match(section) or not section.strip("."):
        raise ValueError(f"Not a model folder: {folder!r}")
    return f"{section}/{paths.safe_rel_path(name)}"


def _add_one(folder: str, name: str, progress=None) -> dict:
    """One model, as ComfyUI names it (folder key + name), onto the fast drive."""
    d = fast_dir()
    if not d:
        raise OSError("No fast drive folder is set (Settings → Fast drive)")
    if not connected():
        raise OSError("The fast drive isn't connected")
    why = misplaced(d)
    if why:
        raise OSError(why)
    key = _key_for(folder, name)
    src = paths.full_path(folder, name)
    if not src or not os.path.isfile(src):
        raise OSError("ComfyUI can't find this model")
    dst = _copy_path(d, key)
    if not _within(dst, d):
        raise OSError(f"a link inside the fast drive folder leads out of it (on the way to {dst}): nothing copied")
    entries = _read(d)
    old = entries.get(key)
    if old and os.path.isfile(dst) and _state(dict(old, removing=False), dst, d) in LONE:
        raise OSError("the copy on the fast drive is of another file that had this name, and may be the only one left: "
                      "see Storage → On the fast drive")
    have = bool(old and _norm(old["source"]) == _norm(src) and _current(old, dst))
    extras = companions(src)

    def beside(x):
        return os.path.join(os.path.dirname(dst), os.path.basename(x))
    ours = _listed(d, entries)
    for p in [dst] + [beside(x) for x in extras]:
        if os.path.lexists(p) and _norm(p) not in ours:  # (it would be replaced now, and deleted with the copy later)
            raise OSError(f"a file that isn't one of the fast drive's copies is already at {p}: move it away, "
                          "or give the fast drive a folder of its own")
    todo = [x for x in extras if not _same_file(x, beside(x))]
    if have and not todo and not old.get("removing"):
        return {"skipped": True, "size": old.get("size") or 0}
    if _device(src) == _device(d):
        raise OSError("It's on the fast drive's own disk already")
    need = (0 if have else os.path.getsize(src)) + sum(os.path.getsize(x) for x in todo)
    free, keep = free_bytes(d), keep_free()
    if free is not None and free - need < keep:
        raise OSError(f"Not enough room on the fast drive ({_gb(free)} free, {_gb(keep)} kept free, {_gb(need)} needed)")
    made = []
    try:
        if have:  # (it was waiting to be deleted, or what belongs next to it is missing: the copy itself is whole)
            entry = {k: v for k, v in old.items() if k != "removing"}
        else:
            known = hashing.cached_strict(src)
            sha, st = _copy_verified(src, dst, progress, _cancel.is_set, known, replace=_norm(dst) in ours)
            made.append(dst)
            if not known:
                try:
                    hashing.store(src, sha)  # the library knows the original's SHA256 from now on
                except OSError:
                    pass
            entry = {"section": key.split("/", 1)[0], "name": key.split("/", 1)[1], "source": src, "size": st.st_size,
                     "mtime": st.st_mtime, "sha256": sha, "copied": time.time()}
        for x in todo:
            _copy_verified(x, beside(x), progress, _cancel.is_set, hashing.cached_strict(x), replace=_norm(beside(x)) in ours)
            made.append(beside(x))
    except BaseException:
        for p in made:
            try:
                _unlink(p)
            except OSError:
                pass
        raise
    entry["extras"] = [os.path.basename(x) for x in extras]
    _update(d, lambda en: en.__setitem__(key, entry))
    return {"size": entry["size"], "skipped": have}


def _same_file(a: str, b: str) -> bool:
    """b is a's copy, going by size and modified time (a copy keeps its original's)."""
    try:
        sa, sb = os.stat(a), os.stat(b)
    except OSError:
        return False
    return sa.st_size == sb.st_size and _same_time(sa.st_mtime, sb.st_mtime)


# ---------------------------------------------------------------- taking them off again
def _elsewhere(e: dict, d: str) -> str | None:
    """The same file, somewhere else in the library now: one with the copy's SHA256, unchanged since it was
    hashed (from the hash cache; nothing is hashed here)."""
    sha = str(e.get("sha256") or "").lower()
    try:
        p = hashing.find_by_sha(sha) if len(sha) == 64 else None
        if not p or _under(os.path.realpath(p), os.path.realpath(d)):  # (that's the copy, or another one, maybe through a link)
            return None
        return p if hashing.cached_strict(p) == sha else None
    except Exception:
        return None


def _is_original(source: str, cpath: str) -> bool:
    """The original is there, and is a file apart from the copy. When the folder it was in has become a link
    into the fast folder, both names are one file: the only one."""
    if not os.path.isfile(source):
        return False
    try:
        return not os.path.samefile(source, cpath)
    except (OSError, ValueError):
        return False


LONE = ("stale", "orphan")  # the copy may be the only one of its file: never deleted without being told to


def _state(e: dict, cpath: str, d: str) -> str:
    """ok       loads from the fast drive
    moved    the same file is somewhere else in the library now (renamed, sorted into another folder):
             the copy is no use and nothing is lost with it
    stale    the original is another file now (replaced, updated, damaged): the copy isn't loaded, and may
             be the only one of what was there before
    orphan   the original is gone and its folder is there (or it and the copy are one file, through a link):
             the copy may be the only one
    offline  the original's folder isn't there (its drive isn't connected)
    removing waiting to be deleted: ComfyUI had the copy open. Only while nothing is lost with it (it would
             be ok or moved): if the original has gone or changed since, it's stale, orphan or offline again,
             and kept
    gone     the copy isn't there any more"""
    if e.get("removing"):
        real = _state(dict(e, removing=False), cpath, d)
        return "removing" if real in ("ok", "moved") else real
    if not os.path.isfile(cpath):
        return "gone"
    there = _is_original(e["source"], cpath)
    if there and _current(e, cpath):
        return "ok"
    if _elsewhere(e, d):
        return "moved"
    if there:
        return "stale"
    return "orphan" if os.path.isdir(os.path.dirname(e["source"])) else "offline"


def _prune(folder: str, d: str) -> None:
    """Remove the folders a deleted copy leaves empty (never the fast folder itself, nor a link out of it)."""
    while _under(folder, d) and _norm(folder) != _norm(d) and _within(folder, d):
        try:
            os.rmdir(folder)
        except OSError:
            return
        folder = os.path.dirname(folder)


def _delete_copy(d: str, key: str) -> bool:
    """Delete a model's copy, and what was copied with it unless another copy needs that too. It stops
    being loaded first. False: ComfyUI still has it open, so it's marked and goes later (sweep)."""
    entries = _update(d, lambda en: en[key].__setitem__("removing", True) if key in en else None)
    e = entries.get(key)
    if not e:
        return True
    cpath = _copy_path(d, key)
    folder = os.path.dirname(cpath)
    shared = {x for k, o in entries.items() if k != key and os.path.dirname(_copy_path(d, k)) == folder
              for x in o.get("extras") or []}
    left = False
    for p in [cpath] + [os.path.join(folder, x) for x in e.get("extras") or [] if x not in shared]:
        if not _within(p, d):  # (a link in the fast folder leads out of it: what's there isn't the fast drive's)
            continue
        try:
            _unlink(p)
        except FileNotFoundError:
            pass
        except OSError:
            left = True
    if left:
        return False
    _update(d, lambda en: en.pop(key, None))
    _prune(folder, d)
    return True


def _put_back(d: str, key: str, e: dict, progress=None) -> None:
    """A copy whose original is gone, back to where the original was (verified like any copy)."""
    cpath = _copy_path(d, key)
    src = e["source"]
    if os.path.exists(src):
        if not _is_original(src, cpath):
            raise FileExistsError(f"{src} leads to this same file, through a link: there's nothing to put back")
        raise FileExistsError(f"{os.path.basename(src)} is there again")
    if not any(_under(src, r) for r in _model_folders()):  # (the list says where to write: only where models live)
        raise OSError(f"its original was in a folder that models aren't listed from any more ({os.path.dirname(src)}): "
                      f"copy it from the fast drive by hand ({cpath})")
    sha, _st = _copy_verified(cpath, src, progress, _cancel.is_set, e.get("sha256"))
    try:
        hashing.store(src, sha)
    except OSError:
        pass
    for x in e.get("extras") or []:
        a, b = os.path.join(os.path.dirname(cpath), x), os.path.join(os.path.dirname(src), x)
        if os.path.isfile(a) and not os.path.exists(b):
            _copy_verified(a, b, progress, _cancel.is_set)


def _remove_one(key: str, lone: str | None = None, progress=None) -> dict:
    """Take one model off the fast drive: delete its copy. lone: what to do with a copy that may be the
    only one of its file (its original is gone, or is another file now): "put_back" where the original
    was, "delete" it all the same, or (None) keep it and say so."""
    d = fast_dir()
    if not d:
        raise OSError("No fast drive folder is set (Settings → Fast drive)")
    e = _read(d).get(key)
    if not e:
        return {"removed": True}
    state = _state(e, _copy_path(d, key), d)
    if state == "gone":
        _update(d, lambda en: en.pop(key, None))
        return {"removed": True}
    if state == "offline":
        raise OSError("its original's drive isn't connected: kept until it is")
    put_back = False
    if state in LONE:
        if lone == "put_back" and state == "orphan":
            _put_back(d, key, e, progress)
            put_back = True
        elif lone != "delete":
            raise OSError("its original is gone, so this may be the only copy: put it back or delete it from its row" if state == "orphan"
                          else "its original is another file now, so this may be the only copy of what was there: delete it from its row")
    if _delete_copy(d, key):
        return {"removed": True, "put_back": put_back}
    return {"removed": False, "pending": True, "put_back": put_back}


def sweep() -> int:
    """Tidy up without being asked, only where nothing can be lost: forget copies that aren't there any
    more, delete the ones whose file is somewhere else in the library now, and finish removals that were
    waiting for ComfyUI to let go of a file."""
    d = fast_dir()
    if not d or not os.path.isfile(_manifest(d)):
        return 0
    n = 0
    for key, e in list(_read(d).items()):
        state = _state(e, _copy_path(d, key), d)
        if state == "gone":
            _update(d, lambda en, k=key: en.pop(k, None))
            n += 1
        elif state in ("moved", "removing") and _delete_copy(d, key):
            n += 1
    return n


def _sweep_quietly() -> None:
    try:
        sweep()
    except Exception:
        log.exception("[Model Librarian] couldn't tidy the fast drive")


# ---------------------------------------------------------------- for the UI
def status() -> dict:
    raw = str(config.load().get("fast_dir") or "").strip()
    d = fast_dir()
    out = {"dir": d, "connected": False, "free": None, "keep_free": keep_free(), "problem": None,
           "entries": [], "bytes": 0, "job": job_status()}
    if raw and not d:
        out["problem"] = "The fast drive folder needs a full path (like D:\\ModelCache)."
    if not d:
        return out
    out["connected"] = connected()
    out["problem"] = misplaced(d)
    if not out["connected"]:
        return out
    if _job.get("status") != "running":
        _sweep_quietly()
    out["free"] = free_bytes(d)
    for key, e in sorted(_read(d).items()):
        out["entries"].append({"key": key, "section": e.get("section"), "name": e.get("name"), "size": e.get("size") or 0,
                               "copied": e.get("copied"), "source": e["source"], "path": _copy_path(d, key),
                               "extras": e.get("extras") or [], "state": _state(e, _copy_path(d, key), d)})
    out["bytes"] = sum(x["size"] for x in out["entries"])
    return out


def annotate(items: list[dict]) -> dict | None:
    """For the open workflow's scan: marks each model that loads from the fast drive ("on"), can be copied
    there ("can": ComfyUI has it, on another drive), or has a copy there that isn't loaded and is for you to
    look at in Storage ("kept"). Models LoRA Manager's nodes load by name aren't marked: its loaders find
    their files themselves. -> the fast drive, or None when there's none."""
    d = fast_dir()
    if not d:
        return None
    ok = connected() and not misplaced(d)
    dev = _device(d) if ok else None
    entries = _read(d) if ok else {}
    for g in items:
        if g.get("status") != "present" or g.get("lm") or not g.get("found_folder") or not g.get("found_as"):
            continue
        try:
            src = paths.full_path(g["found_folder"], g["found_as"])
            if not src or not os.path.isfile(src):
                continue
            if fast_path(src) != src:
                g["fast"] = "on"
            elif ok and _device(src) != dev:
                key = _key_for(g["found_folder"], g["found_as"])
                e = entries.get(key)
                g["fast"] = "kept" if e and _state(dict(e, removing=False), _copy_path(d, key), d) in LONE else "can"
        except Exception:
            continue
    return {"dir": d, "connected": ok, "job": job_status()}


# ---------------------------------------------------------------- jobs
def job_status() -> dict:
    return {k: v for k, v in _job.items() if not k.startswith("_")}


def cancel() -> None:
    _cancel.set()


def _run(kind: str, items: list, lone: str | None) -> None:
    def progress(n):
        _job["done_bytes"] = _job.get("done_bytes", 0) + n

    if kind == "add":
        total = 0
        for m in items:
            try:
                src = paths.full_path(m["folder"], m["name"])
                total += sum(os.path.getsize(x) for x in [src] + companions(src)) if src else 0
            except Exception:
                pass
        _job["total_bytes"] = total
    results = []
    for it in items:
        if _cancel.is_set():
            break
        label = os.path.basename(paths.norm_rel(it["name"] if kind == "add" else it))
        _job["current"] = label
        try:
            if kind == "add":
                r = _add_one(it["folder"], it["name"], progress)
                if r.get("skipped"):
                    progress(r.get("size") or 0)
            else:
                r = _remove_one(it, lone, progress)
            results.append({"name": label, "ok": True, **r})
        except Cancelled:
            break
        except Exception as ex:
            results.append({"name": label, "ok": False, "error": str(ex)})
        _job["done"] = _job.get("done", 0) + 1
    _job.update(results=results, ok=sum(r["ok"] for r in results), failed=sum(not r["ok"] for r in results))


async def start(kind: str, items: list, lone: str | None = None) -> dict:
    """kind "add": items are {folder, name}, models as ComfyUI names them. "remove": items are keys (lone:
    see _remove_one)."""
    if _job.get("status") == "running":
        raise busy.Busy("The fast drive is busy — wait for it to finish (or stop it) first.")
    name = "Copying to the fast drive" if kind == "add" else "Taking models off the fast drive"
    busy.begin(name)
    _cancel.clear()
    _job.clear()
    _job.update(status="running", kind=kind, done=0, total=len(items), done_bytes=0, total_bytes=0, current=None,
                started=time.time())

    async def run():
        try:
            await asyncio.to_thread(_run, kind, items, lone)
            _job["status"] = "cancelled" if _cancel.is_set() else "done"
        except Exception as ex:
            log.exception("[Model Librarian] the fast drive job failed")
            _job.update(status="error", error=str(ex))
        finally:
            _job["current"] = None
            busy.end(name)
    _job["_task"] = asyncio.ensure_future(run())
    return job_status()
