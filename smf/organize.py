"""Sort models into base-model folders, find duplicates, undo."""
from __future__ import annotations

import asyncio
import errno
import json
import logging
import os
import re
import time
import uuid

from . import basemodel, busy, config, hashing, library, paths, smmeta, tiering

_LOG = "organize_log.json"

ALIASES = {  # extra folder names people commonly use for each family
    "Illustrious": ["il", "illustriousxl", "illu", "ilxl"],
    "NoobAI": ["noob", "noobxl", "nai"],
    "Pony": ["pdxl", "ponyxl", "ponydiffusion"],
    "SDXL": ["xl", "sdxl10", "sdxl1.0", "sd xl"],
    "SD1.5": ["sd15", "sd1", "sd 1.5", "15", "sd1x"],
    "SD2": ["sd21", "sd20", "sd2x"],
    "Flux": ["flux1", "flux.1", "fluxdev", "flux1dev"],
    "Flux.2": ["flux2"],
    "Wan": ["wan21", "wan22", "wan2.1", "wan2.2", "wanvideo"],
    "Z-Image": ["zimage", "z image", "zimageturbo"],
    "Qwen": ["qwenimage", "qwen-image", "qwen image", "qwenimageedit"],
    "HunyuanVideo": ["hunyuan", "hyvideo"],
    "LTXV": ["ltx", "ltxvideo"],
}


# Architecture-level detection can't tell these apart from their parent
PARENT = {"Illustrious": "SDXL", "Pony": "SDXL", "NoobAI": "SDXL", "Flux Kontext": "Flux", "Chroma": "Flux",
          "Krea 2": None}


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def folder_for(family: str, cfg: dict | None = None) -> str:
    cfg = cfg or config.load()
    return (cfg.get("folder_names") or {}).get(family) or family


def _known_family_folders(cfg: dict) -> dict[str, str]:
    """normalized folder name -> family"""
    out = {}
    for fam in basemodel.FAMILIES:
        for n in [fam, folder_for(fam, cfg)] + ALIASES.get(fam, []):
            out[_norm(n)] = fam
    return out


# ------------------------------------------------------------------ plan
def plan(sections: list[str], mode: str = "loose") -> dict:
    cfg = config.load()
    known = _known_family_folders(cfg)
    moves, unknown, ok = [], [], 0
    taken: set[str] = set()
    for section in sections:
        for e in library.build(section):
            if tiering.is_archived(e["path"]):
                continue  # the HDD archive mirrors the SSD layout; it isn't organized separately
            parts = e["rel"].split("/")
            fname, dirs = parts[-1], parts[:-1]
            if mode == "loose" and dirs:
                continue
            fam = e["family"]
            if not fam:
                unknown.append(library.public(e))
                continue
            target = folder_for(fam, cfg)
            cur = dirs[0] if dirs else None
            if cur and _norm(cur) == _norm(target):
                ok += 1
                continue
            cur_fam = known.get(_norm(cur)) if cur else None
            if cur_fam and PARENT.get(cur_fam) == fam and e["confidence"] != "high":
                # e.g. tensor layout says "SDXL" and it sits in Illustrious/ — consistent, leave it
                ok += 1
                continue
            if cur and _norm(cur) in known:
                new_dirs = [target] + dirs[1:]
                reason = f"In “{cur}” but detected {fam}"
            elif cur:
                new_dirs = [target] + dirs
                reason = f"Custom folder “{cur}” kept inside {target}"
            else:
                new_dirs = [target]
                reason = "Loose in root"
            to_rel = "/".join(new_dirs + [fname])
            dst = os.path.join(e["root"], *to_rel.split("/"))
            conflict = None
            if os.path.exists(dst) or dst.lower() in taken:
                conflict = "A file with this name already exists there"
            taken.add(dst.lower())
            moves.append({
                **library.public(e), "from_rel": e["rel"], "to_rel": to_rel, "target_folder": target,
                "reason": reason, "conflict": conflict,
                "checked": (e["confidence"] in ("high", "medium")) and not conflict,
            })
    order = {"high": 0, "medium": 1, "low": 2}
    moves.sort(key=lambda m: (order.get(m["confidence"], 3), m["rel"].lower()))
    return {"mode": mode, "moves": moves, "unknown": unknown, "already_sorted": ok,
            "folders": sorted({folder_for(f, cfg) for f in basemodel.FAMILIES})}


