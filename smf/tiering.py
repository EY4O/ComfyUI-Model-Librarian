"""SSD/HDD storage tiers.

Models you haven't used for a while can move to an archive folder (e.g. on an
external HDD) and come back to the SSD when a workflow uses them again.

* The archive mirrors Stability Matrix's layout (<archive>/Lora/Illustrious/x)
  and is registered with ComfyUI at startup, so archived models keep their
  exact names: workflows don't break, they just load more slowly from the HDD.
* "Used" means a queued prompt loaded it (recorded by an on-prompt hook) —
  including LoRA Manager lists and <lora:...> text. Models never seen used start
  their clock when they're first seen, so nothing is archived on day one.
* Archiving is suggested and needs approval. Every copy is SHA256-verified
  before the original is removed; sidecars move with the model; runs are
  logged in the organize history, so Undo works.
* After a prompt uses an archived model, it's copied back to the SSD once the
  queue is idle. If ComfyUI still holds the HDD copy open, removing it is
  retried later (the SSD copy wins in ComfyUI's lists meanwhile).
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import shutil
import threading
import time

from . import busy, config, hashing, infer, library, mentions, paths, smmeta, storehist

try:
    import folder_paths
except ImportError:
    folder_paths = None

_USAGE = "usage.json"   # shared: {"last_used": {key: ts}, "first_seen": {key: ts}, "cleanup": [paths]}
_ORIGINS = "tier_origins.json"  # shared: {archived file: where it was on the SSD}, so it returns to that folder
_CHUNK = 16 * 1024 * 1024
MARGIN = 512 * 1024 * 1024  # free space a model's copy has to leave on the drive it goes to
_LORA_SYNTAX = re.compile(r"<lora:([^:>]+):[^>]*>", re.I)
log = logging.getLogger("Model Librarian")

_events: list[dict] = []          # for the UI: archived / restored / errors
_job: dict = {"status": "idle"}
_restore_q: dict[str, float] = {}  # archived path -> queued at
_no_room: dict[str, tuple] = {}    # archived path -> (size, mtime) of the model the SSD had no room for
_q_lock = threading.Lock()
_worker: threading.Thread | None = None


# ---------------------------------------------------------------- locations
_ad_cache: tuple[float, str | None] = (0.0, None)


def archive_dir() -> str | None:
    """The archive folder setting (cached briefly: is_archived runs once per model)."""
    global _ad_cache
    if time.time() - _ad_cache[0] < 2:
        return _ad_cache[1]
    d = str(config.load().get("archive_dir") or "").strip()
    d = os.path.normpath(os.path.expandvars(os.path.expanduser(d))) if d else None
    _ad_cache = (time.time(), d)
    return d


def reset_cache() -> None:
    global _ad_cache
    _ad_cache = (0.0, None)


# ComfyUI's own folder names on the archive drive (checkpoints, loras, ...)
_ARCHIVE_DIRS = {"ultralytics_bbox": "ultralytics/bbox", "ultralytics_segm": "ultralytics/segm"}


def archive_root(section: str) -> str | None:
    """The archive folder for a model type: ComfyUI's folder name (archive/loras). Archives
    made before 1.11 used Stability Matrix's names (archive/Lora); those are still used if
    that's what's there."""
    d = archive_dir()
    sm = paths.COMFY_TO_SM.get(section)
    if not d or not sm:
        return None
    comfy = os.path.join(d, *_ARCHIVE_DIRS.get(section, section).split("/"))
    old = os.path.join(d, *sm.split("/"))
    if not os.path.isdir(comfy) and os.path.isdir(old):
        return old
    return comfy


def connected() -> bool:
    d = archive_dir()
    if not d:
        return False
    drive = os.path.splitdrive(d)[0]
    return os.path.isdir(drive + os.sep) if drive else os.path.isdir(os.path.dirname(d) or d)


def is_archived(path: str) -> bool:
    d = archive_dir()
    if not d:
        return False
    a = os.path.normcase(os.path.abspath(d)) + os.sep
    return os.path.normcase(os.path.abspath(path)).startswith(a)


def ssd_root(section: str) -> str | None:
    return next((r for r in library.roots(section) if not is_archived(r)), None)


_late = False          # the archive folder wasn't there when its folders were last registered
_catch_lock = threading.Lock()
_watcher: threading.Thread | None = None
_WATCH_EVERY = 15.0    # seconds between looks for a drive that wasn't connected


def _there(d: str, limit: float = 8.0) -> bool:
    """Is the archive folder there? No, when its drive doesn't answer in time (a network share that is
    away can take a minute): catch_up() sees to it once it does."""
    said: list[bool] = []
    t = threading.Thread(target=lambda: said.append(connected() and os.path.isdir(d)), name="smf-archive-look", daemon=True)
    t.start()
    t.join(limit)
    return bool(said and said[0])


def register_folders() -> list[str]:
    """Add existing archive folders to ComfyUI's model folder lists (after the
    SSD ones, so an SSD copy always wins)."""
    global _late, _watcher
    added = []
    reset_cache()  # called after settings change
    d = archive_dir()
    if folder_paths is None or not d:
        _late = False
        return added
    # An external drive that isn't always on: started without it, ComfyUI never learns its folders.
    # catch_up() registers them once the drive is seen (the Storage tab, a queued prompt, the watcher).
    _late = not _there(d)
    with _q_lock:
        if _late and _watcher is None:
            _watcher = threading.Thread(target=_watch_for_drive, name="smf-archive-drive", daemon=True)
            _watcher.start()
    if _late:  # nothing to register yet, and asking about every folder of a drive that is away takes its time
        paths.invalidate()
        return added
    for section in paths.COMFY_TO_SM:
        root = archive_root(section)
        if root and os.path.isdir(root):
            try:
                if root not in folder_paths.get_folder_paths(section):
                    folder_paths.add_model_folder_path(section, root, is_default=False)
                    added.append(root)
            except Exception:
                pass
    paths.invalidate()
    return added


def catch_up() -> list[str]:
    """The archive drive was away when its folders were last registered and is there now: register
    them, so the archived models are listed and workflows find them without a restart.
    -> the folders added. Costs nothing while there is nothing to catch up on."""
    if not _late:
        return []
    with _catch_lock:  # (the Storage tab, a queued prompt and the watcher can all look at once)
        d = archive_dir()
        if not _late or not d or not connected() or not os.path.isdir(d):
            return []
        added = register_folders()
        if added:
            _event("connected", folders=len(added))
            from . import gallery_link  # late import: gallery_link imports this module
            gallery_link.publish_soon(0)
        return added


def _watch_for_drive() -> None:
    global _watcher
    while True:
        with _q_lock:
            if not _late:
                _watcher = None
                return
        time.sleep(_WATCH_EVERY)
        try:
            catch_up()
        except Exception:
            log.exception("[Model Librarian] couldn't register the archive folders")


_catching: threading.Thread | None = None


def _catch_up_briefly(wait: float = 0.25) -> None:
    """catch_up() for the moment a prompt is queued, before ComfyUI checks its model names. A drive
    letter answers at once; a network folder that can't be reached can take many seconds, and the
    queue must not wait for that: the look runs on its own thread (one at a time) and is waited
    for only this long."""
    global _catching
    if not _late:
        return
    with _q_lock:
        t = _catching
        if t is None or not t.is_alive():
            def look():
                try:
                    catch_up()
                except Exception:
                    log.exception("[Model Librarian] couldn't register the archive folders")
            t = _catching = threading.Thread(target=look, name="smf-archive-look", daemon=True)
            t.start()
    t.join(wait)


def lm_extra_paths() -> dict:
    """Archive folders in LoRA Manager's extra_folder_paths format."""
    out = {}
    for lm_key, section in (("loras", "loras"), ("checkpoints", "checkpoints"), ("unet", "diffusion_models"),
                            ("embeddings", "embeddings")):
        r = archive_root(section)
        if r:
            out[lm_key] = [r.replace("\\", "/")]
    return out


