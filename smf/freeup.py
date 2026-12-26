"""Free up space: what takes room in the model folders and may be missed the least, in one list.

  leftovers    unfinished downloads and copies (downloader.partials)
  copies       more than one of the same file (the last scan of Duplicates)
  old          versions of a model you also have a newer one of
  unused       models in no saved workflow, recipe or run this ComfyUI knows of, and no character's LoRA

Everything is a suggestion: you tick what goes, and it goes to the Recycle Bin (recyclebin.py) or the archive drive
(tiering.py). Nothing here deletes. Each file is looked at again when its turn comes: it must be the one that was
listed, for the reason it was listed, and nothing may have used or named it since. A copy goes only while another one, compared with it byte by byte, stays; an old
version only while the newer one stays. What is sent names the list it was ticked in, and only the last list counts.
"""
from __future__ import annotations

import asyncio
import os
import re
import time
import uuid

from . import busy, charstore, config, downloader, fastcache, gallery_link, library, links, notes, organize, paths, recyclebin, smmeta, tiering, updates, usage

NEW = 14  # days: what came in since isn't called unused
# (embeddings are named in prompts in ways that can't be told for sure, so they are never called unused)
NAMED = [s for s in library.SECTIONS if s != "embeddings"]
# files of one model page that are different things, whatever their versions are called
APART = {"inpaint", "inpainting", "refiner", "pruned", "full", "ema", "vae", "novae", "baked", "edit", "fill", "depth", "canny", "base", "dev", "schnell"}
JUST = 3600  # seconds: a file this new may still be being written, so it isn't the newer version of anything yet
# the last list. rows: library id -> {kind, mark: (size, changed), newer: (id, mark) for an old version, grp for a copy, and
# what was known of its use: named, called (by a workflow), last, needed}; left: path of a leftover -> its mark; at, ref: usage.stamp() and referenced()
_plan: dict = {"id": None, "rows": {}, "left": {}}
_job: dict = {"status": "idle"}


def _sure() -> None:
    """OSError while something that says what is used can't be read: then nothing is taken for unused."""
    for name in (tiering._USAGE, charstore.FILE, links.FILE):
        config.read_sure(name, {})


def _mark(path: str) -> tuple | None:
    try:
        st = os.stat(path)
        return st.st_size, st.st_mtime
    except OSError:
        return None


def _here(section: str, alike: dict, alias: dict) -> list[dict]:
    """This type's models outside the archive. A file that is listed twice (one folder for two types, a folder reached
    through a link) comes once. alike: what came before, for all types; alias: library id -> the id it came under."""
    out = []
    for e in library.build(section):
        if tiering.is_archived(e["path"]) or tiering.is_archived(os.path.realpath(e["path"])):
            continue
        same = alike.setdefault((e["size"], e["mtime"]), [])
        first = next((x for x in same if paths.one_file(e["path"], x["path"])), None)
        if first:
            alias[e["id"]] = first["id"]
        else:
            same.append(e)
            out.append(e)
    return out


def _version(name) -> tuple[tuple, str] | None:
    """(its number, the rest of its name) of a version's name, None when it has no number that is surely the version's:
    "v2", "Version 2.1", "V6.0 B1", "2.0" have one; "Rank 32", "4 steps", "480p", "512", "Vol. 1" haven't."""
    s = str(name or "").strip().lower()
    m = re.search(r"(?<![^\W_])(?:version|ver|v)[\s._-]*(\d{1,2}(?:\.\d+)*)(?![^\W_])", s, re.A) or re.match(r"(\d{1,2}(?:\.\d+)*)$", s, re.A)
    if not m:
        return None
    return tuple(int(n) for n in m[1].split(".")), re.sub(r"[\s\-_.,:()\[\]]+", " ", s[:m.start()] + " " + s[m.end():]).strip()


