"""The ways a file could be lost up to 1.30.9: the only file of its kind must still be there afterwards."""
import asyncio
import functools
import hashlib
import importlib
import json
import os
import shutil
import sys
import tempfile
import time
import traceback

import test_archive as TA
import test_organize as TO
import test_shared as T
import test_tiering as TT

check = T.check
WIN = sys.platform == "win32"


def put(p, data, mtime=None):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)
    if mtime:
        os.utime(p, (mtime, mtime))
    return p


def read(p):
    try:
        with open(p, "rb") as f:
            return f.read()
    except OSError:
        return None


def link(target, at):
    if WIN:
        import _winapi
        _winapi.CreateJunction(target, at)
    else:
        os.symlink(target, at)


def places(data, *roots):
    """Every real place these bytes are at."""
    out = set()
    for r in roots:
        for dp, _d, fns in os.walk(r, followlinks=True):
            out |= {os.path.realpath(os.path.join(dp, fn)) for fn in fns if read(os.path.join(dp, fn)) == data}
    return sorted(out)


def new(name):
    """A folder of its own for one part, with a models folder in it."""
    d = tempfile.mkdtemp(prefix=name + "_", dir=T.ROOT)
    os.makedirs(os.path.join(d, "loras"))
    return d, os.path.join(d, "loras")


def load(name, roots, **cfg):
    smf = T.load_smf(*T.fake_install(name))
    TT.install_folder_paths(roots)
    smf.config.save(dict({"write_sm_metadata": False, "download_previews": False}, **cfg))
    smf.tiering.reset_cache()
    smf.fastcache.reset()
    return smf


def job(start, *a):
    status = sys.modules[start.__module__].job_status

    async def go():
        await start(*a)
        while status()["status"] == "running":
            await asyncio.sleep(0.02)
        return status()
    return asyncio.run(go())


def fast_on(smf, nv):
    fc = smf.fastcache
    fc._device = lambda p: "nvme" if p and os.path.abspath(p).startswith(nv) else "usb"
    return fc


def states(fc):
    return {e["key"]: e["state"] for e in fc.status()["entries"]}


def carried_along(h, p, sha):
    """The hash a version before 1.30.10 left on a file that had been written over: as if just read."""
    h.store(p, sha)
    h._get_cache()[h._key(p)].pop("read", None)


def scan(o, sections):
    async def go():
        await o.find_duplicates(sections)
        while o.dup_status()["status"] == "running":
            await asyncio.sleep(0.02)
        return o.dup_status()
    return asyncio.run(go())


def error(j):
    return j["results"][0].get("error") or ""


# ---------------------------------------------------------------- one file under two names
def folders_that_became_links():
    d, L = new("links")
    hdd = os.path.join(d, "hdd")
    os.makedirs(hdd)
    A, C, E = os.urandom(5000), os.urandom(6000), os.urandom(7000)
    put(os.path.join(L, "il", "a.safetensors"), A)
    put(os.path.join(L, "Old", "c.safetensors"), C)
    put(os.path.join(L, "Two", "e.safetensors"), E)
    smf = load("LINKS", {"loras": [L]}, archive_dir=hdd, archive_sections=["loras"])
    o, t = smf.organize, smf.tiering
    ids = {e["name"]: e["id"] for e in smf.library.build("loras")}
    r = o.apply([{"id": ids["a.safetensors"], "to_rel": "Illustrious/a.safetensors"}])
    shutil.rmtree(os.path.join(L, "il"), ignore_errors=True)
    link(os.path.join(L, "Illustrious"), os.path.join(L, "il"))
    u = o.undo(r["run_id"])
    check(places(A, L) and not u["ok"] and "link" in u["failed"][0]["reason"],
          f"Undo, with the old folder a link to the new one, leaves the only file ({u['failed']})")

    job(t.start_job, "archive", [ids["c.safetensors"], ids["e.safetensors"]])
    arch = {e["name"]: e for e in smf.library.build("loras") if t.is_archived(e["path"])}
    check(len(arch) == 2, "two models archived")
    shutil.rmtree(os.path.join(L, "Old"), ignore_errors=True)
    link(os.path.join(hdd, "loras", "Old"), os.path.join(L, "Old"))
    smf.config.update_json(t._USAGE, {"last_used": {}, "first_seen": {}, "cleanup": []},
                           lambda u: u.__setitem__("cleanup", [arch["c.safetensors"]["path"]]))
    check(any("c.safetensors" in p for p in t._usage()["cleanup"]), "its archive file is listed to be removed at start-up")
    t.retry_cleanup()
    check(places(C, L, hdd), "the start-up tidy leaves the only file when its folder is a link to the archive")
    j = job(t.start_job, "restore", [arch["c.safetensors"]["id"]])
    check(places(C, L, hdd), f"and so does Bring back ({error(j)})")

    a, b = put(os.path.join(d, "x", "1.bin"), A), os.path.join(d, "x", "2.bin")
    os.link(a, b)
    link(os.path.join(d, "x"), os.path.join(d, "y"))
    one = smf.paths.one_file
    check(one(a, os.path.join(d, "y", "1.bin")) and one(a, a) and not one(a, b) and not one(a, os.path.join(d, "none")),
          "one file under two names is told from two hard links, and from a file that isn't there")


def duplicates_that_are_one_file():
    d, L = new("dups")
    A = os.urandom(1_200_000)
    ck, dm = os.path.join(d, "checkpoints"), os.path.join(d, "dm")
    put(os.path.join(ck, "flux.safetensors"), A)
    link(ck, dm)
    for how, second in (("a link", dm), ("the same folder", ck)):
        smf = load("DUPS", {"loras": [L], "checkpoints": [ck], "diffusion_models": [second]})
        o = smf.organize

        st = scan(o, ["checkpoints", "diffusion_models"])
        check(st["status"] == "done" and st["groups"] == [], f"two model types that lead to one file through {how}: no duplicate ({st['groups']})")
        copy = put(os.path.join(ck, "copy.safetensors"), A)
        check(len(scan(o, ["checkpoints", "diffusion_models"])["groups"]) == 1, "a real second copy is still found")
        os.remove(copy)