# ---------------------------------------------------------------- usage
def key_for(section: str, name: str) -> str:
    stem = paths.norm_rel(name).rsplit("/", 1)[-1].lower()
    if paths.is_model_value(stem):
        stem = os.path.splitext(stem)[0]
    return f"{paths.canonical(section) or '*'}:{stem}"


def _merge_usage(shared, local):
    out = shared or {"last_used": {}, "first_seen": {}, "cleanup": []}
    for k in ("last_used", "first_seen"):
        d = out.setdefault(k, {})
        for key, t in (local.get(k) or {}).items():
            d[key] = max(t, d.get(key, 0)) if k == "last_used" else min(t, d.get(key, t))
    counts = out.setdefault("count", {})
    for key, n in (local.get("count") or {}).items():
        counts[key] = max(n, counts.get(key, 0))  # the same uses may be in both copies
    out["cleanup"] = sorted(set(out.get("cleanup") or []) | set(local.get("cleanup") or []))
    return out


config.register_merger(_USAGE, _merge_usage)


def _usage() -> dict:
    u = config.read_json(_USAGE, {})
    for k in ("last_used", "first_seen"):
        u.setdefault(k, {})
    u.setdefault("cleanup", [])
    return u


def _folder_for(class_type: str, input_name: str) -> str:
    f = infer.KNOWN.get((class_type, input_name)) or infer.KNOWN.get((class_type, "*"))
    if f:
        return f
    w = f"{input_name} {class_type}".lower()
    return next((folder for needle, folder in infer.HEURISTICS if needle in w), "*")


