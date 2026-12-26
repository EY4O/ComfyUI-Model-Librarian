"""Persistent settings + data directories for Model Librarian.

Two locations:

* local  - ComfyUI's user directory (user/sm_model_fetcher/). Holds API keys
  and the share_data switch, which belong to this ComfyUI install.
* shared - <Stability Matrix Data/Models>/.sm_model_fetcher/. Holds the
  registry, hash cache, undo log and every other setting, so all ComfyUI
  packages in Stability Matrix (and ComfyUI Desktop pointed at the same
  folders) see the same state. Used whenever SM's shared folders are detected
  and share_data is on; otherwise everything stays local.

Several ComfyUI processes may use the shared folder at once, so every
read-modify-write goes through update_json(), which holds a lock file.

A data file that can't be read is never taken for an empty one: it is put
aside as <name>.unreadable-<time> and the copy from before the last change
(<name>.bak) takes its place (_read_path, _recover). When the data folder
changes, the data follows it (_follow).
"""
from __future__ import annotations

import copy
import json
import logging
import math
import os
import random
import re
import shutil
import threading
import time
from contextlib import contextmanager

try:
    import folder_paths  # provided by ComfyUI
except ImportError:  # unit tests
    folder_paths = None

DEFAULTS = {
    "hf_token": "",
    "civitai_token": "",
    "share_data": True,          # keep registry/caches/undo next to SM's shared models
    "models_root": "",            # shared models folder, set by hand ("" = find it: Stability Matrix / Comfy Desktop)
    "allowed_hosts": [],          # other names this ComfyUI is opened by (a tunnel, a proxy, your own domain): see guard.py
    "vram_gb": 12.0,             # VRAM typed in Settings. It counts only while vram_set is on: 12 is what older versions saved for everyone
    "vram_set": False,           # a VRAM figure was typed in Settings; off = use what the GPU reports (swaps.vram)
    "headroom_gb": 1.5,          # VRAM kept free for activations / latents
    "write_sm_metadata": True,   # write .cm-info.json for Stability Matrix
    "download_previews": True,   # save <name>.preview.<ext> next to models
    "auto_check_on_load": True,  # scan every workflow when it's opened
    "auto_check_action": "notify",  # "notify" (corner notice) or "open" (open the window)
    "max_concurrent": 2,
    "fix_workflows_after_moves": True,  # repoint saved workflows after Organize / Undo
    "archive_dir": "",            # SSD/HDD tiers: archive folder (e.g. on an external HDD); "" = off
    "archive_after_days": 60.0,   # suggest archiving models unused for this long
    "archive_sections": ["checkpoints", "diffusion_models", "loras", "text_encoders", "controlnet", "upscale_models"],
    "restore_on_use": True,       # bring an archived model back to the SSD after a prompt uses it
    "free_goal_gb": 0.0,          # keep this much free on the SSD: suggests archiving more when below; 0 = off
    "protect_days": 14.0,         # never suggest models used in the last N days (free-space goal)
    "fast_dir": "",               # the fast drive: a folder on your fastest drive for copies of the models a workflow uses; "" = off
    "fast_keep_free_gb": 20.0,    # never fill the fast drive past this much free space
    "recipes_mirror_lm": True,    # also save new recipes to LoRA Manager when it's installed
    "check_updates": False,       # look for newer CivitAI versions of your models once a day; off until it's ticked in Settings (the Library's Check for updates works either way)
    "use_civarchive": True,       # ask CivArchive about models CivitAI doesn't have (removed ones)
    "nsfw_previews": False,      # allow NSFW preview images
    "blur_nsfw": True,           # blur NSFW cards in the gallery
    "folder_names": {},          # family -> folder name override, e.g. {"SD1.5": "SD15"}
    "extra_rules": [],           # [{"match": "regex", "family": "Illustrious"}] checked first
}
SECRET_KEYS = ("hf_token", "civitai_token")
ENV_KEYS = {"hf_token": "HF_TOKEN", "civitai_token": "CIVITAI_API_KEY"}  # a key set outside ComfyUI wins over the saved one
LOCAL_KEYS = SECRET_KEYS + ("share_data", "models_root", "allowed_hosts")  # never written to the shared folder
SHARED_DIRNAME = ".sm_model_fetcher"
_CONFIG = "config.json"
_MIGRATED = "shared_migrated.json"  # local marker: shared dirs this install's data was merged into
_HERE, _SINCE = "*data_dir", "*since"  # in the marker: the data folder this install used last, and since when
BAK = ".bak"                # <name>.bak: a data file as it was before its last change
ASIDE = ".unreadable-"      # <name>.unreadable-<time>: a data file that couldn't be read, put aside

