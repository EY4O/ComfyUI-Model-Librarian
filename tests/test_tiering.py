"""SSD/HDD storage tiers: usage tracking, archive suggestions, verified archive/restore, restore after use."""
import asyncio
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import types

import test_shared as T
from test_organize import damaged_copies, other_drive  # stand-ins: a second drive, a copy that arrives damaged

check = T.check


def install_folder_paths(roots: dict):
    """A folder_paths stub that, like ComfyUI's, supports extra folders per type."""
    fp = sys.modules["folder_paths"]
    fp.folder_names_and_paths = {k: (v, set()) for k, v in roots.items()}

    def get_folder_paths(k):
        return list(roots.get(k, []))

    def add_model_folder_path(k, p, is_default=False):
        lst = roots.setdefault(k, [])
        if p not in lst:
            lst.insert(0, p) if is_default else lst.append(p)
        fp.folder_names_and_paths[k] = (lst, set())

    def get_filename_list(k):
        seen = []
        for r in roots.get(k, []):
            for dp, _, fns in os.walk(r):
                for fn in fns:
                    if fn.endswith((".safetensors", ".gguf")):
                        rel = os.path.relpath(os.path.join(dp, fn), r)
                        if rel not in seen:
                            seen.append(rel)
        return seen

    def get_full_path(k, name):
        for r in roots.get(k, []):
            p = os.path.join(r, name)
            if os.path.isfile(p):
                return p
        return None
    fp.get_folder_paths, fp.add_model_folder_path = get_folder_paths, add_model_folder_path
    fp.get_filename_list, fp.get_full_path = get_filename_list, get_full_path


def put(rel, data=b"\0" * 4096):
    p = os.path.join(T.LORA, *rel.split("/"))
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "wb").write(data)
    return p