# ------------------------------------------------------------------ moving
def _exclusive(fn):
    """Moves refuse to run alongside a metadata fetch / duplicate scan (busy.Busy)."""
    import functools

    @functools.wraps(fn)
    def wrapper(*a, **k):
        with busy.operation("Moving files"):
            return fn(*a, **k)
    return wrapper


class MoveError(Exception):
    def __init__(self, msg, stranded=None):
        super().__init__(msg)
        self.stranded = stranded or []


def _mv(a: str, b: str) -> str | None:
    """Rename. Only a genuine cross-drive move is a copy, and then it is the storage tiers'
    verified one: written under a temp name, read back and compared by SHA256, given its real
    name, and only after that is the source removed. So a copy cut short (ComfyUI closed, a
    cable pulled) never sits under the model's name, and a copy that arrived damaged is never
    taken for the file. -> the SHA256 when the file was copied, None when it was renamed.
    A locked file (WinError 32) or permission problem fails instead of leaving a copy behind."""
    try:
        os.rename(a, b)
        return None
    except OSError as ex:
        if ex.errno != errno.EXDEV and getattr(ex, "winerror", None) != 17:
            raise
    full = tiering.room_error(os.path.dirname(b), os.path.getsize(a),
                              tiering.MARGIN if a.lower().endswith(paths.MODEL_EXTS) else 0)
    if full:
        raise OSError(full)
    sha = tiering._copy_verified(a, b)
    try:
        os.unlink(a)
    except BaseException:
        if not os.path.lexists(a):  # it is gone all the same (a network drive can say otherwise): the copy is the file now
            return sha
        try:
            os.remove(b)  # the source couldn't be removed (in use): one file, where it was, as before
        except OSError:
            pass
        raise
    return sha


def _fix_lm_metadata(dst_model: str) -> None:
    """LoRA Manager's .metadata.json stores absolute paths; keep them current."""
    p = smmeta.model_stem(dst_model) + ".metadata.json"
    if not os.path.isfile(p):
        return
    try:
        with open(p, "r", encoding="utf-8") as f:
            meta = json.load(f)
        meta["file_path"] = dst_model.replace("\\", "/")
        prev = smmeta.find_preview(dst_model)
        if prev and meta.get("preview_url"):
            meta["preview_url"] = prev.replace("\\", "/")
        _write_whole(p, meta)
    except Exception:  # (the file is as it was: only the path in it is the old one)
        logging.getLogger("Model Librarian").warning("[Model Librarian] couldn't update the path in %s", p, exc_info=True)