_lock = threading.RLock()
_shared: tuple = (False, None)  # (worked out, the shared folder or None): one name, so no thread reads half of a change
_shared_why: tuple | None = None  # why the data stays with this install: ("off" | "none" | "unwritable", the folder, the error)
_mergers: dict = {}  # file name -> fn(shared_data, local_data) -> merged
_folders: dict = {}  # folder beside the data files that follows the data folder -> fn(file names copied) -> words for the notice
_set_aside: list = []  # data files this ComfyUI couldn't read since it started: {path, kept, restored, time}
_moved: dict | None = None  # the last time the data followed the data folder since this ComfyUI started (see _follow)


def reset_shared() -> None:
    global _shared
    _shared = (False, None)


def local_dir() -> str:
    if folder_paths is not None:
        d = os.path.join(folder_paths.get_user_directory(), "sm_model_fetcher")
    else:
        d = os.path.join(os.path.dirname(__file__), "..", "_data")
    os.makedirs(d, exist_ok=True)
    return d


class Unreadable(OSError):
    """A data file can't be read and couldn't be put aside either, so nothing is written over it."""


def _parse(p: str):
    with open(p, "r", encoding="utf-8-sig") as f:  # (a BOM isn't damage: Notepad and PowerShell 5 write one)
        return json.load(f)


def _fits(data, default) -> bool:
    """A list where a dict belongs, or the other way round, isn't a file this code wrote."""
    return not isinstance(default, (dict, list)) or isinstance(data, type(default))


def _filled(data, default):
    """data with the top-level keys of default it lacks: a file holding {} reads like one that isn't there."""
    if isinstance(default, dict) and isinstance(data, dict):
        for k, v in default.items():
            if k not in data:
                data[k] = copy.deepcopy(v)
    return data


def _read_path(p: str, default, strict: bool = False):
    """The data in a JSON file; default when there is no such file.

    A file that is there but can't be used (cut short, zero-filled, a hand edit that broke it,
    another encoding, a list where a dict belongs) is never taken for an empty one, which the
    next save would then write over it: see _recover.

    strict: before a rewrite. Whatever keeps the file from being read, or from being put aside,
    raises instead of returning default."""
    tries = 10 if strict else 5
    odd = 0
    for i in range(tries):
        try:
            data = _parse(p)
        except FileNotFoundError:
            return default
        except PermissionError:  # Windows: another process is replacing the file
            if strict and i == tries - 1:
                raise
            time.sleep(0.05 * (i + 1))
            continue
        except ValueError:  # not JSON, or not UTF-8
            odd += 1
            if odd < 3:  # (a sync tool may be half-way through putting the file there)
                time.sleep(0.05 * odd)
                continue
            return _recover(p, default, strict)
        return _filled(data, default) if _fits(data, default) else _recover(p, default, strict)
    return default


def _free_name(p: str) -> str:
    out, n = p, 1
    while os.path.exists(out):
        n += 1
        out = f"{p}-{n}"
    return out


def _recover(p: str, default, strict: bool):
    """p is there and can't be used -> the data to carry on with.

    The file is put aside as <name>.unreadable-<time> (nothing is deleted), and the copy from
    before the last change (<name>.bak, see _write_path) becomes the file again when there is
    one; without one the caller starts from default. Either way the user is told (notices()).
    If the file can't be put aside: strict raises Unreadable, so nothing is written over it;
    otherwise the copy from before, or default, is returned and the file stays as it is."""
    with _lock:
        try:  # another thread, or another ComfyUI, may have seen to it meanwhile
            data = _parse(p)
            if _fits(data, default):
                return _filled(data, default)
        except FileNotFoundError:
            return default
        except (OSError, ValueError):
            pass
        try:
            prev, has_prev = _parse(p + BAK), True
            has_prev = _fits(prev, default)
        except (OSError, ValueError):
            prev, has_prev = None, False
        kept = _free_name(p + ASIDE + time.strftime("%Y%m%d-%H%M%S"))
        tmp = f"{p}.{os.getpid()}.{threading.get_ident()}.back.tmp"
        try:
            if has_prev:  # written first: the name is without a file only for as long as two renames take
                _dump(tmp, prev)
            os.replace(p, kept)
            if has_prev:
                _swap_in(tmp, p)
        except OSError as e:
            try:
                os.remove(tmp)
            except OSError:
                pass
            logging.warning("[Model Librarian] %s can't be read and couldn't be put aside (%s)", p, e)
            _note(p, None, has_prev)
            if strict:
                raise Unreadable(f"{os.path.basename(p)} can't be read, and it couldn't be moved out of the way ({e}). "
                                 f"Nothing was changed. The file is in {os.path.dirname(p)}.") from e
            return _filled(prev, default) if has_prev else default
        _note(p, kept, has_prev)
        logging.warning("[Model Librarian] %s couldn't be read: it was put aside as %s, and %s", p, os.path.basename(kept),
                        "the copy from before the last change is used" if has_prev else "there is no earlier copy to go back to")
        return _filled(prev, default) if has_prev else default