# ---------------------------------------------------------------- a hash that isn't the file's
def trained_again():
    d, L = new("again")
    nv, hdd = os.path.join(d, "nvme"), os.path.join(d, "hdd")
    os.makedirs(nv), os.makedirs(hdd)
    V1, V2 = os.urandom(1_200_000), os.urandom(1_200_000)
    sha1 = hashlib.sha256(V1).hexdigest()
    p = put(os.path.join(L, "me.safetensors"), V1, time.time() - 5 * 86400)
    smf = load("AGAIN", {"loras": [L]}, fast_dir=os.path.join(nv, "cache"), fast_keep_free_gb=0, archive_dir=hdd, archive_sections=["loras"])
    fc, o, h = fast_on(smf, nv), smf.organize, smf.hashing
    check(job(fc.start, "add", [{"folder": "loras", "name": "me.safetensors"}])["ok"] == 1, "v1 copied to the fast drive")
    put(p, V2)  # trained again: the same name and size
    e = smf.library.build("loras")[0]
    o.apply([{"id": e["id"], "to_rel": "Illustrious/me.safetensors"}])
    q = os.path.join(L, "Illustrious", "me.safetensors")
    check(read(q) == V2 and h.cached_strict(q) is None and h.cached(q) is None, "Organize doesn't take v1's SHA256 along to v2")
    fc.status()
    check(places(V1, nv), "opening Storage leaves v1, the only one, on the fast drive")

    carried_along(h, q, sha1)
    check(states(fc) == {"loras/me.safetensors": "orphan"} and places(V1, nv), f"nor does a wrong hash an older version left take it ({states(fc)})")


def hashes_an_older_version_left():
    d, L = new("older")
    nv, hdd = os.path.join(d, "nvme"), os.path.join(d, "hdd")
    os.makedirs(nv), os.makedirs(hdd)
    MB = 1024 * 1024
    V1 = os.urandom(14 * MB)  # (compared at the start, middle and end only, these two are the same)
    V2 = V1[:4 * MB + 1000] + os.urandom(1000) + V1[4 * MB + 2000:]
    sha1 = hashlib.sha256(V1).hexdigest()
    old, p = (os.path.join(L, n) for n in ("m.safetensors", os.path.join("SDXL", "m.safetensors")))
    put(old, V1)
    smf = load("OLDER", {"loras": [L]}, fast_dir=os.path.join(nv, "cache"), fast_keep_free_gb=0, archive_dir=hdd, archive_sections=["loras"])
    fc, o, h, t = fast_on(smf, nv), smf.organize, smf.hashing, smf.tiering
    job(fc.start, "add", [{"folder": "loras", "name": "m.safetensors"}])
    os.remove(old)
    put(p, V2)
    carried_along(h, p, sha1)
    fc.sweep()
    check(places(V1, nv) and h.cached_strict(p) == hashlib.sha256(V2).hexdigest(), "the start-up tidy reads the other file before a copy goes, and puts its hash right")
    carried_along(h, p, sha1)
    j = job(fc.start, "remove", ["loras/m.safetensors"])
    check(places(V1, nv), f"Take off as well ({error(j)})")
    keep = put(os.path.join(L, "keep.safetensors"), V1)
    carried_along(h, p, sha1)
    check(scan(o, ["loras"])["groups"] == [], "a duplicate scan doesn't take such a hash for the file's")
    carried_along(h, p, sha1)
    j = job(fc.start, "add", [{"folder": "loras", "name": os.path.join("SDXL", "m.safetensors")}])
    check(not error(j), f"it can be copied to the fast drive ({error(j)})")
    carried_along(h, p, sha1)
    ids = {e["rel"]: e["id"] for e in smf.library.build("loras")}
    j = job(t.start_job, "archive", [ids["SDXL/m.safetensors"]])
    check(j["ok"] == 1 and places(V2, hdd), f"and archived ({error(j)})")
    arch = put(os.path.join(hdd, "loras", "keep.safetensors"), V1)
    same, read, real = [], [], h._sha256_sync
    h._sha256_sync = lambda x, *a: (read.append(x), real(x, *a))[1]
    for _ in range(3):
        same.append(t._same(arch, keep))
    h._sha256_sync = real
    check(all(same) and len(read) <= 2, f"a model waiting to be tidied away is read once, not at every look ({len(read)})")


def tidy_while_undoing():
    d, L = new("tidy")
    hdd = os.path.join(d, "hdd")
    os.makedirs(hdd)
    A = os.urandom(300_000)
    put(os.path.join(L, "m.safetensors"), A)
    smf = load("TIDY", {"loras": [L]}, archive_dir=hdd, archive_sections=["loras"])
    t, o, h, real = smf.tiering, smf.organize, smf.hashing, os.remove
    one = lambda: smf.library.build("loras")[0]
    job(t.start_job, "archive", [one()["id"]])
    p = one()["path"]

    def in_use(q, *a, **k):  # ComfyUI has the archive copy open
        if os.path.normcase(str(q)) == os.path.normcase(p):
            raise PermissionError(13, "in use", q)
        return real(q, *a, **k)

    def back_in_use():
        os.remove = in_use
        job(t.start_job, "restore", [one()["id"]])
        os.remove = real
        for q in (p, os.path.join(L, "m.safetensors")):  # (as after an update: nothing on record to go by)
            h._get_cache().pop(h._key(q), None)
    back_in_use()
    sync, tsha, reads = h._sha256_sync, t._sha256, []

    def last(fn):  # Undo comes when both have been read, and before one is deleted
        def go(q, *a):
            out = fn(q, *a)
            reads.append(q)
            if len(reads) == 2:
                o.undo()
            return out
        return go
    h._sha256_sync, t._sha256 = last(sync), last(tsha)
    t.retry_cleanup()
    h._sha256_sync, t._sha256 = sync, tsha
    check(len(reads) >= 2 and places(A, L, hdd), "Undo while the start-up tidy compares the two copies: one stays")

    back_in_use()
    smf.busy.begin("Organizing")
    n = t.retry_cleanup()
    smf.busy.end("Organizing")
    check(n == 0 and len(places(A, L, hdd)) == 2 and t._usage()["cleanup"] == [p], "while files are being moved it waits, and keeps the copy on its list")
    seen = []

    def watch(q, *a, **k):
        if os.path.normcase(str(q)) == os.path.normcase(p):
            seen.append(smf.busy.current())
        return real(q, *a, **k)
    os.remove = watch
    n = t.retry_cleanup()
    os.remove = real
    check(n == 1 and seen and seen[0] and smf.busy.current() is None and places(A, L, hdd) == [os.path.realpath(os.path.join(L, "m.safetensors"))],
          f"and tidies later, under the lock, which it gives back ({n}, {seen})")