def models_in_prompt(prompt: dict) -> list[tuple[str, str]]:
    """(section, name) for every model a queued prompt (API format) uses.
    LoRA Manager names come without an extension."""
    out = []
    for node in (prompt or {}).values():
        if not isinstance(node, dict):
            continue
        ct = str(node.get("class_type") or "")
        lm = ct.endswith("(LoraManager)")
        for name, v in (node.get("inputs") or {}).items():
            if isinstance(v, str):
                several = mentions.file_names(v)
                if paths.is_model_value(v) and "\n" not in v:
                    out.append((_folder_for(ct, name), v))
                    if len(several) > 1:
                        out += [("*", n) for n in several]
                elif lm and "<lora:" in v.lower():
                    out += [("loras", m.strip()) for m in _LORA_SYNTAX.findall(v)]
                else:  # (JSON text, or several names in one text)
                    out += [("*", n) for n in several]
            elif lm and name == "loras":
                lst = v.get("__value__") if isinstance(v, dict) else v
                out += [("loras", str(e["name"])) for e in lst or []
                        if isinstance(e, dict) and e.get("active") and e.get("name")]
            elif isinstance(v, dict) and v.get("on", True):  # rgthree Power Lora Loader rows
                out += [("loras" if "lora" in ct.lower() else "*", s) for s in v.values()
                        if isinstance(s, str) and paths.is_model_value(s)]
    return out


def record_use(models: list[tuple[str, str]]) -> None:
    if not models:
        return
    now = time.time()

    def mut(u):
        d = u.setdefault("last_used", {})
        c = u.setdefault("count", {})
        for section, name in set(models):
            for k in {key_for(section, name), key_for("*", name)}:  # folder unknown to the hook: match by name too
                d[k] = now
                c[k] = c.get(k, 0) + 1
    config.update_json(_USAGE, {"last_used": {}, "first_seen": {}, "cleanup": []}, mut)


def last_used(u: dict, section: str, name: str) -> float:
    lu = u.get("last_used") or {}
    return max(lu.get(key_for(section, name), 0), lu.get(key_for("*", name), 0))


def use_count(u: dict, section: str, name: str) -> int:
    c = u.get("count") or {}
    return max(c.get(key_for(section, name), 0), c.get(key_for("*", name), 0))


def annotate_usage(entries: list[dict]) -> list[dict]:
    """Adds last_used (epoch seconds or None) and use_count to library entries."""
    u = _usage()
    for e in entries:
        e["last_used"] = last_used(u, e["section"], e["name"]) or None
        e["use_count"] = use_count(u, e["section"], e["name"])
    return entries