def _bare(e: dict) -> str:
    """The file's name without its version: "ink_v2_HighNoise" -> "inkhighnoise"."""
    squash = lambda s: re.sub(r"[\W_]+", "", s.lower())  # noqa: E731
    name, said = os.path.splitext(e["name"])[0], squash(e["version"])
    whole = squash(name)
    if said and whole.endswith(said):  # (as CivitAI names a file: the model, then the version)
        return re.sub(r"(?:version|ver|v)$", "", whole[:-len(said)]) if said[0].isdigit() else whole[:-len(said)]
    name = re.sub(r"(?<=[a-z\d])(?=V\d)", " ", name).lower()
    number = "[._]?".join(map(str, _version(e["version"])[0]))
    # ("v1_5" is a version 1.5, and "v1_480" a version 1 in 480p: the version's own number says how far it goes)
    for form in (rf"(?<![^\W_])(?:version|ver|v)[\s._-]*{number}(?![^\W_]|\.\d)", r"(?<![^\W_])(?:version|ver|v)[\s._-]*\d+(?:\.\d+)*(?![^\W_])", rf"(?<![^\W_]){number}(?![^\W_])"):
        rest, n = re.subn(form, " ", name, flags=re.A)
        if n:
            return squash(rest)
    return squash(name)


def _line(e: dict) -> tuple | None:
    """What two files must share to be an older and a newer version of one thing: the page, base model, kind and variant, and
    the names of the version and of the file but for their number. ("V6 Inpainting" isn't an older "V6", nor "Ponytail" an
    older "Twin braids", nor ink_v1_HighNoise an older ink_v2_LowNoise.)"""
    base = str(e.get("base_label") or "").strip().lower()
    if not e.get("model_id") or not str(e.get("version_id") or "").isdigit() or base in ("", "unknown", "other") or not _version(e.get("version")):
        return None
    words = lambda s: re.findall(r"[^\W\d_]+", str(s or "").lower())  # noqa: E731
    return (str(e["model_id"]), base, os.path.splitext(e["name"])[1].lower(), updates.variant(f"{e.get('version') or ''} {e['name']}"),
            frozenset(APART & set(words(e["name"]))), _version(e["version"])[1], _bare(e))


def _older(entries: list[dict], now: float) -> dict[str, dict]:
    """id -> the newest version you have of the same model, for each older one."""
    groups: dict[tuple, list[dict]] = {}
    for e in entries:
        line = _line(e)
        if line:
            groups.setdefault(line, []).append(e)
    out = {}
    for g in groups.values():
        at = {e["id"]: (_version(e["version"])[0], int(e["version_id"])) for e in g}
        for e in g:  # (newer by its number and by when it was added: a page can add a V5.1 after its V6)
            newer = [n for n in g if now - n["mtime"] > JUST and at[n["id"]][0] > at[e["id"]][0] and at[n["id"]][1] > at[e["id"]][1]]
            if newer:
                out[e["id"]] = max(newer, key=lambda n: at[n["id"]])
    return out


def _new(e: dict, now: float) -> bool:
    try:
        return now - max(e["mtime"], os.path.getctime(e["path"])) <= NEW * 86400
    except OSError:
        return True  # (it went meanwhile)