def main():
    base, user = T.fake_install("Tier")
    hdd = tempfile.mkdtemp(prefix="smf_hdd_")
    idle = put("Illustrious/idle.safetensors", os.urandom(300_000))
    open(os.path.splitext(idle)[0] + ".preview.png", "wb").write(b"png")
    busy_f = put("Illustrious/busy.safetensors", os.urandom(1000))
    fresh = put("fresh.safetensors", os.urandom(1000))
    smf = T.load_smf(base, user)
    roots = {"loras": [T.LORA]}
    install_folder_paths(roots)

    # ---- which models does a queued prompt use?
    prompt = {
        "1": {"class_type": "LoraLoader", "inputs": {"lora_name": "Illustrious\\busy.safetensors", "strength_model": 1}},
        "2": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "ck.safetensors"}},
        "3": {"class_type": "Lora Loader (LoraManager)", "inputs": {"text": "x", "loras": {"__value__": [
            {"name": "lmA", "strength": 1, "active": True}, {"name": "lmOff", "strength": 1, "active": False}]}}},
        "4": {"class_type": "Text (LoraManager)", "inputs": {"text": "cat <lora:inText:0.5>"}},
        "5": {"class_type": "Power Lora Loader (rgthree)", "inputs": {"lora_1": {"on": True, "lora": "rg.safetensors", "strength": 1},
                                                                       "lora_2": {"on": False, "lora": "rgOff.safetensors"}}},
        "6": {"class_type": "KSampler", "inputs": {"sampler_name": "euler", "seed": 1}},
    }
    got = set(smf.tiering.models_in_prompt(prompt))
    want = {("loras", "Illustrious\\busy.safetensors"), ("checkpoints", "ck.safetensors"), ("loras", "lmA"),
            ("loras", "inText"), ("loras", "rg.safetensors")}
    check(got == want, f"models found in a prompt: plain, LM list, <lora:> text, rgthree; inactive skipped ({got ^ want or 'ok'})")

    more = {"1": {"class_type": "Stack", "inputs": {"data": json.dumps([{"lora": "a.safetensors"}]), "names": "b.safetensors\nsub/c.safetensors", "text": "a cat, <lora:x:1>"}}, "2": {"class_type": "Y", "inputs": {"model": "llava-x", "s": "z_1 style"}}}
    check(set(smf.tiering.models_in_prompt(more)) == {("*", "a.safetensors"), ("*", "b.safetensors"), ("*", "sub/c.safetensors")}, f"names in JSON text and several in one text ({smf.tiering.models_in_prompt(more)})")
    check(smf.usage.in_prompt(more, ["llava-x/model-00001-of-00002.safetensors", "z_1.safetensors", "cat.safetensors", "q/model.safetensors"]) == ["llava-x/model-00001-of-00002.safetensors", "z_1.safetensors"], "a model loaded by its folder's name")

    # ---- suggestions: idle for N days (first-seen counts for never-used models)
    smf.config.save({"archive_dir": hdd, "archive_after_days": 30, "archive_sections": ["loras"]})
    check(smf.config.load()["archive_sections"] == ["loras"], "archive sections saved as a plain list")
    smf.tiering.reset_cache()
    smf.tiering.plan()  # first look: everything gets first_seen = now
    k_idle = smf.tiering.key_for("loras", "idle.safetensors")
    smf.config.update_json("usage.json", {}, lambda u: u["first_seen"].__setitem__(k_idle, time.time() - 40 * 86400))
    k_busy = smf.tiering.key_for("loras", "busy.safetensors")
    smf.config.update_json("usage.json", {}, lambda u: u["first_seen"].__setitem__(k_busy, time.time() - 90 * 86400))
    wild = {"1": {"class_type": "ImpactWildcardEncode", "inputs": {"text": "a cat <lora:sub/detailer:0.8> <lora:Bare>, plain"}}}
    check(smf.usage.in_prompt(wild, ["x/detailer.safetensors", "bare.safetensors", "plain.safetensors"]) == ["x/detailer.safetensors", "bare.safetensors"], "<lora:...> in another node's text, with and without a strength")
    parts = [f"{d}/model-0000{i}-of-00002.safetensors" for d in ("llava-a", "llava-b") for i in (1, 2)]
    inv, smf.paths.Inventory = smf.paths.Inventory, lambda: type("I", (), {"lists": {"text_encoders": set(parts)}})
    try:
        for d in ("llava-a", "llava-b"):
            got = smf.tiering._also_named({"1": {"class_type": "X", "inputs": {"m": d}}}, [])
            check([n for _, n in got] == [p for p in parts if p.startswith(d)], f"one of two models whose files have the same names, by its folder ({got})")
    finally:
        smf.paths.Inventory = inv
    smf.tiering.record_use(smf.tiering.models_in_prompt(prompt))  # busy was used just now
    p = smf.tiering.plan()
    ready = {x["name"] for x in p["ready"]}
    check(ready == {"idle.safetensors"}, f"only the idle model is suggested ({ready})")
    check(p["connected"] and p["free"] > 0, "archive drive connected, free space reported")
    check(p["goal"] and p["goal"]["goal"] is None and p["goal"]["free"] > 0, "SSD free space reported; no goal set")

    # ---- free-space goal: least recently used models added until the goal would be met
    k_fresh = smf.tiering.key_for("loras", "fresh.safetensors")
    smf.config.update_json("usage.json", {}, lambda u: u["first_seen"].__setitem__(k_fresh, time.time() - 20 * 86400))
    real_free = smf.tiering.free_bytes
    smf.tiering.free_bytes = lambda path: 0
    GB = 1024 ** 3
    smf.config.save({"free_goal_gb": 200_000 / GB})  # idle.safetensors (300 KB) alone covers it
    g = smf.tiering.plan()
    check(g["goal"]["reachable"] and g["goal"]["picked"] == 0 and {x["name"] for x in g["ready"]} == {"idle.safetensors"},
          "goal already met by the time-based suggestions: nothing added")
    smf.config.save({"free_goal_gb": 600_000 / GB})
    g = smf.tiering.plan()
    reasons = {x["name"]: x["reason"] for x in g["ready"]}
    check(reasons == {"idle.safetensors": "idle", "fresh.safetensors": "goal"},
          f"below the goal: least recently used model added, the one used just now protected ({reasons})")
    check(not g["goal"]["reachable"] and g["goal"]["after"] == 301_000 and g["ready"][0]["name"] == "fresh.safetensors",
          "goal out of reach is reported; goal suggestions listed first")
    smf.config.save({"protect_days": 0})
    g = smf.tiering.plan()
    check({x["name"] for x in g["ready"]} == {"idle.safetensors", "fresh.safetensors", "busy.safetensors"}, "protection period 0: recently used models allowed")
    smf.config.save({"free_goal_gb": 0, "protect_days": 14})
    smf.tiering.free_bytes = real_free
    check({x["name"] for x in smf.tiering.plan()["ready"]} == {"idle.safetensors"}, "goal off: back to time-based suggestions")

    # ---- archive (verified), names unchanged, sidecars moved, undoable
    async def run_job(kind, ids):
        await smf.tiering.start_job(kind, ids)
        while smf.tiering.job_status()["status"] == "running":
            await asyncio.sleep(0.05)
        return smf.tiering.job_status()
    idle_id = next(x["id"] for x in p["ready"])
    j = asyncio.run(run_job("archive", [idle_id]))
    arch = os.path.join(hdd, "loras", "Illustrious", "idle.safetensors")
    check(j["ok"] == 1 and os.path.isfile(arch) and not os.path.exists(idle), "archived: moved to <archive>/loras/... (ComfyUI's names) and gone from the SSD")
    check(os.path.isfile(os.path.splitext(arch)[0] + ".preview.png"), "sidecar moved with it")
    check(os.path.join(hdd, "loras") in roots["loras"], "archive folder registered with ComfyUI")
    check(os.path.join("Illustrious", "idle.safetensors") in sys.modules["folder_paths"].get_filename_list("loras"),
          "ComfyUI still lists it under the same name")
    check(smf.hashing.cached(arch) is not None, "hash cache follows the file")
    p = smf.tiering.plan()
    check([x["name"] for x in p["archived"]] == ["idle.safetensors"] and not p["ready"], "plan shows it as archived")
    lib = {e["name"]: smf.library.public(e) for e in smf.library.build("loras")}
    check(lib["idle.safetensors"]["archived"] and not lib["busy.safetensors"]["archived"], "Library flags archived models")
    check(not any(m["name"] == "idle.safetensors" for m in smf.organize.plan(["loras"], "full")["moves"]), "Organize leaves the archive alone")
    run = smf.organize.history()[0]
    check(run["kind"] == "archive", "archive run logged (undo via Organize history)")

    # ---- drive disconnected -> refused, nothing touched
    smf.config.save({"archive_dir": "Q:\\definitely-not-here"})
    smf.tiering.reset_cache()
    fresh_id = next(e["id"] for e in smf.library.build("loras") if e["name"] == "fresh.safetensors")
    j = asyncio.run(run_job("archive", [fresh_id]))
    check(j["failed"] == 1 and "connected" in j["results"][0]["error"] and os.path.exists(fresh), "disconnected drive: refused, file untouched")
    smf.config.save({"archive_dir": hdd})
    smf.tiering.reset_cache()

    # ---- restore after use: prompt uses the archived model -> back on the SSD when the queue is idle
    smf.tiering.on_prompt({"prompt": {"1": {"class_type": "LoraLoader", "inputs": {"lora_name": os.path.join("Illustrious", "idle.safetensors")}}}})
    def reported():
        return any(e["kind"] == "restored" and e.get("auto") for e in smf.tiering.events())
    for _ in range(80):  # the event is recorded after the move (and its history entry), and the lock goes last: wait for all
        if os.path.exists(idle) and not os.path.exists(arch) and reported() and not smf.busy.current():
            break
        time.sleep(0.25)
    check(os.path.exists(idle) and not os.path.exists(arch), "used while archived -> moved back to the SSD automatically")
    check(os.path.isfile(os.path.splitext(idle)[0] + ".preview.png"), "its sidecar came back too")
    check(reported(), "restore reported to the UI (LM rescan + toast)")

    # ---- restore while the archive copy is still open (ComfyUI loaded it from the HDD)
    j = asyncio.run(run_job("archive", [next(e["id"] for e in smf.library.build("loras") if e["name"] == "idle.safetensors")]))
    check(j["ok"] == 1 and os.path.exists(arch), "archived again")
    held = open(arch, "rb")
    try:
        smf.tiering._restore_path(arch)
        check(os.path.exists(idle), "copied back to the SSD even though the HDD copy is open")
        still = os.path.exists(arch)
        cleanup = smf.tiering._usage()["cleanup"]
        check(not still or arch in cleanup, "HDD copy that couldn't be removed is remembered for cleanup")
    finally:
        held.close()
    smf.tiering.retry_cleanup()
    check(not os.path.exists(arch) and not smf.tiering._usage()["cleanup"], "cleanup retried once it's no longer in use")

    # ---- restore when the SSD already has a file with that name
    j = asyncio.run(run_job("archive", [next(e["id"] for e in smf.library.build("loras") if e["name"] == "idle.safetensors")]))
    archived_bytes = open(arch, "rb").read()
    open(idle, "wb").write(b"a different file")
    try:
        smf.tiering._restore_path(arch)
        check(False, "different SSD file: refused")
    except FileExistsError as ex:
        check("both kept" in str(ex), "different SSD file with the same name: refused")
    check(os.path.exists(arch) and open(arch, "rb").read() == archived_bytes, "...and the HDD copy is NOT deleted")
    open(idle, "wb").write(archived_bytes)
    smf.tiering._restore_path(arch)
    check(not os.path.exists(arch) and os.path.exists(idle), "identical SSD file: the redundant HDD copy is removed")

    # ---- the cleanup list is only a note of what to look at: a listed archive file is deleted
    #      only while its copy on the SSD is there and is the same file
    def listed():
        return smf.tiering._usage()["cleanup"]

    def note(p):  # what a failed delete leaves there (and what versions before 1.30.5 never took off again)
        smf.config.update_json("usage.json", {}, lambda u: u.setdefault("cleanup", []).append(p))

    def lib_id(archived):
        return next(e["id"] for e in smf.library.build("loras")
                    if e["name"] == "idle.safetensors" and smf.tiering.is_archived(e["path"]) == archived)

    asyncio.run(run_job("archive", [lib_id(False)]))
    held = open(arch, "rb")  # ComfyUI loaded it from the HDD and still has it open
    try:
        smf.tiering._restore_path(arch)
    finally:
        held.close()
    if not os.path.exists(arch):  # (where an open file can be deleted: set up what Windows leaves)
        shutil.copy2(idle, arch)
        note(arch)
    check(os.path.exists(idle) and arch in listed(), "back on the SSD while the HDD copy was open: the HDD copy is listed")
    j = asyncio.run(run_job("restore", [lib_id(True)]))  # the user brings the leftover entry back
    check(j["ok"] == 1 and not os.path.exists(arch) and arch not in listed(), "the leftover HDD copy removed another way: it comes off the list")
    note(arch)  # (an older version left it listed)
    j = asyncio.run(run_job("archive", [lib_id(False)]))
    check(j["ok"] == 1 and os.path.exists(arch) and not os.path.exists(idle) and arch not in listed(),
          "archived again: the HDD file is the only copy, and archiving takes it off the list")
    note(arch)  # the list as an older version left it: the only copy, listed for removal
    n = smf.tiering.retry_cleanup()
    check(n == 0 and os.path.exists(arch) and open(arch, "rb").read() == archived_bytes,
          "listed, but there is no copy on the SSD: NOT deleted (it is the only copy)")
    check(arch not in listed(), "...and it comes off the list")
    open(idle, "wb").write(b"another file with this name")
    note(arch)
    n = smf.tiering.retry_cleanup()
    check(n == 0 and os.path.exists(arch) and arch not in listed(), "listed, and the SSD has a different file of that name: NOT deleted")
    os.remove(idle)
    note(fresh)  # a path that isn't in the archive at all (a damaged or edited list)
    n = smf.tiering.retry_cleanup()
    check(n == 0 and os.path.exists(fresh) and fresh not in listed(), "a listed path outside the archive is never deleted")
    note(arch)
    smf.config.save({"archive_dir": "Q:\\definitely-not-here"})
    smf.tiering.reset_cache()
    n = smf.tiering.retry_cleanup()
    check(n == 0 and arch in listed() and os.path.exists(arch), "archive drive away: nothing is checked or dropped, the list waits")
    smf.config.save({"archive_dir": hdd})
    smf.tiering.reset_cache()
    smf.tiering._restore_path(arch)
    check(os.path.exists(idle) and not os.path.exists(arch) and arch not in listed(), "brought back: the HDD copy is removed and off the list")
    shutil.copy2(idle, arch)  # a leftover that IS redundant: the same file is on the SSD
    note(arch)
    n = smf.tiering.retry_cleanup()
    check(n == 1 and not os.path.exists(arch) and os.path.exists(idle) and not listed(), "listed, and the same file is on the SSD: removed")

    # ---- undo an archive run
    j = asyncio.run(run_job("archive", [next(e["id"] for e in smf.library.build("loras") if e["name"] == "idle.safetensors")]))
    rid = next(r["id"] for r in smf.organize.history() if r["kind"] == "archive")
    smf.organize.undo(rid)
    check(os.path.exists(idle) and not os.path.exists(arch), "Undo brings an archived model back")

    # ---- The parts from here on each start from the same place (idle.safetensors on the SSD and nowhere
    #      else), and one that stops with an error is one failed check: the others still run.
    good = archived_bytes

    def part(fn):
        for p in (arch, os.path.splitext(arch)[0] + ".preview.png"):
            if os.path.exists(p):
                os.remove(p)
        open(idle, "wb").write(good)
        open(os.path.splitext(idle)[0] + ".preview.png", "wb").write(b"png")
        try:
            fn()
        except Exception as ex:
            check(False, f"{fn.__name__} stopped: {type(ex).__name__}: {ex}")

    def newest(kind):
        return next(r["id"] for r in smf.organize.history() if r["kind"] == kind)

    def in_history(rid):
        return any(r["id"] == rid for r in smf.organize.history())

    # ---- Undo between two drives: the copy back is checked like the copy out
    def undo_between_drives():
        asyncio.run(run_job("archive", [lib_id(False)]))
        rid = newest("archive")
        with other_drive(hdd), damaged_copies():
            u = smf.organize.undo(rid)
        check(not u["ok"] and open(arch, "rb").read() == good and not os.path.exists(idle),
              f"Undo of an archive run with a copy that arrives damaged: refused, the archive copy kept, nothing under the model's name on the SSD ({u.get('failed')})")
        check(in_history(rid) and [x["name"] for x in smf.tiering.plan()["archived"]] == ["idle.safetensors"], "...the run stays in the history and the model stays archived")
        with other_drive(hdd):
            u = smf.organize.undo(rid)
        check(u["ok"] and open(idle, "rb").read() == good and not os.path.exists(arch) and not in_history(rid)
              and smf.hashing.cached(idle) == hashlib.sha256(good).hexdigest(), "with a sound copy the same Undo brings it back, and the hash on record is the one read back")
        asyncio.run(run_job("archive", [lib_id(False)]))
        j = asyncio.run(run_job("restore", [lib_id(True)]))
        rid = newest("restore")
        with other_drive(hdd), damaged_copies():
            u = smf.organize.undo(rid)
        check(j["ok"] == 1 and not u["ok"] and open(idle, "rb").read() == good and not os.path.exists(arch) and in_history(rid),
              "Undo of a restore run with a damaged copy: refused, the model stays on the SSD, the run stays in the history")
        with other_drive(hdd):
            u = smf.organize.undo(rid)
        check(u["ok"] and open(arch, "rb").read() == good and not os.path.exists(idle) and [x["name"] for x in smf.tiering.plan()["archived"]] == ["idle.safetensors"],
              "with a sound copy it is in the archive again")
    part(undo_between_drives)

    # ---- bring-back when the SSD has no room: nothing is copied, it is said once, and it is looked at again after each prompt
    def no_room_on_the_ssd():
        def leftovers():
            return [f for dp, _dn, fns in os.walk(T.LORA) for f in fns if f.endswith(".smf-copy")]

        def use_it():
            """A queued prompt loads the archived model. -> what the tiers then report about it."""
            t0 = time.time()
            smf.tiering._after_prompt([("loras", os.path.join("Illustrious", "idle.safetensors"))])
            for _ in range(500):
                if smf.tiering._worker is None and not smf.tiering._restore_q:
                    break
                time.sleep(0.02)
            return [e for e in smf.tiering.events() if e["time"] >= t0 and e.get("name") == "idle.safetensors"]

        asyncio.run(run_job("archive", [lib_id(False)]))
        real_free, real_time = smf.tiering.free_bytes, smf.tiering.time
        smf.tiering.free_bytes = lambda path: 100_000  # the SSD is nearly full
        smf.tiering.time = types.SimpleNamespace(time=time.time, sleep=lambda s: time.sleep(0.02))  # (the worker waits 5 s before each pass)
        try:
            try:
                smf.tiering._restore_path(arch)
                check(False, "no room on the SSD: the copy isn't started")
            except OSError as ex:
                check("Not enough room" in str(ex) and "stays on the archive drive" in str(ex), f"no room on the SSD: the copy isn't started, and the message says where the model is ({ex})")
            check(os.path.exists(arch) and not os.path.exists(idle) and not leftovers(), "...nothing was written to the SSD")
            j = asyncio.run(run_job("restore", [lib_id(True)]))
            check(j["failed"] == 1 and "Not enough room" in j["results"][0]["error"] and os.path.exists(arch), "Bring back to SSD says the same")
            ev = use_it()
            check([e["kind"] for e in ev] == ["error"] and ev[0].get("no_room") and "Not enough room" in ev[0]["error"]
                  and os.path.exists(arch) and not os.path.exists(idle) and not leftovers(), "used while archived, SSD full: nothing copied, one notice")
            check(smf.tiering.plan().get("no_room") == ["idle.safetensors"], "Storage shows it as waiting for room")
            ev = use_it()
            check(ev == [] and os.path.exists(arch) and not os.path.exists(idle), "used again, still no room: looked at again, no copy and no second notice")
            smf.tiering.free_bytes = real_free
            ev = use_it()
            check([e["kind"] for e in ev] == ["restored"] and open(idle, "rb").read() == good and not os.path.exists(arch)
                  and smf.tiering.plan().get("no_room") == [], "room again: it comes back after the next run that uses it")
        finally:
            smf.tiering.free_bytes, smf.tiering.time = real_free, real_time
    part(no_room_on_the_ssd)

    # ---- a model type with two folders on the SSD (Stability Matrix: Lora and LyCORIS are both "loras"):
    #      a model returns to the folder it was archived from, not to the type's first folder
    lyco_root = os.path.join(T.MODELS, "LyCORIS")
    os.makedirs(lyco_root)
    roots["loras"].insert(1, lyco_root)

    def back_to_its_own_folder():
        lyco = os.path.join(lyco_root, "Styles", "lyco.safetensors")
        os.makedirs(os.path.dirname(lyco))
        open(lyco, "wb").write(os.urandom(5000))
        open(os.path.splitext(lyco)[0] + ".preview.png", "wb").write(b"png")
        wrong = os.path.join(T.LORA, "Styles", "lyco.safetensors")
        arch_l = os.path.join(hdd, "loras", "Styles", "lyco.safetensors")

        def lyco_id(archived):
            return next(e["id"] for e in smf.library.build("loras") if e["name"] == "lyco.safetensors" and smf.tiering.is_archived(e["path"]) == archived)

        def there_and_back(prepare):
            j1 = asyncio.run(run_job("archive", [lyco_id(False)]))
            ok = j1["ok"] == 1 and os.path.isfile(arch_l) and not os.path.exists(lyco)
            prepare()
            j2 = asyncio.run(run_job("restore", [lyco_id(True)]))
            ok = ok and j2["ok"] == 1 and os.path.isfile(lyco) and os.path.isfile(os.path.splitext(lyco)[0] + ".preview.png") \
                and not os.path.exists(wrong) and not os.path.exists(arch_l)
            if os.path.exists(wrong):  # (so the next try starts from the LyCORIS folder again)
                shutil.rmtree(os.path.dirname(lyco), ignore_errors=True)
                shutil.move(os.path.dirname(wrong), os.path.dirname(lyco))
            return ok
        check(there_and_back(lambda: os.rmdir(os.path.dirname(lyco))), "archived from the LyCORIS folder and brought back: it is in the LyCORIS folder again (its subfolder made anew)")
        check(smf.config.read_json("tier_origins.json", {}) == {}, "...and the note of where it came from is dropped once it is back")

        def forget_note():  # as if archived by a version that kept no note: the undo history still knows
            smf.config.write_json("tier_origins.json", {})
            os.rmdir(os.path.dirname(lyco))
        check(there_and_back(forget_note), "without the note, the place is taken from the archive run in the undo history")

        def forget_all():  # no note and no history: the folder that already has the model's subfolder
            smf.config.write_json("tier_origins.json", {})
            smf.config.write_json("organize_log.json", {"runs": []})
        check(there_and_back(forget_all), "without note and history, the folder of its type that already has its subfolder")
        asyncio.run(run_job("archive", [lyco_id(False)]))
        u = smf.organize.undo(newest("archive"))
        check(u["ok"] and os.path.isfile(lyco) and not os.path.exists(wrong), "Undo of the archive run puts it back in the LyCORIS folder too")
    part(back_to_its_own_folder)

    # ---- an archive made the old way (Stability Matrix's folder names) keeps being used
    old = tempfile.mkdtemp(prefix="smf_hdd_old_")
    os.makedirs(os.path.join(old, "StableDiffusion"))
    smf.config.save({"archive_dir": old})
    smf.tiering.reset_cache()
    check(smf.tiering.archive_root("checkpoints") == os.path.join(old, "StableDiffusion")
          and smf.tiering.archive_root("loras") == os.path.join(old, "loras"),
          "old SM-named archive folders still used; new types get ComfyUI's names")
    check(smf.tiering.archive_root("ultralytics_bbox") == os.path.join(old, "ultralytics", "bbox"), "ultralytics/bbox like ComfyUI")
    shutil.rmtree(old, ignore_errors=True)

    # ---- ComfyUI is started without the archive drive, and the drive is plugged in afterwards
    #      (last: each start here is a fresh load of the plugin)
    smf.config.save({"archive_dir": hdd})
    smf.tiering.reset_cache()
    hdd_loras, away = os.path.join(hdd, "loras"), hdd + "-unplugged"
    listed_name = os.path.join("Illustrious", "idle.safetensors")

    def start_without_drive(watch_every):
        """-> (the plugin after a restart of ComfyUI with the archive folder away, ComfyUI's folder lists)"""
        os.rename(hdd, away)
        s = T.load_smf(base, user)
        r = {"loras": [T.LORA, lyco_root]}
        install_folder_paths(r)
        s.tiering._WATCH_EVERY = watch_every
        s.tiering.connected = lambda: os.path.isdir(hdd)  # (the "drive" is a folder here: no folder, no drive letter)
        s.tiering.register_folders()  # (what install() does at the start)
        return s, r

    def plug_in():
        if os.path.isdir(away):
            os.rename(away, hdd)

    def sees_it(s, r):
        return hdd_loras in r["loras"] and listed_name in sys.modules["folder_paths"].get_filename_list("loras")

    def drive_plugged_in_later():
        asyncio.run(run_job("archive", [lib_id(False)]))
        check(os.path.isfile(arch), "(a model is in the archive)")
        try:
            s, r = start_without_drive(0.05)
            p = s.tiering.plan()
            check(not sees_it(s, r) and p["archived"] == [] and not p.get("caught_up"), "started without the drive: its folders aren't registered, nothing is listed as archived")
            plug_in()
            for _ in range(200):  # the watcher looks every few seconds (here: 0.05 s)
                if sees_it(s, r):
                    break
                time.sleep(0.05)
            check(sees_it(s, r), "the drive is plugged in: its folders are registered by themselves, ComfyUI lists the archived model, no restart")
            check([e["kind"] for e in s.tiering.events()] == ["connected"], "...and the browser is told once, so it can refresh its lists")
            check([x["name"] for x in s.tiering.plan()["archived"]] == ["idle.safetensors"], "...Storage lists the archived model")

            s, r = start_without_drive(3600)  # (the watcher out of the way: the Storage tab gets there first)
            plug_in()
            p = s.tiering.plan()
            check(p.get("caught_up") and [x["name"] for x in p["archived"]] == ["idle.safetensors"] and sees_it(s, r),
                  "opening Storage after plugging the drive in registers its folders and lists the model")
            check(not s.tiering.plan().get("caught_up"), "...once")

            s, r = start_without_drive(3600)  # ...or a queued prompt does
            plug_in()
            s.tiering.on_prompt({"prompt": {}})
            check(sees_it(s, r), "queueing a prompt after plugging the drive in registers its folders before ComfyUI checks the model names")
        finally:
            plug_in()
    part(drive_plugged_in_later)

    print("\nFAILED: %d" % check.failed if check.failed else "\nALL PASSED")
    shutil.rmtree(T.ROOT, ignore_errors=True)
    shutil.rmtree(hdd, ignore_errors=True)
    sys.exit(1 if check.failed else 0)


if __name__ == "__main__":
    main()