# ---------------------------------------------------------------- copying
def _sha256(path: str, progress=None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(_CHUNK)
            if not b:
                break
            h.update(b)
            if progress:
                progress(len(b))
    return h.hexdigest()


def _copy_verified(src: str, dst: str, progress=None) -> str:
    """Copy src -> dst via a temp file, verify SHA256, keep mtime. -> sha256.
    Raises (and leaves nothing behind) on any mismatch, and when src was written to meanwhile: the
    caller deletes src next, and that would be the newer file."""
    st = os.stat(src)
    want = hashing.cached_strict(src) or _sha256(src)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + ".smf-copy"
    try:
        with open(src, "rb") as fi, open(tmp, "wb") as fo:
            while True:
                b = fi.read(_CHUNK)
                if not b:
                    break
                fo.write(b)
                if progress:
                    progress(len(b))
            fo.flush()
            os.fsync(fo.fileno())
        shutil.copystat(src, tmp)
        got = _sha256(tmp)  # re-read from the target disk, not the write buffer
        if got != want:
            raise OSError("copy verification failed (SHA256 mismatch) — original kept")
        now = os.stat(src)
        if (now.st_size, now.st_mtime) != (st.st_size, st.st_mtime):
            raise OSError("the file was written to while it was being copied — original kept")
        if os.path.exists(dst):
            raise FileExistsError(f"{os.path.basename(dst)} already exists in the target folder")
        os.replace(tmp, dst)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    return want


class NoRoom(OSError):
    """The drive a copy would go to hasn't the space for it."""


def room_error(folder: str, size: int, margin: int = MARGIN) -> str | None:
    """Why a file of this size can't be copied into this folder: its drive would be left with less
    than `margin` free. None when there is room (or the free space can't be read)."""
    d = folder
    while d and not os.path.isdir(d) and os.path.dirname(d) != d:
        d = os.path.dirname(d)  # (the folder may not be there yet)
    free = free_bytes(d)
    if free is None or size + margin <= free:
        return None
    drive = os.path.splitdrive(os.path.abspath(d))[0] or d
    need = f"{_size(size + margin)} ({_size(size)} for the file, {_size(margin)} kept free)" if margin else _size(size)
    return f"Not enough room on {drive}: {_size(free)} is free and this copy needs {need}"


def _size(n: float) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{max(1, round(n / 1e6))} MB"


def _move_verified(src: str, dst: str, progress=None, about_to=None) -> list[tuple[str, str]]:
    """Model + sidecars to another drive: verified copy, then remove the originals.
    -> moved pairs. If the original is in use it isn't removed and the copy is undone.
    about_to(pairs) is told what is going to move before anything is written (the undo history)."""
    if os.path.exists(dst):
        raise FileExistsError(f"{os.path.basename(dst)} already exists in the target folder")
    s_stem, d_stem = smmeta.model_stem(src), smmeta.model_stem(dst)
    side = [(sc, d_stem + sc[len(s_stem):]) for sc in smmeta.sidecars(src)]
    if about_to:
        about_to([(src, dst)] + [(a, b) for a, b in side if not os.path.exists(b)])
    sha = _copy_verified(src, dst, progress)
    try:
        os.remove(src)
    except OSError as ex:
        if os.path.lexists(src):  # (else it is gone all the same, and the copy is the file now)
            os.remove(dst)
            if isinstance(ex, PermissionError):
                raise PermissionError("File is in use (loaded by ComfyUI or another app) — skipped") from None
            raise
    moved, stayed = [(src, dst)], []
    for a, b in side:
        if not os.path.exists(b):
            try:
                _copy_verified(a, b)  # (previews can be fetched again; notes and LoRA Manager's file can't)
                os.remove(a)
                moved.append((a, b))
            except OSError as ex:
                log.warning("[Model Librarian] %s stays beside where its model was: %s", a, ex)
                stayed.append(a)
    if stayed:
        _event("stayed", name=os.path.basename(src), files=stayed)
    hashing.store(dst, sha)
    from .organize import _fix_lm_metadata
    _fix_lm_metadata(dst)
    return moved


# ---------------------------------------------------------------- plan / jobs
def plan() -> dict:
    from . import gallery_link  # late import: gallery_link imports this module
    cfg = config.load()
    caught_up = len(catch_up())  # the archive drive was plugged in after ComfyUI started
    d = archive_dir()
    days = float(cfg.get("archive_after_days") or 60)
    sections = [s for s in cfg.get("archive_sections") or [] if s in library.SECTIONS]
    now = time.time()
    u = _usage()
    ready, archived, unseen, active = [], [], {}, []
    for section in sections:
        for e in library.build(section):
            item = {"id": e["id"], "name": e["name"], "rel": e["rel"], "section": section, "size": e["size"],
                    "title": e.get("title"), "family": e.get("family")}
            lu = last_used(u, section, e["name"])
            item["last_used"] = lu or None
            told = gallery_link.pictures(section, e["name"])
            if told:
                item["pictures"] = told
            if is_archived(e["path"]):
                archived.append(item)
                continue
            k = key_for(section, e["name"])
            first = u["first_seen"].get(k)
            if not first:
                unseen[k] = first = now
            idle = (now - max(lu, first)) / 86400
            item["idle_days"] = round(idle, 1)
            item["_age"], item["_path"] = max(lu, first), e["path"]
            active.append(item)
            if idle >= days:
                item["reason"] = "idle"
                ready.append(item)
    if unseen:
        config.update_json(_USAGE, {"last_used": {}, "first_seen": {}, "cleanup": []},
                           lambda x: [x.setdefault("first_seen", {}).setdefault(k, t) for k, t in unseen.items()])
    free = None
    if d and connected():
        try:
            os.makedirs(d, exist_ok=True)
            free = shutil.disk_usage(d).free
        except OSError:
            free = None
    goal = _goal_pass(cfg, sections, active, ready)
    for x in active:
        x.pop("_age", None)
        x.pop("_path", None)
    ready.sort(key=lambda x: (x["reason"] != "goal", -x["size"]))
    return {"goal": goal, "archive_dir": d, "connected": bool(d) and connected(), "free": free, "after_days": days,
            "sections": sections, "ready": ready, "archived": sorted(archived, key=lambda x: x["rel"].lower()),
            "ready_bytes": sum(x["size"] for x in ready), "archived_bytes": sum(x["size"] for x in archived),
            "restore_on_use": bool(cfg.get("restore_on_use", True)), "queued_restores": len(_restore_q),
            # models used while archived that the SSD has no room for (they stay on the archive drive)
            "no_room": sorted(os.path.basename(p) for p in list(_no_room) if os.path.exists(p)),
            "caught_up": caught_up}


def free_bytes(path: str | None) -> int | None:
    try:
        return shutil.disk_usage(path).free if path else None
    except OSError:
        return None


def _device(path: str | None):
    try:
        return os.stat(path).st_dev if path else None
    except OSError:
        return None


def _goal_pass(cfg: dict, sections: list[str], active: list[dict], ready: list[dict]) -> dict | None:
    """Free-space goal: when the SSD has less free space than the goal, suggest the
    least recently used models on it (never ones used in the last protect_days)
    until archiving the suggestions would meet the goal."""
    goal = float(cfg.get("free_goal_gb") or 0) * 1024 ** 3
    root = paths.sm_info().get("models_root") or next((r for s in sections if (r := ssd_root(s))), None)
    free = free_bytes(root)
    if free is None:
        return None
    out = {"drive": root, "free": free, "goal": goal or None, "protect_days": float(14 if cfg.get("protect_days") in (None, "") else cfg["protect_days"])}
    if not goal:
        return out
    dev = _device(root)
    on_ssd = [x for x in active if _device(x["_path"]) == dev]
    on_ids = {x["id"] for x in on_ssd}
    freed = sum(x["size"] for x in ready if x["id"] in on_ids)
    need = goal - free
    picked = 0
    if need > freed:
        taken = {x["id"] for x in ready}
        pool = sorted((x for x in on_ssd if x["id"] not in taken and x["idle_days"] >= out["protect_days"]),
                      key=lambda x: (x["_age"], -x["size"]))  # least recently used first
        for x in pool:
            if freed >= need:
                break
            x["reason"] = "goal"
            ready.append(x)
            freed += x["size"]
            picked += 1
    out.update(need=max(0, need), picked=picked, after=free + freed, reachable=free + freed >= goal)
    return out


def job_status() -> dict:
    return {k: v for k, v in _job.items() if not k.startswith("_")}


def events(since: float = 0) -> list[dict]:
    return [e for e in _events if e["time"] > since]


def _event(kind: str, **kw) -> None:
    _events.append({"kind": kind, "time": time.time(), **kw})
    del _events[:-200]
    if kind in ("archived", "restored"):
        try:
            storehist.record_move(kind, kw.get("size"))
        except Exception:
            pass


def _archive_one(e: dict, progress, about_to=None) -> list[tuple[str, str]]:
    root = archive_root(e["section"])
    if not root:
        raise OSError("No archive folder set (Settings → Storage tiers)")
    if not connected():
        raise OSError("The archive drive isn't connected")
    os.makedirs(root, exist_ok=True)
    free = shutil.disk_usage(root).free
    if e["size"] + MARGIN > free:
        raise OSError(f"Not enough space on the archive drive ({free / 1e9:.1f} GB free)")
    dst = os.path.join(root, *e["rel"].split("/"))
    moved = _move_verified(e["path"], dst, progress, about_to)
    _unlist([b for _a, b in moved])  # these are the only copies now: never on the list of files to remove
    _note_origin({dst: e["path"]})
    register_folders()
    return moved


# Where each archived model was on the SSD. The archive has one folder per model type, the SSD can
# have several (Stability Matrix's Lora and LyCORIS are both "loras"), so without this note a model
# would come back to the first of them.
def _merge_origins(shared, local):
    return {**(local or {}), **(shared or {})}


config.register_merger(_ORIGINS, _merge_origins)


def _key(p: str) -> str:
    return os.path.normcase(os.path.abspath(p))


def _note_origin(came_from: dict) -> None:
    """{archived file: its place on the SSD} to remember; a value of None forgets the file."""
    have = config.read_json(_ORIGINS, {})
    have = have if isinstance(have, dict) else {}
    if all(have.get(_key(k)) == v for k, v in came_from.items()):
        return

    def mut(o):
        for k, v in came_from.items():
            if v:
                o[_key(k)] = v
            else:
                o.pop(_key(k), None)
    try:
        config.update_json(_ORIGINS, {}, mut)
    except Exception:  # only a note: the model still comes back, to its type's first folder
        log.exception("[Model Librarian] couldn't note where an archived model came from")


def _ssd_places(src: str) -> list[str]:
    """Where an archived file can belong on the SSD, the best first: the place it was archived from
    (noted when it was archived, else found in the undo history), else the same relative path in
    each SSD folder of its type, one that already has the model's subfolder before one that doesn't."""
    me = _key(src)
    for section in paths.COMFY_TO_SM:
        root = archive_root(section)
        if not root or not me.startswith(_key(root) + os.sep):
            continue
        ssd = [r for r in library.roots(section) if not is_archived(r)]
        if not ssd:
            raise OSError(f"No SSD folder for {section}")
        rel = os.path.relpath(src, root)
        out = [os.path.join(r, rel) for r in ssd]
        out.sort(key=lambda p: not os.path.isdir(os.path.dirname(p)))  # (stable: the type's first folder otherwise)
        was = config.read_json(_ORIGINS, {})
        was = was.get(me) if isinstance(was, dict) else None
        if not was:
            try:
                from . import organize
                runs = config.read_json(organize._LOG, {}).get("runs") or []
                was = next((m["src"] for r in reversed(runs) if r.get("kind") == "archive"
                            for m in r.get("moves") or [] if _key(m.get("dst") or "") == me), None)
            except Exception:
                was = None
        # the note counts only while it names a place ComfyUI still lists models from
        if isinstance(was, str) and any(_key(was).startswith(_key(r) + os.sep) for r in ssd):
            out = [was] + [p for p in out if _key(p) != _key(was)]
        return out
    raise OSError("Not in the archive")


def _ssd_path(src: str) -> str:
    """Where an archived file belongs on the SSD: the folder it was archived from, same relative path
    (see _ssd_places)."""
    return _ssd_places(src)[0]


def _same(a: str, b: str) -> bool:
    """Two files, both there, that hold the same bytes: one of them can go. A hash on record counts only when
    it was read from that very file (hashing.sure). One file under two names (a folder replaced by a link
    to the other) is not two."""
    try:
        if not (os.path.isfile(a) and os.path.isfile(b)) or os.path.getsize(a) != os.path.getsize(b) or paths.one_file(a, b):
            return False
        hashing.sure(a), hashing.sure(b)  # (can take minutes, so what counts is how both are after it)
        sha = hashing.cached_strict(a)
        return bool(sha) and sha == hashing.cached_strict(b)
    except OSError:
        return False


def _restore_path(src: str, progress=None, about_to=None) -> list[tuple[str, str]]:
    """Archived file -> the SSD folder it was archived from (same relative path).
    about_to(pairs) is told what is going to move before anything is written (the undo history).
    Raises NoRoom, before anything is copied, when the SSD hasn't the space."""
    places = _ssd_places(src)
    dst = places[0]
    # Already back (e.g. an earlier cleanup failed)? Only drop the HDD copy
    # when it's provably the same file — never delete a different one.
    if any(os.path.exists(p) and _same(src, p) for p in places):
        _try_cleanup(src)
        return []
    if os.path.exists(dst):
        if paths.one_file(src, dst):
            raise FileExistsError(f"its folder on the SSD is a link to the archive, so {os.path.basename(dst)} is there already: nothing to bring back")
        raise FileExistsError(f"a different {os.path.basename(dst)} is already on the SSD — both kept")
    full = room_error(os.path.dirname(dst), os.path.getsize(src))
    if full:
        raise NoRoom(f"{full}. {os.path.basename(src)} stays on the archive drive, where it still loads")
    s_stem, d_stem = smmeta.model_stem(src), smmeta.model_stem(dst)
    side = [(sc, d_stem + sc[len(s_stem):]) for sc in smmeta.sidecars(src)]
    side = [(a, b) for a, b in side if not os.path.exists(b)]
    if about_to:
        about_to([(src, dst)] + side)
    sha = _copy_verified(src, dst, progress)
    moved, stayed = [(src, dst)], []
    for sc, b in side:
        if not os.path.exists(b):
            try:
                _copy_verified(sc, b)
                moved.append((sc, b))
            except OSError as ex:  # (the model is back; what couldn't follow it isn't deleted)
                log.warning("[Model Librarian] %s stays on the archive drive: %s", sc, ex)
                stayed.append(sc)
    if stayed:
        _event("stayed", name=os.path.basename(src), files=stayed)
    hashing.store(dst, sha)
    from .organize import _fix_lm_metadata
    _fix_lm_metadata(dst)
    for a, _b in moved:
        _try_cleanup(a)
    paths.invalidate()
    return moved


def _unlist(gone: list[str]) -> None:
    """Take paths off the list of archive copies to remove later (the file is gone, or is wanted again)."""
    if gone and any(p in gone for p in _usage().get("cleanup") or []):
        config.update_json(_USAGE, {"last_used": {}, "first_seen": {}, "cleanup": []},
                           lambda u: u.__setitem__("cleanup", [p for p in u.get("cleanup") or [] if p not in gone]))


def after_undo(pairs: list[tuple[str, str]]) -> None:
    """Undo (Organize → History) put these files back: (where the run had left it, where it is again).
    Keeps the tiers' notes in step. A file that is in the archive again is wanted there, so it is never
    on the list of copies to remove, and it remembers the SSD place it has just left. An archive file
    that went back to the SSD has nothing to remember any more."""
    if not archive_dir():
        return
    _unlist([a for _b, a in pairs if is_archived(a)])
    models = [(b, a) for b, a in pairs if a.lower().endswith(paths.MODEL_EXTS)]
    notes = {a: b for b, a in models if is_archived(a) and not is_archived(b)}
    notes.update({b: None for b, a in models if is_archived(b) and not is_archived(a) and not os.path.exists(b)})
    if notes:
        _note_origin(notes)


def _try_cleanup(path: str) -> None:
    """Remove an archive copy that's back on the SSD; if ComfyUI still has it open,
    remember it and retry later."""
    try:
        os.remove(path)
    except FileNotFoundError:
        pass
    except OSError:
        config.update_json(_USAGE, {"last_used": {}, "first_seen": {}, "cleanup": []},
                           lambda u: u.setdefault("cleanup", []).append(path) if path not in u.get("cleanup", []) else None)
        return
    _unlist([path])  # (it may be listed from an earlier try)
    _note_origin({path: None})  # (the archive file is gone: nothing left to bring back from there)


def retry_cleanup() -> int:
    """Remove the archive copies that couldn't be removed when their model came back to the SSD
    (ComfyUI still had them open). -> files removed.

    The list is only a note of what to look at. By the time it is read, the model may have been
    archived again, so a listed file is deleted only when its copy on the SSD is there and is the
    same file. Anything else comes off the list and stays where it is.

    Undo can take the SSD copy away while the two are being read, so they are looked at again under the
    lock that every operation on the library takes, and deleted under it. That second look reads nothing
    (the hashes are on record by then): the lock is held for a moment, not for the minutes before."""
    listed = [p for p in _usage().get("cleanup") or [] if isinstance(p, str)]
    if not listed or not connected():  # drive away: nothing can be checked, so the list waits for it
        return 0
    done, off, gone = 0, [], {}
    for p in listed:
        def redundant() -> bool:
            try:
                return os.path.isfile(p) and any(_same(p, x) for x in _ssd_places(p))
            except OSError:  # not in the archive folder set now, or no SSD folder for its type
                return False
        if redundant():
            try:
                with busy.operation("Tidying the archive drive"):
                    if redundant():
                        os.remove(p)
                        done += 1
                        gone[p] = None
            except FileNotFoundError:
                pass
            except (OSError, busy.Busy):
                continue  # still open, or something else is moving files: stays listed for the next try
        off.append(p)
    _unlist(off)
    if gone:
        _note_origin(gone)
    return done


def _run_job(kind: str, ids: list[str]) -> None:
    from . import organize
    entries = [library.get(i) for i in ids]
    entries = [e for e in entries if e]
    _job.update(total_bytes=sum(e["size"] for e in entries), done_bytes=0, total=len(entries))

    def progress(n):
        _job["done_bytes"] = _job.get("done_bytes", 0) + n

    # Organize → History can undo it. The run is written as it goes (before each model moves), so a
    # job cut short by closing ComfyUI still has an Undo for the models that had moved.
    run, results = organize.Run(kind), []
    for e in entries:
        _job["current"] = e["name"]
        try:
            if kind == "archive":
                if is_archived(e["path"]):
                    raise OSError("already on the archive drive")
                moved = _archive_one(e, progress, run.about_to)
            else:
                if not is_archived(e["path"]):
                    raise OSError("not on the archive drive")
                moved = _restore_path(e["path"], progress, run.about_to)
                _no_room.pop(e["path"], None)
            run.moved(moved)
            results.append({"id": e["id"], "name": e["name"], "ok": True})
            _event("archived" if kind == "archive" else "restored", name=e["name"], section=e["section"], size=e["size"])
        except Exception as ex:
            results.append({"id": e["id"], "name": e["name"], "ok": False, "error": str(ex)})
            _event("error", name=e["name"], section=e["section"], error=str(ex))
        _job["done"] = _job.get("done", 0) + 1
    run.close()
    paths.invalidate()
    from . import gallery_link  # late import: gallery_link imports this module
    gallery_link.publish_soon()  # (the first model of a type in the archive makes a folder there)
    _job.update(results=results, ok=sum(r["ok"] for r in results), failed=sum(not r["ok"] for r in results))


async def start_job(kind: str, ids: list[str]) -> dict:
    if _job.get("status") == "running":
        return job_status()
    name = "Archiving to the HDD" if kind == "archive" else "Restoring from the HDD"
    busy.begin(name)
    _job.clear()
    _job.update(status="running", kind=kind, done=0, total=len(ids), current=None, started=time.time())

    async def run():
        try:
            await asyncio.to_thread(_run_job, kind, ids)
            _job["status"] = "done"
        except Exception as ex:
            _job.update(status="error", error=str(ex))
        finally:
            _job["current"] = None
            busy.end(name)
    _job["_task"] = asyncio.ensure_future(run())
    return job_status()


# ---------------------------------------------------------------- restore after use
def _archived_files_for(models: list[tuple[str, str]]) -> list[str]:
    if not archive_dir() or folder_paths is None:
        return []
    out = []
    inv = None
    for section, name in models:
        full = None
        if section != "*" and paths.is_model_value(name):
            try:
                full = paths.full_path(section, name, folder_paths)  # (the archived file, not its copy on the fast drive)
            except Exception:
                full = None
        elif section == "loras" and not paths.is_model_value(name):  # LoRA Manager name
            inv = inv or paths.Inventory()
            state, f, n = inv.find_lm(name)
            full = inv.full_path(f, n) if state == "present" else None
        if full and is_archived(full) and full not in out:
            out.append(full)
    return out


def _queue_idle() -> bool:
    try:
        from server import PromptServer
        return PromptServer.instance.prompt_queue.get_tasks_remaining() == 0
    except Exception:
        return True


def _restore_worker() -> None:
    global _worker
    try:
        while True:
            time.sleep(5)
            with _q_lock:
                if not _restore_q:
                    return
            if not _queue_idle() or busy.current():
                continue
            with _q_lock:
                todo = list(_restore_q)
                _restore_q.clear()
            from . import organize
            run = organize.Run("restore")  # one history entry for what this pass brings back
            for p in todo:
                if not os.path.exists(p):
                    continue
                try:
                    busy.begin("Restoring from the HDD")
                except busy.Busy:
                    with _q_lock:
                        _restore_q[p] = time.time()
                    continue
                try:
                    st = os.stat(p)
                    moved = _restore_path(p, None, run.about_to)
                    run.moved(moved)
                    _no_room.pop(p, None)
                    _event("restored", name=os.path.basename(p), section=_section_of(p), auto=True, size=st.st_size)
                except NoRoom as ex:
                    # Nothing was copied. Said once: this is looked at again after every prompt that uses the
                    # model, and stays quiet until there is room (then it comes back) or the model is another file.
                    if _no_room.get(p) != (st.st_size, st.st_mtime):
                        _no_room[p] = (st.st_size, st.st_mtime)
                        _event("error", name=os.path.basename(p), section=_section_of(p), error=str(ex),
                               after_use=True, no_room=True, size=st.st_size)
                except Exception as ex:
                    _event("error", name=os.path.basename(p), error=f"restore after use failed: {ex}", after_use=True)
                finally:
                    busy.end("Restoring from the HDD")
            run.close()
            retry_cleanup()
    finally:
        _worker = None


def _section_of(p: str) -> str | None:
    for section in paths.COMFY_TO_SM:
        r = archive_root(section)
        if r and os.path.normcase(os.path.abspath(p)).startswith(os.path.normcase(os.path.abspath(r)) + os.sep):
            return section
    return None


def _also_named(prompt: dict, models: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Models that a prompt names in another way than these: in some text, or by their folder."""
    from . import usage  # late import: usage imports most modules
    told = {mentions.stem(n) for _, n in models}
    every = sorted({n for names in paths.Inventory().lists.values() for n in names if mentions.stem(n) not in told})
    return [("*", n) for n in usage.in_prompt(prompt, every)]


def _after_prompt(models: list[tuple[str, str]], prompt: dict | None = None) -> None:
    global _worker
    try:
        record_use(models)
        if prompt:
            record_use(_also_named(prompt, models))
        if not config.load().get("restore_on_use", True):
            return
        files = _archived_files_for(models)
        if not files:
            return
        with _q_lock:
            for f in files:
                _restore_q.setdefault(f, time.time())
            if _worker is None:
                _worker = threading.Thread(target=_restore_worker, name="smf-restore", daemon=True)
                _worker.start()
    except Exception:
        log.exception("[Model Librarian] usage tracking failed")


def on_prompt(json_data):
    """ComfyUI on-prompt handler: never changes or blocks the prompt."""
    try:
        _catch_up_briefly()  # (before ComfyUI checks the prompt's model names: the archive drive may have been plugged in since)
    except Exception:
        pass
    try:
        prompt = json_data.get("prompt") or {}
        models = models_in_prompt(prompt)
        if prompt:
            threading.Thread(target=_after_prompt, args=(models, prompt), daemon=True).start()
    except Exception:
        pass
    return json_data


def install() -> None:
    register_folders()
    try:
        from server import PromptServer
        PromptServer.instance.add_on_prompt_handler(on_prompt)
    except Exception:
        log.warning("[Model Librarian] couldn't hook prompts; usage tracking is off")
    threading.Thread(target=retry_cleanup, daemon=True).start()
    storehist.start()  # free space over time, for Storage → History