def _note(p: str, kept: str | None, restored: bool) -> None:
    _set_aside[:] = [n for n in _set_aside if n["path"] != p or n["kept"]]  # (one line for a file that stays where it is)
    _set_aside.append({"path": p, "kept": kept, "restored": restored, "time": time.time()})


def _dump(tmp: str, obj) -> None:
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            s = json.dumps(obj, ensure_ascii=False)
            # (indented while it's small enough to be read by a person; thousands of models take seconds that way)
            f.write(s if len(s) > 50_000 else json.dumps(obj, indent=2, ensure_ascii=False))
            f.flush()
            try:
                os.fsync(f.fileno())  # on the disk before it takes the old file's name: after a power cut the name must not lead to an empty file
            except OSError:
                pass  # (a drive that can't: the rename still happens)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _swap_in(tmp: str, p: str) -> None:
    for i in range(10):
        try:
            os.replace(tmp, p)
            return
        except PermissionError:  # target open in another process (Windows)
            if i == 9:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise
            time.sleep(0.05 * (i + 1))


def _keep_previous(p: str, checked: bool) -> None:
    """The file as it is now becomes <name>.bak, for the day the file itself can't be read.
    checked: its contents were read just now. Otherwise they are read here first: contents
    that don't parse must never take the place of a copy that does."""
    bak = p + BAK
    tmp = f"{bak}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        if not checked:
            _parse(p)
        try:
            os.link(p, tmp)  # nothing is copied: the old contents keep a second name when the new ones take the first
        except OSError:
            shutil.copyfile(p, tmp)  # a drive without hard links (exFAT, some network shares)
        os.replace(tmp, bak)
    except (OSError, ValueError):  # no file yet, damaged contents, a read-only folder: the write goes ahead without a copy
        try:
            os.remove(tmp)
        except OSError:
            pass


def _write_path(p: str, obj, keep: bool | None = None) -> None:
    """keep: what becomes of the file's present contents. True: they were read just now, and
    stay as <name>.bak. None: the same, once they are seen to parse. False: no copy (a cache
    that is fetched again, or contents that must not stay on the disk)."""
    tmp = f"{p}.{os.getpid()}.{threading.get_ident()}.tmp"
    _dump(tmp, obj)
    if keep is not False:
        _keep_previous(p, bool(keep))
    _swap_in(tmp, p)


def _local_cfg() -> dict:
    return _read_path(os.path.join(local_dir(), _CONFIG), {})


def shared_dir() -> str | None:
    """<SM Data/Models>/.sm_model_fetcher, or None when not sharing."""
    global _shared, _shared_why
    done, d = _shared
    if done:
        return d
    # One thread works it out and the others wait for its answer. Unlocked, two threads asking at once (a
    # background job and a request, or two jobs at start-up) wrote and removed the same probe file: one found
    # it gone or in use, took the folder for read-only, and its answer stood for everyone.
    with _lock:
        done, d = _shared
        if done:
            return d
        d = why = None
        if not _local_cfg().get("share_data", DEFAULTS["share_data"]):
            why = ("off", None, "")
        else:
            from . import paths  # late import: paths doesn't depend on config
            root = paths.sm_info().get("models_root")
            d = os.path.join(root, SHARED_DIRNAME) if root else None
            if not d:
                why = ("none", None, "")
            else:
                try:
                    os.makedirs(d, exist_ok=True)
                    probe = os.path.join(d, f".probe.{os.getpid()}.{threading.get_ident()}")
                    with open(probe, "w") as f:
                        f.write("ok")
                    os.remove(probe)
                except OSError as e:
                    d, why = None, ("unwritable", root, str(e))  # read-only or missing drive: fall back to local
        _shared_why = why  # (before _shared: whoever sees the answer finds its reason there)
        _shared = (True, d)
        return d


def local_reason() -> tuple[str, str]:
    """Why the data stays with this install -> (reason, folder). "" while it is shared; "off": sharing
    is unticked; "none": no shared models folder was found; "unwritable": one was found (folder) and
    nothing can be written there."""
    if shared_dir() or not _shared_why:
        return "", ""
    return _shared_why[0], _shared_why[1] or ""


def data_dir() -> str:
    return shared_dir() or local_dir()


def data_path(name: str) -> str:
    return os.path.join(data_dir(), name)


def read_json(name: str, default):
    return _read_path(data_path(name), default)


def read_sure(name: str, default):
    """read_json for a decision that costs a file: raises OSError while the file is there and can't be read, instead of
    going on without what it says."""
    return _read_path(data_path(name), default, strict=True)


