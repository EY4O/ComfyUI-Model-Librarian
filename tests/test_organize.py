"""Organize, its Undo and "Move to _duplicates": what is proposed, what moves and what never does, a move
between drives (stood in for by a rename that answers as it does across two drives), a run that is cut
short, an Undo that can't put a file back, and the duplicate requests the server refuses."""
import asyncio
import errno
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import traceback
import types

import test_shared as T

check = T.check
ME = os.path.abspath(__file__)
CHILD = sys.argv[1] if len(sys.argv) > 2 else None
if CHILD:  # a second process on the parent's folders: it is killed part-way, as ComfyUI would be
    shutil.rmtree(T.ROOT, ignore_errors=True)
    T.ROOT = sys.argv[2]
    T.MODELS = os.path.join(T.ROOT, "SM", "Data", "Models")
    T.LORA = os.path.join(T.MODELS, "Lora")
DUPS = os.path.join(T.MODELS, "_duplicates")


def put(rel, data=b"x" * 100):
    p = os.path.join(T.LORA, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)
    return p


def info(model, base_model, title=None):
    """A Stability Matrix sidecar: the base model is what Organize sorts by (high confidence)."""
    p = os.path.splitext(model)[0] + ".cm-info.json"
    with open(p, "w", encoding="utf-8") as f:
        json.dump({"ModelName": title or os.path.basename(model), "BaseModel": base_model}, f)
    return p


def read(p):
    with open(p, "rb") as f:
        return f.read()


def L(*rel):
    return os.path.join(T.LORA, *rel)


def tree(root=None):
    out = []
    for dp, _dns, fns in os.walk(root or T.LORA):
        out += [os.path.relpath(os.path.join(dp, fn), root or T.LORA).replace("\\", "/") for fn in fns]
    return sorted(out)


class other_drive:
    """Moves into or out of `folder` cross a drive boundary: os.rename refuses them the way it does
    between two drives, so the plugin has to copy."""

    def __init__(self, folder):
        self.folder = os.path.normcase(os.path.abspath(folder)) + os.sep

    def _in(self, p):
        return os.path.normcase(os.path.abspath(p)).startswith(self.folder)

    def __enter__(self):
        self.real = os.rename

        def rename(a, b, *k, **kw):
            if self._in(a) != self._in(b):
                raise OSError(errno.EXDEV, "cross-device link")
            return self.real(a, b, *k, **kw)
        os.rename = rename
        return self

    def __exit__(self, *a):
        os.rename = self.real