def drives_without_file_numbers():
    d, L = new("numbers")
    a, b = put(os.path.join(L, "a.bin"), b"x" * 50), put(os.path.join(L, "b.bin"), b"x" * 50)
    smf = load("NUMBERS", {"loras": [L]})
    real = os.stat, os.path.realpath
    row = lambda m: type("st", (), {"st_ino": 0, "st_dev": 1, "st_nlink": 1, "st_size": 50, "st_mtime": m})()
    times = {a: 5.0, b: 5.0}
    try:
        os.stat = lambda p, *x, **k: row(times[p]) if p in times else real[0](p, *x, **k)
        os.path.realpath = lambda p, *x, **k: ("Y:" if p == b else "X:") + "\\m.bin" if p in times else real[1](p, *x, **k)
        same = smf.paths.one_file(a, b)
        times[b] = 9.0
        other = smf.paths.one_file(a, b)
    finally:
        os.stat, os.path.realpath = real
    if os.name == "nt":
        check(same and not other, "two addresses of a drive that doesn't number its files: taken for one file when size and time agree")


def duplicates_and_other_work():
    d, L = new("lock")
    A = os.urandom(1_200_000)
    for n in "ab":
        put(os.path.join(L, n + ".safetensors"), A)
    smf = load("LOCK", {"loras": [L]})
    o = smf.organize
    g = scan(o, ["loras"])["groups"][0]
    seen, real = [], o._move_one

    def look(*a, **k):
        seen.append(smf.busy.current())
        return real(*a, **k)
    o._move_one = look
    r = o.quarantine([g["duplicates"][0]["id"]], [g["keep"]["id"]])
    check(r["moved"] == 1 and seen == ["Moving files"], f"while Duplicates moves files nothing else may ({seen})")
    smf.busy.begin("Fetching metadata")
    try:
        o.quarantine([g["keep"]["id"]], [])
        refused = False
    except smf.busy.Busy:
        refused = True
    smf.busy.end("Fetching metadata")
    check(refused, "and it waits for what is running")


# ---------------------------------------------------------------- between drives
class companions_damaged:
    """The model arrives whole; what goes with it doesn't."""

    def __enter__(self):
        self.real = shutil.copystat, shutil.copy2

        def spoil(p):
            if ".safetensors" not in os.path.basename(p):
                TO.damaged_copies.flip(p)

        def copystat(a, b, **k):
            spoil(b)
            return self.real[0](a, b, **k)

        def copy2(a, b, **k):
            self.real[1](a, b, **k)
            spoil(b)
            return b
        shutil.copystat, shutil.copy2 = copystat, copy2

    def __exit__(self, *a):
        shutil.copystat, shutil.copy2 = self.real


def what_goes_with_a_model():
    d, L = new("with")
    hdd = os.path.join(d, "hdd")
    os.makedirs(hdd)
    N, N2 = b"my notes " * 100, b"other notes " * 90
    put(os.path.join(L, "m.safetensors"), os.urandom(9000))
    put(os.path.join(L, "m.txt"), N)
    smf = load("WITH", {"loras": [L]}, archive_dir=hdd, archive_sections=["loras"])
    one = lambda: smf.library.build("loras")[0]["id"]
    with companions_damaged():
        j = job(smf.tiering.start_job, "archive", [one()])
    check(j["ok"] == 1 and places(N, L, hdd), "Archive: notes that arrive damaged aren't deleted here")
    put(os.path.join(hdd, "loras", "m.txt"), N2)
    os.remove(os.path.join(L, "m.txt"))
    with companions_damaged():
        j = job(smf.tiering.start_job, "restore", [one()])
    check(j["ok"] == 1 and places(N2, L, hdd), "Bring back: nor there")
    told = [e["files"] for e in smf.tiering.events() if e["kind"] == "stayed"]
    check(told == [[os.path.join(L, "m.txt")], [os.path.join(hdd, "loras", "m.txt")]], f"and both times it is said what stayed where ({told})")
    m, rm = put(os.path.join(L, "n.safetensors"), os.urandom(8000)), os.remove
    put(os.path.join(L, "n.txt"), b"n" * 300)

    def reported_failed(q, *a, **k):
        rm(q, *a, **k)
        if os.path.normcase(str(q)) == os.path.normcase(m):
            raise OSError(59, "An unexpected network error occurred")
    i = next(e["id"] for e in smf.library.build("loras") if e["name"] == "n.safetensors")
    os.remove = reported_failed
    j = job(smf.tiering.start_job, "archive", [i])
    os.remove = rm
    check(j["ok"] == 1 and os.path.exists(os.path.join(hdd, "loras", "n.txt")), f"a delete that happened but was reported as failed: archived, notes too ({error(j)})")


def a_source_that_goes_or_changes():
    d, L = new("source")
    away = os.path.join(d, "away")
    os.makedirs(away)
    smf = load("SOURCE", {"loras": [L]})
    X = os.urandom(5000)
    a, real = put(os.path.join(L, "a.png"), X), (os.unlink, os.remove)

    def lost(fn):
        def go(p, *k, **w):
            fn(p, *k, **w)
            if os.path.normcase(str(p)) == os.path.normcase(a):
                raise OSError(59, "An unexpected network error occurred")
        return go
    with TO.other_drive(away):
        os.unlink, os.remove = lost(real[0]), lost(real[1])
        try:
            smf.archive._move_file(a, os.path.join(away, "a.png"))
        except OSError:
            pass
        finally:
            os.unlink, os.remove = real
    check(places(X, d), "a drive that reports an error for a delete it did: the copy stays")

    t = smf.tiering
    for name, move in (("Organize", smf.organize._mv), ("Archive", t._move_verified)):
        V2, m, sha = os.urandom(6000), put(os.path.join(L, name + ".safetensors"), os.urandom(5000)), t._sha256

        def saved_again(p, *k, m=m, V2=V2, sha=sha):
            out = sha(p, *k)
            if p.endswith(".smf-copy"):
                put(m, V2)
            return out
        t._sha256 = saved_again
        with TO.other_drive(away):
            try:
                move(m, os.path.join(away, name + ".safetensors"))
            except OSError:
                pass
        t._sha256 = sha
        check(places(V2, d), f"{name}: a model saved again while its copy is checked isn't deleted")