def write_json(name: str, obj) -> None:
    """Replace a data file outright: for what can be fetched again (no copy of the old contents is kept)."""
    with _lock:
        _write_path(data_path(name), obj, keep=False)


def _break_stale(lock: str, stale: float) -> None:
    """Remove a lock file left by a crashed process. It's renamed first, so two
    waiters can't both act on it, and put back (created exclusively, so it never
    replaces a newer lock) if it turns out to be a fresh lock that another
    waiter created after the stale one was checked."""
    grave = f"{lock}.{os.getpid()}.{threading.get_ident()}.stale"
    try:
        os.rename(lock, grave)
    except OSError:
        return  # gone already, or another waiter got there first
    try:
        if time.time() - os.stat(grave).st_mtime > stale:
            os.remove(grave)
            return
        with open(grave, "rb") as f:
            owner = f.read()
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, owner)
            os.close(fd)
        finally:
            os.remove(grave)
    except OSError:
        pass


@contextmanager
def file_lock(path: str, timeout: float = 15.0, stale: float = 30.0):
    """Cross-process lock (a lock file created exclusively).

    Waits while other processes take and release the lock. While it's held the
    holder refreshes the lock file's mtime, so a lock older than `stale` is
    from a crashed process and gets removed. If the same lock sits unchanged
    for `timeout` (a hung holder), or the wait passes 4 x `timeout`, we go ahead
    unlocked: better a rare lost update than a hung ComfyUI."""
    lock = path + ".lock"
    start = last_change = time.time()
    seen = denied = None
    owned = False
    while True:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            owned = True
            break
        except (FileExistsError, PermissionError) as e:
            now = time.time()
            if isinstance(e, PermissionError):
                # Windows: the holder just deleted the lock but someone still has
                # it open (delete pending). Only a long run of these means the
                # folder itself is read-only.
                denied = denied or now
                if now - denied > 1.0:
                    break
            else:
                denied = None
                try:
                    st = os.stat(lock)
                except OSError:
                    continue  # released meanwhile
                if now - st.st_mtime > stale:
                    _break_stale(lock, stale)
                    continue
                if (st.st_ino, st.st_mtime_ns) != seen:  # new holder or a heartbeat
                    seen, last_change = (st.st_ino, st.st_mtime_ns), now
            if now - last_change > timeout or now - start > 4 * timeout:
                break  # better a rare lost update than a hung ComfyUI
            time.sleep(random.uniform(0.01, 0.05))  # jitter: no waiter starves in lockstep
        except OSError:
            break  # can't create lock files here; proceed unlocked
    stop = threading.Event()
    if owned:
        def beat():
            while not stop.wait(min(timeout, stale) / 3):
                try:
                    os.utime(lock)
                except OSError:
                    pass
        hb = threading.Thread(target=beat, name="smf-lock-heartbeat", daemon=True)
        hb.start()
    try:
        yield
    finally:
        if owned:
            stop.set()
            hb.join()
            for i in range(5):
                try:
                    os.remove(lock)
                    break
                except FileNotFoundError:
                    break
                except OSError:  # Windows: briefly open elsewhere (stat, antivirus)
                    time.sleep(0.02 * (i + 1))


def update_json(name: str, default, fn):
    """Atomically read, mutate (fn(data) edits in place) and write a data file.
    Returns the written data."""
    with _lock:
        p = data_path(name)  # (in here: while sharing is being switched on or off, the folder is about to be another)
        with file_lock(p):
            data = _read_path(p, default, strict=True)
            fn(data)
            _write_path(p, data, keep=True)
            return data


def scrub_json(name: str, fn) -> int:
    """Run fn(data) on a data file wherever this install keeps a copy of it: the data folder and,
    when that is the shared one, the copy left in this install's own folder when it was merged.
    fn edits data in place and returns True when it changed something; a file is rewritten only
    then. -> files rewritten. What fn takes out must not stay on the disk, so no copy of the old
    contents is kept, and each file's copy from before its last change (<name>.bak) is gone
    through as well (not counted)."""
    done = 0
    for p in {data_path(name), os.path.join(local_dir(), name)}:
        for q in (p, p + BAK):
            try:
                if not fn(_read_path(q, None) if q == p else _parse(q)):  # a look first: nearly always there is nothing to do
                    continue
            except (OSError, ValueError):
                continue
            with _lock, file_lock(p):
                try:
                    data = _read_path(q, None, strict=True) if q == p else _parse(q)
                except (FileNotFoundError, ValueError):
                    continue
                if fn(data):
                    _write_path(q, data, keep=False)
                    done += q == p
    return done


