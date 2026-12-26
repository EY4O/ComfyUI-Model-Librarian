"""Saved-workflow repair after moves, and embedding model sources (through the HTTP route)."""
import asyncio
import json
import os
import shutil
import sys

import test_shared as T

check = T.check
S = os.sep


def main():
    for d in ("Pony", "A", "B"):
        os.makedirs(os.path.join(T.LORA, d), exist_ok=True)
    for rel in ("Pony/moved.safetensors", "A/dup.safetensors", "B/dup.safetensors", "kept.safetensors"):
        open(os.path.join(T.LORA, *rel.split("/")), "wb").write(rel.encode())
    base, user = T.fake_install("WF")
    smf = T.load_smf(base, user)
    wdir = os.path.join(user, "default", "workflows", "sub")
    os.makedirs(wdir, exist_ok=True)
    moved_new = f"Pony{S}moved.safetensors"
    wf = {
        "nodes": [
            {"id": 1, "type": "LoraLoader", "widgets_values": ["moved.safetensors", 1, 1]},
            {"id": 2, "type": "LoraLoader", "widgets_values": [moved_new, 1, 1]},
            {"id": 3, "type": "LoraLoader", "widgets_values": ["nothere.safetensors", 1, 1]},
            {"id": 4, "type": "LoraLoader", "widgets_values": ["dup.safetensors", 1, 1]},
            {"id": 5, "type": "Power Lora Loader (rgthree)",
             "widgets_values": [{}, {"on": True, "lora": "Old/moved.safetensors", "strength": 1}, "a prompt"]},
            {"id": 6, "type": "LoraLoader", "widgets_values": ["kept.safetensors", 1, 1],
             "properties": {"models": [{"name": "moved.safetensors", "url": "https://x"}]}},
        ],
        "definitions": {"subgraphs": [{"nodes": [{"id": 9, "widgets_values": ["moved.safetensors"]}]}]},
        "models": [{"name": "moved.safetensors", "directory": "loras"}],
    }
    p = os.path.join(wdir, "test.json")
    json.dump(wf, open(p, "w"))  # single-line, like ComfyUI saves
    json.dump({"nodes": [{"id": 1, "widgets_values": ["kept.safetensors"]}]}, open(os.path.join(wdir, "fine.json"), "w"))

    r = smf.workflows.scan(apply=False)
    w = {x["file"]: x for x in r["workflows"]}
    item = w.get("default/workflows/sub/test.json")
    check(item is not None and "default/workflows/sub/fine.json" not in w, "only workflows with problems are listed")
    fixes = {f["old"]: f["new"] for f in item["fixes"]}
    check(fixes.get("moved.safetensors") == moved_new and fixes.get("Old/moved.safetensors") == moved_new,
          "moved model repointed (plain + nested rgthree value)")
    check(item["missing"] == ["nothere.safetensors"], "not-installed model reported as missing")
    check(item["ambiguous"] == ["dup.safetensors"], "name matching two files is ambiguous, not guessed")
    check(json.load(open(p)) == wf, "check-only run changes nothing")

    r = smf.workflows.scan(apply=True)
    out = json.load(open(p))
    vals = [n["widgets_values"] for n in out["nodes"]]
    check(vals[0][0] == moved_new and vals[4][1]["lora"] == moved_new, "widget values rewritten")
    check(vals[3][0] == "dup.safetensors" and vals[2][0] == "nothere.safetensors", "ambiguous/missing left alone")
    check(out["definitions"]["subgraphs"][0]["nodes"][0]["widgets_values"][0] == moved_new, "subgraph definitions fixed")
    check(out["models"][0]["name"] == moved_new and out["nodes"][5]["properties"]["models"][0]["name"] == moved_new,
          "embedded model names fixed")
    check(out["nodes"][4]["widgets_values"][2] == "a prompt", "non-model strings untouched")
    check("\n" not in open(p).read().strip(), "single-line formatting kept")
    bak = os.path.join(r["backup_dir"], "default", "workflows", "sub", "test.json")
    check(os.path.isfile(bak) and json.load(open(bak)) == wf, "original backed up")
    check(smf.workflows.scan(apply=False)["fixable_files"] == 0, "second run: nothing left to fix")

    # ---- as ComfyUI saves it since 0.49: every value twice, in order and by name. The one by name is what it opens
    def lora(name, by_name=None, **more):
        return {"id": 1, "type": "LoraLoader", "widgets_values": [name, 0.8, 1], "widgets_values_named": {"lora_name": by_name or name, "strength_model": 0.8, "strength_clip": 1}, **more}
    both = os.path.join(wdir, "both.json")
    json.dump({"nodes": [lora("moved.safetensors"), {"id": 2, "type": "Power Lora Loader (rgthree)", "widgets_values": [{}, {"on": True, "lora": "moved.safetensors", "strength": 1}],
                                                    "widgets_values_named": {"header": {}, "lora_1": {"on": True, "lora": "moved.safetensors", "strength": 1}}}],
               "definitions": {"subgraphs": [{"id": "s", "nodes": [lora("moved.safetensors")], "definitions": {"subgraphs": [{"id": "in", "nodes": [lora("moved.safetensors")]}]}}]}}, open(both, "w"))
    half = os.path.join(wdir, "half.json")  # repaired by a version that knew one copy only
    json.dump({"nodes": [lora(moved_new, "moved.safetensors")]}, open(half, "w"))
    old = json.load(open(p))
    h = {w["path"]: w for w in smf.workflows.health()["workflows"]}
    check(h["workflows/sub/half.json"]["moved"] == 1 and h["workflows/sub/both.json"]["moved"] == 1, "a workflow repaired in one copy only is still one to repair")
    r = smf.workflows.scan(apply=True)
    check(sorted(x["file"] for x in r["workflows"] if x["written"]) == ["default/workflows/sub/both.json", "default/workflows/sub/half.json"], "both files are repaired")
    b, sub = json.load(open(both)), json.load(open(both))["definitions"]["subgraphs"][0]
    for n in (b["nodes"][0], sub["nodes"][0], sub["definitions"]["subgraphs"][0]["nodes"][0], json.load(open(half))["nodes"][0]):
        check(n["widgets_values"] == [moved_new, 0.8, 1] and n["widgets_values_named"] == {"lora_name": moved_new, "strength_model": 0.8, "strength_clip": 1}, "both copies name the file where it is now; the rest is as it was")
    check(b["nodes"][1]["widgets_values"][1]["lora"] == b["nodes"][1]["widgets_values_named"]["lora_1"]["lora"] == moved_new, "...in rgthree's list too")
    check(json.load(open(p)) == old and "widgets_values_named" not in open(p).read(), "a file that has one copy keeps one")
    h = {w["path"]: w for w in smf.workflows.health()["workflows"]}
    check(h["workflows/sub/half.json"]["moved"] == 0 and h["workflows/sub/half.json"]["models"] == 1, "...and it's fine then, its model counted once")
    refs = smf.workflows.refs_of({"nodes": [lora("a.safetensors", "b.safetensors"), {"id": 3, "type": "Lora Loader (LoraManager)", "widgets_values": ["", [{"name": "x", "active": True}]],
                                                                                    "widgets_values_named": {"text": "", "loras": [{"name": "y", "active": True}]}}]}, "f")
    check([(x["value"], x["widget"]) for x in refs][0] == ("b.safetensors", "lora_name") and [x["value"] for x in refs] == ["b.safetensors", "a.safetensors", "y", "x"], f"where the copies differ, both count, the one ComfyUI opens first ({[x['value'] for x in refs]})")
    os.remove(both), os.remove(half)

    # the list names one of two files of that name, the copy by name is the old one: the list has the answer
    dup = f"A{S}dup.safetensors"
    json.dump({"nodes": [lora(dup, "dup.safetensors"), lora("dup.safetensors")]}, open(both, "w"))
    r = smf.workflows.scan(apply=True)
    n = json.load(open(both))["nodes"]
    check(n[0]["widgets_values_named"]["lora_name"] == dup and n[1]["widgets_values"][0] == n[1]["widgets_values_named"]["lora_name"] == "dup.safetensors", "a name two files have goes by the node's other copy; without that it is left")
    # two files of one name in one node, a high and a low one: the other place's file is no answer
    for d in ("high2", "low"):
        os.makedirs(os.path.join(T.LORA, "wan", d), exist_ok=True)
        open(os.path.join(T.LORA, "wan", d, "ink.safetensors"), "wb").write(d.encode())
    smf.paths.invalidate()
    hi, hi2, lo = (f"wan{S}{d}{S}ink.safetensors" for d in ("high", "high2", "low"))

    def pair(a, b, named_a, named_b):
        return {"id": 1, "type": "LoraStack", "widgets_values": [a, 1, b, 1], "widgets_values_named": {"lora_01": named_a, "strength_01": 1, "lora_02": named_b, "strength_02": 1}}
    was = [pair(hi, lo, hi, lo), pair(hi2, lo, hi, lo), pair(lo, hi, lo, hi), pair(lo, hi2, hi, lo), {**pair(hi, lo, hi, lo), "widgets_values": [hi, 1, lo, 1, lo]},
           {"id": 2, "type": "LoraStack", "widgets_values": [{"high": hi, "low": lo}], "widgets_values_named": {"loras": {"high": hi, "low": lo}}}]
    json.dump({"nodes": was}, open(both, "w"))
    item = next(x for x in smf.workflows.scan(apply=True)["workflows"] if x["file"].endswith("both.json"))
    n = json.load(open(both))["nodes"]
    check(n[1] == pair(hi2, lo, hi2, lo) and [n[i] for i in (0, 2, 3, 4, 5)] == [was[i] for i in (0, 2, 3, 4, 5)] and item["fixes"] == [{"old": hi, "new": hi2}] and item["ambiguous"] == [hi],
          f"a high and a low file of one name: only the same place in the other copy says which one it was ({item})")

    # texts of yours that end in a file's name
    import types

    class Prompt:
        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {"text": ("STRING", {"multiline": True}), "file": ("STRING", {})}}
    sys.modules["nodes"] = types.SimpleNamespace(NODE_CLASS_MAPPINGS={"Prompt": Prompt})
    smf.infer.clear_cache()
    texts = [{"id": 1, "type": "Note", "widgets_values": ["Get it at https://huggingface.co/x/resolve/main/moved.safetensors"]}, {"id": 2, "type": "MarkdownNote", "widgets_values": ["old/moved.safetensors"]},
             {"id": 3, "type": "Text", "widgets_values": ["https://huggingface.co/x/moved.safetensors", "kept.safetensors\nold/moved.safetensors", "kept.safetensors, old/moved.safetensors", "D:\\old\\moved.safetensors", "/old/moved.safetensors"]},
             {"id": 4, "type": "Prompt", "widgets_values": ["look at old/moved.safetensors", "x"], "widgets_values_named": {"text": "look at old/moved.safetensors", "file": "x"}}]
    json.dump({"nodes": texts + [{"id": 5, "type": "Prompt", "widgets_values": ["", "old/moved.safetensors"]}, {"id": 6, "type": "Other", "widgets_values": ["My LoRAs, old/moved.safetensors"]}]}, open(both, "w"))
    smf.workflows.scan(apply=True)
    n = json.load(open(both))["nodes"]
    del sys.modules["nodes"]
    smf.infer.clear_cache()
    check(n[:4] == texts and [x["widgets_values"][-1] for x in n[4:]] == [moved_new, moved_new], f"links, notes, sentences, full paths and several names in one text stay as you wrote them; a path is repaired ({n})")
    # half an emoji, a byte order mark, a file that can't be written: the others are repaired all the same
    with open(half, "w", encoding="utf-8") as f:
        f.write('{"nodes": [{"id": 1, "type": "LoraLoader", "title": "\\ud83d", "widgets_values": ["moved.safetensors", 1, 1]}]}')
    with open(both, "w", encoding="utf-8-sig") as f:
        json.dump({"nodes": [lora("moved.safetensors")]}, f)
    twice = os.path.join(wdir, "atwice.json")
    open(twice, "w").write('{"x": 1, "x": 2, "nodes": [{"id": 1, "type": "LoraLoader", "widgets_values": ["moved.safetensors", 1, 1]}]}')
    r = {x["file"].rsplit("/", 1)[-1]: x for x in smf.workflows.scan(apply=True)["workflows"]}
    check(r["half.json"]["written"] and r["both.json"]["written"] and not r["atwice.json"]["written"] and r["atwice.json"]["error"], f"one that can't be written says so, and the rest is repaired ({r.get('atwice.json')})")
    check(json.load(open(half))["nodes"][0]["title"] == "\ud83d" and json.load(open(half))["nodes"][0]["widgets_values"][0] == moved_new and open(both, "rb").read(3) == b"\xef\xbb\xbf", "and is otherwise as it was")
    check(not [f for f in os.listdir(wdir) if f.endswith(".smf-tmp")], "nothing half-written is left")
    os.remove(both), os.remove(half), os.remove(twice)
    # a subgraph's box shows a widget of a node inside: its name doesn't say which kind of model
    refs = smf.workflows.refs_of({"nodes": [{"id": 1, "type": "abc-1", "widgets_values": ["vision.safetensors"], "widgets_values_named": {"clip_name": "vision.safetensors"}}],
                                  "definitions": {"subgraphs": [{"id": "abc-1", "nodes": [{"id": 2, "type": "CLIPVisionLoader", "widgets_values": ["vision.safetensors"], "widgets_values_named": {"clip_name": "vision.safetensors"}}]}]}}, "f")
    inv = smf.paths.Inventory()
    check([smf.infer.infer_folder(x["node_type"], x["widget"], None, inv)[0] for x in refs] == [None, "clip_vision"], f"a subgraph's box isn't taken for a text encoder's loader ({refs})")

    # ---- embed sources, through the real HTTP route
    from aiohttp import web
    kept = os.path.join(T.LORA, "kept.safetensors")
    smf.hashing.store(kept, "aa" * 32)
    smf.registry.remember("kept.safetensors", "https://civitai.com/api/download/models/1", source="civitai", sha256="aa" * 32)
    smf.registry.remember("Pony/moved.safetensors", "https://civitai.com/api/download/models/2", source="civitai", sha256="ff" * 32)
    smf.hashing.store(os.path.join(T.LORA, "Pony", "moved.safetensors"), "bb" * 32)

    async def nowhere(*a, **k):
        return None
    smf.sources.civitai_by_hash = nowhere  # files without a recorded source: CivitAI, then CivArchive (offline here)
    smf.civarchive._page = nowhere

    async def go():
        routes = web.RouteTableDef()
        smf.routes.register(routes)
        app = web.Application()
        app.add_routes(routes)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            import aiohttp
            async with aiohttp.ClientSession() as s:
                async with s.post(f"http://127.0.0.1:{port}/sm-fetcher/workflows/sources", json={"items": [
                        {"value": "kept.safetensors", "folder": "loras"},
                        {"value": moved_new, "folder": "loras"},
                        {"value": "nothere.safetensors", "folder": "loras"}]}) as r:
                    return await r.json()
        finally:
            await runner.cleanup()
    res = {x["value"]: x for x in asyncio.run(go())["sources"]}
    k = res["kept.safetensors"]
    check(k["url"].endswith("/models/1") and k["sha256"] == "aa" * 32 and k["folder"] == "loras", "source found with hash + folder")
    check(res[moved_new]["url"] is None and res[moved_new].get("note") == "no known source", "registry entry for a different file isn't used")
    check(res["nothere.safetensors"]["url"] is None and res["nothere.safetensors"]["note"] == "not installed", "model not installed: no source")

    # ---- health: every saved workflow checked for missing models
    import types

    class KSampler:
        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {"model": ("MODEL",), "seed": ("INT", {"default": 0}), "steps": ("INT",),
                                 "sampler_name": (["euler", "dpmpp_2m"],), "positive": ("CONDITIONING",)}}

    class DualLoader:  # two model lists: the position decides which one a value is
        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {"clip_name1": (["a.safetensors"],), "clip_name2": ("COMBO", {"options": ["b.safetensors"]}),
                                 "type": (["flux", "sd3"],)}, "optional": {"device": (["default", "cpu"],)}}

    class Dynamic:  # widgets added at run time: fall back to its one model list
        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {"strength": ("FLOAT",), "lora": ([],)}, "optional": {"hidden": ("STRING", {"forceInput": True})}}

    class RIFE:  # lists the models it downloads itself on first use
        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {"ckpt_name": (["rife47.pth", "rife49.pth"],), "multiplier": ("INT",)}}

    sys.modules["nodes"] = types.SimpleNamespace(NODE_CLASS_MAPPINGS={"KSampler": KSampler, "DualCLIPLoader": DualLoader, "MyLoader": Dynamic, "RIFE VFI": RIFE})
    inf = smf.infer
    inf.clear_cache()
    check(inf.widget_names("KSampler") == ["seed", "control_after_generate", "steps", "sampler_name"], "widget order (seed has a control value)")
    check(inf.widget_at("DualCLIPLoader", 1) == "clip_name2" and inf.widget_at("DualCLIPLoader", 0) == "clip_name1", "widget from its position")
    check(inf.widget_at("MyLoader", 5) == "lora" and inf.widget_at("Unknown", 0) == "", "fallback: the node's only model list; unknown nodes → ''")
    check([inf.widget_called(*x) for x in (("DualCLIPLoader", "clip_name2"), ("MyLoader", "lora_3"), ("Unknown", "lora_3"), ("KSampler", "extra"))] == ["clip_name2", "lora", "lora_3", "extra"], "widget from its name: the same fallback")
    check("hidden" not in inf.widget_names("MyLoader"), "forceInput inputs aren't widgets")

    hd = os.path.join(user, "default", "workflows", "health")
    os.makedirs(hd, exist_ok=True)
    json.dump({"nodes": [
        {"id": 1, "type": "CheckpointLoaderSimple", "widgets_values": ["gone_ckpt.safetensors"]},
        {"id": 2, "type": "LoraLoader", "widgets_values": ["kept.safetensors", 1, 1]},
        {"id": 3, "type": "Lora Loader (LoraManager)", "widgets_values": ["<lora:x:1>", [{"name": "lm_missing", "strength": 1, "active": True},
                                                                                        {"name": "lm_off", "active": False}]]},
        {"id": 4, "type": "Note", "widgets_values": ["download note_model.safetensors"]},
        {"id": 5, "type": "LoraLoader", "widgets_values": ["nothere.safetensors", 1, 1],
         "properties": {"models": [{"name": "nothere.safetensors", "url": "https://huggingface.co/x/nothere.safetensors", "directory": "loras"}]}},
    ], "definitions": {"subgraphs": [{"id": "sg1", "nodes": [{"id": 7, "type": "UNETLoader", "widgets_values": ["sub_unet.safetensors", "default"]}]}]}},
        open(os.path.join(hd, "a.json"), "w"))
    json.dump({"nodes": [{"id": 1, "type": "Text (LoraManager)", "widgets_values": ["a cat <lora:lm_missing:0.6>"]},
                         {"id": 3, "type": "RIFE VFI", "widgets_values": ["rife49.pth", 2]},
                         {"id": 2, "type": "Lora Randomizer (LoraManager)", "widgets_values": [[{"name": "random_pick", "active": True}]]}]},
              open(os.path.join(hd, "b.json"), "w"))
    open(os.path.join(hd, "broken.json"), "w").write("{not json")
    smf.paths.invalidate()
    h = smf.workflows.health()
    items = {(i["value"], i["folder"]): i for i in h["items"]}
    wfs = {w["file"]: w for w in h["workflows"]}
    a = wfs["default/workflows/health/a.json"]
    check(items[("gone_ckpt.safetensors", "checkpoints")]["status"] == "missing", "missing checkpoint, folder from the node type")
    check(items[("sub_unet.safetensors", "diffusion_models")]["workflows"] == ["default/workflows/health/a.json"], "subgraph models count, with their workflow")
    lm = items[("lm_missing", "loras")]
    check(lm["lm"] and lm["status"] == "missing" and lm["workflows"] == ["default/workflows/health/a.json", "default/workflows/health/b.json"],
          "LoRA Manager names from the list and from <lora:> text, shared across workflows")
    check(not any(v == "lm_off" or v == "random_pick" or "note_model" in v for v, _ in items), "inactive LoRAs, randomizers and notes skipped")
    check(items[("nothere.safetensors", "loras")]["embedded"]["url"].startswith("https://huggingface.co/"), "embedded source kept for downloads")
    check(items[("kept.safetensors", "loras")]["status"] == "present", "installed model is fine")
    check(a["missing"] == 4 and a["path"] == "workflows/health/a.json" and a["user"] == "default", f"per-workflow counts and userdata path ({a})")
    check(wfs["default/workflows/health/broken.json"].get("error"), "unreadable workflow reported, not fatal")
    check(h["workflows"][0]["file"] == "default/workflows/health/a.json", "worst workflow first")
    rife = next(i for i in h["items"] if i["value"] == "rife49.pth")
    check(rife["status"] == "present" and rife["how"] == "node-provided", "a model the node offers itself isn't missing")
    del sys.modules["nodes"]

    print("\nFAILED: %d" % check.failed if check.failed else "\nALL PASSED")
    shutil.rmtree(T.ROOT, ignore_errors=True)
    sys.exit(1 if check.failed else 0)


if __name__ == "__main__":
    main()
