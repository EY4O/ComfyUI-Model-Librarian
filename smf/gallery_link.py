"""What Model Librarian tells the Gallery on this PC: where the models are.

folders.json in the data folder, and the same from GET /gallery/where (to programs on this PC only: it holds full
paths). It is for finding files, nothing in it is ever read back to decide what happens to one.

    {"v": 1, "ml": "1.33.0", "at": 1766700000, "data_dir": "...",
     "folders": {"checkpoints": [...], "diffusion_models": [...], "loras": [...]}, "archive": {the same},
     "installs": {"<ComfyUI folder>": {"folders": ..., "archive": ...}}}

Several ComfyUIs can share one data folder and each has folders of its own, so each keeps its part under "installs"
and the lists above are all of them together. The fast drive's copies are left out: they are copies.
"""
from __future__ import annotations

import ipaddress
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
            was = [p for p in old.get(t) or [] if isinstance(p, str) and tiering.is_archived(p)]
            out["archive"][t] = _unique(was or kept or [tiering.archive_root(t)])
        else:
            out["archive"][t] = []
    return out


def _gone(base: str) -> bool:
    """A ComfyUI that was removed: its folder isn't there though its drive is."""
    drive = os.path.splitdrive(base)[0]
    return not os.path.isdir(base) and (not drive or os.path.isdir(drive + os.sep))


def _whole(installs: dict, me: str) -> dict:
    from . import ext  # late import: ext imports most modules
    order = [me] + sorted(k for k in installs if k != me)
    lists = {part: {t: _unique(p for k in order for p in _list(installs[k], part, t)) for t in TYPES} for part in ("folders", "archive")}
    for t in TYPES:  # (one ComfyUI's archive can be a plain models folder of another: then it is archived)
        away = {_key(p) for p in lists["archive"][t]}
        lists["folders"][t] = [p for p in lists["folders"][t] if _key(p) not in away]
    return {"v": 1, "ml": ext.plugin_version(), "at": int(time.time()), "data_dir": os.path.abspath(config.data_dir()), **lists, "installs": installs}


def _list(entry, part: str, t: str) -> list:
    v = entry.get(part) if isinstance(entry, dict) else None
    v = v.get(t) if isinstance(v, dict) else None
    return v if isinstance(v, list) else []


def publish() -> dict:
    """Works out where the models are, writes folders.json when that changed -> what it says."""
    with _lock:
        me = _key(paths._comfy_base())
        out: dict = {}

        def fill(data: dict) -> dict:
            installs = data.get("installs") if isinstance(data.get("installs"), dict) else {}
            mine = _mine(installs.get(me) if isinstance(installs.get(me), dict) else {})
            return _whole({me: mine, **{k: v for k, v in installs.items() if k != me and isinstance(v, dict) and not _gone(k)}}, me)

        def same(a: dict, b: dict) -> bool:
            return {k: v for k, v in a.items() if k != "at"} == {k: v for k, v in b.items() if k != "at"}

        before = config.read_json(FILE, {})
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


_PASSED_ON = ("Forwarded", "X-Forwarded-For", "X-Forwarded-Host", "X-Real-IP", "CF-Connecting-IP")


def from_this_pc(request) -> bool:
    """The caller is a program on this PC itself: a loopback address, and not a proxy or tunnel here that passes on
    somebody else's request."""
    try:
        ip = ipaddress.ip_address((request.remote or "").split("%")[0])
    except ValueError:
        return False
    ip = getattr(ip, "ipv4_mapped", None) or ip
    return ip.is_loopback and not any(h in request.headers for h in _PASSED_ON)