# ---------------------------------------------------------------- settings
def _saved(local: dict) -> dict:
    """The settings as the files hold them, over the defaults (never the environment's keys)."""
    cfg = dict(DEFAULTS)
    if shared_dir():
        saved = {k: v for k, v in read_json(_CONFIG, {}).items() if k not in LOCAL_KEYS}
        saved.update({k: v for k, v in local.items() if k in LOCAL_KEYS})
    else:
        saved = local
    cfg.update(saved)
    if "vram_set" not in saved:
        # Settings saved by an older version: it wrote 12 for everyone who never changed it, so a 12
        # there says nothing and the GPU's own figure is used. Any other number was typed, and counts.
        try:
            cfg["vram_set"] = float(cfg["vram_gb"]) not in (0.0, 12.0)
        except (TypeError, ValueError):
            cfg["vram_set"] = False
    return cfg


def load() -> dict:
    cfg = _saved(_local_cfg())
    # Environment variables win if set (handy for Stability Matrix launch options)
    for k, env in ENV_KEYS.items():
        cfg[k] = os.environ.get(env) or cfg[k]
    return cfg


CHOICES = {"auto_check_action": ("notify", "open")}
STR_LISTS = {"archive_sections", "allowed_hosts"}


def _coerce(k: str, v):
    default = DEFAULTS[k]
    if k in CHOICES:
        return v if v in CHOICES[k] else default
    if k in STR_LISTS:
        if isinstance(v, str):  # typed in one box: a name per line, or with commas between them
            v = re.split(r"[\s,;]+", v)
        return [x.strip() for x in (v or []) if isinstance(x, str) and x.strip()][:200]
    if isinstance(default, dict):
        return {str(a): str(b).strip() for a, b in dict(v or {}).items() if str(b).strip()}
    if isinstance(default, list):
        return [dict(match=str(r.get("match", "")), family=str(r.get("family", "")))
                for r in (v or []) if isinstance(r, dict) and r.get("match")]
    if isinstance(default, bool):
        return bool(v)
    try:
        if isinstance(default, float):
            n = float(v)
            if not math.isfinite(n):  # "nan" and "inf" are numbers to float(), and would end up in the settings file as words no reader takes
                raise ValueError
            return n
        if isinstance(default, int):
            return max(1, int(v))
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{k} must be a number")
    return str(v).strip()


def missing_root(cfg: dict | None = None) -> str:
    """The Models folder set in Settings, when there is no such folder ("" otherwise): it is ignored until there is."""
    root = str((cfg or _local_cfg()).get("models_root") or "").strip().strip('"')
    return root if root and not os.path.isdir(root) else ""


def _forget_keys(bak: str, now: dict) -> None:
    """An API key that was replaced or removed must not stay on the disk in the settings' copy from
    before the change: there it gets the value the settings hold now."""
    try:
        old = _parse(bak)
    except (OSError, ValueError):
        return
    if not isinstance(old, dict):
        return
    stale = [k for k in SECRET_KEYS if old.get(k) and old.get(k) != (now.get(k) or "")]
    if stale:
        old.update({k: now.get(k) or "" for k in stale})
        try:
            _write_path(bak, old, keep=False)
        except OSError as e:
            logging.warning("[Model Librarian] the earlier copy of the settings (%s) still holds a key that was changed (%s)", bak, e)


def save(patch: dict, report: dict | None = None) -> dict:
    """report, when given, is filled with what the user should be told besides "saved": "warnings"
    (sentences) and "moved" (the data folder changed: a notice as notices() gives them)."""
    with _lock:  # (from reading to writing: of two saves at once, the second starts from what the first wrote)
        # file contents, not load(): env-var tokens must never be written to disk.
        # strict: a settings file that can't be read and can't be put aside is not written over (Unreadable).
        local = _read_path(os.path.join(local_dir(), _CONFIG), {}, strict=True)
        cfg = _saved(local)
        old_root = str(local.get("models_root") or "")
        for k, v in patch.items():
            if k not in DEFAULTS:
                continue
            if k in SECRET_KEYS and v is None:
                continue  # None = leave unchanged
            if k == "vram_gb" and (v is None or str(v).strip() == ""):
                cfg["vram_set"] = False  # blank: what the GPU reports. (The number stays, for a ComfyUI on an older version that shares these settings.)
                continue
            cfg[k] = _coerce(k, v)
            if k == "vram_gb":
                cfg["vram_set"] = cfg[k] > 0
        moved = None
        if cfg["share_data"] and shared_dir():
            shared = {k: v for k, v in cfg.items() if k not in LOCAL_KEYS}
            update_json(_CONFIG, {}, lambda d: (d.clear(), d.update(shared)))
            local.update({k: cfg[k] for k in LOCAL_KEYS})
        else:
            local = cfg  # sharing off: this install keeps a full copy of the settings
        _write_path(os.path.join(local_dir(), _CONFIG), local)
        _forget_keys(os.path.join(local_dir(), _CONFIG) + BAK, local)
        if bool(cfg["share_data"]) != bool(shared_dir()) or str(cfg.get("models_root") or "") != old_root:
            reset_shared()
            # the data follows the data folder (when it comes back to this install, its settings are the ones written just now)
            moved = _follow(keep_local_settings=local is cfg)
    if report is not None:
        report["warnings"] = warnings = []
        gone = missing_root(cfg)
        if gone:
            from . import paths
            found = paths.sm_info().get("models_root")
            warnings.append(f"The Models folder {gone} isn't there, so it is ignored until it is. Check the spelling, or connect its drive. "
                            + (f"For now Model Librarian uses {found}." if found else "For now Model Librarian uses ComfyUI's own model folders."))
        report["moved"] = _move_notice(moved) if moved else None
    return load()


