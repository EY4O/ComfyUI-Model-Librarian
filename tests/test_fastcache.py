"""The fast drive: verified copies of a workflow's models on a fast drive, ComfyUI loading from them, the
originals never touched; taking them off again, and every way a copy can stop matching its original."""
import asyncio
import hashlib
import os
import shutil
import sys
import tempfile

import test_shared as T
import test_tiering as TT

check = T.check


def put(root, rel, data):
    p = os.path.join(root, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)
    return p


def read(p):
    with open(p, "rb") as f:
        return f.read()


def make_link(target, link):
    """A folder that is a link to another one: a junction on Windows (no special rights needed)."""
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(target, link)
    else:
        os.symlink(target, link)


def drop_link(link):
    os.rmdir(link) if sys.platform == "win32" else os.remove(link)


def main():
    base, user = T.fake_install("Fast")
    nvme = tempfile.mkdtemp(prefix="smf_nvme_")
    fastdir = os.path.join(nvme, "ModelCache")
    TE = os.path.join(T.MODELS, "TextEncoders")
    style = put(T.LORA, "Illustrious/style.safetensors", os.urandom(300_000))
    put(T.LORA, "Illustrious/style.preview.png", b"png")
    other = put(T.LORA, "other.safetensors", os.urandom(5000))
    enc = put(TE, "qwen/Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf", os.urandom(4000))
    proj = put(TE, "qwen/Qwen2.5-VL-7B-Instruct-mmproj-BF16.gguf", os.urandom(900))
    put(TE, "qwen/another-model-mmproj-F16.gguf", os.urandom(100))
    smf = T.load_smf(base, user)
    fc = smf.fastcache
    TT.install_folder_paths({"loras": [T.LORA], "text_encoders": [TE]})
    fp = sys.modules["folder_paths"]
    fc.install()
    fc.install()
    check(getattr(fp.get_full_path, "_ml_fast", False) and not getattr(fp.get_full_path.__wrapped__, "_ml_fast", False),
          "ComfyUI's get_full_path is wrapped, and only once")
    real_device = fc._device
    fc._device = lambda p: "nvme" if p and os.path.abspath(p).startswith(nvme) else "usb"  # (one disk here: stand in for two)
    name = os.path.join("Illustrious", "style.safetensors")
    key = "loras/Illustrious/style.safetensors"
    copy = os.path.join(fastdir, "loras", "Illustrious", "style.safetensors")
    encname = os.path.join("qwen", os.path.basename(enc))

    async def job(kind, items, lone=None):
        await fc.start(kind, items, lone)
        while fc.job_status()["status"] == "running":
            await asyncio.sleep(0.02)
        return fc.job_status()

    def run(kind, items, lone=None):
        return asyncio.run(job(kind, items, lone))

    def add(folder, n):
        return run("add", [{"folder": folder, "name": n}])

    def state(k):
        return next((e["state"] for e in fc.status()["entries"] if e["key"] == k), None)

    def scan_items():
        return [{"status": "present", "found_folder": "loras", "found_as": name},
                {"status": "present", "found_folder": "loras", "found_as": "style", "lm": True},
                {"status": "missing", "found_folder": None, "found_as": None},
                {"status": "present", "found_folder": "text_encoders", "found_as": encname}]

    # ---- off until a folder is set
    check(fc.status()["dir"] is None and fc.annotate(scan_items()) is None, "no fast drive folder set: off")
    check(fp.get_full_path("loras", name) == style, "...and ComfyUI finds models where they are")

    # ---- the setting
    cfg = smf.config.save({"fast_dir": fastdir, "fast_keep_free_gb": "0"})
    fc.reset()
    check(cfg["fast_dir"] == fastdir and cfg["fast_keep_free_gb"] == 0.0, "folder and free-space floor saved")
    st = fc.status()
    check(st["dir"] == os.path.normpath(fastdir) and st["connected"] and st["free"] > 0 and not st["entries"] and not st["problem"]
          and not os.path.exists(fastdir), "set: connected, free space known, and nothing is made on the drive before the first copy")
    its = scan_items()
    info = fc.annotate(its)
    check(info["connected"] and [g.get("fast") for g in its] == ["can", None, None, "can"],
          f"a scan marks the models that can go there; not LoRA Manager's names, not missing ones ({[g.get('fast') for g in its]})")

    # ---- copy: verified, loaded from the fast drive, the original untouched
    before = read(style)
    j = add("loras", name)
    check(j["status"] == "done" and j["ok"] == 1 and j["total_bytes"] == 300_000 and j["done_bytes"] == 300_000 and read(copy) == before,
          f"copied to <fast drive>/loras/<the same path> ({j.get('results')})")
    check(read(style) == before and abs(os.stat(copy).st_mtime - os.stat(style).st_mtime) < 0.01,
          "the original is untouched, and the copy keeps its modified time")
    e = fc._read(fastdir)[key]
    sha = hashlib.sha256(before).hexdigest()
    check(e["sha256"] == sha and e["source"] == style and e["size"] == 300_000 and e["extras"] == [], "listed with its SHA256 and where it came from")
    check(smf.hashing.cached(style) == sha, "the library learned the original's SHA256 from the copy")
    check(fp.get_full_path("loras", name) == copy, "ComfyUI loads the model from the fast drive")
    check(smf.paths.full_path("loras", name) == style and smf.paths.Inventory().full_path("loras", name) == style,
          "Model Librarian itself still works on the original (sidecars, hashes, moves)")
    check(os.listdir(os.path.dirname(copy)) == ["style.safetensors"], "only the model is copied: no sidecars, no temp file left")
    its = scan_items()
    fc.annotate(its)
    st = fc.status()
    check(its[0].get("fast") == "on" and [(x["name"], x["state"]) for x in st["entries"]] == [("Illustrious/style.safetensors", "ok")]
          and st["bytes"] == 300_000, "a scan and the Storage tab show it on the fast drive")
    j = add("loras", name)
    check(j["ok"] == 1 and j["results"][0].get("skipped") and j["done_bytes"] == 300_000, "there already: not copied twice")

    # ---- the original becomes another file (replaced, or damaged): the copy is never loaded again, and is
    #      kept, because it may be the only one of what was there
    put(T.LORA, "Illustrious/style.safetensors", os.urandom(300_001))
    check(fp.get_full_path("loras", name) == style, "original replaced by another file: ComfyUI loads the original, not the old copy")
    its = scan_items()
    fc.annotate(its)
    check(state(key) == "stale" and read(copy) == before and its[0].get("fast") == "kept",
          "...and the copy of what was there before is kept and shown, not deleted")
    j = add("loras", name)
    check(j["failed"] == 1 and "only one left" in j["results"][0]["error"] and read(copy) == before, "copying the new file over it is refused")
    j, j2 = run("remove", [key]), run("remove", [key], "put_back")
    check(j["failed"] == 1 and j2["failed"] == 1 and "another file now" in j["results"][0]["error"] and read(copy) == before and os.path.getsize(style) == 300_001,
          "taking it off with the others, or putting it back over the new file, is refused")
    j = run("remove", [key], "delete")
    check(j["ok"] == 1 and not os.path.exists(copy) and not os.path.exists(os.path.join(fastdir, "loras")) and state(key) is None,
          "Delete: it goes when you say so, with the folders it leaves empty")
    check(fc._same_time(1000.0, 1001.5) and fc._same_time(1000.0, 4600.9) and not fc._same_time(1000.0, 1100.0),
          "modified times: equal within 2 s, or exactly an hour apart (a FAT drive across a clock change)")
    check(add("loras", name)["ok"] == 1 and fp.get_full_path("loras", name) == copy and read(copy) == read(style), "copied again: the new file")

    # ---- a copy that doesn't verify is thrown away
    ocopy = os.path.join(fastdir, "loras", "other.safetensors")
    okey = "loras/other.safetensors"
    real_sha = fc._sha256
    fc._sha256 = lambda p, cancelled=None: "0" * 64
    j = add("loras", "other.safetensors")
    fc._sha256 = real_sha
    check(j["failed"] == 1 and "verification" in j["results"][0]["error"] and not os.path.exists(ocopy) and not os.path.exists(ocopy + ".smf-copy")
          and okey not in fc._read(fastdir) and fp.get_full_path("loras", "other.safetensors") == other and os.path.exists(other),
          "what's read back from the fast drive doesn't match: nothing kept, the original stays in use")
    smf.hashing.store(other, "ab" * 32)
    j = add("loras", "other.safetensors")
    check(j["failed"] == 1 and "known SHA256" in j["results"][0]["error"] and not os.path.exists(ocopy),
          "what's read from the slow drive doesn't match the file's known SHA256: nothing copied")
    smf.hashing.store(other, hashlib.sha256(read(other)).hexdigest())

    # ---- room: the free-space floor
    real_free = fc.free_bytes
    smf.config.save({"fast_keep_free_gb": 2000 / 1024 ** 3})
    fc.reset()
    fc.free_bytes = lambda p: 6000  # 5000 needed, 2000 kept free
    j = add("loras", "other.safetensors")
    check(j["failed"] == 1 and "room" in j["results"][0]["error"] and not os.path.exists(ocopy), "not enough room above the free-space floor: refused")
    fc.free_bytes = lambda p: 8000
    check(add("loras", "other.safetensors")["ok"] == 1 and read(ocopy) == read(other), "enough room: copied")
    fc.free_bytes = real_free
    smf.config.save({"fast_keep_free_gb": 0})
    fc.reset()

    # ---- what can't go there
    third = put(T.LORA, "third.safetensors", os.urandom(100))
    fc._device = lambda p: "one"
    j = add("loras", "third.safetensors")
    its = [{"status": "present", "found_folder": "loras", "found_as": "third.safetensors"}]
    fc.annotate(its)
    check(j["failed"] == 1 and "own disk" in j["results"][0]["error"] and "fast" not in its[0], "a model on the fast drive's own disk: nothing to gain, not offered")
    fc._device = lambda p: "nvme" if p and os.path.abspath(p).startswith(nvme) else "usb"
    j = run("add", [{"folder": "loras", "name": "..\\..\\evil.safetensors"}, {"folder": "loras", "name": "nope.safetensors"},
                    {"folder": "lo ras", "name": "third.safetensors"}])
    check(j["failed"] == 3 and os.listdir(nvme) == ["ModelCache"], f"unsafe names, unknown models and odd folders are refused ({[r.get('error') for r in j['results']]})")
    check(fc._key_for("clip", "a.gguf") == "text_encoders/a.gguf" and fc._key_for("unet_gguf", "sub\\b.gguf") == "diffusion_models/sub/b.gguf",
          "a loader's own folder key lands in ComfyUI's folder name")
    os.remove(third)

    # ---- take it off: the copy goes, the original is where it always was
    j = run("remove", [key])
    check(j["ok"] == 1 and j["results"][0]["removed"] and not os.path.exists(copy) and os.path.exists(style)
          and fp.get_full_path("loras", name) == style and key not in fc._read(fastdir), "taken off: the copy is deleted, ComfyUI loads the original again")

    # ---- ComfyUI still has the copy open
    add("loras", name)
    real_unlink = fc._unlink

    def held(p):
        if os.path.normcase(p) == os.path.normcase(copy):
            raise PermissionError("in use")
        real_unlink(p)
    fc._unlink = held
    j = run("remove", [key])
    check(j["results"][0].get("pending") and os.path.exists(copy) and fp.get_full_path("loras", name) == style and state(key) == "removing",
          "copy still open in ComfyUI: it stops being loaded at once and is marked to go")
    j = add("loras", name)
    check(j["results"][0].get("skipped") and j["done_bytes"] == os.path.getsize(style) and fp.get_full_path("loras", name) == copy and state(key) == "ok",
          "copied again while it waits: the copy that's still there is used again, nothing is copied")
    run("remove", [key])
    fc._unlink = real_unlink
    check(fc.sweep() == 1 and not os.path.exists(copy) and key not in fc._read(fastdir), "...and is deleted once ComfyUI lets go of it")

    # ---- the original goes while its copy waits to be deleted: the copy may be the only one now, so it's kept
    add("loras", name)
    fc._unlink = held
    run("remove", [key])
    away = os.path.join(T.LORA, "Illustrious-away")
    os.rename(os.path.dirname(style), away)
    fc._unlink = real_unlink
    check(fc.sweep() == 0 and state(key) == "offline" and os.path.exists(copy), "waiting to be deleted when the original's drive goes: kept until it's back")
    fc._unlink = held
    os.rename(away, os.path.dirname(style))
    check(state(key) == "removing" and os.path.exists(copy), "...the drive is back with the original on it: waiting to be deleted again")
    data, mtime = read(style), os.stat(style).st_mtime
    os.remove(style)
    fc._unlink = real_unlink
    check(fc.sweep() == 0 and state(key) == "orphan" and os.path.exists(copy),
          "waiting to be deleted when the original is deleted: kept, and shown as possibly the only copy")
    put(T.LORA, "Illustrious/style.safetensors", os.urandom(300_002))
    check(fc.sweep() == 0 and state(key) == "stale" and read(copy) == data, "...or when the original becomes another file: kept too")
    put(T.LORA, "Illustrious/style.safetensors", data)
    os.utime(style, (mtime, mtime))
    check(state(key) is None and not os.path.exists(copy) and read(style) == data, "...and it goes once the original is there again as it was")

    # ---- the original is gone: the copy may be the only one, so it's never deleted without being told to
    add("loras", name)
    data = read(style)
    os.remove(style)
    check(fp.get_full_path("loras", name) is None and state(key) == "orphan" and os.path.exists(copy),
          "original deleted: the copy is kept and shown as possibly the only one")
    j = run("remove", [key])
    check(j["failed"] == 1 and "only copy" in j["results"][0]["error"] and os.path.exists(copy), "taking it off is refused")
    j = run("remove", [key], "put_back")
    check(j["ok"] == 1 and j["results"][0]["put_back"] and read(style) == data and not os.path.exists(copy) and smf.hashing.cached(style),
          "Put back: copied to where the original was, verified, then the copy is deleted")
    add("loras", name)
    os.remove(style)
    j = run("remove", [key], "delete")
    check(j["ok"] == 1 and not os.path.exists(copy) and not os.path.exists(style), "Delete: the copy goes when you say so")
    style2 = put(T.LORA, "Illustrious/style.safetensors", data)
    assert style2 == style

    # ---- the file a loader looks for next to the model comes along (ComfyUI-GGUF's mmproj for a Qwen text encoder)
    check([os.path.basename(x) for x in fc.companions(enc)] == [os.path.basename(proj)] and fc.companions(proj) == [] and fc.companions(style) == [],
          "a GGUF text encoder's mmproj is found by ComfyUI-GGUF's own rule; nothing for other files")
    ecopy = os.path.join(fastdir, "text_encoders", "qwen", os.path.basename(enc))
    pcopy = os.path.join(os.path.dirname(ecopy), os.path.basename(proj))
    ekey = "text_encoders/qwen/" + os.path.basename(enc)
    j = add("text_encoders", encname)
    check(j["ok"] == 1 and read(ecopy) == read(enc) and read(pcopy) == read(proj) and sorted(os.listdir(os.path.dirname(ecopy))) == sorted([os.path.basename(enc), os.path.basename(proj)])
          and fc._read(fastdir)[ekey]["extras"] == [os.path.basename(proj)] and fp.get_full_path("text_encoders", encname) == ecopy,
          "the mmproj is copied next to the encoder's copy (and no other model's mmproj)")

    # ---- the original's drive isn't connected
    os.rename(os.path.join(TE, "qwen"), os.path.join(TE, "qwen-away"))
    j = run("remove", [ekey])
    check(state(ekey) == "offline" and j["failed"] == 1 and "connected" in j["results"][0]["error"] and os.path.exists(ecopy),
          "original's folder not there (drive unplugged): the copy is kept until it's back")
    os.rename(os.path.join(TE, "qwen-away"), os.path.join(TE, "qwen"))
    j = run("remove", [ekey])
    check(state(ekey) is None and j["ok"] == 1 and not os.path.exists(ecopy) and not os.path.exists(pcopy) and os.path.exists(enc) and os.path.exists(proj)
          and not os.path.exists(os.path.join(fastdir, "text_encoders")), "taken off: what was copied with it goes too, never an original")

    # ---- the library moves the original (Organize): the copy is no use, and nothing is lost by dropping it
    moved = os.path.join(T.LORA, "SDXL", "other.safetensors")
    os.makedirs(os.path.dirname(moved))
    os.rename(other, moved)
    smf.hashing.rename(other, moved)
    check(os.path.exists(ocopy) and state(okey) is None and not os.path.exists(ocopy) and os.path.exists(moved),
          "original moved to another folder: its copy is dropped (the file is there under its new name)")

    # ---- stopped mid-copy
    part = os.path.join(fastdir, "loras", "part.safetensors")
    try:
        fc._copy_verified(style, part, cancelled=lambda: True)
        check(False, "a stopped copy raises")
    except fc.Cancelled:
        check(not os.path.exists(part) and not os.path.exists(part + ".smf-copy"), "stopped mid-copy: nothing left behind")

    # ---- a model always loads, whatever state the fast drive is in
    add("loras", name)
    real_index = fc._index
    fc._index = lambda: 1 / 0
    check(fp.get_full_path("loras", name) == style, "an error in the lookup: ComfyUI's own answer")
    fc._index = real_index
    os.remove(copy)
    check(fp.get_full_path("loras", name) == style and state(key) is None, "a copy deleted by hand: the original loads, the entry is dropped")

    # ---- folders that can't be the fast drive
    inside = os.path.join(T.LORA, "cache")
    smf.config.save({"fast_dir": inside})
    fc.reset()
    j = add("loras", name)
    check("models folder" in (fc.status()["problem"] or "") and j["failed"] == 1 and not os.path.exists(inside),
          "a folder inside a models folder is refused (every copy would be listed as a second model)")
    plain = os.path.join(nvme, "ComfyUI", "models")  # (a plain ComfyUI's own models folder: its type folders are in it)
    os.makedirs(plain)  # (there, as it always is: without a drive letter, a folder whose parent is missing counts as not connected)
    fp.models_dir = plain
    for bad, what in ((T.MODELS, "the shared models folder itself"), (os.path.dirname(T.MODELS), "a folder with the shared models folder inside it"),
                      (plain, "ComfyUI's own models folder"), (os.path.dirname(plain), "a folder with ComfyUI's own models folder inside it")):
        smf.config.save({"fast_dir": bad})
        fc.reset()
        j = add("loras", name)
        its = scan_items()
        info = fc.annotate(its)
        check("models folder" in (fc.status()["problem"] or "") and j["failed"] == 1 and "models folder" in j["results"][0]["error"]
              and not info["connected"] and "fast" not in its[0] and not os.path.exists(os.path.join(bad, "fast-drive.json"))
              and not os.path.exists(os.path.join(bad, "loras")), f"{what} is refused: copies would land where ComfyUI lists models")
    # ---- ...nor through a link: what counts is where a path leads
    links = os.path.join(nvme, "links")
    os.makedirs(links)
    os.makedirs(os.path.join(plain, "loras"))
    before = sorted(os.listdir(T.LORA))
    for i, (target, below, what) in enumerate(((plain, "", "a link to ComfyUI's own models folder"), (T.LORA, "", "a link to a folder of one type"),
                                               (plain, "loras", "a folder reached through such a link"), (plain, "cache", "a new folder reached through such a link"),
                                               (os.path.dirname(plain), "", "a link to a folder with a models folder inside it"))):
        ln = os.path.join(links, f"l{i}")
        make_link(target, ln)
        smf.config.save({"fast_dir": os.path.join(ln, below) if below else ln})
        fc.reset()
        j = add("loras", name)
        info = fc.annotate(scan_items())
        check("through a link" in (fc.status()["problem"] or "") and j["failed"] == 1 and "through a link" in j["results"][0]["error"] and not info["connected"]
              and os.listdir(os.path.join(plain, "loras")) == [] and os.listdir(plain) == ["loras"] and sorted(os.listdir(T.LORA)) == before,
              f"{what} is refused, and nothing is written behind it")
        drop_link(ln)
    # the other way round: the models folder is the link, and it leads into the fast folder
    real = os.path.join(nvme, "Real", "models")
    os.makedirs(real)
    fp.models_dir = os.path.join(links, "models")
    make_link(real, fp.models_dir)
    for bad, what in ((real, "the folder a linked models folder leads to"), (os.path.dirname(real), "a folder with that one inside it")):
        smf.config.save({"fast_dir": bad})
        fc.reset()
        j = add("loras", name)
        check("through a link" in (fc.status()["problem"] or "") and j["failed"] == 1 and os.listdir(real) == [], f"{what} is refused")
    drop_link(fp.models_dir)
    del fp.models_dir
    # a link to an ordinary folder is as good as the folder
    apart = os.path.join(nvme, "Apart")
    os.makedirs(apart)
    ln = os.path.join(links, "apart")
    make_link(apart, ln)
    smf.config.save({"fast_dir": ln})
    fc.reset()
    j = add("loras", name)
    lcopy = os.path.join(ln, "loras", name)
    check(fc.status()["problem"] is None and j["ok"] == 1 and fp.get_full_path("loras", name) == lcopy and read(lcopy) == read(style),
          "a link to a folder of its own still works as the fast drive")
    j = run("remove", [key])
    check(j["ok"] == 1 and not os.path.exists(lcopy) and os.path.exists(style), "...and copies are taken off it again")
    # (the hash cache knows files by where they really are: the copy itself, seen there, isn't a second file)
    j = add("loras", name)
    os.rename(style, style + ".away")
    smf.hashing.store(lcopy, fc._sha256(lcopy))
    fc.reset()
    fc.sweep()
    check(j["ok"] == 1 and state(key) == "orphan" and os.path.exists(lcopy), "...and the only copy there isn't taken for a second file and tidied away")
    os.rename(style + ".away", style)
    run("remove", [key])
    drop_link(ln)

    # ---- the folder an original was in became a link into the fast folder: original and copy are one file, the only one
    smf.config.save({"fast_dir": fastdir})
    fc.reset()
    one = put(T.LORA, "Joined/one.safetensors", os.urandom(800))
    data, onekey = read(one), "loras/Joined/one.safetensors"
    add("loras", os.path.join("Joined", "one.safetensors"))
    ocp = os.path.join(fastdir, "loras", "Joined", "one.safetensors")
    shutil.rmtree(os.path.dirname(one))
    make_link(os.path.dirname(ocp), os.path.dirname(one))
    fc.reset()
    fc.sweep()
    j = run("remove", [onekey])
    check(state(onekey) == "orphan" and j["failed"] == 1 and "only copy" in j["results"][0]["error"] and read(ocp) == data,
          "original and copy are one file, through a link: Take off keeps it")
    j = run("remove", [onekey], "put_back")
    check(j["failed"] == 1 and "same file" in j["results"][0]["error"] and read(ocp) == data, "...and so does Put back")
    drop_link(os.path.dirname(one))
    os.makedirs(os.path.dirname(one))
    j = run("remove", [onekey], "put_back")
    check(j["ok"] == 1 and read(one) == data and not os.path.exists(ocp), "...which works once the link is a folder again")
    shutil.rmtree(os.path.dirname(one))
    drive = os.path.splitdrive(nvme)[0] + os.sep  # ("E:\\": a whole drive as the fast folder, or as a models folder)
    check(fc._under(nvme, drive) and fc._under(drive, drive) and fc._within(os.path.join(drive, "loras", "x.safetensors"), drive)
          and not fc._under(drive, nvme) and not fc._under(nvme + "2", nvme), "inside a folder: a whole drive counts as a folder too, a name that only starts the same doesn't")
    smf.config.save({"fast_dir": "cache"})
    fc.reset()
    st = fc.status()
    check(st["dir"] is None and "full path" in (st["problem"] or ""), "a relative folder is refused")
    smf.config.save({"fast_dir": "Q:\\definitely-not-here\\cache" if os.name == "nt" else "/definitely-not-here/cache"})
    fc.reset()
    j = add("loras", name)
    its = scan_items()
    info = fc.annotate(its)
    check(not fc.status()["connected"] and j["failed"] == 1 and "connected" in j["results"][0]["error"] and not info["connected"]
          and "fast" not in its[0] and fp.get_full_path("loras", name) == style, "fast drive not connected: nothing offered, models load from the originals")
    smf.config.save({"fast_dir": fastdir})
    fc.reset()

    # ---- a file that's already where a copy would go isn't the fast drive's: never replaced, so never deleted
    mine = put(fastdir, "loras/Illustrious/style.safetensors", b"my own file")
    j = add("loras", name)
    check(j["failed"] == 1 and "isn't one of the fast drive's copies" in j["results"][0]["error"] and read(mine) == b"my own file"
          and key not in fc._read(fastdir) and fp.get_full_path("loras", name) == style and os.listdir(os.path.dirname(mine)) == ["style.safetensors"],
          f"a file of that name was in the fast folder already: not replaced, not listed, the original stays in use ({j.get('results')})")
    os.remove(mine)
    theirs = put(fastdir, "text_encoders/qwen/" + os.path.basename(proj), b"another projector")
    j = add("text_encoders", encname)
    check(j["failed"] == 1 and read(theirs) == b"another projector" and not os.path.exists(ecopy) and ekey not in fc._read(fastdir),
          "...the same for the file that goes beside a model: nothing is copied over it, and the model isn't copied either")
    try:
        fc._copy_verified(style, theirs)
        check(False, "the copy routine refuses a file that's there")
    except FileExistsError:
        check(read(theirs) == b"another projector" and not os.path.exists(theirs + ".smf-copy"),
              "the copy routine itself keeps a file that's there, unless it's told the file is the fast drive's own")
    os.remove(theirs)

    # ---- the list is believed only where it stays inside the fast folder: it may not be this ComfyUI's own
    #      (a drive from another PC, a hand edit), and what it names gets deleted
    thesis = put(nvme, "thesis.safetensors", b"not a copy")
    listed = put(fastdir, "loras/listed.safetensors", read(style))
    shutil.copystat(style, listed)
    so = os.stat(style)
    row = {"source": style, "size": so.st_size, "mtime": so.st_mtime, "sha256": "", "removing": True}  # (as if waiting to be deleted)
    smf.config._write_path(fc._manifest(fastdir), {"version": 1, "entries": {
        "../thesis.safetensors": dict(row), "loras/../../thesis.safetensors": dict(row), "loras\\..\\..\\thesis.safetensors": dict(row),
        thesis.replace("\\", "/"): dict(row), "/thesis.safetensors": dict(row), "loras/relative.safetensors": dict(row, source="thesis.safetensors"),
        "loras/listed.safetensors": dict(row, extras=["..\\..\\thesis.safetensors", "../../thesis.safetensors", "fine.gguf"])}})
    fc.reset()
    got = fc._read(fastdir)
    check(list(got) == ["loras/listed.safetensors"] and got["loras/listed.safetensors"]["extras"] == ["fine.gguf"],
          f"a list from elsewhere: entries that lead out of the folder, and paths where a file name belongs, are left out ({list(got)})")
    check(fc.sweep() == 1 and not os.path.exists(listed) and read(thesis) == b"not a copy" and not fc._read(fastdir),
          "...so tidying up deletes the copy in the folder, and nothing outside it")
    try:
        fc._key_for("..", "x.safetensors")
        check(False, "'..' isn't a model folder")
    except ValueError:
        check(True, "'..' isn't a model folder")
    elsewhere = os.path.join(nvme, "elsewhere")
    os.makedirs(elsewhere)
    lonely = put(fastdir, "loras/lonely.safetensors", b"the only copy")
    lkey = "loras/lonely.safetensors"
    smf.config._write_path(fc._manifest(fastdir), {"version": 1, "entries": {
        lkey: {"source": os.path.join(elsewhere, "__init__.py"), "size": 13, "mtime": 1.0, "sha256": ""}}})
    fc.reset()
    j = run("remove", [lkey], "put_back")
    check(state(lkey) == "orphan" and j["failed"] == 1 and "aren't listed" in j["results"][0]["error"] and os.listdir(elsewhere) == [] and os.path.exists(lonely),
          f"Put back writes only where models are listed from, whatever the list says ({j.get('results')})")
    j = run("remove", [lkey], "delete")
    check(j["ok"] == 1 and not os.path.exists(lonely) and not fc._read(fastdir), "...and such a copy can still be deleted")

    # ---- a link inside the fast folder that leads out of it: nothing is copied through it, nothing deleted behind it
    linked = put(T.LORA, "Linked/z.safetensors", os.urandom(700))
    out_dir = os.path.join(nvme, "out")
    os.makedirs(out_dir)
    link = os.path.join(fastdir, "loras", "Linked")
    os.makedirs(os.path.dirname(link), exist_ok=True)
    make_link(out_dir, link)
    j = add("loras", os.path.join("Linked", "z.safetensors"))
    check(j["failed"] == 1 and "leads out" in j["results"][0]["error"] and os.listdir(out_dir) == [], f"a copy isn't made through a link that leads out of the fast folder ({j.get('results')})")
    behind = put(out_dir, "z.safetensors", b"someone's file")
    zkey = "loras/Linked/z.safetensors"
    smf.config._write_path(fc._manifest(fastdir), {"version": 1, "entries": {zkey: {"source": linked, "size": 700, "mtime": os.stat(linked).st_mtime, "sha256": ""}}})
    fc.reset()
    check(fc._delete_copy(fastdir, zkey) and read(behind) == b"someone's file" and os.path.isdir(link) and not fc._read(fastdir),
          "...and a file behind such a link isn't deleted: it's only taken off the list")
    os.remove(behind)
    drop_link(link)
    shutil.rmtree(os.path.dirname(linked))

    # ---- HTTP
    from aiohttp import web, ClientSession

    async def http():
        routes = web.RouteTableDef()
        smf.routes.register(routes)
        app = web.Application()
        app.add_routes(routes)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}/sm-fetcher"
        refs = [{"key": "1", "node_type": "LoraLoader", "widget": "lora_name", "value": name}]
        out = {}

        async def wait(s):
            while True:
                async with s.get(url + "/fast/job") as r:
                    jb = await r.json()
                if jb["status"] != "running":
                    return jb
                await asyncio.sleep(0.02)
        try:
            async with ClientSession() as s:
                async with s.post(url + "/scan", json={"refs": refs}) as r:
                    out["scan"] = await r.json()
                async with s.post(url + "/fast/add", json={"models": []}) as r:
                    out["empty"] = r.status
                smf.busy.begin("Organizing")
                async with s.post(url + "/fast/add", json={"models": [{"folder": "loras", "name": name}]}) as r:
                    out["busy"] = (r.status, (await r.json()).get("error"))
                smf.busy.end("Organizing")
                async with s.post(url + "/fast/add", json={"models": [{"folder": "loras", "name": name}, {"folder": 3}]}) as r:
                    out["add"] = (r.status, await r.json())
                out["added"] = await wait(s)
                out["copied"] = os.path.exists(copy)
                async with s.post(url + "/scan", json={"refs": refs}) as r:
                    out["scan2"] = await r.json()
                async with s.get(url + "/fast/status") as r:
                    out["status"] = await r.json()
                os.remove(style)  # (the original is gone: its copy is kept unless the request says what to do with it)
                async with s.post(url + "/fast/remove", json={"keys": [key], "lone": "anything"}) as r:
                    out["remove0"] = r.status
                out["kept"] = (await wait(s), os.path.exists(copy))
                async with s.post(url + "/fast/remove", json={"keys": [key], "lone": "put_back"}) as r:
                    out["remove"] = r.status
                out["removed"] = await wait(s)
                async with s.post(url + "/fast/remove", json={}) as r:
                    out["nothing"] = r.status
                async with s.post(url + "/fast/cancel") as r:
                    out["cancel"] = r.status
            return out
        finally:
            await runner.cleanup()
    o = asyncio.run(http())
    check(o["scan"]["fast"]["dir"] == os.path.normpath(fastdir) and o["scan"]["items"][0].get("fast") == "can",
          f"the open workflow's scan says what can go on the fast drive ({o['scan'].get('fast')})")
    check(o["empty"] == 400 and o["nothing"] == 400 and o["cancel"] == 200, "nothing to do → 400")
    check(o["busy"][0] == 409 and "Organizing" in o["busy"][1], "another library operation running → 409 naming it")
    check(o["add"][0] == 200 and o["add"][1]["total"] == 1 and o["added"]["ok"] == 1 and o["copied"], "copied through the route (a malformed entry is left out)")
    check(o["scan2"]["items"][0].get("fast") == "on" and [x["key"] for x in o["status"]["entries"]] == [key], "the scan and the status route show it there")
    check(o["remove0"] == 200 and o["kept"][0]["failed"] == 1 and o["kept"][1], "through the route, a copy whose original is gone is kept (an unknown `lone` counts as none)")
    check(o["remove"] == 200 and o["removed"]["ok"] == 1 and o["removed"]["results"][0]["put_back"] and not os.path.exists(copy) and os.path.exists(style),
          "...and put back through the route")

    fc._device = real_device
    print("\nFAILED: %d" % check.failed if check.failed else "\nALL PASSED")
    shutil.rmtree(T.ROOT, ignore_errors=True)
    shutil.rmtree(nvme, ignore_errors=True)
    sys.exit(1 if check.failed else 0)


if __name__ == "__main__":
    main()
