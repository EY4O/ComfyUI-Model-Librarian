"""Another version of a model in the saved workflows: what is changed, what is left, the backups, and taking it back."""
import json
import os
import sys
import types

import test_shared as T

check = T.check
S = os.sep


def main():
    os.makedirs(os.path.join(T.LORA, "Pony"), exist_ok=True)
    for rel in ("Pony/ink_v1.safetensors", "Pony/ink_v2.safetensors", "twin.safetensors", "Pony/twin.safetensors", "other.safetensors", "ink.gguf"):
        open(os.path.join(T.LORA, *rel.split("/")), "wb").write(rel.encode())
    base, user = T.fake_install("VS")
    smf = T.load_smf(base, user)
    V = smf.versionswap
    old, new = f"Pony{S}ink_v1.safetensors", f"Pony{S}ink_v2.safetensors"

    class LoraLoader:
        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {"model": ("MODEL",), "lora_name": ([old, new, "other.safetensors"],), "strength_model": ("FLOAT",)}}
    sys.modules["nodes"] = types.SimpleNamespace(NODE_CLASS_MAPPINGS={"LoraLoader": LoraLoader})
    smf.infer.clear_cache()
    wdir = os.path.join(user, "default", "workflows")
    os.makedirs(os.path.join(wdir, "sub"), exist_ok=True)

    def put(name, wf, **kw):
        p = os.path.join(wdir, *name.split("/"))
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write(wf if isinstance(wf, str) else json.dumps(wf, ensure_ascii=False, **kw))
        return p
    read = lambda p: open(p, "rb").read()  # noqa: E731
    wf = {"nodes": [
        {"id": 1, "type": "LoraLoader", "widgets_values": [old, 0.7, 1], "properties": {"models": [
            {"name": "ink_v1.safetensors", "url": "https://x/1", "directory": "loras"}, {"name": "keep.safetensors", "url": "https://x/k"}]}},
        {"id": 2, "type": "CLIPTextEncode", "widgets_values": ["ink_v1 style, ink_v1.safetensors in a sentence 🖋️"]},
        {"id": 3, "type": "Power Lora Loader (rgthree)", "widgets_values": [{}, {"on": True, "lora": "Pony/ink_v1.safetensors", "strength": 0.8}]},
        {"id": 4, "type": "Lora Loader (LoraManager)", "widgets_values": ["<lora:ink_v1:0.70> <lora:other:1>", [
            {"name": "ink_v1", "strength": 0.7, "active": True}, {"name": "other", "strength": 1, "active": True}]]},
        {"id": 5, "type": "MarkdownNote", "widgets_values": [old]},
        {"id": 6, "type": "LoraLoader", "widgets_values": ["other.safetensors", 1, 1]}],
        "definitions": {"subgraphs": [{"nodes": [{"id": 9, "type": "LoraLoader", "widgets_values": ["ink_v1.safetensors", 1]}]}]},
        "models": [{"name": "ink_v1.safetensors", "url": "https://x/1", "directory": "loras"}], "extra": {"ds": {"scale": 0.1}, "big": 12345678901234567890}}
    a = put("sub/a.json", wf, separators=(",", ":"))
    b = put("b.json", {"nodes": [{"id": 1, "type": "LoraLoader", "widgets_values": [old, 1, 1]}]}, indent=2)
    c = put("c.json", {"nodes": [{"id": 1, "type": "LoraLoader", "widgets_values": ["other.safetensors", 1, 1]}]})
    put("broken.json", "{nope")
    put("list.json", "[]")
    text = put("text.json", {"nodes": [{"id": 1, "type": "Some Prompt", "widgets_values": ["a cat <lora:ink_v1:1>"]}]})
    before = {p: read(p) for p in (a, b, c, text)}
    jtext = put("jtext.json", {"nodes": [{"id": 1, "type": "Stack", "widgets_values": [json.dumps([{"lora": "Pony/ink_v1.safetensors", "strength": 1}])]}, {"id": 2, "type": "Stack", "widgets_values": ["ink_v1.safetensors, other.safetensors"]}]})
    n = V._Swap("loras", old, new).run(json.loads(read(jtext)))
    check(n == (0, 2), f"a name inside JSON text or among others is counted as one that can't be told ({n})")
    os.remove(jtext)

    # ---- the plan changes nothing
    p = V.plan("loras", "Pony/ink_v1.safetensors", new)
    got = {f["path"]: f["places"] for f in p["files"]}
    check(got == {"workflows/sub/a.json": 4, "workflows/b.json": 1}, f"which workflows, and in how many places ({got})")
    check(p["unreadable"] == 2 and p["unsure"] == 1 and p["only"], f"unreadable files and a <lora:> in another node's text are counted, not changed ({p['unreadable']}, {p['unsure']})")
    check(all(read(x) == y for x, y in before.items()), "planning writes nothing")

    # ---- used
    smf.registry.remember("ink_v2.safetensors", "https://civitai.com/api/download/models/2?token=SECRET", source="civitai", sha256="cc" * 32, folder="loras")
    r = V.apply("loras", old, new, [f["file"] for f in p["files"]] + ["default/workflows/gone.json"])
    check(sorted(r["changed"]) == ["default/workflows/b.json", "default/workflows/sub/a.json"] and r["places"] == 5, f"both are changed ({r})")
    check([s["file"] for s in r["skipped"]] == ["default/workflows/gone.json"], "one that isn't there is said")
    w = json.loads(read(a))
    n = w["nodes"]
    check(n[0]["widgets_values"] == [new, 0.7, 1] and n[2]["widgets_values"][1] == {"on": True, "lora": new, "strength": 0.8}, "loaders name the new file, strengths stay")
    check(n[1] == wf["nodes"][1] and n[4] == wf["nodes"][4] and n[5] == wf["nodes"][5], "prompts, notes and other models stay")
    check(n[3]["widgets_values"] == ["<lora:ink_v2:0.70> <lora:other:1>", [{"name": "ink_v2", "strength": 0.7, "active": True}, {"name": "other", "strength": 1, "active": True}]],
          "LoRA Manager's list and text")
    check(w["definitions"]["subgraphs"][0]["nodes"][0]["widgets_values"][0] == new, "inside a subgraph")
    m = n[0]["properties"]["models"]
    check([x["name"] for x in m] == ["ink_v2.safetensors", "keep.safetensors"] and m[0]["url"].endswith("/models/2") and m[0]["hash"] == "cc" * 32
          and w["models"][0]["name"] == "ink_v2.safetensors" and "SECRET" not in json.dumps(w), "the download links are the new file's, without a key")
    check(w["extra"] == wf["extra"], "everything else is as it was")
    check(b"\n" not in read(a) and b'": ' not in read(a) and b"\n  " in read(b) and "🖋️".encode() in read(a), "each file keeps its layout")
    check(read(c) == before[c] and read(text) == before[text], "others aren't touched")
    run = os.path.join(smf.config.local_dir(), "workflow_backups", r["id"])
    check(read(os.path.join(run, "default", "workflows", "sub", "a.json")) == before[a] and read(os.path.join(run, "default", "workflows", "b.json")) == before[b], "each was backed up, byte for byte")
    check([x["id"] for x in V.runs()] == [r["id"]] and sorted(V.runs()[0]["files"]) == ["default/workflows/b.json", "default/workflows/sub/a.json"], "the change is listed")
    check(not [f for _d, _s, fs in os.walk(user) for f in fs if f.endswith(".smf-tmp")], "no half-written files are left")

    # ---- taken back: one was saved again since
    mine = read(b).replace(b"1,", b"2,")
    open(b, "wb").write(mine)
    u = V.undo(r["id"])
    check(u["restored"] == ["default/workflows/sub/a.json"] and read(a) == before[a], "undo puts the file back, byte for byte")
    check([k["file"] for k in u["kept"]] == ["default/workflows/b.json"] and read(b) == mine and u["backup"], "one saved since keeps its changes, and the backup is named")
    check(V.runs() == [], "a change taken back isn't offered again")
    for bad in (r["id"], "../../x", "20200101-000000", None):
        try:
            V.undo(bad)
            check(False, f"undo of {bad} refused")
        except ValueError:
            check(True, f"undo of {bad} refused")

    # ---- the backup can't be written: nothing is changed
    open(b, "wb").write(before[b])
    real = V._new_run
    V._new_run = lambda: (_ for _ in ()).throw(OSError("disk full"))
    try:
        V.apply("loras", old, new, ["default/workflows/b.json"])
        check(False, "no backup, no change")
    except OSError:
        check(read(b) == before[b], "no backup, no change")
    V._new_run = real

    # ---- stopped halfway: what was written can be taken back
    real, calls = V._write, []

    def half(path, data, was=None):
        if path.endswith("a.json"):
            raise PermissionError("in use")
        calls.append(path)
        real(path, data, was)
    V._write = half
    r = V.apply("loras", old, new, ["default/workflows/b.json", "default/workflows/sub/a.json"])
    V._write = real
    check(r["changed"] == ["default/workflows/b.json"] and r["skipped"][0]["file"].endswith("a.json") and calls[0].endswith("swap.json"), "one in use is skipped and said; the list is written before any workflow")
    check(V.undo(r["id"]) == {"restored": ["default/workflows/b.json"], "kept": [], "backup": None} and read(b) == before[b] and read(a) == before[a], "and only what was written is put back")

    # ---- names that could be another file
    put("twins.json", {"nodes": [{"id": 1, "type": "LoraLoader", "widgets_values": ["Gone/twin.safetensors", 1]}, {"id": 2, "type": "LoraLoader", "widgets_values": ["twin.safetensors", 1]},
                                 {"id": 3, "type": "Lora Loader (LoraManager)", "widgets_values": ["", [{"name": "twin", "strength": 1, "active": True}]]}]})
    p = V.plan("loras", "twin.safetensors", "other.safetensors")
    check([(f["path"], f["places"]) for f in p["files"]] == [("workflows/twins.json", 1)] and p["unsure"] == 1, "two files of one name: only the exact one is changed")
    p = V.plan("loras", "Pony/twin.safetensors", "other.safetensors")
    check(p["files"] == [] and p["unsure"] == 1, "and the other twin's own loader isn't")

    # ---- the same name in another model folder
    fp = sys.modules["folder_paths"]
    fp.folder_names_and_paths.setdefault("checkpoints", ([os.path.join(base, "ck")], {".safetensors"}))
    loras_only = fp.get_filename_list
    fp.get_filename_list = lambda k: ["other.safetensors"] if k == "checkpoints" else loras_only(k)
    smf.paths.invalidate()
    put("odd.json", {"nodes": [{"id": 1, "type": "Mystery", "widgets_values": ["other.safetensors"]}]})
    p = V.plan("loras", "other.safetensors", new)
    listed = any("other.safetensors" in ns for f, ns in smf.paths.Inventory().lists.items() if f != "loras")
    check(listed and "workflows/odd.json" not in [f["path"] for f in p["files"]] and p["unsure"] == 1, f"an unknown node naming a file two model types have is left ({p['files']}, {p['unsure']})")

    # ---- text, links and full paths that end in the file's name; nodes that don't offer the new file; other formats
    class Prompt:
        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {"text": ("STRING", {}), "n": ("INT", {})}}

    class Own(LoraLoader):
        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {"lora_name": (["Pony/ink_v1.safetensors"],)}}

    class Slash(LoraLoader):
        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {"lora_name": (["Pony/ink_v1.safetensors", "Pony/ink_v2.safetensors"],)}}
    sys.modules["nodes"].NODE_CLASS_MAPPINGS.update(CLIPTextEncode=Prompt, Own=Own, Slash=Slash)
    nodes = [("CLIPTextEncode", "masterpiece, a long prompt, style of loras/ink_v1.safetensors"), ("CLIPTextEncode", old), ("ShowText", "my log\nused Pony/ink_v1.safetensors"),
             ("Fetch", "https://huggingface.co/a/b/resolve/main/ink_v1.safetensors"), ("FullPath", "D:\\backup\\ink_v1.safetensors"), ("Saver", "output/ink_v1.safetensors"),
             ("LoraLoader", "masterpiece, by loras/ink_v1.safetensors"), ("LoraLoader", "https://x/ink_v1.safetensors"), ("Own", old)]
    for i, (t, v) in enumerate(nodes):
        one = put(f"left{i}.json", {"nodes": [{"id": 1, "type": t, "widgets_values": [v, 1]}]})
        r = V.apply("loras", old, new, [f"default/workflows/left{i}.json"])
        p = V.plan("loras", old, new)
        check(r["changed"] == [] and v in json.loads(read(one))["nodes"][0]["widgets_values"], f"left as it is: {t} {v[:40]!r}")
        os.remove(one)
    s = V._Swap("loras", old, new)
    wf2 = {"nodes": [{"id": 1, "type": "Slash", "widgets_values": [old]}]}
    check(s.run(wf2) == (1, 0) and wf2["nodes"][0]["widgets_values"] == ["Pony/ink_v2.safetensors"], "the name is written the way the node itself lists it")
    check(s.run({"1": {"class_type": "LoraLoader", "inputs": {"lora_name": old}}}) == (0, 1), "a file in the API format is counted, not changed")
    check(s.run({"nodes": [{"type": "Lora Cycler (LoraManager)", "widgets_values": [{"name": "ink_v1"}]}]}) == (0, 1), "LoRA Manager's cycler is counted")
    both = {"nodes": [{"type": "Lora Loader (LoraManager)", "widgets_values": ["", [{"name": "ink_v1", "strength": 1, "active": True}, {"name": "ink_v2", "strength": 0.3, "active": True}]]}]}
    check(s.run(json.loads(json.dumps(both))) == (0, 1), "a list that has both versions is left")
    both = {"nodes": [{"type": "Text (LoraManager)", "widgets_values": ["a cat <lora:ink_v1:1> <lora:ink_v2:0.5>"]}]}
    check(s.run(json.loads(json.dumps(both))) == (0, 1), "...and a text that names both")

    # ---- as ComfyUI saves it since 0.49: every value twice, in order and by name; it opens the one by name
    def twice(kind, values, names, **more):
        return {"id": 1, "type": kind, "widgets_values": json.loads(json.dumps(values)), "widgets_values_named": dict(zip(names, json.loads(json.dumps(values)))), **more}
    lm = ("Lora Loader (LoraManager)", ["<lora:ink_v1:0.70>", [{"name": "ink_v1", "strength": 0.7, "active": True}]], ("text", "loras"))
    slots = ("LoraLoader", [old, 0.7], ("lora_name", "strength_model"))
    wf3 = {"nodes": [twice(*slots), twice(*lm), twice("Power Lora Loader (rgthree)", [{}, {"on": True, "lora": old, "strength": 1}], ("header", "lora_1"))],
           "definitions": {"subgraphs": [{"id": "s", "nodes": [twice(*slots)]}]}}
    check(s.run(wf3) == (4, 0), "four places, each counted once")
    for n in [*wf3["nodes"], *wf3["definitions"]["subgraphs"][0]["nodes"]]:
        check("ink_v2" in json.dumps(n) and "ink_v1" not in json.dumps(n) and list(n["widgets_values_named"].values()) == n["widgets_values"], f"both copies name the new file: {n['type']}")
    halfway = {"nodes": [{**twice(*slots), "widgets_values": [new, 0.7]}]}
    check(s.run(halfway) == (1, 0) and halfway["nodes"][0]["widgets_values_named"]["lora_name"] == halfway["nodes"][0]["widgets_values"][0] == new, "one that was changed in one copy only is finished")
    left = twice("CLIPTextEncode", [old, 1], ("text", "n"))
    check(s.run({"nodes": [left]}) == (0, 1) and left["widgets_values"][0] == left["widgets_values_named"]["text"] == old, "what can't be told is left in both, and counted once")
    text = twice("ShowText", ["a <lora:ink_v1:1>"], ("text",))
    check(s.run({"nodes": [text]}) == (0, 1), "...a <lora:...> in another node's text too")
    one = {"nodes": [{"type": "LoraLoader", "widgets_values": [old]}]}
    s.run(one)
    check(one == {"nodes": [{"type": "LoraLoader", "widgets_values": [new]}]}, "a file with one copy keeps one")

    class Grows:  # adds its widgets while it runs
        @classmethod
        def INPUT_TYPES(cls):
            return {"required": {"strength": ("FLOAT",), "lora": ([old, new],)}}
    sys.modules["nodes"].NODE_CLASS_MAPPINGS["Grows"] = Grows
    smf.infer.clear_cache()
    grown = twice("Grows", [1, old, old], ("strength", "lora", "lora_2"))
    check(s.run({"nodes": [grown]}) == (2, 0) and "ink_v1" not in json.dumps(grown), "a widget the node added itself")
    fp.get_filename_list = lambda k: ["ink_v1.safetensors"] if k == "checkpoints" else loras_only(k)
    smf.paths.invalidate()
    check(V._Swap("loras", old, new).run({"nodes": [{"type": "Mystery", "widgets_values": ["ink_v1.safetensors"]}, {"type": "Mystery", "widgets_values": [old]}]}) == (0, 2), "a checkpoint of the same name in a node that isn't known is left")
    fp.get_filename_list = loras_only
    smf.paths.invalidate()

    # ---- the link: only what is known of this very file
    smf.registry.remember("other.safetensors", "https://x/ck", source="civitai", folder="checkpoints")
    check(V._Swap("loras", old, "other.safetensors").entry is None, "a link noted for a checkpoint of that name isn't given to a LoRA")
    smf.registry.remember("other.safetensors", "https://x/lora", source="civitai", folder="loras")
    check((V._Swap("loras", old, "other.safetensors").entry or {}).get("url") == "https://x/lora", "one noted for a LoRA is")

    # ---- changed twice, taken back in the wrong order; then saved in the very moment of writing
    b = put("twice.json", {"nodes": [{"id": 1, "type": "LoraLoader", "widgets_values": [old, 1]}]}, indent="\t")
    t = "default/workflows/twice.json"
    was = read(b)
    one, two = V.apply("loras", old, new, [t]), V.apply("loras", new, "other.safetensors", [t])
    check(b"\n\t" in read(b) and one["changed"] == two["changed"] == [t], "a file indented with tabs keeps them")
    u = V.undo(one["id"])
    check(u["restored"] == [] and "first" in u["kept"][0]["why"] and one["id"] in [x["id"] for x in V.runs()], f"the first change can't be taken back before the second, and stays offered ({u['kept'][0]['why']})")
    check(V.undo(two["id"])["restored"] == [t] and V.undo(one["id"])["restored"] == [t] and read(b) == was, "in the right order it all goes back")
    real_replace, tries = os.replace, []

    def saved_meanwhile(x, y):
        if y.endswith("twice.json") and not tries:
            tries.append(1)
            open(y, "wb").write(b'{"nodes": [], "mine": 1}')
            raise PermissionError("in use")
        return real_replace(x, y)
    V.os.replace = saved_meanwhile
    r = V.apply("loras", old, new, [t])
    V.os.replace = real_replace
    check(tries and r["changed"] == [] and b'"mine"' in read(b) and "saved again" in r["skipped"][0]["why"], "saved while this waits to write: the save stays")
    check(not any(t in x["files"] for x in V.runs()), "a change that changed nothing isn't offered for Undo")
    for raw, why in ((b'{"nodes":[{"id":1,"type":"LoraLoader","widgets_values":["ink_v1.safetensors",1e400]}]}', "a number too big"),
                     (b'{"nodes":[{"id":1,"id":2,"type":"LoraLoader","widgets_values":["ink_v1.safetensors",1]}]}', "a name given twice")):
        open(b, "wb").write(raw)
        check(V.apply("loras", old, new, [t])["changed"] == [] and read(b) == raw, f"{why}: left as it is")
    open(b, "wb").write(b'\xef\xbb\xbf{\r\n  "nodes": [\r\n    {\r\n      "type": "LoraLoader",\r\n      "widgets_values": [\r\n        "ink_v1.safetensors"\r\n      ]\r\n    }\r\n  ]\r\n}\r\n')
    was = read(b)
    V.apply("loras", old, new, [t])
    check(read(b) == was.replace(b"ink_v1.safetensors", json.dumps(new)[1:-1].encode()), "line ends, the mark at the start and the last line stay")
    os.remove(b)
    b = os.path.join(wdir, "b.json")

    # ---- refused
    try:
        V.plan("embeddings", old, new)
        check(False, "embeddings are refused")
    except ValueError as ex:
        check("prompts" in str(ex), f"embeddings are refused ({ex})")
    for args, why in ((("loras", old, "nope.safetensors"), "a file ComfyUI doesn't list"), (("loras", old, "Pony/INK_v1.safetensors"), "the same file"),
                      (("nowhere", old, new), "an unknown model type"), (("loras", None, new), "no name")):
        try:
            V.plan(*args)
            check(False, why + " is refused")
        except ValueError as ex:
            check(True, f"{why} is refused ({ex})")
    check(V.apply("loras", old, new, "default/workflows/b.json")["changed"] == [] and read(b) == before[b], "a list of files that isn't a list changes nothing")
    print("ALL PASSED" if not check.failed else f"FAILED {check.failed}")
    sys.exit(bool(check.failed))


main()
