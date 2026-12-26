"""What Model Librarian tells the Gallery on this PC (where the models are), and what the Gallery tells it (which models
your pictures were made with).

folders.json in the data folder, and the same from GET /gallery/where (to programs on this PC only: it holds full
paths). It is for finding files, nothing in it is ever read back to decide what happens to one.

    {"v": 1, "ml": "1.33.0", "at": 1766700000, "data_dir": "...",
     "folders": {"checkpoints": [...], "diffusion_models": [...], "loras": [...]}, "archive": {the same},
     "installs": {"<ComfyUI folder>": {"folders": ..., "archive": ...}}}

Several ComfyUIs can share one data folder and each has folders of its own, so each keeps its part under "installs"
and the lists above are all of them together. The fast drive's copies are left out: they are copies.

gallery_use.json there is the Gallery's: counts only, by the model's file name (no folders, no ending, lower case), so
two files of one name share them. A hint to show beside a model, never a reason to move or delete one.

    {"v": 1, "models": {"lora": {"ink_wash": {"n": 340, "last": 1766600000, "s": [[strength, pictures, rating or null], ...]}}, "checkpoint": {}}}
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import threading
import time

from . import config, fastcache, paths, tiering

FILE = "folders.json"
TYPES = ("checkpoints", "diffusion_models", "loras")
log = logging.getLogger("Model Librarian")
_lock = threading.Lock()


def _key(p: str) -> str:
    return os.path.normcase(os.path.abspath(p))


def _unique(ps) -> list[str]:
    seen: dict[str, str] = {}
    for p in ps:
        if isinstance(p, str) and os.path.isabs(p):
            seen.setdefault(_key(p), os.path.normpath(p))
    return list(seen.values())


def _registered(kind: str) -> list[str]:
    """Every folder ComfyUI has for this type, under any name for it (unet, Stability Matrix's Lora and LyCORIS)."""
    out: list[str] = []
    for f in paths._folders():
        if paths.canonical(f) == kind:
            try:
                out += paths.folder_paths.get_folder_paths(f)
            except Exception:  # (a node pack's odd entry)
                continue
    return _unique(out)


def _mine(before: dict) -> dict:
    """This ComfyUI's folders. before: what it said last time (the archive's own folders, while its drive is away)."""
    fast = fastcache.fast_dir()
    archive = tiering.archive_dir()
    here = bool(archive) and tiering._there(archive)
    old = before.get("archive") if isinstance(before.get("archive"), dict) else {}
    out: dict = {"folders": {}, "archive": {}}
    for t in TYPES:
        all_of = [p for p in _registered(t) if not (fast and fastcache._under(p, fast))]
        out["folders"][t] = [p for p in all_of if not tiering.is_archived(p)]
        kept = [p for p in all_of if tiering.is_archived(p)]
        if here:  # connected: only what is there, so a type never archived isn't taken for a drive that is away
            out["archive"][t] = [p for p in _unique(kept + [tiering.archive_root(t)]) if os.path.isdir(p)]
        elif archive:
            was = [p for p in (old[t] if isinstance(old.get(t), list) else []) if isinstance(p, str) and tiering.is_archived(p)]
            out["archive"][t] = _unique(was or kept or [tiering.archive_root(t)])
        else:
            out["archive"][t] = []
    return out


def _gone(base: str) -> bool:
    """A ComfyUI that was removed: its folder isn't there though its drive is."""
    drive = os.path.splitdrive(base)[0]
    return not os.path.isdir(base) and (not drive or os.path.isdir(drive + os.sep))


def _whole(installs: dict, me: str, theirs: dict) -> dict:
    """theirs: folders in the archive that only another ComfyUI lists."""
    from . import ext  # late import: ext imports most modules
    order = [me] + sorted(k for k in installs if k != me)
    lists = {"folders": {t: _unique(p for k in order for p in _list(installs[k], "folders", t)) for t in TYPES},
             "archive": {t: _unique(_list(installs[me], "archive", t) + theirs[t]) for t in TYPES}}
    for t in TYPES:  # (one ComfyUI's archive can be a plain models folder of another: then it is archived)
        away = {_key(p) for p in lists["archive"][t]}
        lists["folders"][t] = [p for p in lists["folders"][t] if _key(p) not in away]
    return {"v": 1, "ml": ext.plugin_version(), "at": int(time.time()), "data_dir": os.path.abspath(config.data_dir()), **lists, "installs": installs}


def _list(entry, part: str, t: str) -> list:
    v = entry.get(part) if isinstance(entry, dict) else None
    v = v.get(t) if isinstance(v, dict) else None
    return [p for p in v if isinstance(p, str)] if isinstance(v, list) else []


def publish() -> dict:
    """Works out where the models are, writes folders.json when that changed -> what it says."""
    with _lock:
        me = _key(paths._comfy_base())
        out: dict = {}

        before = config.read_json(FILE, {})
        known = before.get("installs") if isinstance(before.get("installs"), dict) else {}
        # the drives are looked at here, not while the file is held: one that is slow to answer would hold up every other file
        mine, gone = _mine(known.get(me) if isinstance(known.get(me), dict) else {}), {k for k in known if k != me and _gone(k)}
        # the archive folder is one setting for all of them: what another ComfyUI said about it before it was changed is old
        archive = tiering.archive_dir()
        here = bool(archive) and tiering._there(archive)
        theirs = {t: [p for k, v in known.items() if k != me and k not in gone for p in _list(v, "archive", t)
                      if tiering.is_archived(p) and p != tiering.archive_root(t) and (not here or os.path.isdir(p))] for t in TYPES}

        def fill(data: dict) -> dict:
            installs = data.get("installs") if isinstance(data.get("installs"), dict) else {}
            return _whole({me: mine, **{k: v for k, v in installs.items() if k != me and isinstance(v, dict) and k not in gone}}, me, theirs)

        def said(d: dict):
            """What it says, whichever ComfyUI wrote it: they take turns, and the order of the folders isn't news."""
            sets = lambda x: {t: sorted(_key(p) for p in _list({"x": x}, "x", t)) for t in TYPES}  # noqa: E731
            return ([sets(d.get(part)) for part in ("folders", "archive")], d.get("v"), d.get("ml"), d.get("data_dir"), d.get("installs"))

        def same(a: dict, b: dict) -> bool:
            return said(a) == said(b)

        out = fill(before)
        if same(before, out):
            return before
        try:
            def change(data):
                new = fill(data)
                data.clear()
                data.update(new)
            return config.update_json(FILE, {}, change)
        except OSError as ex:  # (a data folder that can't be written: the Gallery can still ask)
            log.warning("[Model Librarian] couldn't write %s for the Gallery: %s", FILE, ex)
            return out


def publish_soon(*after: float) -> None:
    """publish() on a thread of its own, once after each wait: it looks at drives, and other node packs may still be
    adding folders while ComfyUI starts."""
    def run():
        for s in after or (0,):
            time.sleep(s)
            try:
                publish()
            except Exception:
                log.exception("[Model Librarian] couldn't tell the Gallery where the models are")
    threading.Thread(target=run, name="smf-gallery-folders", daemon=True).start()


# ---------------------------------------------------------------- your pictures with a model
USE = "gallery_use.json"
_KIND = {"loras": "lora", "checkpoints": "checkpoint", "diffusion_models": "checkpoint"}
_ENDINGS = (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".sft")  # (the Gallery's list)
_use_cache: tuple = (None, None)


def _use() -> dict | None:
    """The Gallery's counts: {"lora": {...}, "checkpoint": {...}}, or None when it leaves none (no Gallery, or turned off).
    The file is the Gallery's: read as it is, never repaired or put aside."""
    global _use_cache
    p = config.data_path(USE)
    try:
        st = os.stat(p)
        key = (p, st.st_mtime_ns, st.st_size)
        if _use_cache[0] == key:
            return _use_cache[1]
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        at = d.get("at") if isinstance(d, dict) else None
        models = d.get("models") if isinstance(d, dict) and d.get("v") == 1 else None
        out = {k: models[k] if isinstance(models.get(k), dict) else {} for k in ("lora", "checkpoint")} if isinstance(models, dict) else None
        if out is not None:
            out["at"] = at if _number(at) and at > 0 else None
    except OSError:
        return None  # (asked again next time: the Gallery may be writing it)
    except (ValueError, RecursionError):
        out = None  # (not asked again until the file changes)
    _use_cache = (key, out)
    return out


def _number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e15  # (NaN and Infinity aren't)


def _stem(name) -> str:
    """The name the Gallery counts under: no folders, no ending, lower case."""
    key = os.path.basename(str(name).replace("\\", "/")).lower()
    return next((key[:-len(e)] for e in _ENDINGS if key.endswith(e)), key)


def pictures(section: str, name: str) -> dict | None:
    """{n, last, s: the strength most of them used, best: the one you rated highest} for this model; {n: 0, at: when the
    Gallery counted} when it is in none. None: the Gallery says nothing, or not about this type."""
    kind, use = _KIND.get(section), _use()
    if not kind or use is None:
        return None
    m = use[kind].get(_stem(name))
    n = m.get("n") if isinstance(m, dict) else None
    if not _number(n) or n < 1:
        return {"n": 0, "last": None, "s": None, "best": None, "at": use["at"]}
    rows = [r for r in (m.get("s") if isinstance(m.get("s"), list) else []) if isinstance(r, list) and len(r) >= 3 and _number(r[0]) and _number(r[1])]
    rated = [r for r in rows if _number(r[2])]
    return {"n": int(n), "last": m["last"] if _number(m.get("last")) and m["last"] > 0 else None,
            "s": max(rows, key=lambda r: r[1])[0] if rows else None, "best": max(rated, key=lambda r: (r[2], r[1]))[0] if rated else None}


def annotate(entries: list[dict]) -> list[dict]:
    """Adds "pictures" to library entries, when the Gallery leaves its counts."""
    if _use() is not None:
        for e in entries:
            p = pictures(e["section"], e["name"])
            if p:
                e["pictures"] = p
    return entries


def _with(where: list[dict]) -> dict:
    """"pictures" for the files of one model in /ext/lookup: {} or {"pictures": {n, last, s}}."""
    got = [p for p in (pictures(w["folder"], w["rel"]) for w in {(_KIND.get(w["folder"]), _stem(w["rel"])): w for w in where}.values()) if p]
    if not got:
        return {}
    most = max(got, key=lambda p: p["n"])
    return {"pictures": {"n": sum(p["n"] for p in got), "last": max((p["last"] or 0 for p in got)) or None, "s": most["s"]}}


_PASSED_ON = ("Forwarded", "X-Forwarded-For", "X-Forwarded-Host", "X-Real-IP", "CF-Connecting-IP", "Via")


def from_this_pc(request) -> bool:
    """The caller is a program on this PC itself: a loopback address, and not a proxy or tunnel here that passes on
    somebody else's request."""
    try:
        ip = ipaddress.ip_address((request.remote or "").split("%")[0])
    except ValueError:
        return False
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_loopback and not any(h in request.headers for h in _PASSED_ON)