def plan(keep=()) -> dict:
    """keep: library ids chosen with "Keep this one instead" in the Duplicates tab."""
    global _plan
    at = usage.stamp()  # (before it is read: what is saved meanwhile is looked at again)
    _sure()
    now, u, ref, said, keep = time.time(), tiering._usage(), usage.referenced(), notes.load(), set(keep)
    leftovers = downloader.partials()
    cut_short = {os.path.normcase(x["path"]) for x in leftovers}
    alike, alias = {}, {}
    here = {s: [e for e in _here(s, alike, alias) if os.path.normcase(e["path"]) not in cut_short] for s in library.SECTIONS}
    seen = {e["id"]: e for entries in here.values() for e in entries}
    in_group = {}
    for grp in {g["sha256"]: g for g in organize._dup_groups().values()}.values():
        real = list(dict.fromkeys(i for i in (alias.get(i, i) for i in grp["ids"]) if i in seen))
        kept = next((i for i in grp["ids"] if i in keep), grp["keep"])
        kept = alias.get(kept, kept)
        if len(real) > 1 and kept in seen:
            in_group.update({i: {**grp, "keep": kept} for i in real})
    old, unused, copies, listed, needed = [], [], [], {}, {}

    def item(e: dict, **more) -> dict:
        try:
            linked = os.stat(e["path"]).st_nlink > 1
        except OSError:
            linked = False
        out = {"id": e["id"], "name": e["name"], "rel": e["rel"], "section": e["section"], "size": e["size"], "title": e.get("title"), "version": e.get("version"),
               "family": e.get("family"), "last_used": tiering.last_used(u, e["section"], e["name"]) or None, "linked": linked, "needed_by": needed.get(os.path.normcase(e["path"])), **more,
               "in_workflows": usage.called(e, ref["in_workflows"]), "used": usage.named(e, ref)}
        mine = said.get(notes.key(e["section"], e["name"])) or {}
        out.update({"rating": mine.get("rating") or None, "note": bool(mine.get("note"))})
        told = gallery_link.pictures(e["section"], e["name"])
        if told:
            out["pictures"] = told
        return out

    def row(kind: str, e: dict, **more) -> None:
        listed[e["id"]] = {"kind": kind, "mark": (e["size"], e["mtime"]), "named": usage.named(e, ref), "called": usage.called(e, ref["in_workflows"]), "last": tiering.last_used(u, e["section"], e["name"]),
                           "needed": os.path.normcase(e["path"]) in needed, **more}

    for section, entries in here.items():
        older = _older([e for e in entries if e["id"] not in in_group or in_group[e["id"]]["keep"] == e["id"]], now)
        ran = lambda e, s=section: bool(tiering.last_used(u, s, e["name"]))  # noqa: E731
        needed.update(usage.beside([e for e in entries if usage.named(e, ref) or ran(e)]))
        idle = set(usage.unused(section, ref, ran)["unused_ids"]) if section in NAMED else set()
        for e in entries:
            if e["id"] in in_group and in_group[e["id"]]["keep"] != e["id"]:
                continue  # (listed as a copy)
            if e["id"] in older:
                n = older[e["id"]]
                old.append(item(e, newer={"rel": n["rel"], "name": n["name"], "version": n.get("version")}))
                row("old", e, newer=(n["id"], (n["size"], n["mtime"])))
            elif e["id"] in idle and not _new(e, now):
                unused.append(item(e))
                row("unused", e)
    for fid, grp in in_group.items():
        if fid != grp["keep"]:
            copies.append(item(seen[fid], of={"rel": seen[grp["keep"]]["rel"], "section": seen[grp["keep"]]["section"]}))
            row("copies", seen[fid], grp=grp)
    _plan = {"id": uuid.uuid4().hex, "at": at, "ref": ref, "rows": listed, "left": {os.path.normcase(x["path"]): _mark(x["path"]) for x in leftovers}}
    for xs in (old, unused, copies):
        xs.sort(key=lambda x: -x["size"])
    return {"id": _plan["id"], "leftovers": leftovers, "copies": copies, "old": old, "unused": unused, "scanned": organize.dup_status().get("status") == "done",
            "workflows": ref["workflows"], "unreadable": ref["unreadable"], "bin": recyclebin.NAME, "archive": bool(tiering.archive_dir()) and tiering.connected()}


def _same_bytes(a: str, b: str, chunk: int = 8 * 1024 * 1024) -> bool:
    with open(a, "rb") as x, open(b, "rb") as y:
        while True:
            p = x.read(chunk)
            if p != y.read(chunk):
                return False
            if not p:
                return True