def _write_whole(p: str, obj) -> None:
    """Replace a JSON file in one step, or not at all: it holds the user's own notes and tags."""
    try:
        data = json.dumps(obj, indent=2, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:  # half an emoji in a text: kept as the escape it was
        data = json.dumps(obj, indent=2).encode("ascii")
    tmp = p + ".smf-tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, p)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _pairs(src: str, dst: str, taken: set | None = None, leaving: set | None = None) -> list[tuple[str, str]]:
    """What moving a model to dst moves: the model, then its sidecars whose names are free there.
    Raises when the model's own name is taken. taken: the destinations already given to other
    files of the same run (they count as taken, and this model's are added). leaving: the models of
    that run already dealt with, this one is added: what two models of one name share goes with the last."""
    def free(p):
        return not os.path.exists(p) and (taken is None or os.path.normcase(p) not in taken)

    if not free(dst):
        raise FileExistsError(f"{os.path.basename(dst)} already exists in the target folder")
    pairs = [(src, dst)]
    s_stem, d_stem = smmeta.model_stem(src), smmeta.model_stem(dst)
    for sc in smmeta.sidecars(src, leaving or ()):
        b = d_stem + sc[len(s_stem):]
        if free(b):  # never overwrite a sidecar either
            pairs.append((sc, b))
    if taken is not None:
        taken.update(os.path.normcase(b) for _a, b in pairs)
    if leaving is not None:
        leaving.add(os.path.normcase(os.path.abspath(src)))
    return pairs


def _move_one(src: str, dst: str, pairs: list[tuple[str, str]] | None = None) -> list[tuple[str, str]]:
    """Move a model + its sidecars. Returns list of (src, dst) actually moved.
    pairs: what to move (see _pairs), when the caller has worked it out already: a run does, for
    all of its models, so that it can write them to the undo history before the first one moves."""
    if os.path.exists(dst):
        raise FileExistsError(f"{os.path.basename(dst)} already exists in the target folder")
    done = []
    if pairs is None:
        pairs = _pairs(src, dst)
    made = _new_dirs(os.path.dirname(dst))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    sha = None
    try:
        for a, b in pairs:
            if os.path.exists(b) or (a != src and not os.path.exists(a)):  # (a sidecar that has gone since isn't an error)
                continue
            got = _mv(a, b)
            done.append((a, b))
            if a == src:
                sha = got
    except Exception as ex:
        stranded = []
        for a, b in reversed(done):  # roll back this model
            try:
                _mv(b, a)
            except Exception:
                stranded.append((a, b))
        for d in reversed(made):  # ...and don't leave the empty folders made for it
            try:
                os.rmdir(d)
            except OSError:
                break
        if isinstance(ex, PermissionError) or getattr(ex, "winerror", None) in (5, 32):
            raise MoveError("File is in use (loaded by ComfyUI or another app) — skipped", stranded)
        raise MoveError(str(ex), stranded)
    hashing.rename(src, dst)
    if sha:  # it was copied to another drive: the hash on record is the one just read back from there
        hashing.store(dst, sha)
    _fix_lm_metadata(dst)
    return done


_KEEP_RUNS = 20


def _merge_log(shared, local):
    runs = {r["id"]: r for r in (shared or {}).get("runs", [])}
    for r in local.get("runs", []):
        runs.setdefault(r["id"], r)
    return {"runs": sorted(runs.values(), key=lambda r: r["time"])[-_KEEP_RUNS:]}


config.register_merger(_LOG, _merge_log)


def _new_dirs(d: str) -> list[str]:
    """The folders that making d would create (outermost first)."""
    out = []
    while d and not os.path.isdir(d) and os.path.dirname(d) != d:
        out.insert(0, d)
        d = os.path.dirname(d)
    return out


class Run:
    """One run in the undo history (Organize → History).

    It is written before its first file moves, so a run that is cut short (ComfyUI closed, a
    crash, the PC asleep) still has an Undo for what had moved by then. about_to() is told the
    files that are going to move; if the history can't be written it raises, and the caller
    moves nothing. moved() takes what really moved, and close() leaves exactly that in the
    history (or no run, when nothing moved). Until then the run lists what was going to move,
    which can be more than did: Undo works that out from the disk (_undo_one).

    Organize and duplicates tell it all of a run's files in one go (two writes of the history
    for a run of any size). The storage tiers tell it model by model: they copy for minutes
    between two writes."""

    def __init__(self, kind: str):
        self.id, self.kind, self.time = uuid.uuid4().hex[:10], kind, time.time()
        self.moves: list[tuple[str, str]] = []
        self.made: list[str] = []  # folders this run creates: the only ones Undo may remove
        self._written = False

    def _save(self, moves: list[tuple[str, str]], running: bool) -> None:
        def mut(log):
            runs = [r for r in log.get("runs") or [] if r.get("id") != self.id]
            if moves:
                r = {"id": self.id, "kind": self.kind, "time": self.time,
                     "moves": [{"src": a, "dst": b} for a, b in moves], "made": list(self.made)}
                if running:
                    r["running"] = True
                runs.append(r)
            log["runs"] = sorted(runs, key=lambda r: r.get("time") or 0)[-_KEEP_RUNS:]

        config.update_json(_LOG, {"runs": []}, mut)
        self._written = True

    def about_to(self, pairs: list[tuple[str, str]]) -> None:
        for folder in dict.fromkeys(os.path.dirname(b) for _a, b in pairs):
            self.made += [d for d in _new_dirs(folder) if d not in self.made]
        try:
            self._save(self.moves + list(pairs), True)
        except Exception as ex:
            raise OSError(f"The undo history can't be written, so nothing was moved ({ex})")

    def moved(self, pairs: list[tuple[str, str]]) -> None:
        self.moves += pairs

    def close(self) -> str | None:
        """-> the run's id, or None when nothing moved."""
        if self.moves or self._written:
            try:
                self._save(self.moves, False)
            except Exception:  # (what about_to wrote stays: Undo works out from the disk what really moved)
                pass
        return self.id if self.moves else None


@_exclusive
def apply(items: list[dict], kind: str = "organize") -> dict:
    """items: [{id, to_rel}] (ids from the last library build)."""
    items = items if isinstance(items, list) else []
    results: list = [None] * len(items)  # (in the order asked for)
    todo, taken, leaving = [], set(), set()
    for i, it in enumerate(items):
        it = it if isinstance(it, dict) else {}
        e = library.get(it.get("id", "")) if isinstance(it.get("id"), str) else None
        if not e:
            results[i] = {"id": it.get("id"), "ok": False, "error": "Unknown file (rescan)"}
            continue
        try:
            rel = paths.safe_rel_path(it["to_rel"])
            root = os.path.normpath(e["root"])
            dst = os.path.normpath(os.path.join(root, *rel.split("/")))
            if not os.path.normcase(dst).startswith(os.path.normcase(root) + os.sep):
                raise ValueError("Target escapes the model folder")
            todo.append((i, e, dst, _pairs(e["path"], dst, taken, leaving),
                         {"id": e["id"], "ok": True, "from": e["rel"], "to": rel, "section": e["section"]}))
        except Exception as ex:
            results[i] = {"id": e["id"], "name": e["name"], "ok": False, "error": str(ex)}
    rid = _run_moves(Run(kind), todo, results)
    paths.invalidate()
    return {"run_id": rid, "results": results,
            "moved": sum(1 for r in results if r["ok"]), "failed": sum(1 for r in results if not r["ok"])}


def _run_moves(run: Run, todo: list[tuple], results: list) -> str | None:
    """Move the models of one run. todo: [(place in results, Library entry, where to, its _pairs,
    the answer when it moved)]. The whole run goes into the undo history before the first file
    moves; if that can't be written, nothing moves. -> the run's id (None: nothing moved)."""
    try:
        if todo:
            run.about_to([p for *_x, pairs, _ok in todo for p in pairs])
    except OSError as ex:
        for i, e, *_x in todo:
            results[i] = {"id": e["id"], "name": e["name"], "ok": False, "error": str(ex)}
        return None
    for i, e, dst, pairs, ok in todo:
        try:
            # (what it shares with another model of its name stays when that one turns out not to have moved)
            mine = {e["path"], *smmeta.sidecars(e["path"])}
            run.moved(_move_one(e["path"], dst, [p for p in pairs if p[0] in mine]))
            results[i] = ok
        except MoveError as ex:
            run.moved(ex.stranded)
            results[i] = {"id": e["id"], "name": e["name"], "ok": False, "error": str(ex)}
        except Exception as ex:
            results[i] = {"id": e["id"], "name": e["name"], "ok": False, "error": str(ex)}
    return run.close()


def history() -> list[dict]:
    """The runs that can be undone, newest first. unfinished: the run was cut short (or is still
    going), so some of the files it lists may never have moved; Undo puts back the ones that did."""
    log = config.read_json(_LOG, {"runs": []})
    return [{"id": r["id"], "kind": r["kind"], "time": r["time"], "unfinished": bool(r.get("running")),
             "count": sum(1 for m in r["moves"] if m["src"].lower().endswith(paths.MODEL_EXTS))}
            for r in reversed(log.get("runs") or [])]


def _reason(ex: Exception) -> str:
    """Why a file wasn't moved, in words for the panel."""
    if isinstance(ex, PermissionError) or getattr(ex, "winerror", None) in (5, 32):
        return "in use by ComfyUI or another app"
    if isinstance(ex, OSError) and ex.strerror and ex.errno is not None:
        return ex.strerror[:1].lower() + ex.strerror[1:].rstrip(".")  # ("No space left on device", not "[Errno 28] ...: 'F:\\x'")
    return str(ex)


def _away(path: str) -> str | None:
    """Why nothing can be at this path right now: its drive, or its folder, isn't there."""
    drive = os.path.splitdrive(path)[0]
    if drive and not os.path.isdir(drive + os.sep):
        return f"drive {drive} isn't connected"
    if not os.path.isdir(os.path.dirname(path)):
        return "the folder it was moved to isn't there now (if it is on another drive, connect it)"
    return None


def _undo_one(a: str, b: str) -> bool:
    """Put one file of a run back: b is where the run left it, a is where it was. -> True when it
    was put back, False when there was nothing to do (it is at its old place and not at the new
    one, or it is a preview or metadata file that isn't anywhere any more). Raises, with the
    reason, when the file stays where it is: the caller keeps the move in the history."""
    if not os.path.exists(b):
        _drop_part(b)
        if os.path.exists(a):
            return False  # plainly back (or, in a run that was cut short, it never moved)
        away = _away(b)
        if away:
            raise OSError(away)
        if not a.lower().endswith(paths.MODEL_EXTS):
            return False
        raise OSError("it isn't where this run put it any more (moved or deleted since)")
    if os.path.exists(a):
        # Both places hold a file: a move between drives that was cut short after its copy, or a
        # model brought back to the SSD while ComfyUI still had the archive copy open. Only when
        # the two are the same file is the run's copy removed; anything else is left alone.
        if paths.one_file(a, b):  # its old folder is a link to the new one now
            raise FileExistsError("its old folder is a link to where it is now, so it is in both places already: nothing to put back")
        if not tiering._same(a, b):
            raise FileExistsError("another file has its old name now — both kept")
        os.remove(b)
        return True
    drive = os.path.splitdrive(a)[0]
    if drive and not os.path.isdir(drive + os.sep):
        raise OSError(f"drive {drive}, where it was, isn't connected")
    os.makedirs(os.path.dirname(a), exist_ok=True)
    sha = _mv(b, a)
    _drop_part(a)
    hashing.rename(b, a)
    if sha:
        hashing.store(a, sha)
    return True


def _drop_part(path: str) -> None:
    """Remove what a copy to this path left under its temp name when it was cut short (ComfyUI
    closed during a move between drives). Only ever that one name: the file itself is elsewhere."""
    try:
        os.remove(path + ".smf-copy")
    except OSError:
        pass


def _is_link(d: str) -> bool:
    """A junction or symlink: a folder that stands for another place, never one a run made."""
    try:
        return os.path.islink(d) or bool(getattr(os.lstat(d), "st_file_attributes", 0) & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
    except OSError:
        return True


@_exclusive
def undo(run_id: str | None = None) -> dict:
    """Put a run's files back. A file that couldn't be put back stays in the history with the rest
    of its run, so Undo can be tried again (once the drive is connected, the file is no longer in
    use, there is room). -> {ok: everything is back, restored, failed: [{name, reason}], left}."""
    log = config.read_json(_LOG, {"runs": []})
    runs = log.get("runs") or []
    if not runs:
        return {"ok": False, "error": "Nothing to undo"}
    run = next((r for r in runs if r["id"] == run_id), None) if run_id else runs[-1]
    if not run:
        return {"ok": False, "error": "Run not found"}
    restored, failed, keep, back = 0, [], set(), []
    groups: list[list[dict]] = []  # each model with the preview and metadata files that moved with it
    for m in run["moves"]:
        if not groups or m["src"].lower().endswith(paths.MODEL_EXTS):
            groups.append([])
        groups[-1].append(m)
    for grp in reversed(groups):
        for i, m in enumerate(grp):
            a, b = m["src"], m["dst"]
            try:
                if _undo_one(a, b):
                    restored += 1
                    back.append((b, a))
            except Exception as ex:
                failed.append({"name": os.path.basename(b), "reason": _reason(ex)})
                if i == 0 and a.lower().endswith(paths.MODEL_EXTS):
                    keep.update(id(x) for x in grp)  # the model stays where it is, so its files stay with it
                    break
                keep.add(id(m))
        if grp[0]["src"].lower().endswith(paths.MODEL_EXTS) and os.path.isfile(grp[0]["src"]):
            _fix_lm_metadata(grp[0]["src"])  # (after its metadata file is back beside it)
    left = [m for m in run["moves"] if id(m) in keep]
    try:
        tiering.after_undo(back)
    except Exception:
        pass
    # Remove the folders the run created, where they are empty now. A run logged by an older
    # version didn't note them: for it, empty folders are removed upwards from each file,
    # never to or above the folder the file came from. A junction is never removed.
    made = run.get("made")
    if made is not None:
        for d in sorted((d for d in made if isinstance(d, str)), key=len, reverse=True):
            try:
                if not _is_link(d) and not os.listdir(d):
                    os.rmdir(d)
            except OSError:
                pass
    else:
        for m in run["moves"]:
            d = os.path.dirname(m["dst"])
            src_dir = os.path.normcase(os.path.dirname(m["src"])) + os.sep
            try:
                while (d and not src_dir.startswith(os.path.normcase(d) + os.sep) and not _is_link(d)
                       and not os.listdir(d)):
                    os.rmdir(d)
                    d = os.path.dirname(d)
            except OSError:
                pass
    # Moving can take minutes (cross-drive copies), so the log isn't locked while it
    # runs; re-read it now so runs other ComfyUI processes logged meanwhile survive.
    def mut(cur):
        runs = cur.setdefault("runs", [])
        if left:
            for r in runs:
                if r["id"] == run["id"]:
                    r["moves"] = left  # still undoable later (e.g. once the drive is connected)
                    r.pop("running", None)
        else:
            cur["runs"] = [r for r in runs if r["id"] != run["id"]]

    config.update_json(_LOG, {"runs": []}, mut)
    paths.invalidate()
    out = {"ok": not failed, "restored": restored, "failed": failed, "left": len(left), "kind": run["kind"]}
    if failed:
        out["error"] = (f"{len(failed)} file(s) couldn't be put back. They are where the run left them, "
                        "and the run stays in the history, so Undo can be tried again.")
    return out


# ------------------------------------------------------------------ duplicates
_dup: dict = {"status": "idle"}


def dup_status() -> dict:
    return {k: v for k, v in _dup.items() if not k.startswith("_")}


async def find_duplicates(sections: list[str]) -> dict:
    if _dup.get("status") == "running":
        return dup_status()
    busy.begin("Scanning for duplicates")  # raises busy.Busy while files are being moved
    _dup.clear()
    # (scan: the browser keeps the user's choices for one scan's groups and drops them for the next)
    _dup.update(status="running", phase="listing", done=0, total=0, groups=[], current=None, scan=uuid.uuid4().hex[:10])
    _dup["_task"] = asyncio.ensure_future(_find_dups(sections))
    return dup_status()


def _keeper_score(e: dict, known: dict) -> tuple:
    dirs = e["rel"].split("/")[:-1]
    in_family = bool(dirs) and _norm(dirs[0]) in known
    return (e["has_meta"], bool(e.get("preview")), in_family, -len(dirs), -e["mtime"])


async def _find_dups(sections: list[str]):
    cfg = config.load()
    known = _known_family_folders(cfg)
    try:
        entries = []
        for s in sections:
            entries += [e for e in await asyncio.to_thread(library.build, s) if not tiering.is_archived(e["path"])]
        by_size: dict[int, list[dict]] = {}
        for e in entries:
            if e["size"] >= 1024 * 1024:
                by_size.setdefault(e["size"], []).append(e)
        cands = [g for g in by_size.values() if len(g) > 1]
        todo = [e for g in cands for e in g]
        _dup.update(phase="hashing", total=len(todo))
        for e in todo:
            _dup["current"] = e["name"]
            # never trust sidecar hashes here, nor one that wasn't read from this very file: a wrong one
            # could quarantine a unique file
            e["sha256"] = await hashing.sha256_file(e["path"], strict=True)
            _dup["done"] += 1
        by_hash: dict[str, list[dict]] = {}
        for e in todo:
            by_hash.setdefault(e["sha256"].lower(), []).append(e)
        groups = []
        for sha, g in by_hash.items():
            g.sort(key=lambda e: _keeper_score(e, known), reverse=True)
            apart: list[dict] = []
            for e in g:  # one file listed under two names (two model types that lead to one folder) is one copy
                if not any(paths.one_file(e["path"], x["path"]) for x in apart):
                    apart.append(e)
            g = apart
            if len(g) < 2:
                continue
            groups.append({"sha256": sha, "size": g[0]["size"],
                           "keep": library.public(g[0]),
                           "duplicates": [library.public(x) for x in g[1:]]})
        groups.sort(key=lambda g: -g["size"] * len(g["duplicates"]))
        _dup.update(status="done", phase="done", groups=groups,
                    wasted=sum(g["size"] * len(g["duplicates"]) for g in groups))
    except asyncio.CancelledError:
        _dup["status"] = "cancelled"
    except Exception as ex:
        _dup.update(status="error", error=str(ex))
    finally:
        _dup["current"] = None
        busy.end("Scanning for duplicates")


def quarantine_dir(e: dict) -> str:
    root = paths.sm_info().get("models_root") or os.path.dirname(os.path.normpath(e["root"]))
    return os.path.join(root, "_duplicates", e["section"])


def _dup_groups() -> dict[str, dict]:
    """Library id -> its group, for every copy in the last scan's groups (the kept one included)."""
    out = {}
    for g in _dup.get("groups") or []:
        grp = {"sha256": g["sha256"], "keep": g["keep"]["id"],
               "ids": [g["keep"]["id"]] + [x["id"] for x in g["duplicates"]]}
        for fid in grp["ids"]:
            out[fid] = grp
    return out


def _still_copy(fid: str, grp: dict) -> bool:
    """This file is still the copy the scan saw: on disk, and unchanged since it was hashed."""
    e = library.get(fid)
    try:
        return bool(e) and os.path.isfile(e["path"]) and (hashing.cached(e["path"]) or "").lower() == grp["sha256"]
    except OSError:
        return False


def _ids(v) -> list[str]:
    return list(dict.fromkeys(i for i in v if isinstance(i, str))) if isinstance(v, list) else []


def _really_two(e: dict, other: dict) -> bool:
    """Two files, not one under two names, that agree where they are compared directly."""
    try:
        return not paths.one_file(e["path"], other["path"]) and _same_samples(e["path"], other["path"], os.path.getsize(e["path"]))
    except OSError:
        return False


@_exclusive
def quarantine(ids: list[str], keep: list[str] | None = None) -> dict:
    """Move duplicate copies to the _duplicates folder. ids: the copies to move; keep: the copies the
    user chose to keep (the scan's own choice counts where they chose none).

    The request is checked against the last scan, because by now its picture of the folders can be
    old: only a copy from one of the scan's groups is moved, only while it is still the file the scan
    hashed, and only while another copy of its group, one that isn't being moved by this request,
    is still on disk and unchanged. Otherwise the file stays where it is and the answer says why."""
    ids, kept, groups = _ids(ids), set(_ids(keep)), _dup_groups()
    going = set(ids) - kept
    results: list = [None] * len(ids)
    todo, taken, leaving = [], set(), set()
    for n_, fid in enumerate(ids):
        e, grp = library.get(fid), groups.get(fid)
        why = None
        if not e or not grp:
            why = "Not in the last duplicate scan — scan again"
        elif fid in kept:
            why = "This is the copy you chose to keep"
        elif not _still_copy(fid, grp):
            why = "Changed, moved or deleted since the scan — scan again"
        elif not any(i not in going and _still_copy(i, grp) and _really_two(e, library.get(i)) for i in grp["ids"]):
            # (every copy was picked, or the copy to keep has gone or changed since the scan)
            why = "Not moved: no other copy of this model would be left in your model folders — scan again"
        if why:
            results[n_] = {"id": fid, "name": e["name"] if e else None, "ok": False, "error": why}
            continue
        dst = os.path.join(quarantine_dir(e), *e["rel"].split("/"))
        base, ext = os.path.splitext(dst)
        n = 1
        while os.path.exists(dst) or os.path.normcase(dst) in taken:
            dst = f"{base} ({n}){ext}"
            n += 1
        try:
            todo.append((n_, e, dst, _pairs(e["path"], dst, taken, leaving), {"id": fid, "name": e["name"], "ok": True, "to": dst}))
        except Exception as ex:
            results[n_] = {"id": fid, "name": e["name"], "ok": False, "error": str(ex)}
    rid = _run_moves(Run("duplicates"), todo, results)
    paths.invalidate()
    first = next((library.get(r["id"]) for r in results if r["ok"]), None) or (library.get(ids[0]) if ids else None)
    return {"run_id": rid, "results": results, "moved": sum(r["ok"] for r in results),
            "failed": sum(not r["ok"] for r in results), "quarantine": quarantine_dir(first) if first else None}


def _same_samples(a: str, b: str, size: int, chunk: int = 4 * 1024 * 1024) -> bool:
    """Compare the start, middle and end of two equally sized files byte for byte."""
    offsets = sorted({0, max(0, size // 2 - chunk // 2), max(0, size - chunk)})
    with open(a, "rb") as fa, open(b, "rb") as fb:
        for off in offsets:
            fa.seek(off)
            fb.seek(off)
            if fa.read(chunk) != fb.read(chunk):
                return False
    return True


def _keeper_for(dup_id: str, kept: set[str] | None = None) -> dict | None:
    """The copy of this file's group that stays: the one the user chose ("Keep this one instead"),
    else the scan's. None for a file that isn't in the last scan, or that is the kept copy itself."""
    grp = _dup_groups().get(dup_id)
    if not grp:
        return None
    keep = next((i for i in grp["ids"] if i in (kept or ())), grp["keep"])
    return library.get(keep) if keep != dup_id else None


@_exclusive
def hardlink(ids: list[str], kept: list[str] | None = None) -> dict:
    """Replace duplicate copies with hard links to the kept file: every path keeps
    working (workflows, LoRA Manager, SM) but the bytes are stored once. Same
    drive only. Nothing to undo: both paths hold identical bytes either way.
    kept: the copies the user chose to keep (the scan's own choice counts where they chose none)."""
    results, freed = [], 0
    chosen = set(_ids(kept))
    for fid in _ids(ids):
        e, keep = library.get(fid), _keeper_for(fid, chosen)
        if not e or not keep:
            results.append({"id": fid, "ok": False, "error": "Unknown file (scan again)"})
            continue
        try:
            a, b = os.stat(keep["path"]), os.stat(e["path"])
            if a.st_ino and a.st_ino == b.st_ino and a.st_dev == b.st_dev:
                results.append({"id": fid, "ok": True, "freed": 0, "note": "already linked"})
                continue
            if a.st_dev != b.st_dev:
                raise OSError("on a different drive — hard links only work within one drive (use Move instead)")
            # Linking replaces the duplicate's bytes, so be strict: exact size/mtime
            # as hashed, plus a direct comparison of sampled regions.
            ha, hb = hashing.cached_strict(keep["path"]), hashing.cached_strict(e["path"])
            if not ha or ha != hb or a.st_size != b.st_size or not _same_samples(keep["path"], e["path"], a.st_size):
                raise OSError("files changed since the scan — scan again")
            tmp = e["path"] + ".smf-link"
            if os.path.exists(tmp):
                os.remove(tmp)
            os.link(keep["path"], tmp)
            try:
                os.replace(tmp, e["path"])
            except BaseException:
                os.remove(tmp)
                raise
            hashing.store(e["path"], ha)
            freed += b.st_size
            results.append({"id": fid, "ok": True, "freed": b.st_size})
        except PermissionError:
            results.append({"id": fid, "ok": False, "error": "File is in use (loaded by ComfyUI or another app) — skipped"})
        except Exception as ex:
            results.append({"id": fid, "ok": False, "error": str(ex)})
    paths.invalidate()
    return {"results": results, "linked": sum(1 for r in results if r["ok"] and r.get("freed")),
            "failed": sum(1 for r in results if not r["ok"]), "freed": freed}