def public(cfg: dict | None = None) -> dict:
    """Config safe to send to the browser: tokens are never returned."""
    cfg = cfg or load()
    out = {k: v for k, v in cfg.items() if k not in SECRET_KEYS}
    for k in SECRET_KEYS:
        out["has_" + k] = bool(cfg.get(k))
        out[k + "_env"] = ENV_KEYS[k] if os.environ.get(ENV_KEYS[k]) else ""  # set outside ComfyUI: Settings can't change or remove it
    out["data_dir"] = data_dir()
    out["data_shared"] = bool(shared_dir())
    out["data_local_why"], out["data_local_folder"] = local_reason()
    out["models_root_missing"] = bool(missing_root(cfg))
    return out


# ---------------------------------------------------------------- migration
def register_merger(name: str, fn) -> None:
    """fn(shared_data or None, local_data) -> merged data to write to the shared file."""
    _mergers[name] = fn


def _merge_config(shared, local):
    if shared:  # another install got there first; its settings win
        return shared
    return {k: v for k, v in local.items() if k not in LOCAL_KEYS}


register_merger(_CONFIG, _merge_config)


def register_folder(name: str, words) -> None:
    """A folder of files beside the data files (recipes/, characters/) that goes where the data
    folder goes. words(file names copied) -> what the notice calls them ("3 recipes"), "" for
    nothing worth a mention."""
    _folders[name] = words


def _norm(d) -> str:
    return os.path.normcase(os.path.abspath(d)) if d else ""


def _copy_files(src: str, dst: str, sub: str, since: float = 0.0) -> list[str]:
    """Copy the files of src/sub that dst/sub doesn't have -> their names. Nothing is replaced and
    nothing is taken away, and a file that was deleted at the new place (it is in its _deleted
    folder) stays deleted. What was deleted at the old place travels too (to _deleted, not
    counted), so it stays deleted wherever the data goes next.
    since: only files changed at or after this time (0: all of them)."""
    out = []
    for part in ("", "_deleted"):
        s, d = os.path.join(src, sub, part), os.path.join(dst, sub, part)
        try:
            names = sorted(os.listdir(s))
        except OSError:
            continue
        for fn in names:
            a, b = os.path.join(s, fn), os.path.join(d, fn)
            if fn.endswith(".tmp") or not os.path.isfile(a) or os.path.exists(b) or (not part and os.path.exists(os.path.join(d, "_deleted", fn))):
                continue
            tmp = f"{b}.{os.getpid()}.tmp"
            try:
                if since and os.path.getmtime(a) < since - 2:
                    continue
                os.makedirs(d, exist_ok=True)
                shutil.copy2(a, tmp)
                os.replace(tmp, b)
                if not part:
                    out.append(fn)
            except OSError as e:
                logging.warning("[Model Librarian] couldn't copy %s to %s (%s)", a, d, e)
                try:
                    os.remove(tmp)
                except OSError:
                    pass
    return out


def _retire(src: str, dst: str, sub: str) -> None:
    """What was deleted at src (it is in src/sub/_deleted) and is still in dst/sub, an older copy of the
    same folder, goes to dst/sub/_deleted too: a deleted recipe doesn't come back with this install's old copy."""
    gone, d = os.path.join(src, sub, "_deleted"), os.path.join(dst, sub)
    try:
        names = os.listdir(gone)
    except OSError:
        return
    for fn in names:
        a, b = os.path.join(d, fn), os.path.join(d, "_deleted", fn)
        if os.path.isfile(a) and not os.path.exists(b) and not os.path.exists(os.path.join(src, sub, fn)):
            try:
                os.makedirs(os.path.dirname(b), exist_ok=True)
                os.replace(a, b)
            except OSError:
                pass