class damaged_copies:
    """One byte of every copy arrives wrong (a bad cable, a failing sector): the file on the target drive
    is not the file that was read."""

    @staticmethod
    def flip(p):
        with open(p, "r+b") as f:
            f.seek(os.path.getsize(p) // 2)
            b = f.read(1)
            f.seek(os.path.getsize(p) // 2)
            f.write(bytes([b[0] ^ 0xFF]))

    def __enter__(self):
        self.real = shutil.copystat, shutil.copy2

        def copystat(src, dst, **kw):  # (the checked copy writes a temp name, then gives it the source's times)
            if str(dst).endswith(".smf-copy"):
                self.flip(dst)
            return self.real[0](src, dst, **kw)

        def copy2(src, dst, **kw):  # (a plain copy)
            out = self.real[1](src, dst, **kw)
            self.flip(dst)
            os.utime(dst, (os.path.getatime(src), os.path.getmtime(src)))
            return out
        shutil.copystat, shutil.copy2 = copystat, copy2
        return self

    def __exit__(self, *a):
        shutil.copystat, shutil.copy2 = self.real


def child(smf):
    """Runs in the second process. Never returns: the process dies inside a move."""
    org = smf.organize
    smf.library.build("loras")
    by_name = {e["name"]: e["id"] for e in smf.library._index.values()}
    if CHILD == "kill-run":  # ComfyUI is closed while the second model of a run is about to move
        real, n = org._mv, [0]

        def mv(a, b):
            n[0] += 1
            if n[0] == 3:  # k1 and its sidecar have moved; k2 is next
                os._exit(9)
            return real(a, b)
        org._mv = mv
        org.apply([{"id": by_name["k1.safetensors"], "to_rel": "Pony/k1.safetensors"},
                   {"id": by_name["k2.safetensors"], "to_rel": "Pony/k2.safetensors"}])
    if CHILD == "kill-copy":  # ...or while a model is being copied to another drive
        smf.tiering._CHUNK = 20_000
        real_open = open

        class Dying:
            def __init__(self, f):
                self.f, self.n = f, 0

            def __enter__(self):
                return self

            def __exit__(self, *a):
                self.f.close()

            def write(self, b):
                self.f.write(b)
                self.n += 1
                if self.n == 2:
                    self.f.flush()
                    os._exit(9)

            def flush(self):
                self.f.flush()

            def fileno(self):
                return self.f.fileno()

        def dying_open(p, mode="r", *a, **k):
            f = real_open(p, mode, *a, **k)
            return Dying(f) if "w" in mode and str(p).endswith(".smf-copy") else f
        smf.tiering.open = dying_open

        def dying_copy2(a, b, **k):  # (a plain copy, cut short the same way)
            with real_open(a, "rb") as fi, real_open(b, "wb") as fo:
                fo.write(fi.read(40_000))
                fo.flush()
                os._exit(9)
        shutil.copy2 = dying_copy2
        with other_drive(L("Flux")):
            org.apply([{"id": by_name["crash.safetensors"], "to_rel": "Flux/crash.safetensors"}])
    os._exit(0)


def main():
    if CHILD:
        try:
            child(T.load_smf(*T.fake_install("Organize")))
        finally:
            os._exit(3)  # (never the ordinary exit: that would clear the folders, which are the parent's)
    base, user = T.fake_install("Organize")
    os.makedirs(T.LORA, exist_ok=True)
    S = types.SimpleNamespace()  # the plugin as loaded now; load() again is a restart of ComfyUI

    def load():
        S.smf = T.load_smf(base, user)
        S.org, S.lib, S.cfg, S.hashing = S.smf.organize, S.smf.library, S.smf.config, S.smf.hashing
        S.mv, S.update = S.org._mv, S.cfg.update_json  # (the real ones: some parts put a stand-in in their place)
    load()

    def fresh():
        """Empty model folders and an empty history: every part below starts from here."""
        for d in (T.LORA, DUPS):
            shutil.rmtree(d, ignore_errors=True)
        os.makedirs(T.LORA)
        S.cfg.write_json("organize_log.json", {"runs": []})
        S.org._mv, S.cfg.update_json = S.mv, S.update

    def part(fn):
        """One part of the suite. If it stops with an error, that is one failed check and the next part still runs."""
        fresh()
        try:
            fn()
        except Exception as ex:
            line = next((f.lineno for f in reversed(traceback.extract_tb(ex.__traceback__)) if f.filename == ME), "?")
            check(False, f"{fn.__name__} stopped at line {line}: {type(ex).__name__}: {ex}")

    def fid(name):
        S.lib.build("loras")
        return next(e["id"] for e in S.lib._index.values() if e["name"] == name and os.path.exists(e["path"]))

    def hist():
        return [(r["kind"], r["count"]) for r in S.org.history()]

    def log_runs():
        return S.cfg.read_json("organize_log.json", {"runs": []})["runs"]

    def organize(*pairs):
        """organize(("a.safetensors", "Pony/a.safetensors"), ...) -> the answer of POST /organize/apply"""
        return S.org.apply([{"id": fid(name), "to_rel": to} for name, to in pairs])

    def names(u):
        return sorted(f["name"] for f in u["failed"])

    # ================================================================ what Organize proposes
    def proposes():
        info(put("a_loose.safetensors"), "Pony")
        info(put("Custom/b.safetensors"), "Illustrious")
        info(put("SDXL/c.safetensors"), "Pony")
        info(put("Pony/d.safetensors"), "Pony")
        put("mystery.safetensors")
        info(put("e.safetensors"), "Pony")
        put("Pony/e.safetensors", b"another file with this name")
        put("ponyStyle_by_name_only.safetensors")
        p = S.org.plan(["loras"], "loose")
        moves = {m["name"]: m for m in p["moves"]}
        a = moves["a_loose.safetensors"]
        check(a["to_rel"] == "Pony/a_loose.safetensors" and a["checked"] and a["reason"] == "Loose in root",
              "a loose model goes into its base model's folder, ticked (CivitAI base: high confidence)")
        check("b.safetensors" not in moves and "c.safetensors" not in moves, "loose mode leaves models that are in a subfolder alone")
        check([u["name"] for u in p["unknown"]] == ["mystery.safetensors"], "a model with no evidence is listed as unknown and never proposed")
        check(moves["e.safetensors"]["conflict"] and not moves["e.safetensors"]["checked"], "a name that is taken in the target folder: shown as a conflict, unticked")
        by_name = moves.get("ponyStyle_by_name_only.safetensors")
        check(by_name and by_name["confidence"] == "low" and not by_name["checked"], "a guess from the file name alone starts unticked")
        p = S.org.plan(["loras"], "full")
        moves = {m["name"]: m for m in p["moves"]}
        check(moves["b.safetensors"]["to_rel"] == "Illustrious/Custom/b.safetensors", "full review: a custom folder is kept inside the base model's folder")
        check(moves["c.safetensors"]["to_rel"] == "Pony/c.safetensors" and "SDXL" in moves["c.safetensors"]["reason"],
              "full review: a model in another base model's folder is proposed for its own")
        check("d.safetensors" not in moves and p["already_sorted"] >= 1, "a model that is in its folder already is counted as sorted")
        S.cfg.save({"folder_names": {"Pony": "PDXL"}})
        try:
            check({m["name"]: m for m in S.org.plan(["loras"], "loose")["moves"]}["a_loose.safetensors"]["to_rel"] == "PDXL/a_loose.safetensors",
                  "a folder name set in Settings is used for its base model")
        finally:
            S.cfg.save({"folder_names": {}})
    part(proposes)

    # ================================================================ moving, and the plain Undo
    def moves_and_undo():
        a = put("a_loose.safetensors")
        info(a, "Pony")
        put("a_loose.preview.png", b"png")
        with open(L("a_loose.metadata.json"), "w") as f:
            json.dump({"file_path": a.replace("\\", "/"), "model_name": "A"}, f)
        put("Pony/other.safetensors")
        S.hashing.store(a, "ab" * 32)
        r = organize(("a_loose.safetensors", "Pony/a_loose.safetensors"))
        check(r["moved"] == 1 and r["failed"] == 0 and os.path.isfile(L("Pony", "a_loose.safetensors")) and not os.path.exists(a), "Organize moves the model")
        check(all(os.path.isfile(L("Pony", "a_loose" + s)) and not os.path.exists(L("a_loose" + s)) for s in (".cm-info.json", ".preview.png", ".metadata.json")),
              "...and its preview and metadata files with it")
        check(S.hashing.cached(L("Pony", "a_loose.safetensors")) == "ab" * 32, "the hash on record follows the file")
        check(json.load(open(L("Pony", "a_loose.metadata.json")))["file_path"] == L("Pony", "a_loose.safetensors").replace("\\", "/"),
              "LoRA Manager's metadata names the new place")
        check(hist() == [("organize", 1)] and r["run_id"] == S.org.history()[0]["id"], "the run is in the history")
        u = S.org.undo(r["run_id"])
        check(u["ok"] and u["restored"] == 4 and u["failed"] == [] and os.path.isfile(a) and not os.path.exists(L("Pony", "a_loose.safetensors")),
              "Undo puts the model and its files back")
        check(json.load(open(L("a_loose.metadata.json")))["file_path"] == a.replace("\\", "/") and S.hashing.cached(a) == "ab" * 32,
              "...with LoRA Manager's metadata and the hash on record following again")
        check(hist() == [] and S.org.undo() == {"ok": False, "error": "Nothing to undo"}, "the run leaves the history once it is undone")
        check(os.path.isdir(L("Pony")), "a folder that holds other files stays")

        os.makedirs(L("WasHere"))
        info(put("f1.safetensors"), "Pony")
        info(put("f2.safetensors"), "Pony")
        r = organize(("f1.safetensors", "WasHere/f1.safetensors"), ("f2.safetensors", "New/Deeper/f2.safetensors"))
        check(r["moved"] == 2 and os.path.isfile(L("New", "Deeper", "f2.safetensors")), "two models organized, one into a folder that didn't exist")
        u = S.org.undo(r["run_id"])
        check(u["ok"] and not os.path.exists(L("New")), "Undo removes the folders the run created")
        check(os.path.isdir(L("WasHere")), "...and leaves an empty folder that was there before the run")
    part(moves_and_undo)

    def refuses():
        info(put("e.safetensors"), "Pony")
        put("Pony/e.safetensors", b"another file with this name")
        put("mystery.safetensors")
        before = tree()
        m = fid("mystery.safetensors")
        r = S.org.apply([{"id": fid("e.safetensors"), "to_rel": "Pony/e.safetensors"}, {"id": m, "to_rel": "../outside.safetensors"},
                         {"id": m, "to_rel": "C:/Windows/x.safetensors"}, {"id": "not-an-id", "to_rel": "Pony/x.safetensors"}, "not even a dict"])
        check(r["moved"] == 0 and r["failed"] == 5 and tree() == before and r["run_id"] is None and hist() == [],
              "a taken name, a path out of the model folder, an unknown file: nothing moves and no run is recorded")
        check("already exists" in r["results"][0]["error"] and read(L("Pony", "e.safetensors")) == b"another file with this name", "a model is never moved onto another one")
        check(r["results"][0].get("name") == "e.safetensors", "the answer names the model that wasn't moved")

        # a file of the model can't be moved (in use): the model goes back, nothing is left half-moved
        info(put("lock.safetensors"), "Pony")

        def mv_locked(a, b):
            if a.endswith(".cm-info.json") and "lock" in a:
                raise PermissionError(13, "in use")
            return S.mv(a, b)
        S.org._mv = mv_locked
        r = organize(("lock.safetensors", "Fresh/lock.safetensors"))
        S.org._mv = S.mv
        check(r["moved"] == 0 and "in use" in r["results"][0]["error"] and os.path.isfile(L("lock.safetensors")) and os.path.isfile(L("lock.cm-info.json"))
              and not os.path.exists(L("Fresh", "lock.safetensors")), "a file of the model is in use: the model is put back, both files where they were")
        check(hist() == [] and not os.path.exists(L("Fresh")), "...no run is recorded for it, and the folder made for it is removed again")
    part(refuses)

    # ================================================================ an Undo that can't put a file back
    def undo_keeps_what_it_could_not_undo():
        info(put("u1.safetensors", b"one" * 40), "Pony")
        put("u2.safetensors", b"two" * 40)
        r = organize(("u1.safetensors", "Away/u1.safetensors"), ("u2.safetensors", "Away/u2.safetensors"))
        rid = r["run_id"]
        os.rename(L("Away"), L("Away-unplugged"))  # the drive or folder the files went to isn't there right now
        u = S.org.undo(rid)
        check(u["ok"] is False and u["restored"] == 0 and u["left"] == 3, "the folder the files went to is away: Undo says it put nothing back")
        check(names(u) == ["u1.safetensors", "u2.safetensors"] and all("isn't there" in f["reason"] for f in u["failed"]),
              f"...with the reason for each model ({u['failed'][0]['reason'] if u['failed'] else ''})")
        check(hist() == [("organize", 2)], "...and the run stays in the history")
        os.rename(L("Away-unplugged"), L("Away"))
        u = S.org.undo(rid)
        check(u["ok"] and u["restored"] == 3 and os.path.isfile(L("u1.safetensors")) and os.path.isfile(L("u2.safetensors")) and hist() == [],
              "the folder is back: the same Undo now puts everything back")

        os.makedirs(L("Pony"))
        r = organize(("u1.safetensors", "Pony/u1.safetensors"), ("u2.safetensors", "Pony/u2.safetensors"))
        rid = r["run_id"]
        put("u1.safetensors", b"a newer download that took the old name")
        u = S.org.undo(rid)
        check(not u["ok"] and u["restored"] == 1 and names(u) == ["u1.safetensors"] and os.path.isfile(L("u2.safetensors")),
              f"the old name is taken by another file: that model stays, the other one goes back ({u['restored']} back, not {names(u)})")
        why = next((f["reason"] for f in u["failed"]), "")
        check("another file has its old name" in why and read(L("u1.safetensors")) == b"a newer download that took the old name"
              and read(L("Pony", "u1.safetensors")) == b"one" * 40, "...both files are kept, and the reason says so")
        check(os.path.isfile(L("Pony", "u1.cm-info.json")) and not os.path.exists(L("u1.cm-info.json")), "...the model's metadata file stays beside it, not beside the other file")
        check(hist() == [("organize", 1)], "the run stays in the history with what is left of it")
        os.remove(L("u1.safetensors"))
        u = S.org.undo(rid)
        check(u["ok"] and read(L("u1.safetensors")) == b"one" * 40 and os.path.isfile(L("u1.cm-info.json")) and hist() == [], "the name is free again: Undo finishes the run")

        r = organize(("u2.safetensors", "Pony/u2.safetensors"))

        def mv_in_use(a, b):
            raise PermissionError(13, "Permission denied")
        S.org._mv = mv_in_use
        u = S.org.undo(r["run_id"])
        S.org._mv = S.mv
        check(not u["ok"] and u["failed"] == [{"name": "u2.safetensors", "reason": "in use by ComfyUI or another app"}] and hist() == [("organize", 1)],
              "a file that is in use: left where it is, said in plain words, the run kept")
        shutil.copy2(L("Pony", "u2.safetensors"), L("u2.safetensors"))
        u = S.org.undo(r["run_id"])
        check(u["ok"] and u["restored"] == 1 and os.path.isfile(L("u2.safetensors")) and not os.path.exists(L("Pony", "u2.safetensors")) and hist() == [],
              "the same file is at its old place as well: only the run's copy is removed")
        r = organize(("u2.safetensors", "Pony/u2.safetensors"))
        os.rename(L("Pony", "u2.safetensors"), L("u2.safetensors"))
        u = S.org.undo(r["run_id"])
        check(u["ok"] and u["restored"] == 0 and u["failed"] == [] and hist() == [], "a file that is plainly back already: nothing to do, the run leaves the history")
        r = organize(("u1.safetensors", "Pony/u1.safetensors"))
        os.remove(L("Pony", "u1.safetensors"))
        os.remove(L("Pony", "u1.cm-info.json"))
        u = S.org.undo(r["run_id"])
        check(not u["ok"] and names(u) == ["u1.safetensors"] and "isn't where this run put it" in u["failed"][0]["reason"] and hist() == [("organize", 1)],
              "the moved model was deleted since: said so, not counted as put back (its metadata file, gone too, isn't listed)")
    part(undo_keeps_what_it_could_not_undo)

    def undo_of_older_runs_and_junctions():
        # a run logged by an older version (no list of the folders it made)
        info(put("old1.safetensors"), "Pony")
        os.makedirs(L("OldRun", "Sub"))
        os.rename(L("old1.safetensors"), L("OldRun", "Sub", "old1.safetensors"))
        os.rename(L("old1.cm-info.json"), L("OldRun", "Sub", "old1.cm-info.json"))
        S.cfg.write_json("organize_log.json", {"runs": [{"id": "old0000001", "kind": "organize", "time": time.time() - 60, "moves": [
            {"src": L("old1.safetensors"), "dst": L("OldRun", "Sub", "old1.safetensors")},
            {"src": L("old1.cm-info.json"), "dst": L("OldRun", "Sub", "old1.cm-info.json")}]}]})
        check(hist() == [("organize", 1)], "a run from an older version is listed")
        u = S.org.undo("old0000001")
        check(u["ok"] and os.path.isfile(L("old1.safetensors")) and not os.path.exists(L("OldRun")) and os.path.isdir(T.LORA), "...and undone as before, its emptied folders removed")

        # a folder that is a junction is never removed (Undo used to remove it once it was empty)
        try:
            import _winapi
            target = os.path.join(T.ROOT, "elsewhere", "BigDrive")
            os.makedirs(target, exist_ok=True)
            link = L("Linked")
            _winapi.CreateJunction(target, link)
        except Exception as ex:
            print("SKIP the junction checks:", ex)
            return
        try:
            info(put("j1.safetensors"), "Pony")
            r = organize(("j1.safetensors", "Linked/j1.safetensors"))
            u = S.org.undo(r["run_id"])
            check(r["moved"] == 1 and u["ok"] and os.path.isfile(L("j1.safetensors")) and os.path.lexists(link) and os.path.isdir(target),
                  "Undo after organizing into a folder that is a junction: the junction stays")
            os.makedirs(link, exist_ok=True)
            os.rename(L("j1.safetensors"), os.path.join(link, "j1.safetensors"))
            os.rename(L("j1.cm-info.json"), os.path.join(link, "j1.cm-info.json"))
            S.cfg.write_json("organize_log.json", {"runs": [{"id": "old0000002", "kind": "organize", "time": time.time(), "moves": [
                {"src": L("j1.safetensors"), "dst": os.path.join(link, "j1.safetensors")},
                {"src": L("j1.cm-info.json"), "dst": os.path.join(link, "j1.cm-info.json")}]}]})
            u = S.org.undo("old0000002")
            check(u["ok"] and os.path.lexists(link) and os.path.isfile(L("j1.safetensors")), "...also for a run logged by an older version")
        finally:
            if os.path.lexists(link):
                os.rmdir(link)  # (the junction only)
    part(undo_of_older_runs_and_junctions)

    # ================================================================ the history is written before the first move
    def history_comes_first():
        info(put("w1.safetensors"), "Pony")
        put("w2.safetensors")
        os.makedirs(L("Pony"))
        info(put("w3.safetensors"), "Pony")
        put("Pony/w3.safetensors", b"its name is taken: this one won't move")
        seen, writes = [], [0]

        def mv_spy(a, b):
            seen.append([(m["src"], m["dst"]) for r_ in log_runs() if r_.get("running") for m in r_["moves"]])
            return S.mv(a, b)

        def counting(name, default, fn):
            writes[0] += name == "organize_log.json"
            return S.update(name, default, fn)
        S.org._mv, S.cfg.update_json = mv_spy, counting
        r = organize(("w1.safetensors", "Pony/w1.safetensors"), ("w3.safetensors", "Pony/w3.safetensors"), ("w2.safetensors", "Pony/w2.safetensors"))
        S.org._mv, S.cfg.update_json = S.mv, S.update
        want = {(L("w1.safetensors"), L("Pony", "w1.safetensors")), (L("w1.cm-info.json"), L("Pony", "w1.cm-info.json")), (L("w2.safetensors"), L("Pony", "w2.safetensors"))}
        check(len(seen) == 3 and set(seen[0]) == want, "before the first file of a run moves, the run is in the history with every file that is going to move")
        check([x["ok"] for x in r["results"]] == [True, False, True] and r["results"][1].get("name") == "w3.safetensors", "the answers come in the order asked for")
        check(writes[0] == 2, f"the history is written twice for a run, however many models it moves ({writes[0]} times)")
        run = log_runs()[-1]
        check(not run.get("running") and len(run["moves"]) == 3 and run.get("made") == [] and r["run_id"] == run["id"]
              and S.org.history()[0].get("unfinished") is False, "a finished run holds exactly what moved, and isn't marked as cut short")
        S.org.undo(r["run_id"])
        # two models sent to one name: the first gets it
        put("Sub/w2.safetensors", b"another w2")
        lib_ids = {e["rel"]: e["id"] for e in S.lib.build("loras")}
        r = S.org.apply([{"id": lib_ids["w2.safetensors"], "to_rel": "Pony/w2.safetensors"}, {"id": lib_ids["Sub/w2.safetensors"], "to_rel": "Pony/w2.safetensors"}])
        check([x["ok"] for x in r["results"]] == [True, False] and read(L("Pony", "w2.safetensors")) == b"x" * 100 and read(L("Sub", "w2.safetensors")) == b"another w2"
              and len(log_runs()[-1]["moves"]) == 1, "two models sent to the same name in one run: the first gets it, the second stays and isn't in the run")
        S.org.undo(r["run_id"])

        def no_update(name, default, fn):
            if name == "organize_log.json":
                raise PermissionError(13, "the data folder can't be written right now")
            return S.update(name, default, fn)
        S.cfg.update_json = no_update
        before = tree()
        r = organize(("w1.safetensors", "Pony/w1.safetensors"))
        S.cfg.update_json = S.update
        check(r["moved"] == 0 and tree() == before and "undo history can't be written" in r["results"][0].get("error", ""),
              "the history can't be written: nothing is moved, and the answer says why (a move without an Undo never happens)")
    part(history_comes_first)

    def comfyui_closed_during_a_run():
        info(put("k1.safetensors", b"k1" * 50), "Pony")
        info(put("k2.safetensors", b"k2" * 50), "Pony")
        os.makedirs(L("Pony"))
        c = subprocess.run([sys.executable, ME, "kill-run", T.ROOT], capture_output=True, text=True, timeout=120)
        load()  # the restart
        check(c.returncode == 9 and os.path.isfile(L("Pony", "k1.safetensors")) and os.path.isfile(L("k2.safetensors")) and not os.path.exists(L("Pony", "k2.safetensors")),
              f"the process died with one model moved and the next not yet (exit {c.returncode} {c.stderr.strip()[-200:]})")
        h = S.org.history()
        check(len(h) == 1 and h[0].get("unfinished") and h[0]["kind"] == "organize", "after the restart the cut-short run is in the history, marked as cut short")
        u = S.org.undo(h[0]["id"])
        check(u["ok"] and u["restored"] == 2 and u["failed"] == [] and os.path.isfile(L("k1.safetensors")) and os.path.isfile(L("k1.cm-info.json"))
              and read(L("k2.safetensors")) == b"k2" * 50, "Undo puts back what had moved; the model that never moved is left alone and isn't a failure")
        check(hist() == [] and not os.path.exists(L("Pony", "k1.safetensors")), "...and the run leaves the history")
    part(comfyui_closed_during_a_run)

    # ================================================================ a move between drives
    def between_drives():
        data = os.urandom(100_000)
        sha = hashlib.sha256(data).hexdigest()
        info(put("x1.safetensors", data), "Flux")
        put("x1.preview.png", b"png")
        with other_drive(L("Flux")):
            r = organize(("x1.safetensors", "Flux/x1.safetensors"))
        check(r["moved"] == 1 and read(L("Flux", "x1.safetensors")) == data and not os.path.exists(L("x1.safetensors"))
              and os.path.isfile(L("Flux", "x1.preview.png")) and not os.path.exists(L("x1.preview.png")), "a move to another drive: copied, and the source removed")
        check(S.hashing.cached(L("Flux", "x1.safetensors")) == sha, "...the hash on record is the one read back from the copy")
        check(not [p for p in tree() if p.endswith(".smf-copy")], "...no temp file left")
        with other_drive(L("Flux")), damaged_copies():
            u = S.org.undo(r["run_id"])
        check(not u["ok"] and u["restored"] == 0 and any("verification failed" in f["reason"] for f in u["failed"]),
              f"Undo across drives with a copy that arrives damaged: refused ({u['failed'][0]['reason'] if u['failed'] else u})")
        check(read(L("Flux", "x1.safetensors")) == data and not os.path.exists(L("x1.safetensors")), "...the good file stays where it was and nothing is under the model's old name")
        check(S.hashing.cached(L("x1.safetensors")) is None and hist() == [("organize", 1)], "...no hash vouches for a damaged file, and the run stays in the history")
        with other_drive(L("Flux")):
            u = S.org.undo(r["run_id"])
        check(u["ok"] and read(L("x1.safetensors")) == data and not os.path.exists(L("Flux")) and S.hashing.cached(L("x1.safetensors")) == sha,
              "with a sound copy the same Undo puts it back, checked, and removes the folder the run made")
        with other_drive(L("Flux")), damaged_copies():
            r = organize(("x1.safetensors", "Flux/x1.safetensors"))
        check(r["moved"] == 0 and "verification failed" in r["results"][0]["error"] and read(L("x1.safetensors")) == data
              and not os.path.exists(L("Flux", "x1.safetensors")) and not [p for p in tree() if p.endswith(".smf-copy")],
              "Organize across drives with a damaged copy: refused, the source kept, nothing left at the target")
        check(hist() == [], "...and no run recorded")
        real_free = S.smf.tiering.free_bytes
        S.smf.tiering.free_bytes = lambda path: 50_000
        before = tree()
        try:
            with other_drive(L("Flux")):
                r = organize(("x1.safetensors", "Flux/x1.safetensors"))
        finally:
            S.smf.tiering.free_bytes = real_free
        check(r["moved"] == 0 and "Not enough room" in r["results"][0]["error"] and tree() == before, "the other drive hasn't the room: said before anything is copied")
    part(between_drives)

    def comfyui_closed_during_a_copy():
        crash = os.urandom(100_000)
        info(put("crash.safetensors", crash), "Flux")
        c = subprocess.run([sys.executable, ME, "kill-copy", T.ROOT], capture_output=True, text=True, timeout=120)
        load()
        part_file = L("Flux", "crash.safetensors.smf-copy")
        check(c.returncode == 9 and read(L("crash.safetensors")) == crash, f"the process died half-way through the copy; the source is whole (exit {c.returncode} {c.stderr.strip()[-200:]})")
        check(not os.path.exists(L("Flux", "crash.safetensors")) and os.path.isfile(part_file) and os.path.getsize(part_file) < len(crash),
              "no cut-short file sits under the model's name on the other drive: what was written has a temp name")
        check(sorted(e["rel"] for e in S.lib.build("loras") if e["name"] == "crash.safetensors") == ["crash.safetensors"], "the Library lists the model once")
        h = S.org.history()
        u = S.org.undo(h[0]["id"]) if h else {}
        check(len(h) == 1 and h[0].get("unfinished") and u.get("ok") and u["restored"] == 0 and u["failed"] == [] and hist() == [],
              "the cut-short run can be undone: there is nothing to put back, and it leaves the history")
        check(not os.path.exists(part_file) and not os.path.exists(L("Flux")), "...Undo removes what the cut-short copy left, and the folder the run made for it")
        with other_drive(L("Flux")):
            r = organize(("crash.safetensors", "Flux/crash.safetensors"))
        check(r["moved"] == 1 and read(L("Flux", "crash.safetensors")) == crash and not os.path.exists(part_file), "the move can be made again")
    part(comfyui_closed_during_a_copy)

    # ================================================================ duplicates
    blob, other, third = os.urandom(1024 * 1024 + 7), os.urandom(1024 * 1024 + 7), os.urandom(1024 * 1024 + 99)

    ages = iter(range(10_000, 0, -1000))

    def copies():
        files = [put("A/model.safetensors", blob), put("B/model_copy.safetensors", blob), put("C/same_size_other_bytes.safetensors", other),
                 put("A/tiny.safetensors", b"z" * 5000), put("B/tiny_copy.safetensors", b"z" * 5000)]
        files += [put(f"{n}/three.safetensors", third) for n in ("T1", "T2", "T3")]
        info(files[0], "Pony", "The model")
        age = next(ages)  # (each part's files have a time of their own: a hash on record from the part before is never taken for theirs)
        for p in files:
            os.utime(p, (time.time() - age, time.time() - age))

    def scan():
        async def go():
            await S.org.find_duplicates(["loras"])
            while S.org.dup_status()["status"] == "running":
                await asyncio.sleep(0.05)
            return S.org.dup_status()
        return asyncio.run(go())

    def group(st, name):
        """-> (the scan's kept copy, its duplicates): Library ids"""
        g = next(g for g in st["groups"] if name in [g["keep"]["name"]] + [x["name"] for x in g["duplicates"]])
        return g["keep"]["id"], [x["id"] for x in g["duplicates"]]

    def path(i):
        return S.lib.get(i)["path"]

    def rewrite(p, data, age):
        with open(p, "wb") as f:
            f.write(data)
        os.utime(p, (time.time() - age, time.time() - age))  # (a time of its own: never taken for the file that was hashed)

    def duplicates_found_and_moved():
        copies()
        st = scan()
        keep, dups = group(st, "model.safetensors")
        check(len(st["groups"]) == 2 and S.lib.get(keep)["rel"] == "A/model.safetensors" and [S.lib.get(i)["rel"] for i in dups] == ["B/model_copy.safetensors"],
              "the scan groups byte-identical files; same size with other bytes, and small files, are not duplicates")
        check(st.get("scan") and scan().get("scan") != st["scan"], "each scan has its own id (the browser drops its choices when it changes)")
        keep, dups = group(scan(), "model.safetensors")
        r = S.org.quarantine(dups)
        check(r["moved"] == 1 and r["failed"] == 0 and tree(DUPS) == ["loras/B/model_copy.safetensors"] and os.path.isfile(L("A", "model.safetensors"))
              and r["quarantine"] == os.path.join(DUPS, "loras"), "a duplicate moves to _duplicates; the kept copy stays")
        check(hist() == [("duplicates", 1)], "...as a run in the history")
        u = S.org.undo(r["run_id"])
        check(u["ok"] and os.path.isfile(L("B", "model_copy.safetensors")) and tree(DUPS) == [], "...and Undo brings it back")
        # _duplicates on another drive than the model folder
        keep, dups = group(scan(), "model.safetensors")
        with other_drive(DUPS):
            r = S.org.quarantine(dups)
        moved_to = os.path.join(DUPS, "loras", "B", "model_copy.safetensors")
        check(r["moved"] == 1 and read(moved_to) == blob and not os.path.exists(L("B", "model_copy.safetensors")), "to a _duplicates folder on another drive: copied, checked, the source removed")
        with other_drive(DUPS), damaged_copies():
            u = S.org.undo(r["run_id"])
        check(not u["ok"] and read(moved_to) == blob and not os.path.exists(L("B", "model_copy.safetensors")) and hist() == [("duplicates", 1)],
              "...Undo with a copy that arrives damaged: refused, the file in _duplicates kept, the run kept")
        with other_drive(DUPS):
            u = S.org.undo(r["run_id"])
        check(u["ok"] and read(L("B", "model_copy.safetensors")) == blob and tree(DUPS) == [], "...and with a sound copy it comes back")
    part(duplicates_found_and_moved)

    def duplicates_the_server_refuses():
        copies()
        st = scan()
        keep, dups = group(st, "model.safetensors")
        dup = dups[0]
        lone = fid("same_size_other_bytes.safetensors")
        r = S.org.quarantine([lone, "nonsense", 7])
        check(r["moved"] == 0 and r["run_id"] is None and "Not in the last duplicate scan" in r["results"][0]["error"]
              and os.path.isfile(L("C", "same_size_other_bytes.safetensors")), "a file that isn't in a scanned group is never moved, whatever the request says")
        r = S.org.quarantine([keep, dup])
        check(r["moved"] == 0 and r["failed"] == 2 and all("no other copy" in x["error"] for x in r["results"]) and tree(DUPS) == []
              and os.path.isfile(L("A", "model.safetensors")) and os.path.isfile(L("B", "model_copy.safetensors")),
              "every copy of a model in one request: nothing is moved, and the answer says a copy has to stay")
        check(r["results"][0].get("name") == "model.safetensors" and hist() == [], "...the answer names the files, and no run is recorded")
        k3, d3 = group(st, "three.safetensors")
        r = S.org.quarantine([k3] + d3)
        check(r["moved"] == 0 and len([p for p in tree() if p.endswith("three.safetensors")]) == 3, "the same for a group of three")

        # the kept copy went away after the scan
        keep_path, dup_path = path(keep), path(dup)
        os.rename(keep_path, keep_path + ".away")
        r = S.org.quarantine([dup])
        check(r["moved"] == 0 and "no other copy" in r["results"][0]["error"] and os.path.isfile(dup_path) and tree(DUPS) == [],
              "the copy to keep was deleted after the scan: its duplicate is the last copy and is NOT moved")
        os.rename(keep_path + ".away", keep_path)
        rewrite(keep_path, other, 300)  # ...or replaced by other bytes under the same name
        r = S.org.quarantine([dup])
        check(r["moved"] == 0 and os.path.isfile(dup_path), "the copy to keep was changed after the scan: its duplicate is NOT moved")
        rewrite(keep_path, blob, 400)
        keep, dups = group(scan(), "model.safetensors")
        dup_path = path(dups[0])
        rewrite(dup_path, other, 500)
        r = S.org.quarantine(dups)
        check(r["moved"] == 0 and "since the scan" in r["results"][0]["error"] and os.path.isfile(dup_path), "a file that changed after the scan is no duplicate any more: NOT moved")
    part(duplicates_the_server_refuses)

    def duplicates_keep_this_one_instead():
        copies()
        st = scan()
        keep, dups = group(st, "model.safetensors")
        dup = dups[0]
        # the browser sends the copy the user chose to keep
        r = S.org.quarantine([keep, dup], [dup])
        by = {x["id"]: x for x in r["results"]}
        check(r["moved"] == 1 and by[keep]["ok"] and "chose to keep" in by[dup]["error"] and os.path.isfile(L("B", "model_copy.safetensors"))
              and not os.path.exists(L("A", "model.safetensors")), "with the copy to keep named in the request, that copy stays and the scan's own choice moves")
        check(tree(DUPS) == ["loras/A/model.cm-info.json", "loras/A/model.safetensors"], "...with its metadata file")
        S.org.undo(r["run_id"])
        k3, d3 = group(st, "three.safetensors")
        at = {i: path(i) for i in [k3] + d3}
        r = S.org.quarantine([k3] + d3, [d3[1]])
        check(r["moved"] == 2 and [i for i in at if os.path.isfile(at[i])] == [d3[1]], "a group of three with the copy to keep named: the other two move")
        S.org.undo(r["run_id"])
        # hard links go by the user's choice too
        r = S.org.hardlink([dup], [dup])
        check(r["linked"] == 0 and r["failed"] == 1 and os.stat(path(keep)).st_ino != os.stat(path(dup)).st_ino, "hard links: the copy the user chose to keep is never the one replaced")
        r = S.org.hardlink([keep], [dup])
        s1, s2 = os.stat(path(keep)), os.stat(path(dup))
        check(r["linked"] == 1 and s1.st_ino == s2.st_ino and s1.st_ino != 0 and read(path(keep)) == blob,
              f"hard links after \"Keep this one instead\": the scan's own choice becomes a link to the chosen copy ({r['results'][0].get('error', 'linked')})")
    part(duplicates_keep_this_one_instead)

    def duplicates_through_the_routes():
        copies()
        st = scan()
        k3, d3 = group(st, "three.safetensors")
        all3 = [k3] + d3

        async def http():
            from aiohttp import web
            from aiohttp.test_utils import TestClient, TestServer
            rt = web.RouteTableDef()
            S.smf.routes.organize_routes.register(rt)
            app = web.Application()
            app.add_routes(rt)
            async with TestClient(TestServer(app)) as cl:
                P = S.smf.routes.P
                a1 = await (await cl.post(P + "/duplicates/quarantine", json={"ids": all3})).json()
                a2 = await (await cl.post(P + "/duplicates/quarantine", json={"ids": all3, "keep": [all3[1]]})).json()
                a3 = await (await cl.post(P + "/organize/undo", json={"run_id": a2["run_id"]})).json()
                a4 = await (await cl.get(P + "/duplicates")).json()
                a5 = await (await cl.get(P + "/organize/history")).json()
                return a1, a2, a3, a4, a5
        a1, a2, a3, a4, a5 = asyncio.run(http())
        check(a1["moved"] == 0 and a1["failed"] == 3, "POST /duplicates/quarantine with every copy of a model: refused, nothing moved")
        check(a2["moved"] == 2 and a2["failed"] == 1 and a3["ok"] and a3["restored"] == 2 and a3["failed"] == [], "...with keep: the others move, and POST /organize/undo brings them back")
        check(a4.get("scan") == st.get("scan") and a4["scan"], "GET /duplicates gives the scan's id")
        check(a5 == {"runs": []}, "GET /organize/history is empty again")
    part(duplicates_through_the_routes)

    S.hashing.flush()
    print("\nFAILED: %d" % check.failed if check.failed else "\nALL PASSED")
    shutil.rmtree(T.ROOT, ignore_errors=True)
    sys.exit(1 if check.failed else 0)


if __name__ == "__main__":
    main()
