"""Free up space: what is offered, what goes, and that a file never goes for good. No real Recycle Bin is used: a folder stands in."""
import asyncio
import json
import os
import shutil
import struct
import sys
import time

import test_shared as T

check = T.check
OLD = time.time() - 90 * 86400


def main():
    base, user = T.fake_install("Free")
    smf = T.load_smf(base, user)
    F, R, L = smf.freeup, smf.recyclebin, smf.library
    real_send, real_ctime = R.send, os.path.getctime
    F.os.path.getctime = lambda p: os.stat(p).st_mtime  # (the files are made now; their age is in the time they were changed)

    def put(rel, data=b"x", age=OLD, **meta):
        data = bytes(8) + data  # (a header that says nothing: not a download cut short)
        p = os.path.join(T.LORA, *rel.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
        os.utime(p, (age, age))
        if meta:
            with open(os.path.splitext(p)[0] + ".metadata.json", "w", encoding="utf-8") as f:
                json.dump({"model_name": "Ink", "base_model": "Pony", "from_civitai": True, "civitai": {"id": meta["v"], "modelId": meta["m"], "name": f"v{meta['v']}", "model": {"name": "Ink"}}}, f)
        return p
    big = os.urandom(1200000)
    types = {"loras": T.LORA, "text_encoders": os.path.join(T.MODELS, "TextEncoders")}
    os.makedirs(types["text_encoders"], exist_ok=True)
    sys.modules["folder_paths"].get_folder_paths = lambda k: [types[k]] if k in types else []
    v1, v2 = put("ink_v1.safetensors", m=5, v=10), put("ink_v2.safetensors", m=5, v=20)
    gguf = put("ink_v1.gguf", m=5, v=10)
    idle, used, fresh = put("idle.safetensors", b"idle"), put("used.safetensors"), put("fresh.safetensors", age=time.time())
    ran = put("ran.safetensors")
    c1, c2, c3 = put("Pony/copy.safetensors", big), put("copy_b.safetensors", big), put("copy_c.safetensors", big)
    note = os.path.splitext(idle)[0] + ".preview.png"
    open(note, "wb").write(b"p")
    part = put("half.safetensors.smf-part", b"12345")
    open(part + ".src", "w").write("https://x")
    wdir = os.path.join(user, "default", "workflows")
    os.makedirs(wdir, exist_ok=True)
    json.dump({"nodes": [{"id": 1, "type": "LoraLoader", "widgets_values": [n, 1]} for n in ("used.safetensors", "copy_c.safetensors")]}, open(os.path.join(wdir, "a.json"), "w"))
    config = smf.config
    config.update_json(smf.tiering._USAGE, {}, lambda d: d.setdefault("last_used", {}).update({smf.tiering.key_for("loras", "ran.safetensors"): time.time()}))

    bin_ = os.path.join(T.ROOT, "bin")
    os.makedirs(bin_, exist_ok=True)
    sent = []

    def send(p):
        sent.append(os.path.basename(p))
        os.replace(p, os.path.join(bin_, os.path.basename(p)))
    R.send = send
    names = lambda xs: sorted(x["name"] for x in xs)  # noqa: E731
    by = lambda plan, kind, name: next(x["id"] for x in plan[kind] if x["name"] == name)  # noqa: E731

    async def go(ids=(), left=(), of=None):
        await F.start(list(ids), list(left), of or F._plan["id"])
        await F._job["_task"]
        return F.job_status()

    async def scan(what=("loras",)):
        await smf.organize.find_duplicates(list(what))
        await smf.organize._dup["_task"]
    # ---- the list
    p = F.plan()
    check(names(p["old"]) == ["ink_v1.safetensors"] and p["old"][0]["newer"]["name"] == "ink_v2.safetensors", f"an older version you have a newer one of; a .gguf isn't one of a .safetensors ({names(p['old'])})")
    un = names(p["unused"])
    check("idle.safetensors" in un and not {"used.safetensors", "fresh.safetensors", "ran.safetensors", "ink_v1.safetensors"} & set(un), f"unused: in no workflow, never run, not new ({un})")
    check([os.path.basename(x["path"]) for x in p["leftovers"]] == ["half.safetensors.smf-part"] and p["copies"] == [] and not p["scanned"], "leftovers; copies only after a scan")
    asyncio.run(scan())
    p = F.plan()
    kept = {x["of"]["rel"] for x in p["copies"]}
    check(len(p["copies"]) == 2 and len(kept) == 1 and p["scanned"], f"copies, and what each is a copy of ({names(p['copies'])} of {kept})")
    second = next(i for i in smf.organize._dup["groups"][0]["duplicates"])["id"]
    q = F.plan([second])
    check(second not in [x["id"] for x in q["copies"]] and len(q["copies"]) == 2 and {x["of"]["rel"] for x in q["copies"]} == {L.get(second)["rel"]}, "the copy chosen to keep in the Duplicates tab is the one that stays")
    p = F.plan()
    check([x["in_workflows"] for x in p["copies"] if x["name"] == "copy_c.safetensors"] in ([True], []), "one that a workflow loads says so")
    check(sent == [] and all(map(os.path.isfile, (v1, v2, gguf, idle, used, fresh, ran, c1, c2, c3, part))), "listing moves nothing")

    # ---- to the bin
    r = asyncio.run(go([by(p, "unused", "idle.safetensors")], [part]))
    check(r["status"] == "done" and r["ok"] == 2 and sent == ["half.safetensors.smf-part", "half.safetensors.smf-part.src", "idle.safetensors", "idle.preview.png"], f"a leftover, a model and its preview ({sent})")
    check(r["bytes"] == 25 and not os.path.exists(part + ".src") and not os.path.exists(note) and os.path.isfile(os.path.join(bin_, "idle.safetensors")), "all in the bin, and the bytes are counted")
    check(smf.busy.current() is None, "other jobs can start again")

    # ---- every copy ticked, the kept one too
    keep = smf.organize._dup["groups"][0]["keep"]["id"]
    r = asyncio.run(go([x["id"] for x in p["copies"]] + [keep]))
    left = [x for x in (c1, c2, c3) if os.path.isfile(x)]
    check(len(left) == 1 and r["ok"] == 2 and "no other copy" in "".join(x.get("error", "") for x in r["results"]), f"all copies of a file ticked: one stays ({r['results']})")

    # ---- a copy whose twin changed since, with its size and date as before
    put("copy_b.safetensors", big), put("copy_c.safetensors", big), put("Pony/copy.safetensors", big)
    asyncio.run(scan())
    p = F.plan()
    for e in list(L._index.values()):
        if e["path"] in (c1, c2, c3) and e["id"] != p["copies"][0]["id"]:
            t = os.stat(e["path"]).st_mtime
            with open(e["path"], "r+b") as f:
                f.seek(300000)
                f.write(b"other")
            os.utime(e["path"], (t, t))
    r = asyncio.run(go([p["copies"][0]["id"]]))
    check(r["ok"] == 0 and all(map(os.path.isfile, (c1, c2, c3))), f"copies are compared whole before one goes ({r['results']})")

    # ---- changed, gone, unknown
    p = F.plan()
    fid = by(p, "old", "ink_v1.safetensors")
    open(v1, "wb").write(bytes(8) + b"another file")
    r = asyncio.run(go([fid, "nope", 5, fid], [used, 7]))
    check(r["ok"] == 0 and os.path.isfile(v1) and os.path.isfile(used) and len(r["results"]) == 3, f"a file that changed, one never listed and a model named as a leftover stay ({[x.get('error') for x in r['results']]})")
    for bad in (None, "x", {"a": 1}):
        check(asyncio.run(go(bad or (), ()))["ok"] == 0, f"{bad!r} moves nothing")
    fid = next(e["id"] for e in L._index.values() if e["path"] == used)
    check(asyncio.run(go([fid]))["ok"] == 0 and os.path.isfile(used), "a model that isn't in the list stays")

    # ---- the bin refuses, and the bin that doesn't keep
    p = F.plan()
    ids = [by(p, "old", "ink_v1.safetensors"), by(p, "unused", "ink_v1.gguf")]

    def refuse(q):
        raise R.NoBin("the Recycle Bin is turned off")
    R.send = refuse
    r = asyncio.run(go(ids))
    check(r["ok"] == 0 and len(r["results"]) == 2 and os.path.isfile(v1) and "turned off" in r["results"][0]["error"], "the bin takes nothing: everything stays, with the reason")

    def lose(q):
        sent.append(q)
        raise RuntimeError("Windows deleted it without keeping it")
    sent.clear()
    R.send = lose
    r = asyncio.run(go(ids))
    check(len(sent) == 1 and r["results"][0]["lost"] and r["status"] == "done", "a file the bin didn't keep: said, and nothing more is given to it")

    R.send = send
    # ---- only the last list counts
    async def late(of):
        try:
            await F.start(ids, [], of)
        except smf.busy.Busy as ex:
            return "out of date" in str(ex)
    was = F.plan()["id"]
    F.plan()
    check(asyncio.run(late(was)) and asyncio.run(late(None)) and smf.busy.current() is None and os.path.isfile(v1), "a list that was made before the last one moves nothing")

    # ---- an old version stays when the newer one is gone, or goes too
    v1, v2 = put("ink_v1.safetensors", b"old", m=5, v=10), put("ink_v2.safetensors", b"new", m=5, v=20)
    p = F.plan()
    fid, new = by(p, "old", "ink_v1.safetensors"), next(e["id"] for e in L._index.values() if e["path"] == v2)
    r = asyncio.run(go([fid, new]))
    check(r["ok"] == 1 and os.path.isfile(v1) and not os.path.isfile(v2), f"the newer one ticked too, as not used: one of the two stays ({[x.get('error') for x in r['results']]})")
    put("ink_v2.safetensors", b"new", m=5, v=20)
    fid = by(F.plan(), "old", "ink_v1.safetensors")
    os.remove(v2)
    r = asyncio.run(go([fid]))
    check(r["ok"] == 0 and os.path.isfile(v1), f"the newer version is gone: the old one stays ({r['results'][0]['error']})")
    for x in (v1, gguf):
        os.remove(x)

    # ---- which names are versions
    told = {n: F._version(n) for n in ("v1", "V2.1", "Version 3", "1.0", "v6.0 B1", "Style v2", "Rank 32", "4 steps", "480p", "512", "Epoch 10", "Vol. 1", "Character 2", "Ponytail", "\U0001f431", "", None)}
    check([told[n] and told[n][0] for n in ("v1", "V2.1", "Version 3", "1.0", "v6.0 B1", "Style v2")] == [(1,), (2, 1), (3,), (1, 0), (6, 0), (2,)] and told["v6.0 B1"][1] == "b1" and told["Style v2"][1] == "style"
          and not any(told[n] for n in list(told)[6:]), f"a version number, and what only looks like one ({[n for n in list(told)[6:] if told[n]]})")

    # ---- one page, different things
    def page(rel, v, name, base_="Pony"):
        q = put(rel, rel.encode(), m=7, v=v)
        s = os.path.splitext(q)[0] + ".metadata.json"
        d = json.load(open(s))
        d["civitai"]["name"], d["base_model"] = name, base_
        json.dump(d, open(s, "w"))
        return q
    made = [page("d_v60B1Inpainting.safetensors", 1, "V6.0 B1 Inpainting"), page("d_v60B1.safetensors", 2, "V6.0 B1"), page("d_ponytail.safetensors", 3, "Ponytail"), page("d_twinBraids.safetensors", 4, "Twin braids"),
            page("u_v1.safetensors", 5, "v1", "Unknown"), page("u_v2.safetensors", 6, "v2", "Unknown"), page("n_inpainting_v7.safetensors", 7, "v7"), page("n_v8.safetensors", 8, "v8"),
            page("k_10髪.safetensors", 9, "1.0 髪"), page("k_20服.safetensors", 10, "2.0 服"), page("d_v51B1.safetensors", 11, "V5.1 B1"),
            page("w_v1_HighNoise.safetensors", 21, "v1"), page("w_v2_LowNoise.safetensors", 22, "v2"), page("r_v1_480p.safetensors", 23, "v1"), page("r_v2_720p.safetensors", 24, "v2"),
            page("s_v1_480.safetensors", 27, "v1"), page("s_v2_720.safetensors", 28, "v2"), page("z_v1.safetensors", 25, "v1"), page("z_v2_Lightning.safetensors", 26, "v2"),
            page("r32.safetensors", 13, "Rank 32"), page("r128.safetensors", 14, "Rank 128"), page("e1.safetensors", 15, ""), page("e2.safetensors", 16, "")]
    p = F.plan()
    check(names(p["old"]) == [], f"other things on one model page aren't old versions ({names(p['old'])})")
    made.append(page("d_v70B1.safetensors", 12, "V7.0 B1"))
    p = F.plan()
    check(names(p["old"]) == ["d_v51B1.safetensors", "d_v60B1.safetensors"] and {x["newer"]["name"] for x in p["old"]} == {"d_v70B1.safetensors"}, f"...and the same thing in an older version is ({names(p['old'])})")
    for x in made:
        os.remove(x)

    made = [page("q_v1_5.safetensors", 41, "v1.5"), page("q_v2_0.safetensors", 42, "v2.0"), page("q_v3.safetensors", 43, "v3.0")]
    check(names(F.plan()["old"]) == ["q_v1_5.safetensors", "q_v2_0.safetensors"], "v1_5 is a version 1.5 where the page calls it that")
    for x in made:
        os.remove(x)

    # ---- the newer one is still being written
    a, b = page("y_v1.safetensors", 31, "v1"), page("y_v2.safetensors", 32, "v2")
    check("y_v1.safetensors" in names(F.plan()["old"]), "an old version")
    os.utime(b, (time.time() - 60,) * 2)
    check("y_v1.safetensors" not in names(F.plan()["old"]), "...not while the newer one came in just now")
    os.utime(b, (OLD, OLD))

    # ---- used or named after the list was made
    put("idle2.safetensors", b"idle2")
    recipe = smf.recipe_store.save({"title": "Old", "loras": [{"name": "Y", "file": "y_v1.safetensors", "weight": 1}]})
    p = F.plan()
    wild = os.path.join(wdir, "wild.json")
    json.dump({"nodes": [{"id": 1, "type": "ImpactWildcardEncode", "widgets_values": ["a cat <lora:y_v1:0.8>"]}]}, open(wild, "w"))
    r = asyncio.run(go([by(p, "old", "y_v1.safetensors")]))
    check(r["ok"] == 0 and "names it" in r["results"][0]["error"], f"an old version that a recipe named already stays once a workflow names it too ({r['results']})")
    open(wild, "w").write('{"nodes": [{"id')
    p = F.plan()
    open(os.path.join(wdir, "wild2.json"), "w").write('{"nodes": [{"id')
    r = asyncio.run(go([by(p, "unused", "idle2.safetensors")]))
    check(p["unreadable"] == 1 and r["ok"] == 0 and "can't be read" in r["results"][0]["error"], f"one more workflow that can't be read since: nothing goes ({r['results']})")
    os.remove(wild), os.remove(os.path.join(wdir, "wild2.json"))
    p = F.plan()
    sure = config.read_sure

    def locked(name, default):
        raise PermissionError(13, "in use", name)
    config.read_sure = locked
    r = asyncio.run(go([by(p, "unused", "idle2.safetensors")]))
    try:
        F.plan()
        listed = True
    except OSError:
        listed = False
    config.read_sure = sure
    check(r["ok"] == 0 and not listed, "while the record of what was run can't be read, nothing is unused")
    rid = recipe["id"] if isinstance(recipe, dict) else recipe
    os.remove(os.path.join(smf.recipe_store.folder(), f"{rid}.json"))
    late = [put(f"late{i}.safetensors", str(i).encode()) for i in range(4)]
    p = F.plan()
    ids = [by(p, "unused", f"late{i}.safetensors") for i in range(4)] + [by(p, "old", "y_v1.safetensors")]
    smf.tiering.record_use([("loras", "late0.safetensors")])
    json.dump({"nodes": [{"id": 1, "type": "LoraLoader", "widgets_values": ["late1.safetensors", 1]}]}, open(os.path.join(wdir, "late.json"), "w"))
    run_ = [1, "id", {"1": {"class_type": "X", "inputs": {"a": json.dumps({"lora": "late2.safetensors"})}}, "2": {"class_type": "X", "inputs": {"b": "y_v1.safetensors"}}}, {}, []]
    queue = type("Q", (), {"get_current_queue": lambda self: ([], [run_])})()
    smf.runs._queue, was_q = lambda: queue, smf.runs._queue
    r = asyncio.run(go(ids))
    smf.runs._queue = was_q
    why = {x["name"]: x.get("error") for x in r["results"]}
    check([os.path.isfile(x) for x in late] == [True, True, True, False] and os.path.isfile(a) and r["ok"] == 1, f"what was run, saved in a workflow or queued since the list was made stays ({why})")
    check("it was used" in why["late0.safetensors"] and "names it" in why["late1.safetensors"] and "waiting" in why["late2.safetensors"], "...and says why")
    p = F.plan()
    late1 = [x["name"] for k in ("copies", "old", "unused") for x in p[k]]
    check("late0.safetensors" not in late1 and "late1.safetensors" not in late1 and "late2.safetensors" in late1, "the next list has it right")
    for x in (a, b, late[0], late[1], late[2]):
        os.remove(x)
    os.remove(os.path.join(wdir, "late.json"))

    # ---- named in ways that no loader's field shows
    said = {"jsontext": [json.dumps([{"lora": "jsontext.safetensors", "strength": 1}])], "deep": [{"a": {"b": {"c": {"d": {"e": {"f": "deep.safetensors"}}}}}}], "bom": ["bom.safetensors"],
            "two_a": ["two_a.safetensors\nother.safetensors"], "two_b": ["x.safetensors, sub/two_b.safetensors and more"], "note_v3": ["a note on note_v3"], "shards": ["llava-llama"], "cut": ["cut_1.safetensors"],
            "wildcard": ["a cat <lora:sub/wildcard>, more"]}
    odd = [put(f"{n}.safetensors", n.encode()) for n in said if n not in ("shards", "cut")] + [put("cut_1.safetensors"), put("llava-llama/model-00001-of-00002.safetensors"), put("qwen/model-00001-of-00002.safetensors"), put("semi-real.safetensors"), put("word.safetensors"), put("afterbreak.safetensors"), put("qwenvl/model-00001-of-00002.safetensors"), put("hero.safetensors")]
    said["cut"] += ["x\nafterbreak.safetensors", "qwenvl", "\u9aea"]
    for n, wv in said.items():
        text = json.dumps({"nodes": [{"id": 1, "type": "X", "widgets_values": wv}]})
        with open(os.path.join(wdir, f"odd_{n}.json"), "w", encoding="utf-8-sig" if n == "bom" else "utf-8") as fh:
            fh.write(text[:-3] if n == "cut" else text)
    json.dump({"nodes": 5, "models": 7}, open(os.path.join(wdir, "odd_shape.json"), "w"))
    json.dump({"nodes": [{"id": 1, "type": "X", "properties": 3, "widgets_values": ["a word, semi-real style"]}, 4]}, open(os.path.join(wdir, "odd_prompt.json"), "w"))
    broken = os.path.join(smf.recipe_store.folder(), "a" * 12 + ".json")
    open(broken, "w").write(json.dumps({"title": "t", "loras": [{"name": "hero"}], "z": 1})[:-6])
    p = F.plan()
    os.remove(broken)
    un = {x["rel"] for x in p["unused"]}
    check(un & {os.path.relpath(x, T.LORA).replace(os.sep, "/") for x in odd} == {"qwen/model-00001-of-00002.safetensors", "semi-real.safetensors", "word.safetensors"},
          f"a name inside JSON text, deep down, after a byte order mark, among others in one text, in a note, a folder's name, in a file cut short; a word of a prompt names nothing ({sorted(un)})")
    check(p["unreadable"] == 2, "a workflow and a recipe that can't be read are counted")
    check(smf.usage.unused("loras")["unreadable"] == 1 and smf.workflows.health()["workflows"] and smf.workflows.scan(True) is not None, "the Unused filter, the check and the repair get over odd files too")
    for x in odd:
        os.remove(x)
    for n in os.listdir(wdir):
        if n.startswith("odd_"):
            os.remove(os.path.join(wdir, n))

    # ---- one folder listed for two types, as it is and through a link
    link = os.path.join(T.MODELS, "Again")
    pair = [put("pair_a.safetensors", big[:-7]), put("Pony/pair_b.safetensors", big[:-7])]
    y1, y2 = page("y_v1.safetensors", 31, "v1"), page("y_v2.safetensors", 32, "v2")
    try:
        import _winapi
        _winapi.CreateJunction(T.LORA, link)
    except ImportError:
        os.symlink(T.LORA, link)
    for again in (T.LORA, link):
        types["checkpoints"] = again
        asyncio.run(scan(["loras", "checkpoints"]))
        p = F.plan()
        got = [x["name"] for k in ("copies", "old", "unused") for x in p[k]]
        check(got.count("y_v1.safetensors") == got.count("y_v2.safetensors") == 1 and got.count("pair_a.safetensors") == got.count("pair_b.safetensors") == 1, f"each file is listed once ({got})")
        every = [e["id"] for e in L._index.values() if e["name"] in ("y_v1.safetensors", "y_v2.safetensors", "pair_a.safetensors", "pair_b.safetensors")]
        rows = F._plan["rows"]
        one = next(i for i in every if i in rows and rows[i]["kind"] == "copies")
        r = asyncio.run(go([one] + [i for i in every if i != one]))
        check(sum(map(os.path.isfile, pair)) == 1 and os.path.isfile(y1) + os.path.isfile(y2) >= 1, f"all ids ticked: one of the two copies stays ({r['results']})")
        pair = [put("pair_a.safetensors", big[:-7]), put("Pony/pair_b.safetensors", big[:-7])]
        y1, y2 = page("y_v1.safetensors", 31, "v1"), page("y_v2.safetensors", 32, "v2")
    del types["checkpoints"]
    os.rmdir(link) if os.name == "nt" else os.remove(link)
    for x in pair + [y1, y2]:
        os.remove(x)
    smf.organize._dup.clear()
    smf.organize._dup["status"] = "idle"

    # ---- what a recipe, a character or a workflow saved for the API names, and what goes with a model that is used
    for n in ("mine", "aqua", "api", "starred", "linked", "inside", "byhash"):
        put(f"{n}.safetensors", n.encode())
    enc, proj = (os.path.join(types["text_encoders"], n) for n in ("Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf", "Qwen2.5-VL-7B-Instruct-mmproj-F16.gguf"))
    for q in (enc, proj):
        open(q, "wb").write(b"GGUF" + os.path.basename(q).encode())
        os.utime(q, (OLD, OLD))
    page("byid.safetensors", 77, "Some name")
    smf.notes.save("loras", "starred.safetensors", {"rating": 5, "note": "my best"})
    un = F.plan()["unused"]
    check({"mine.safetensors", "aqua.safetensors", "api.safetensors", "starred.safetensors", os.path.basename(enc), os.path.basename(proj)} <= set(names(un)), "nothing names them yet")
    check([(x["rating"], x["note"]) for x in un if x["name"] == "starred.safetensors"] == [(5, True)], "your stars and note are told")
    smf.recipe_store.save({"title": "Mine", "loras": [{"name": "Mine", "file": "mine.safetensors", "weight": 1}, None]})
    smf.recipe_store.save({"title": "From CivitAI", "loras": [{"name": "Another name", "file": None, "hash": None, "civitai_version_id": 77}],
                           "comfy": {"workflow": {"nodes": [{"id": 1, "type": "LoraLoader", "widgets_values": ["inside.safetensors", 1]}]}}})
    smf.links.link("lora", ["Its name there"], [], "linked.safetensors", "loras")
    cs = smf.characters.charstore
    config.update_json(cs.FILE, cs.empty(), lambda d: d["characters"].append({"id": "abc", "name": "Aqua", "lora": {"name": "sub/aqua.safetensors", "trigger": []}}))
    json.dump({"1": {"class_type": "LoraLoader", "inputs": {"lora_name": "api.safetensors", "model": ["2", 0]}}}, open(os.path.join(wdir, "api.json"), "w"))
    json.dump({"nodes": [{"id": 1, "type": "CLIPLoaderGGUF", "widgets_values": [os.path.basename(enc), "qwen_image"]}]}, open(os.path.join(wdir, "q.json"), "w"))
    un = names(F.plan()["unused"])
    check("starred.safetensors" in un and not {"byid.safetensors", "inside.safetensors", "linked.safetensors", "mine.safetensors", "aqua.safetensors", "api.safetensors", os.path.basename(enc), os.path.basename(proj)} & set(un), f"recipes, characters, API workflows, and the projector beside a used encoder ({un})")

    # a copy of the projector, beside another encoder that is used
    more = os.path.join(types["text_encoders"], "more")
    os.makedirs(more)
    for q in (enc, proj):
        with open(q, "ab") as fh:
            fh.write(big)
        os.utime(q, (OLD, OLD))
        shutil.copy2(q, more)
    asyncio.run(scan(["text_encoders"]))
    row = next(x for x in F.plan()["copies"] if "mmproj" in x["name"])
    check(row["needed_by"] == os.path.basename(enc), "a projector that a used encoder needs says so")
    shutil.rmtree(more)

    # ---- a file that is written while it is compared
    a, b = put("w1.safetensors", big[:-1]), put("Pony/w2.safetensors", big[:-1])
    asyncio.run(scan())
    p = F.plan()
    row = next(x for x in p["copies"] if x["name"] in ("w1.safetensors", "w2.safetensors"))
    whole = F._same_bytes

    def slow(x, y):
        same = whole(x, y)
        open(x, "wb").write(b"a newer file")
        return same
    F._same_bytes = slow
    r = asyncio.run(go([row["id"]]))
    F._same_bytes = whole
    check(r["ok"] == 0 and os.path.isfile(a) and os.path.isfile(b), f"it stays ({r['results']})")

    # ---- leftovers: our own copies, a model cut short with its preview, a part that has grown
    copy = put("big.safetensors.smf-copy", b"123")
    head = json.dumps({"t": {"dtype": "F32", "shape": [100], "data_offsets": [0, 4000]}}).encode()
    cut = put("cut.safetensors")
    open(cut, "wb").write(struct.pack("<Q", len(head)) + head + b"0" * 50)
    os.utime(cut, (OLD, OLD))
    shot = os.path.join(T.LORA, "cut.preview.png")
    open(shot, "wb").write(b"p")
    part = put("grows.safetensors.smf-part", b"1")
    clock = time.time
    smf.downloader.time.time = lambda: clock() + 3 * 86400  # (a file's own date of making can't be set on Windows)
    try:
        p = F.plan()
        with open(part, "ab") as fh:
            fh.write(b"more")
        r = asyncio.run(go([], [x["path"] for x in p["leftovers"]]))
    finally:
        smf.downloader.time.time = clock
    check(len(p["leftovers"]) == 3 and r["ok"] == 2 and not any(map(os.path.exists, (copy, cut, shot))) and os.path.isfile(part), f"a copy cut short goes, a cut model with its preview too, a part that has grown stays ({r['results']})")
    p = F.plan()

    def only_models(q):
        if q.endswith(".png"):
            raise R.NoBin("in use")
        send(q)
    R.send = only_models
    open(os.path.join(T.LORA, "starred.preview.png"), "wb").write(b"p")
    r = asyncio.run(go([by(p, "unused", "starred.safetensors")]))
    check(r["ok"] == 1 and r["results"][0]["beside"] == ["starred.preview.png"], "a preview that couldn't go is told")

    # ---- one job at a time
    async def two():
        smf.busy.begin("Scanning")
        try:
            await F.start(ids, [], F._plan["id"])
        except smf.busy.Busy:
            return True
        finally:
            smf.busy.end("Scanning")
    check(asyncio.run(two()), "not while files are being moved")

    # ---- the bin itself, with Windows' part stood in
    R.send = real_send
    F.os.path.getctime = real_ctime
    f = put("room.safetensors", b"1" * 100)
    calls = []
    if os.name == "nt":
        keep_ = R._settings, R._holds, R._shell_delete, R._volume
        R._volume = lambda q: (os.path.splitdrive(q)[0] + "\\", "")
        state = {"off": False, "most": 1000, "held": 0, "n": 0, "kept": True}
        R._settings = lambda v: (state["off"], state["most"], state.get("percent"))
        R._holds = lambda m: (state["held"], state["n"])

        def shell(q):
            calls.append(q)
            os.replace(q, os.path.join(bin_, "room.safetensors"))
            state["n"] += state["kept"]
            return 0
        R._shell_delete = shell

        def refused(why, **kw):
            state.update(kw)
            try:
                R.send(f)
                check(False, why)
            except R.NoBin as ex:
                check(os.path.isfile(f) and not calls, f"{why}: refused, nothing done ({ex})")
        refused("the bin is turned off", off=True)
        refused("bigger than the bin", off=False, most=50)
        refused("no room left in the bin", most=1000, held=950)
        refused("an administrator's limit", held=0, percent=0)
        state.update(percent=None)
        drive, R._volume = R._volume, lambda q: ("E:\\models\\", "")
        refused("a drive mounted in a folder")
        R._volume = drive
        with open(f, "rb"):
            refused("in use")
        R.send(f)
        check(calls == [os.path.realpath(f)] and not os.path.exists(f), "with room it goes")
        f = put("room.safetensors", b"1")
        state["kept"] = False
        try:
            R.send(f)
            check(False, "not kept: said")
        except RuntimeError as ex:
            check(True, f"not kept: said ({ex})")
        R._settings, R._holds, R._shell_delete, R._volume = keep_
        # Windows' own copy, with the same record as its delete: the record is laid out as Windows wants it
        a, b = put("a.bin2", b"abc"), os.path.join(T.ROOT, "b.bin2")
        import ctypes
        s, d = ctypes.create_unicode_buffer(a + "\0"), ctypes.create_unicode_buffer(b + "\0")
        op = R._FileOp(hwnd=None, wFunc=2, pFrom=ctypes.cast(s, ctypes.c_void_p), pTo=ctypes.cast(d, ctypes.c_void_p), fFlags=0x0004 | 0x0010 | 0x0400)
        check(ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op)) == 0 and open(b, "rb").read() == bytes(8) + b"abc" and os.path.isfile(a), "the record given to Windows is laid out right")
    trash = os.path.join(T.ROOT, "Trash")
    for data in (b"one", b"two"):
        R._to_trash(put("é a.safetensors", data), trash)
    info = open(os.path.join(trash, "info", "é a.safetensors.trashinfo"), encoding="utf-8").read()
    check(sorted(os.listdir(os.path.join(trash, "files"))) == ["é a 2.safetensors", "é a.safetensors"] and "Path=" in info and "%C3%A9%20a" in info and "DeletionDate=20" in info,
          "Linux: a trash with a note of where each file was; two of one name are both kept")
    top = os.path.join(T.ROOT, ".Trash-1000")
    R._to_trash(put("b c.safetensors", b"x"), top)
    note = open(os.path.join(top, "info", "b c.safetensors.trashinfo"), encoding="utf-8").read()
    where = os.path.relpath(os.path.join(T.LORA, "b c.safetensors"), T.ROOT).replace(os.sep, "/").replace(" ", "%20")
    check(f"Path={where}\n" in note, f"...in a trash at the top of a drive, from there ({note.splitlines()[1]})")
    f = put("stays.safetensors")
    open(os.path.join(T.ROOT, "afile"), "w").close()
    try:
        R._to_trash(f, os.path.join(T.ROOT, "afile", ".Trash-1000"))
        check(False, "a trash folder that can't be made")
    except R.NoBin as ex:
        check(os.path.isfile(f) and "can't be made" in str(ex), "a trash folder that can't be made: said, and the file stays")
    shutil.rmtree(bin_, ignore_errors=True)
    print("ALL PASSED" if not check.failed else f"FAILED {check.failed}")
    sys.exit(bool(check.failed))


main()