def _since(e: dict, row: dict, state: dict) -> str | None:
    """What says by now that this model is used, and didn't when the list was made. state: usage.stamp() and referenced() as
    they were last looked at."""
    _sure()
    at, before = usage.stamp(), state.setdefault("unreadable", state["ref"]["unreadable"])
    if at != state["at"]:
        state.update(at=at, ref=usage.referenced())
    if not row["named"] and usage.named(e, state["ref"]) or not row["called"] and usage.called(e, state["ref"]["in_workflows"]):
        return "a saved workflow, a recipe or a character names it since the list was made"
    u = tiering._usage()
    if tiering.last_used(u, e["section"], e["name"]) > row["last"]:
        return "it was used since the list was made"
    if state["ref"]["unreadable"] > before:
        return "a workflow or recipe was saved since the list was made, and can't be read"
    if any(usage.in_prompt(p, [e["rel"]]) for p in usage.queued()):
        return "a run that is going on or waiting uses it"
    if not row["needed"] and "mmproj" in e["name"].lower():
        for x in list(library._index.values()):
            if os.path.dirname(x["path"]) == os.path.dirname(e["path"]) and (usage.named(x, state["ref"]) or tiering.last_used(u, x["section"], x["name"])) \
                    and any(paths.one_file(p, e["path"]) for p in fastcache.companions(x["path"])):
                return f"{x['name']} needs it in the same folder"
    return None


def _goes(e: dict, but: str, going: set[str]) -> bool:
    """Is this file among those that go, under this or another id (one folder can be listed twice)? but: the one in question."""
    others = (library.get(i) for i in going if i != but)
    return e["id"] != but and e["id"] in going or any(x and x["size"] == e["size"] and paths.one_file(x["path"], e["path"]) for x in others)


def _may_go(fid: str, going: set[str], rows: dict, state: dict) -> dict:
    """The library entry, when this file may leave now. ValueError: why not."""
    e = _stands(fid, going, rows)
    why = _since(e, rows[fid], state)  # (last: comparing copies takes minutes)
    if why:
        raise ValueError(why)
    return e


def _stands(fid: str, going: set[str], rows: dict) -> dict:
    """The library entry, while the reason it was listed for stands. ValueError: why it doesn't."""
    e, row = library.get(fid), rows.get(fid)
    if not e or not os.path.isfile(e["path"]):
        raise ValueError("it isn't there any more")
    if not row:
        raise ValueError("it isn't in the list any more")
    if _mark(e["path"]) != row["mark"]:
        raise ValueError("it changed since the list was made")
    if row["kind"] == "old":
        nid, mark = row["newer"]
        newer = library.get(nid)
        if newer and _goes(newer, fid, going):
            raise ValueError("its newer version was ticked too, so none of the two would be left")
        if not newer or _mark(newer["path"]) != mark:
            raise ValueError("the newer version isn't there any more")
    if row["kind"] != "copies":
        return e
    grp = row["grp"]
    if not organize._still_copy(fid, grp):
        raise ValueError("it changed since the scan")
    for i in grp["ids"]:
        other = library.get(i)
        if i == fid or not other or not organize._still_copy(i, grp) or paths.one_file(e["path"], other["path"]) or _goes(other, fid, going):
            continue
        was = _mark(e["path"]), _mark(other["path"])
        if _same_bytes(e["path"], other["path"]):
            if None in was or was != (_mark(e["path"]), _mark(other["path"])):  # (comparing big files takes minutes)
                raise ValueError("it or its copy changed while they were compared")
            return e
    raise ValueError("no other copy of it would be left")


def _bin(path: str, name: str, size: int) -> dict:
    try:
        recyclebin.send(path)
        return {"name": name, "ok": True, "size": size}
    except RuntimeError as ex:
        return {"name": name, "ok": False, "lost": True, "error": str(ex)}
    except recyclebin.NoBin as ex:
        return {"name": name, "ok": False, "error": str(ex)}
    except OSError as ex:
        return {"name": name, "ok": False, "error": organize._reason(ex)}