# ---------------------------------------------------------------- the fast drive
def saved_again_during_a_copy():
    MB = 1024 * 1024
    d, L = new("again")
    nv = os.path.join(d, "nvme")
    os.makedirs(nv)
    V1 = os.urandom(14 * MB)
    V2 = V1[:4 * MB + 1000] + os.urandom(1000) + V1[4 * MB + 2000:]
    p = put(os.path.join(L, "m.safetensors"), V1, 1.7e9)
    smf = load("AGAIN", {"loras": [L]}, fast_dir=os.path.join(nv, "cache"), fast_keep_free_gb=0)
    fc, h = fast_on(smf, nv), smf.hashing
    real = fc._sha256

    def saved_again(q, *a):
        out = real(q, *a)
        if q.endswith(fc._TMP):
            put(p, V2)
        return out
    fc._sha256 = saved_again
    job(fc.start, "add", [{"folder": "loras", "name": "m.safetensors"}])
    fc._sha256 = real
    fc.sweep()
    check(h.cached_strict(p) != hashlib.sha256(V1).hexdigest() and places(V1, nv) and states(fc) == {"loras/m.safetensors": "stale"},
          f"a model saved again while its copy is read back: the copy, the only one of the first version, stays ({states(fc)})")

    # a wrong hash an older version left names another file first
    B = os.urandom(5000)
    q = put(os.path.join(L, "b.safetensors"), B)
    w = put(os.path.join(L, "a.safetensors"), os.urandom(5000))
    job(fc.start, "add", [{"folder": "loras", "name": "b.safetensors"}])
    good = dict(h._get_cache())
    h._get_cache().clear()
    carried_along(h, w, hashlib.sha256(B).hexdigest())
    h._get_cache().update(good)
    now = os.path.join(L, "X", "b.safetensors")
    os.makedirs(os.path.dirname(now))
    os.rename(q, now)
    h.rename(q, now)
    fc.sweep()
    check("loras/b.safetensors" not in states(fc) and read(now) == B, f"a wrong hash on another file doesn't hide where a model went ({states(fc)})")


def the_fast_folder_under_another_address():
    d, L = new("address")
    nv, A = os.path.join(d, "nvme"), os.urandom(5000)
    os.makedirs(nv)
    put(os.path.join(L, "m.safetensors"), A)
    smf = load("ADDRESS", {"loras": [L]}, fast_dir=os.path.join(nv, "cache"), fast_keep_free_gb=0)
    fc = fast_on(smf, nv)
    job(fc.start, "add", [{"folder": "loras", "name": "m.safetensors"}])
    shutil.rmtree(L)
    link(os.path.join(nv, "cache", "loras"), L)
    smf.hashing._key.cache_clear()
    real, home = os.path.realpath, os.path.normcase(L)
    os.path.realpath = lambda p, **k: os.path.abspath(p) if os.path.normcase(os.path.abspath(p)).startswith(home) else real(p, **k)
    try:
        s = states(fc)
        fc.sweep()
    finally:
        os.path.realpath = real
    check(places(A, nv), f"a models folder that is the fast folder, by a link Windows or Linux doesn't show: the only file stays ({s})")


def beside_the_model():
    d, L = new("beside")
    nv, TE = os.path.join(d, "nvme"), os.path.join(d, "text_encoders")
    os.makedirs(nv)
    ENC, PRJ = "Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf", "Qwen2.5-VL-7B-Instruct-mmproj-BF16.gguf"
    P = {n: os.urandom(900) for n in "abcde"}
    for i, n in enumerate(P):
        put(os.path.join(TE, n, ENC), os.urandom(4000 + i))
        put(os.path.join(TE, n, PRJ), P[n])
    smf = load("BESIDE", {"loras": [L], "text_encoders": [TE]}, fast_dir=os.path.join(nv, "cache"), fast_keep_free_gb=0)
    fc = fast_on(smf, nv)
    key = lambda n: f"text_encoders/{n}/{ENC}"
    item = lambda n: {"folder": "text_encoders", "name": os.path.join(n, ENC)}
    check(job(fc.start, "add", [item(n) for n in P])["ok"] == 5, "five text encoders and their vision projectors copied")
    os.remove(os.path.join(TE, "a", PRJ))
    j = job(fc.start, "remove", [key("a")])
    check(places(P["a"], d) and states(fc)[key("a")] == "orphan", f"Take off keeps the last vision projector ({error(j)})")
    j = job(fc.start, "remove", [key("a")], "put_back")
    check(read(os.path.join(TE, "a", PRJ)) == P["a"] and key("a") not in states(fc) and not error(j),
          f"Put back puts it back beside its text encoder, and then the copies go ({error(j)})")

    old, moved = os.path.join(TE, "b", ENC), os.path.join(TE, "sorted", ENC)
    os.remove(os.path.join(TE, "b", PRJ))
    os.makedirs(os.path.dirname(moved))
    os.rename(old, moved)
    smf.hashing.rename(old, moved)
    fc.status()
    check(places(P["b"], d), "opening Storage doesn't delete it either, when only the text encoder is somewhere else now")

    put(os.path.join(TE, "c", PRJ), os.urandom(950))
    j = job(fc.start, "add", [item("c")])
    check(places(P["c"], d), f"Copy again doesn't write over it when its original is another file now ({error(j)})")

    shutil.move(os.path.join(TE, "d"), os.path.join(TE, "moved-d"))
    smf.hashing.rename(os.path.join(TE, "d", ENC), os.path.join(TE, "moved-d", ENC))
    fc.status()
    check(key("d") not in states(fc) and len(places(P["d"], d)) == 1, "both moved together: the copies aren't needed and go")
    check(not error(job(fc.start, "remove", [key("e")])) and len(places(P["e"], d)) == 1, "nothing changed: Take off removes both copies")