def _bring(src: str, dst: str, into_shared: bool, since: float = 0.0, settings: bool = True) -> list[str]:
    """Merge the data files of src into dst -> their names; src is left as it is.

    Into the shared folder each file's merger decides, with the file already there first (another
    ComfyUI may have written it). Back into this install's own folder it is the other way round:
    the copy there dates from before sharing began, so the file that was in use comes first.
    since: only files changed at or after this time (0: all of them)."""
    merged = []
    for name, fn in _mergers.items():
        a = os.path.join(src, name)
        if name == _CONFIG and not settings:
            continue
        try:
            if since and os.path.getmtime(a) < since - 2:  # (2 s: a FAT drive's clock)
                continue
        except OSError:
            continue
        data = _read_path(a, None)
        if not isinstance(data, dict):
            continue
        p = os.path.join(dst, name)
        with _lock, file_lock(p):
            have = _read_path(p, None, strict=True)
            have = have if isinstance(have, dict) else None
            if into_shared:
                new = fn(have, data)
            elif name == _CONFIG:  # the settings that were in use, beside this install's own keys and switches
                new = {**(have or {}), **{k: v for k, v in data.items() if k not in LOCAL_KEYS}}
            else:
                new = fn(data, have) if have else data
            _write_path(p, new, keep=True)
        merged.append(name)
    return merged


def _follow(force: bool = False, keep_local_settings: bool = False) -> dict | None:
    """Make the data follow the data folder. Runs when ComfyUI starts and when Settings may have
    moved the folder (sharing switched, a models folder set, found or changed).

    The marker in this install's own folder says where the data was last. From there, and
    from this install's own folder when the data comes to a shared folder, it brings the lists
    (through their mergers) and the files of the folders that belong with them (recipes,
    character pictures). Nothing is deleted at the old place. A folder that can't be reached
    (a drive that isn't connected) is remembered and brought along at a later start.

    -> None when there was nothing to bring and the folder is where it was, else
    {"to", "shared", "changed", "from": [{"folder", "lists", "files": {name: [...]}}], "unreachable", "time"}"""
    global _moved
    with _lock:
        local, now, sd = local_dir(), data_dir(), shared_dir()
        marker = os.path.join(local, _MIGRATED)
        done = _read_path(marker, {})
        before = json.dumps(done, sort_keys=True)
        here, loc = _norm(now), _norm(local)
        prev = done.get(_HERE) if isinstance(done.get(_HERE), str) else None  # None: a version that didn't keep track (it brought the lists, never the folders)
        was = _norm(prev)
        changed = bool(was) and was != here
        owed = [d for d in done.get("*owed") or [] if isinstance(d, str) and _norm(d) != here]
        if changed and was != loc and _norm(prev) not in map(_norm, owed):
            owed.append(prev)
        out = {"to": now, "shared": bool(sd), "changed": changed, "from": [], "unreachable": [], "time": time.time()}

        def take(src, lists, since=0.0):
            got = {"folder": src, "lists": lists, "files": {}}
            for name in ([] if _norm(src) == here else _folders):
                if not sd:
                    _retire(src, now, name)
                names = _copy_files(src, now, name, since)
                if names:
                    got["files"][name] = names
            if got["lists"] or got["files"]:
                out["from"].append(got)

        if sd:  # this install's own folder: what it held before it shared, or wrote while the shared folder was away
            first = not done.get(here)
            # an earlier shared folder that is in reach and took this install's own data already: it brings everything,
            # and this install's own copies (older, with what was deleted since) stay out of it
            others = [d for d in owed if os.path.isdir(d) and done.get(_norm(d))]
            if force or (first and not others):
                take(local, _bring(local, sd, True))
            elif changed and was == loc:  # back from a while of keeping the data here: what changed in that while
                since = float(done.get(_SINCE) or 0)
                take(local, _bring(local, sd, True, since=since), since)
            elif prev is None or (changed and not others):  # (the folders: versions that kept no track never brought them)
                take(local, [])
            done[here] = done.get(here) or time.time()
        for d in list(owed):
            if os.path.isdir(d):
                take(d, _bring(d, now, bool(sd), settings=bool(sd) or not keep_local_settings))
                owed.remove(d)
            else:
                out["unreachable"].append(d)
        if prev is None or changed:
            # since: from when this folder's files are the ones in use. Not known for a version that kept no track (0: all of them count).
            done[_HERE], done[_SINCE] = now, time.time() if changed else 0.0
        done["*owed"] = owed
        if not owed:
            done.pop("*owed")
        if json.dumps(done, sort_keys=True) != before:
            _write_path(marker, done, keep=False)
        if not (out["from"] or changed or (out["unreachable"] and prev is None)):
            return None
        _moved = out
        return out


def migrate_to_shared(force: bool = False) -> list[str]:
    """Bring this install's data to the data folder in use (see _follow) -> the names of what came
    into the shared folder: the lists, and the folders files were copied for. Nothing is
    removed where it was."""
    m = _follow(force)
    if not m or not m["shared"]:
        return []
    out = []
    for src in m["from"]:
        out += [n for n in src["lists"] + list(src["files"]) if n not in out]
    return out