def _beside(files: list[str], r: dict) -> bool:
    """What belongs to a file that went (its preview, its notes) goes after it. -> False when the bin lost one"""
    for s in files:
        x = _bin(s, os.path.basename(s), 0)
        if x.get("lost"):
            _job["results"].append(x)
            return False
        if not x["ok"]:
            r.setdefault("beside", []).append(x["name"])
    return True


def _run(ids: list[str], leftovers: list[str], plan_: dict) -> None:
    results: list[dict] = _job["results"]
    offered = {os.path.normcase(x["path"]): x for x in downloader.partials(ours=True)} if leftovers else {}
    gone: set[str] = set()   # models in the bin by now: what two of one name share goes with the last
    try:
        for p in leftovers:
            k, name = os.path.normcase(p), os.path.basename(p)
            x, side = offered.get(k), []
            _job.update(current=name, done=len(results))
            if not x:
                r = {"name": name, "ok": False, "error": "it isn't a leftover any more"}
            elif k not in plan_["left"] or _mark(x["path"]) != plan_["left"][k]:
                r = {"name": name, "ok": False, "error": "it changed since the list was made"}
            else:
                if x["kind"] == "truncated":
                    side = smmeta.sidecars(x["path"], gone)
                elif x["path"].lower().endswith(downloader.PART) and os.path.isfile(x["path"] + ".src"):
                    side = [x["path"] + ".src"]  # (our own note about where this download came from)
                r = _bin(x["path"], name, x["size"])
            results.append(r)
            if r.get("lost"):
                return  # the bin doesn't keep what it is given: nothing more goes there
            if r["ok"]:
                gone.add(os.path.normcase(os.path.abspath(x["path"])))
                if not _beside(side, r):
                    return
    finally:
        if leftovers:
            downloader.forget_gone()
    going, state = set(ids), {"at": plan_["at"], "ref": plan_["ref"]}
    for fid in ids:
        e = library.get(fid) or {}
        name = e.get("name") or "a file"
        _job.update(current=name, done=len(results))
        try:
            e = _may_go(fid, going, plan_["rows"], state)
            side = smmeta.sidecars(e["path"], gone)
            r = _bin(e["path"], name, 0 if os.stat(e["path"]).st_nlink > 1 else e["size"])  # (a hard link: its bytes stay under the other name)
        except (OSError, ValueError) as ex:
            r = {"name": name, "ok": False, "error": organize._reason(ex)}
        results.append(r)
        if r.get("lost"):
            return
        if not r["ok"]:
            going.discard(fid)  # it stays, so it counts as a copy that is left
            continue
        gone.add(os.path.normcase(os.path.abspath(e["path"])))
        if not _beside(side, r):
            return


def job_status() -> dict:
    return {k: v for k, v in _job.items() if not k.startswith("_")}


async def start(ids, leftovers, list_id) -> dict:
    """These models and leftovers of the last list (its id) to the bin, one after the other. busy.Busy while files are
    being moved, or when another list was made since."""
    plan_ = _plan
    if not plan_["id"] or list_id != plan_["id"]:
        raise busy.Busy("This list is out of date: a newer one was made, or ComfyUI was started again. Press Refresh.")
    def texts(v):
        return list(dict.fromkeys(x for x in v if isinstance(x, str))) if isinstance(v, list) else []
    ids, leftovers = texts(ids), texts(leftovers)
    name = f"Moving files to the {recyclebin.NAME}"
    busy.begin(name)
    _job.clear()
    _job.update(status="running", total=len(ids) + len(leftovers), done=0, current=None, results=[], bin=recyclebin.NAME)

    async def run():
        status = {"status": "done"}
        try:
            await asyncio.to_thread(_run, ids, leftovers, plan_)
        except Exception as ex:
            status = {"status": "error", "error": str(ex)}
        finally:
            r = _job["results"]
            paths.invalidate()
            busy.end(name)
            _job.update(current=None, done=len(r), ok=sum(x["ok"] for x in r), bytes=sum(x["size"] for x in r if x["ok"]), **status)
    _job["_task"] = asyncio.ensure_future(run())
    return job_status()