def beside_two_models():
    ENC, ENC8, PRJ = "qwen-Q4_K_M.gguf", "qwen-Q8_0.gguf", "qwen-mmproj.gguf"

    def start(n):
        d, L = new(n)
        nv, te = os.path.join(d, "nvme"), os.path.join(d, "te")
        os.makedirs(nv)
        P = os.urandom(900)
        put(os.path.join(te, "q", ENC), os.urandom(4000))
        put(os.path.join(te, "q", ENC8), os.urandom(8000))
        put(os.path.join(te, "q", PRJ), P)
        fc = fast_on(load(n.upper(), {"loras": [L], "text_encoders": [te]}, fast_dir=os.path.join(nv, "cache"), fast_keep_free_gb=0), nv)
        return d, te, fc, P, os.path.join(nv, "cache", "text_encoders", "q", PRJ)
    add = lambda fc, n: job(fc.start, "add", [{"folder": "text_encoders", "name": n}])
    d, te, fc, P, copy = start("held")
    add(fc, os.path.join("q", ENC))
    real = fc._unlink

    def held(p):
        if "mmproj" in p:
            raise PermissionError(13, "in use")
        real(p)
    fc._unlink = held
    job(fc.start, "remove", ["text_encoders/q/" + ENC])
    listed = states(fc)
    fc._unlink = real
    fc.sweep()
    check(listed and not os.path.exists(copy) and states(fc) == {}, f"a projector still open when its model's copy goes stays listed, and goes later ({listed})")
    add(fc, os.path.join("q", ENC))
    os.remove(os.path.join(te, "q", PRJ))
    os.remove(os.path.join(os.path.dirname(copy), ENC))
    check(states(fc) == {"text_encoders/q/" + ENC: "orphan"}, f"the model's copy deleted by hand: the last projector is still listed ({states(fc)})")
    j = job(fc.start, "remove", ["text_encoders/q/" + ENC], "put_back")
    check(read(os.path.join(te, "q", PRJ)) == P and states(fc) == {}, f"and Put back puts it back ({error(j)})")

    d, te, fc, P, copy = start("own")
    add(fc, os.path.join("q", ENC))
    add(fc, os.path.join("q", PRJ))
    job(fc.start, "remove", ["text_encoders/q/" + PRJ])
    check(os.path.exists(copy), "a projector copied by itself too: taking that off leaves the one its text encoder needs")
    put(os.path.join(te, "q", PRJ), os.urandom(950))
    j = add(fc, os.path.join("q", PRJ))
    check(places(P, d) and error(j), f"nor is a kept one written over by copying the new projector ({error(j)})")

    if os.path.exists(d.upper()):  # (upper and lower case are the same here)
        d, te, fc, P, copy = start("case")
        add(fc, os.path.join("q", ENC))
        os.rename(os.path.join(te, "q"), os.path.join(te, "Q"))
        add(fc, os.path.join("Q", ENC8))
        job(fc.start, "remove", ["text_encoders/q/" + ENC])
        check(os.path.exists(copy), f"two text encoders in a folder renamed to upper case share one projector: it stays for the other ({states(fc)})")


def copy_over_a_kept_copy():
    d, _L = new("kept")
    nv, old, now = (os.path.join(d, x) for x in ("nvme", "usb", "new"))
    os.makedirs(nv)
    V1, V2 = os.urandom(5000), os.urandom(6000)
    put(os.path.join(old, "loras", "style.safetensors"), V1)
    roots = {"loras": [os.path.join(old, "loras")]}
    smf = load("KEPT", roots, fast_dir=os.path.join(nv, "cache"), fast_keep_free_gb=0)
    fc = fast_on(smf, nv)
    item = [{"folder": "loras", "name": "style.safetensors"}]
    job(fc.start, "add", item)
    os.rename(old, old + "-away")
    put(os.path.join(now, "loras", "style.safetensors"), V2)
    roots["loras"][:] = [os.path.join(now, "loras")]
    smf.paths.invalidate()
    seen = [{"status": "present", "found_folder": "loras", "found_as": "style.safetensors"}]
    fc.annotate(seen)
    check(seen[0].get("fast") == "kept", "a copy whose drive is away isn't offered for replacing")
    j = job(fc.start, "add", item)
    check(places(V1, nv) and "isn't there now" in error(j), f"and Copy leaves it ({error(j)})")
    put(os.path.join(now, "loras", "style.safetensors"), V1)
    check(not error(job(fc.start, "add", item)) and states(fc) == {"loras/style.safetensors": "ok"}, "the same file under another drive letter is copied as usual")

    os.remove(os.path.join(now, "loras", "style.safetensors"))
    gone = os.path.join(d, "third", "loras")
    put(os.path.join(gone, "set", "s.safetensors"), V2)
    roots["loras"].append(gone)
    smf.paths.invalidate()
    job(fc.start, "add", [{"folder": "loras", "name": os.path.join("set", "s.safetensors")}])
    shutil.rmtree(os.path.join(d, "third"))
    k = "loras/set/s.safetensors"
    kept = error(job(fc.start, "remove", [k]))
    check(states(fc).get(k) == "offline" and kept, f"its original's folder is gone: kept ({kept})")
    job(fc.start, "remove", [k], "delete")
    check(k not in states(fc), "until told to delete it")

    if os.path.exists(nv.upper()):  # (upper and lower case are the same here)
        W1, W2 = os.urandom(3000), os.urandom(3100)
        put(os.path.join(now, "loras", "style", "w.safetensors"), W1)
        job(fc.start, "add", [{"folder": "loras", "name": os.path.join("style", "w.safetensors")}])
        shutil.rmtree(os.path.join(now, "loras", "style"))
        put(os.path.join(now, "loras", "Style", "w.safetensors"), W2)
        j = job(fc.start, "add", [{"folder": "loras", "name": os.path.join("Style", "w.safetensors")}])
        check(places(W1, nv) and error(j), f"a folder renamed in upper and lower case only: the old copy is still seen ({error(j)})")

    X = os.urandom(2000)
    put(os.path.join(now, "loras", "x.safetensors"), X)
    real = fc._update

    def full(*a, **k):
        raise OSError(28, "No space left on device")
    fc._update = full
    j = job(fc.start, "add", [{"folder": "loras", "name": "x.safetensors"}])
    fc._update = real
    check(error(j) and not places(X, nv), "a copy that can't be put on the list isn't left behind")
    check(not error(job(fc.start, "add", [{"folder": "loras", "name": "x.safetensors"}])), "so the next try works")


# ---------------------------------------------------------------- downloads
def downloads():
    from aiohttp import web
    _d, L = new("down")
    smf = load("DOWN", {"loras": [L]})
    dl = smf.downloader
    dl.TEST_ALLOW_HTTP = True
    NEW, MINE = os.urandom(200_000), os.urandom(5000)
    served = []

    async def go():
        gate = asyncio.Event()

        async def f(req):
            rng = req.headers.get("Range")
            at = int(rng.split("=")[1].split("-")[0]) if rng else 0
            served.append(at)
            if at >= len(NEW):
                return web.Response(status=416, headers={"Content-Range": f"bytes */{len(NEW)}", "ETag": '"x"'})
            r = web.StreamResponse(headers={"Content-Type": "application/octet-stream", "ETag": '"x"', "Accept-Ranges": "bytes"})
            r.content_length = len(NEW)
            await r.prepare(req)
            await r.write(NEW[:100_000])
            await gate.wait()
            await r.write(NEW[100_000:])
            return r
        app = web.Application()
        app.router.add_get("/x.safetensors", f)
        run = web.AppRunner(app)
        await run.setup()
        site = web.TCPSite(run, "127.0.0.1", 0)
        await site.start()
        url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/x.safetensors"

        async def ended(j):
            while j["status"] in ("queued", "downloading", "verifying"):
                await asyncio.sleep(0.02)
        j = dl.start(url=url, folder="loras", rel="style.safetensors")
        while j["done"] < 100_000 and j["status"] in ("queued", "downloading"):
            await asyncio.sleep(0.02)
        dest = j["dest"]
        put(dest, MINE)
        gate.set()
        await ended(j)
        check(read(dest) == MINE and j["status"] == "error" and "left alone" in j["error"], f"a file that took the name meanwhile is left alone ({j['error']})")
        os.rename(dest, dest + ".mine")
        j = dl.retry(j["id"])
        await ended(j)
        check(j["status"] == "done" and read(dest) == NEW and served[1:] == [len(NEW)],
              f"Retry then finishes from what was downloaded ({j['status']}, {j['error']}, asked from {served})")
        await run.cleanup()
        await smf.net.session().close()
    asyncio.run(go())