# ---------------------------------------------------------------- what the panel has to tell the user
_WHAT = {
    "config.json": "your settings", "notes.json": "your ratings, notes and tags", "registry.json": "where your downloads came from",
    "model_links.json": "the models you linked to recipes by hand", "characters.json": "your characters",
    "organize_log.json": "the Undo history", "usage.json": "when each model was last used", "storage_history.json": "the storage history",
    "tier_origins.json": "the folder each archived model came from",
    "hash_cache.json": "the SHA256 of each model, which is worked out again", "fast-drive.json": "the list of copies on the fast drive",
    "updates.json": "the newer versions found on CivitAI", "civarchive.json": "details from CivArchive, which are fetched again",
    "hf_meta.json": "details from HuggingFace, which are fetched again", "civitai_not_found.json": "the models CivitAI doesn't know",
    "manager_model_list.json": "ComfyUI-Manager's model list, which is fetched again",
}


def _file_notice(path: str, kept: str | None, restored: bool | None) -> dict:
    name, folder = os.path.basename(path), os.path.dirname(path)
    label = f"{name} ({_WHAT[name]})" if name in _WHAT else name
    if kept is None:
        text = (f"{label} in {folder} can't be read, and it couldn't be moved out of the way. Model Librarian leaves it as it is and "
                + ("uses its copy from before the last change" if restored else "works without what is in it")
                + ". Changes to it fail until the file is repaired or removed.")
    elif restored is None:
        text = (f"{label} couldn't be read at some point and was put aside as {os.path.basename(kept)} in {folder}. Nothing was deleted. "
                "Once you have looked at it, delete that file and this message goes away.")
    elif restored:
        text = (f"{label} couldn't be read. It was put aside as {os.path.basename(kept)}, and Model Librarian went back to its copy from before "
                f"the last change, so at most that one change is missing. Both files are in {folder}.")
    else:
        text = (f"{label} couldn't be read. It was put aside as {os.path.basename(kept)} in {folder}; nothing was deleted. Model Librarian "
                "carries on without what was in it. If you can repair the file, close ComfyUI and give it its name back.")
    return {"id": "unreadable:" + os.path.basename(kept or path), "kind": "unreadable", "title": f"{name} couldn't be read",
            "text": text, "file": kept or path, "folder": folder}


def _move_notice(m: dict) -> dict:
    parts = []
    if m["changed"]:
        parts.append(f"Model Librarian's data is now in {m['to']}, "
                     + ("shared with every ComfyUI that uses this models folder." if m["shared"] else "kept with this ComfyUI only."))
    for src in m["from"]:
        got = ["your lists (ratings and notes, download sources, undo history and the rest)"] if src["lists"] else []
        got += [w for w in (_folders[n](files) for n, files in src["files"].items() if n in _folders) if w]
        if got:
            parts.append(f"Brought along from {src['folder']}: {', '.join(got)}."
                         if m["changed"] else f"Brought to {m['to']} from {src['folder']}, where it had stayed behind: {', '.join(got)}.")
    if m["from"]:
        parts.append("Nothing was removed where it was.")
    for d in m["unreachable"]:
        parts.append(f"The folder the data was in before, {d}, can't be reached (is its drive connected?), so what was added there isn't here for now. "
                     "Nothing is lost: it is there again, or brought along, when ComfyUI next starts with that folder in reach.")
    return {"id": f"moved:{int(m['time'])}", "kind": "moved", "title": "Your data folder changed" if m["changed"] else "Data brought along",
            "text": " ".join(parts), "folder": m["to"]}


def notices(cfg: dict | None = None) -> list[dict]:
    """What the panel shows once and Settings lists: a data file that couldn't be read (as long as the
    file that was put aside is there), and the data having followed the data folder (until ComfyUI restarts)."""
    out, told = [], set()
    for n in _set_aside:
        if n["kept"] and not os.path.exists(n["kept"]):
            continue  # (looked at and deleted)
        told.add(_norm(n["kept"] or n["path"]))
        out.append(_file_notice(n["path"], n["kept"], n["restored"]))
    dirs = [data_dir(), local_dir(), str((cfg or {}).get("fast_dir") or "")]
    for d in dict.fromkeys(x for x in dirs if x):
        try:
            names = sorted(os.listdir(d))
        except OSError:
            continue
        for fn in names:
            p = os.path.join(d, fn)
            if ASIDE in fn and _norm(p) not in told and os.path.isfile(p):
                out.append(_file_notice(os.path.join(d, fn.split(ASIDE)[0]), p, None))
    if _moved:
        out.append(_move_notice(_moved))
    return out