def downloads_saved_for_later():
    _d, L = new("saved")
    smf = load("SAVED", {"loras": [L]})
    dl = smf.downloader
    dl._restore()
    p = dl._state_path()
    put(p, json.dumps([{"id": "x1", "url": "https://huggingface.co/a/b", "dest": os.path.join(L, "big.safetensors"), "rel": "big.safetensors",
                        "folder": "loras", "status": "error", "error": "", "created": 1.0}]).encode())
    was = read(p)
    dl._restored = False
    dl._jobs.clear()

    def in_use(q, *a, **k):
        if str(q) == p:
            raise PermissionError(13, "in use by another program", p)
        return open(q, *a, **k)
    dl.open = in_use
    dl.jobs()
    dl._save()
    del dl.open
    check(read(p) == was, "a list of unfinished downloads that is in use for a moment isn't written over")
    check([j["id"] for j in dl.jobs()] == ["x1"], "and is read at the next look")
    put(p, b'[{"id": "x1", ')
    dl._restored = False
    dl._jobs.clear()
    dl._save()
    check(os.path.exists(p + ".damaged") and read(p + ".damaged") == b'[{"id": "x1", ', "a damaged one is put aside")


def cancel_when_it_is_on_its_way():
    from aiohttp import web
    d, L = new("cancel")
    ck, dm = os.path.join(d, "checkpoints"), os.path.join(d, "diffusion_models")
    os.makedirs(ck), os.makedirs(dm)
    smf = load("CANCEL", {"loras": [L], "checkpoints": [ck], "diffusion_models": [dm]})
    dl, o = smf.downloader, smf.organize
    dl.TEST_ALLOW_HTTP = True
    head = json.dumps({"model.diffusion_model.x": {"dtype": "U8", "shape": [5000], "data_offsets": [0, 5000]}}).encode()
    X = len(head).to_bytes(8, "little") + head + os.urandom(5000)
    moving, real = [], o._mv

    def slow(a, b):
        moving.append(a)
        time.sleep(0.4)
        return real(a, b)
    o._mv = slow

    async def go():
        async def f(_r):
            return web.Response(body=X, content_type="application/octet-stream")
        app = web.Application()
        app.router.add_get("/x.safetensors", f)
        run = web.AppRunner(app)
        await run.setup()
        site = web.TCPSite(run, "127.0.0.1", 0)
        await site.start()
        j = dl.start(url=f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/x.safetensors", folder="checkpoints", rel="x.safetensors", auto_place=True)
        end = time.time() + 20
        while not moving and time.time() < end:
            await asyncio.sleep(0.01)
        dl.cancel(j["id"])
        await asyncio.sleep(0.1)
        dl.cancel(j["id"])  # (it still says "verifying" for a moment: pressed again)
        while j["id"] in dl._tasks and time.time() < end:
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.5)
        await smf.net.session().close()
        await run.cleanup()
        return j
    j = asyncio.run(go())
    check(j["status"] == "done" and places(X, d) == [os.path.realpath(os.path.join(dm, "x.safetensors"))],
          f"Cancel while a finished download is moved to its folder: it is finished, not half forgotten ({j['status']})")


def checkpoint_moved_after_its_download():
    d, L = new("place")
    ck, dm = os.path.join(d, "checkpoints"), os.path.join(d, "diffusion_models")
    os.makedirs(ck), os.makedirs(dm)
    dl = load("PLACE", {"loras": [L], "checkpoints": [ck], "diffusion_models": [dm]}).downloader
    U = os.urandom(9000)
    src = put(os.path.join(ck, "unet.safetensors"), U)
    where = lambda: dl._relocate({"dest": src, "rel": "unet.safetensors"}, "diffusion_models")
    move = shutil.move
    with TO.other_drive(dm), TO.damaged_copies():
        shutil.move = functools.partial(move, copy_function=shutil.copy2)  # (what it copies with is fixed when Python starts)
        try:
            got = where()
        finally:
            shutil.move = move
    check(got == src and read(src) == U and not places(U, dm), "a checkpoint that arrives damaged on the other drive stays where it was")
    with TO.other_drive(dm):
        got = where()
    check(got.startswith(dm) and read(got) == U and not os.path.exists(src), "a good one moves to diffusion_models")


# ---------------------------------------------------------------- the picture archive
def picture_archive():
    _d, L = new("pics")
    smf = load("PICS", {"loras": [L]})
    ar = smf.archive

    def moved_away():
        d = tempfile.mkdtemp(prefix="pics_", dir=T.ROOT)
        root, ext = os.path.join(d, "out"), os.path.join(d, "ext")
        os.makedirs(root), os.makedirs(ext)
        for i in range(2):
            TA.make_png(os.path.join(root, f"img_{i}.png"), f"a castle number {i} on a hill, sunset", 100 + i, (i * 40, 90, 120))
            os.utime(os.path.join(root, f"img_{i}.png"), (time.time() - 90000,) * 2)
        ar.run(root)
        ar.move_originals(root, os.path.join(ext, "outputs"))
        return root, ext

    def kept(root):
        o = os.path.join(root, "_ml_archive")
        return len(os.listdir(os.path.join(o, "thumbs"))), len(read(os.path.join(o, "recipes.jsonl")).splitlines()), len(os.listdir(os.path.join(o, "workflows")))
    root, ext = moved_away()
    whole = kept(root)
    check(whole[0] == 2 and whole[1] == 2 and whole[2] >= 1, f"two pictures archived and moved away {whole}")

    os.rename(os.path.join(ext, "outputs"), os.path.join(ext, "elsewhere"))
    s = ar.run(root)
    check(kept(root) == whole and s["images"] == 2, f"Update archive keeps them when the folder they went to isn't there {kept(root)}")
    os.rename(os.path.join(ext, "elsewhere"), os.path.join(ext, "outputs"))

    ix = os.path.join(root, "_ml_archive", "index.json")
    real, n = open, [0]

    def once(p, *a, **k):
        if str(p) == ix and not n[0]:
            n[0] = 1
            raise PermissionError(13, "in use by another program", ix)
        return real(p, *a, **k)
    ar.open = once
    s = ar.run(root)
    del ar.open
    check(n[0] and kept(root) == whole and s["images"] == 2, "and when another program held its list for a moment")

    good = read(ix)
    put(ix, good[:len(good) // 2])
    try:
        ar.run(root)
        said = ""
    except ValueError as ex:
        said = str(ex)
    check("can't be read" in said and kept(root) == whole, f"a damaged list: nothing is touched, and it says so ({said[:60]})")
    os.rename(ix, ix + ".damaged")
    ar.run(root)
    check(kept(root) == whole, f"started afresh as it says: the moved pictures are read again {kept(root)}")
    os.remove(ix)
    os.rename(ext, ext + "-unplugged")
    ar.run(root)
    aside = [n for n in os.listdir(os.path.dirname(ix)) if n.startswith("before-")]
    was = len(read(os.path.join(os.path.dirname(ix), aside[0], "recipes.jsonl")).splitlines()) if aside else 0
    check(kept(root)[0] == 2 and was == 2, "afresh while their drive is away: the thumbnails stay, and the old tables are put aside")
    os.rename(ext + "-unplugged", ext)
    for off in ({"embed": False}, {"thumbs": False}):
        d2 = tempfile.mkdtemp(prefix="pics_", dir=T.ROOT)
        root2, ext2 = os.path.join(d2, "out"), os.path.join(d2, "ext")
        for i in range(2):
            TA.make_png(os.path.join(root2, f"p{i}.png"), ["a red fox in snow", "a blue whale"][i], 1 + i, (i * 40, 90, 120))
            os.utime(os.path.join(root2, f"p{i}.png"), (time.time() - 90000,) * 2)
        ar.run(root2, **off)
        w = os.path.join(root2, "_ml_archive", "workflows")
        had = sorted(read(os.path.join(w, n)) for n in os.listdir(w))
        ar.move_originals(root2, ext2)
        os.rename(ext2, ext2 + "-unplugged")
        ar.run(root2, **off)
        now = sorted(read(os.path.join(w, n)) for n in os.listdir(w))
        check(len(had) == 2 and had == now, f"their drive is away and no thumbnail carries the workflow ({off}): the saved ones stay ({len(now)} of {len(had)})")
    put(ix, good)

    os.remove(os.path.join(ext, "outputs", "img_0.png"))
    s = ar.run(root)
    check(s["images"] == 1 and kept(root)[0] == 1, "a moved picture that was deleted, its folder still there: tidied as before")

    d = tempfile.mkdtemp(prefix="pics_", dir=T.ROOT)
    root = os.path.join(d, "out")
    for i in range(3):
        TA.make_png(os.path.join(root, f"p{i}.png"), ["a red fox in snow", "a blue whale", "old castle ruins"][i], 1 + i, (i * 40, 90, 120))
        os.utime(os.path.join(root, f"p{i}.png"), (time.time() - 90000,) * 2)
    ar.run(root)
    whole, real, n = kept(root), ar._move_file, [0]

    def closed(a, b):
        n[0] += 1
        if n[0] == 3:
            raise KeyboardInterrupt
        real(a, b)
    ar._move_file = closed
    try:
        ar.move_originals(root, os.path.join(d, "ext"))
    except KeyboardInterrupt:
        pass
    ar._move_file = real
    ar.run(root)
    check(n[0] == 3 and kept(root) == whole, f"ComfyUI closed while pictures were moving: Update archive still knows them all {kept(root)}")

    PR = ["a red fox in snow", "a blue whale", "old castle ruins"]

    def three():
        d = tempfile.mkdtemp(prefix="pics_", dir=T.ROOT)
        root = os.path.join(d, "out")
        for i in range(3):
            TA.make_png(os.path.join(root, f"p{i}.png"), PR[i], 1 + i, (i * 40, 90, 120))
            os.utime(os.path.join(root, f"p{i}.png"), (time.time() - 90000,) * 2)
        ar.run(root)
        return root, os.path.join(d, "ext")

    def listed(root):
        ix = json.loads(read(os.path.join(root, "_ml_archive", "index.json")))["files"]
        return sorted((e.get("prompt"), bool(e.get("moved"))) for e in ix.values())

    def flows(root):
        w = os.path.join(root, "_ml_archive", "workflows")
        return sorted(next((s for s in ("fox", "whale", "castle", "cat") if s.encode() in read(os.path.join(w, x))), "?") for x in os.listdir(w))
    new_one = lambda root: TA.make_png(os.path.join(root, "p0.png"), "a cat on a sofa, brand new", 99, (9, 9, 9))
    root, ext = three()
    n[0] = 0
    ar._move_file = closed
    try:
        ar.move_originals(root, ext)
    except KeyboardInterrupt:
        pass
    ar._move_file = real
    new_one(root)
    ar.run(root)
    check(listed(root) == [("a blue whale", True), ("a cat on a sofa, brand new", False), ("a red fox in snow", True), ("old castle ruins", False)],
          f"and a new picture under a moved one's name doesn't take its place in the list {listed(root)}")
    check(flows(root) == ["castle", "cat", "fox", "whale"], f"nor its workflow {flows(root)}")
    os.remove(os.path.join(root, "p0.png"))
    ar.run(root)
    check(listed(root) == [("a blue whale", True), ("a red fox in snow", True), ("old castle ruins", False)], f"deleted again: the new one goes, the moved one stays {listed(root)}")

    root, ext = three()
    ar.move_originals(root, ext)
    os.remove(os.path.join(root, "_ml_archive", "index.json"))
    rf = ar.read_file

    def in_use(p, rel, *a):
        if rel == "p1.png":
            raise PermissionError(13, "in use")
        return rf(p, rel, *a)
    ar.read_file = in_use
    ar.run(root)
    ar.read_file = rf
    ar.run(root)
    check(len(listed(root)) == 3 and all(p in PR and m for p, m in listed(root)), f"a moved picture that can't be read once is read at the next run {listed(root)}")

    d = tempfile.mkdtemp(prefix="pics_", dir=T.ROOT)
    p = os.path.join(d, "out", "img.png")
    os.makedirs(os.path.dirname(p))
    TA.make_png(p, "a castle on a hill", 1, (9, 90, 120))
    os.utime(p, (time.time() - 90000,) * 2)
    was = read(p)
    ar.run(os.path.dirname(p))
    away = os.path.join(d, "ext")
    os.makedirs(away)
    with TO.other_drive(away), TO.damaged_copies():
        m = ar.move_originals(os.path.dirname(p), os.path.join(away, "o"))
    check(read(p) == was and m["moved"] == 0 and m["failed_count"] == 1, "a picture that arrives damaged on the other drive isn't deleted here")
    with TO.other_drive(away):
        m = ar.move_originals(os.path.dirname(p), os.path.join(away, "o"))
        check(m["moved"] == 1 and read(os.path.join(away, "o", "img.png")) == was and not os.path.exists(p), "a good one moves")
    with TO.other_drive(os.path.dirname(p)), TO.damaged_copies():
        ar.undo_move(os.path.dirname(p), m["log"])
    check(read(os.path.join(away, "o", "img.png")) == was, "and Undo is as careful")


# ---------------------------------------------------------------- LoRA Manager's notes
def lora_manager_notes():
    _d, L = new("notes")
    for n, text in (("a", "nice \ud83d"), ("b", "plain")):  # (a: half an emoji, as a cut text has it)
        p = put(os.path.join(L, n + ".safetensors"), os.urandom(500))
        put(os.path.join(L, n + ".metadata.json"), json.dumps({"file_path": p, "notes": "my own notes", "modelDescription": text}).encode())
    smf = load("NOTES", {"loras": [L]})
    ids = {e["rel"]: e["id"] for e in smf.library.build("loras")}
    at = lambda n: os.path.join(L, "IL", n + ".metadata.json")
    smf.organize.apply([{"id": ids["a.safetensors"], "to_rel": "IL/a.safetensors"}])
    try:
        m = json.loads(read(at("a")))
    except ValueError:
        m = {}
    check(m.get("notes") == "my own notes" and m.get("modelDescription") == "nice \ud83d" and m.get("file_path", "").endswith("IL/a.safetensors"),
          "half an emoji in the notes: they are kept, with the new path")
    mod, real = importlib.import_module("json"), (json.dump, json.dumps)

    class Full:
        def __getattr__(self, k):
            return getattr(mod, k)

        def dump(self, obj, f, **k):  # the drive is full when the file is written
            raise OSError(28, "No space left on device")

        def dumps(self, *a, **k):
            raise OSError(28, "No space left on device")
    smf.organize.json = Full()
    try:
        smf.organize._fix_lm_metadata(os.path.join(L, "b.safetensors"))
    finally:
        smf.organize.json = mod
    left = read(os.path.join(L, "b.metadata.json"))
    check(left and json.loads(left).get("notes") == "my own notes" and real[0], "the drive is full: the notes file is as it was")
    check(not [f for f in os.listdir(L) if f.endswith(".smf-tmp")], "and nothing is left beside it")


def picture_archive_small():
    _d, L = new("pics2")
    smf = load("PICS2", {"loras": [L]})
    ar = smf.archive
    d = tempfile.mkdtemp(prefix="pics_", dir=T.ROOT)
    root, ext, then = os.path.join(d, "out"), os.path.join(d, "ext"), time.time() - 90000

    def png(n, seed):
        TA.make_png(os.path.join(root, n), f"a lighthouse number {seed} at dusk", seed, (seed, 90, 120))
        os.utime(os.path.join(root, n), (then + seed,) * 2)
    png("a.png", 1), png("b.png", 2)
    ar.run(root)
    ar.move_originals(root, ext)
    png("a.png", 30)
    ar.run(root, cancelled=lambda: True)
    s = ar.run(root)
    check(s["images"] == 3 and s["moved"] == 2, f"a new picture under a moved one's name, an update stopped, another one: nothing is listed twice ({s['images']}, {s['moved']} moved)")

    clip = put(os.path.join(ext, "v.mp4"), b"not really a video")
    e = ar.read_file(clip, "v.mp4#moved", os.path.join(root, ar.OUT), False, False)
    check(e["video"] is True, "a moved video whose name was taken is still read as a video")

    from PIL import Image
    from PIL.PngImagePlugin import PngInfo
    rec = smf.recipe_parse.from_text(smf.imagemeta.read(read(os.path.join(root, "a.png")))["text"])
    cards = os.path.join(d, "cards")
    os.makedirs(cards)
    for i in range(6):
        info = PngInfo()
        info.add_text("recipe", json.dumps(rec))
        Image.new("RGB", (64, 64), (i, 0, 0)).save(os.path.join(cards, f"p{i}.png"), pnginfo=info)
    ar.run(cards)
    real, reads = ar.imagemeta.read, []
    ar.imagemeta.read = lambda *a, **k: reads.append(1) or real(*a, **k)
    ar.run(cards)
    ar.imagemeta.read = real
    kept = os.listdir(os.path.join(cards, ar.OUT, "workflows"))
    check(len(reads) == 1 and len(kept) == 1, f"pictures with the workflow inside a recipe: an update reads one of them again, not all ({len(reads)}), and keeps its workflow ({kept})")

    # where a drive is a folder (Linux, Mac)
    mnt = os.path.join(d, "mnt")
    os.makedirs(mnt)
    whole, ar.os.path.splitdrive = ar.os.path.splitdrive, lambda p: ("", p)
    try:
        empty = ar._reachable(os.path.join(mnt, "x.png"))
        put(os.path.join(mnt, "other.png"), b"x")
        check(not empty and ar._reachable(os.path.join(mnt, "x.png")), "no drive letters: an empty mount point counts as away, one with files in it as there")
    finally:
        ar.os.path.splitdrive = whole

    fc = smf.fastcache
    big = put(os.path.join(L, "big.safetensors"), b"x" * 1000)
    fc._cancel.set()
    try:
        smf.hashing.sure(big, fc._or_stop)
        stopped = False
    except fc.Cancelled:
        stopped = True
    fc._cancel.clear()
    check(stopped and not smf.hashing.cached(big) and smf.hashing.sure(big, fc._or_stop) == hashlib.sha256(b"x" * 1000).hexdigest(),
          "Stop is heard while a model is read before its copy is taken off")


def main():
    for part in (folders_that_became_links, tidy_while_undoing, drives_without_file_numbers, duplicates_that_are_one_file, duplicates_and_other_work, trained_again,
                 hashes_an_older_version_left, saved_again_during_a_copy, the_fast_folder_under_another_address, beside_the_model, beside_two_models, copy_over_a_kept_copy,
                 what_goes_with_a_model, a_source_that_goes_or_changes, downloads, downloads_saved_for_later,
                 cancel_when_it_is_on_its_way, checkpoint_moved_after_its_download, picture_archive, picture_archive_small, lora_manager_notes):
        try:
            part()
        except Exception:
            traceback.print_exc()
            check(False, f"{part.__name__} ran to its end")
    print("\nFAILED: %d" % check.failed if check.failed else "\nALL PASSED")
    return 1 if check.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
