"""Downloads keep to model folders and model files, and an API key pasted inside a link is never kept.

Every key and token in this file is made up. civitai.com and its file host are stood in for by a
local server: nothing here goes out to the internet."""
import asyncio
import hashlib
import json
import os
import shutil
import sys
from urllib.parse import urlsplit

import test_shared as T

check = T.check
KEY = "FAKEtoken0123456789abcdef0123456789"   # the ?token= of a pasted link
OTHER = "FAKEsomebodyelse9876543210fedcba"    # a key left inside a workflow somebody shared
SAVED = "FAKEsaved-in-settings-000000000000"  # the key saved in Settings
BODY = os.urandom(6000)
CIV = "https://civitai.com/api/download/models"


def refused(fn, *a, **kw):
    try:
        fn(*a, **kw)
    except ValueError:
        return True
    return False


def holders(root, needle):
    """Every file under root whose bytes contain needle."""
    out = []
    for dp, _, fns in os.walk(root):
        for fn in fns:
            try:
                with open(os.path.join(dp, fn), "rb") as f:
                    if needle.encode() in f.read():
                        out.append(os.path.relpath(os.path.join(dp, fn), root).replace("\\", "/"))
            except OSError:
                pass
    return sorted(out)


def tree(root):
    return sorted(os.path.relpath(os.path.join(dp, fn), root) for dp, _, fns in os.walk(root) for fn in fns)


def main():
    base, user = T.fake_install("Safe")
    models = os.path.join(base, "models")
    nodes = os.path.join(base, "custom_nodes")
    pack = os.path.join(nodes, "SomePack")
    for d in (T.LORA, os.path.join(T.MODELS, "StableDiffusion"), os.path.join(models, "animatediff_models"),
              os.path.join(pack, "models"), os.path.join(pack, "fonts"), os.path.join(models, "configs"), os.path.join(base, "datasets")):
        os.makedirs(d, exist_ok=True)
    open(os.path.join(pack, "__init__.py"), "w").write("# a node pack\n")
    smf = T.load_smf(base, user)
    P = smf.paths

    # folder types as a real ComfyUI lists them: (folders, file types)
    pt = {".ckpt", ".pt", ".pt2", ".bin", ".pth", ".safetensors", ".pkl", ".sft"}
    known = {
        "loras": ([T.LORA], pt),
        "checkpoints": ([os.path.join(T.MODELS, "StableDiffusion")], pt),
        "custom_nodes": ([nodes], set()),
        "configs": ([os.path.join(models, "configs")], [".yaml"]),
        "datasets": ([os.path.join(base, "datasets")], set()),
        "diffusers": ([os.path.join(models, "diffusers")], ["folder"]),
        "classifiers": ([os.path.join(models, "classifiers")], {""}),
        # node packs add their own: a model folder (twice, as AnimateDiff does), a model folder inside the pack, fonts
        "animatediff_models": ([os.path.join(pack, "models"), os.path.join(models, "animatediff_models")], set()),
        "somepack_models": ([os.path.join(pack, "models")], set()),
        "somepack_fonts": ([os.path.join(pack, "fonts")], {".ttf", ".otf"}),
    }
    fp = sys.modules["folder_paths"]
    fp.models_dir = models
    fp.folder_names_and_paths = known
    fp.get_folder_paths = lambda k: list(known[k][0])  # (KeyError for a type ComfyUI doesn't list, like the real one)
    roots = [os.path.normcase(T.MODELS) + os.sep, os.path.normcase(models) + os.sep]

    def inside_models(p):
        return os.path.normcase(os.path.abspath(p)).startswith(tuple(roots))

    # ---------------------------------------------------------------- where a download may land
    full, shared = P.dest_path("loras", "Pony/x.safetensors")
    check(full == os.path.join(T.LORA, "Pony", "x.safetensors") and shared, "a LoRA goes to the LoRA folder, sub-folder kept")
    check(P.dest_path("Lora", "x.safetensors")[0] == os.path.join(T.LORA, "x.safetensors")
          and P.dest_path("lycoris", "x.safetensors")[0] == os.path.join(T.LORA, "x.safetensors"), "other spellings of a folder type still work")
    check(P.dest_path("unet", "f.gguf")[0] == os.path.join(models, "diffusion_models", "f.gguf"), "unet -> diffusion_models")
    check(P.dest_path("photomaker", "p.bin")[0] == os.path.join(models, "photomaker", "p.bin"),
          "a type this ComfyUI doesn't list goes to a folder of that name inside models")
    check(P.dest_path("animatediff_models", "mm.ckpt")[0] == os.path.join(models, "animatediff_models", "mm.ckpt"),
          "a node pack's model folder: the one inside models")
    check(P.dest_path("somepack_models", "m.safetensors")[0] == os.path.join(pack, "models", "m.safetensors"),
          "a model folder a node pack keeps inside its own folder still takes model files")
    ok_ext = [e for e in P.MODEL_EXTS if not refused(P.dest_path, "loras", "m" + e) and not refused(P.dest_path, "loras", "M" + e.upper())]
    check(ok_ext == list(P.MODEL_EXTS), f"every model file type is taken, in any case ({sorted(set(P.MODEL_EXTS) - set(ok_ext)) or 'all'})")

    # every folder name the panel, the Recipes tab, the Library and the Chrome extension (0.10.0 to 0.10.4) send
    panel = ["checkpoints", "loras", "diffusion_models", "text_encoders", "vae", "clip_vision", "controlnet", "upscale_models",
             "embeddings", "style_models", "ipadapter", "model_patches", "audio_encoders", "latent_upscale_models", "hypernetworks",
             "gligen", "sams", "ultralytics", "vae_approx"]  # js/lib/workflow.js FOLDERS
    sent = set(panel) | set(smf.ext.TYPE_FOLDERS.values()) | set(smf.ext.FILE_TYPE_FOLDERS.values()) | set(smf.ext.URL_FOLDERS) \
        | set(smf.ext.LIBRARY_SECTIONS) | {f for fs in smf.recipes.KIND_FOLDERS.values() for f in fs} | set(smf.infer.KNOWN.values()) \
        | {f for _, f in smf.infer.HEURISTICS} | set(smf.civarchive._FOLDER.values()) | set(smf.library.SECTIONS) \
        | set(P.COMFY_TO_SM) | set(P.ALIASES)
    sent.discard("diffusers")  # (a folder of folders: ComfyUI lists it with no model file type, so no file is downloaded into it)
    bad = sorted(f for f in sent if refused(P.dest_path, f, "m.safetensors") or not inside_models(P.dest_path(f, "m.safetensors")[0]))
    check(not bad and len(sent) > 40, f"all {len(sent)} folder names the plugin and the extension use are taken, each inside a models folder ({bad or 'ok'})")

    # ---- not a model folder
    for f in ("custom_nodes", "Custom_Nodes", "custom_nodes/", "\\custom_nodes\\x", "custom_nodes.", "custom_nodes ", "configs", "datasets",
              "diffusers", "classifiers", "somepack_fonts", "..", "../custom_nodes", "..\\..\\custom_nodes", ".", "...", ".sm_model_fetcher",
              "", " ", None, 5, ["loras"], {"a": 1}, "C:", "C:\\Windows", "c:custom_nodes", "lo<ras", "loras\x00", "lor*as", 'lo"ras'):
        check(refused(P.dest_path, f, "x.safetensors") and refused(P.dest_dir, f), f"folder {f!r}: refused")
    check(P.model_folder("custom_nodes") is None and P.model_folder(5) is None and P.model_folder("LoRA") == "loras",
          "model_folder: None for what isn't a model folder's name")

    # ---- not a model file, or not inside the folder
    for rel in ("evil.py", "pack/__init__.py", "x.safetensors.py", "x.yaml", "x.json", "x.zip", "x", "x.safetensors.", "x.safetensors ",
                "x.py.", "sub./x.safetensors", "sub /x.safetensors", "../x.safetensors", "a/../../x.safetensors",
                "..\\..\\custom_nodes\\SomePack\\x.safetensors", "C:\\x.safetensors", "c:x.safetensors", "x.safetensors:s", "x?.safetensors",
                "", ".", "..", None, 5, ["x.safetensors"]):
        check(refused(P.dest_path, "loras", rel), f"file {rel!r}: refused")
    try:
        P.dest_path("loras", "tool.py")
    except ValueError as ex:
        check("isn't a model file" in str(ex), f"...with a reason a person can read ({ex})")
    try:
        P.dest_path("custom_nodes", "x.safetensors")
    except ValueError as ex:
        check("isn't a model folder" in str(ex), f"...({ex})")

    # ---- whatever passes lands inside a models folder as a model file (anything that got through)
    hostile_f = ["custom_nodes", "..", "../..", "/", "\\", "//server/share", "\\\\server\\share", "/etc", "~", "%APPDATA%", "$HOME", "loras/../../custom_nodes",
                 "models", "user", "input", "output", "temp", "web", "CUSTOM~1", "con", "nul"]
    hostile_r = ["x.safetensors", "../x.safetensors", "sub/x.safetensors", "/abs/x.safetensors", "\\abs\\x.safetensors", "~/x.safetensors", "x.py"]
    out = []
    for f in hostile_f:
        for rel in hostile_r:
            try:
                p = P.dest_path(f, rel)[0]
            except ValueError:
                continue
            if not inside_models(p) or not p.lower().endswith(P.MODEL_EXTS):
                out.append((f, rel, p))
    check(not out, f"no folder/file pair lands outside the models folders ({out[:3] or 'none'})")

    # ---- the routes and everything that shares their path code
    def comfy_files():  # everything in the ComfyUI folder but the plugin's own data folder (user/sm_model_fetcher)
        return [p for p in tree(base) if not p.startswith("user" + os.sep)]
    before = comfy_files()

    async def flows():
        d = smf.downloader
        for kw in ({"folder": "custom_nodes", "rel": "Evil/__init__.py"}, {"folder": "..", "rel": "custom_nodes/Evil/__init__.py"},
                   {"folder": "loras", "rel": "../../custom_nodes/evil.py"}, {"folder": "loras", "rel": "evil.py"},
                   {"folder": "custom_nodes", "rel": "SomePack/m.safetensors"}, {"folder": "configs", "rel": "x.safetensors"},
                   {"folder": "somepack_models", "rel": "__init__.py"}, {"folder": 5, "rel": "x.safetensors"}, {"folder": "loras", "rel": 5}):
            check(refused(d.start, url="https://example.com/payload", **kw), f"download into {kw['folder']!r} as {kw['rel']!r}: refused")
        check(refused(d.start, url=5, folder="loras", rel="x.safetensors") and refused(d.start, url="http://example.com/x", folder="loras", rel="x.safetensors"),
              "a link that isn't https text: refused")
        check(not d.jobs(), "...and no download is queued for any of them")
        # a saved, unfinished download whose folder was edited into something else
        json.dump([{"id": "bad1", "url": "https://example.com/p", "folder": "custom_nodes", "rel": "Evil/__init__.py", "dest": os.path.join(nodes, "Evil", "__init__.py"),
                    "status": "error", "created": 1, "sha256": None, "size": None}], open(d._state_path(), "w"))
        d._restored = False
        d._jobs.clear()
        check(refused(d.retry, "bad1"), "Retry of a saved download that points into custom_nodes: refused")
        job = {"dest": os.path.join(T.LORA, "u.safetensors"), "rel": "u.safetensors", "folder": "loras"}
        check(d._relocate(job, "custom_nodes") == job["dest"] and job["folder"] == "loras", "a finished download is never moved there either")
        d._jobs.clear()
        d._save()

        from aiohttp import web, ClientSession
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
            async with ClientSession() as s:
                async def post(path, body):
                    async with s.post(f"http://127.0.0.1:{port}/sm-fetcher{path}", json=body) as r:
                        return r.status, await r.json(content_type=None)
                st, r = await post("/download", {"url": "https://example.com/payload", "folder": "custom_nodes", "rel": "Evil/__init__.py"})
                check(st == 400 and "model folder" in r.get("error", ""), f"POST /download into custom_nodes: 400 ({r.get('error')})")
                st, r = await post("/download", {"url": "https://example.com/payload", "folder": "../custom_nodes", "rel": "Evil/x.safetensors"})
                check(st == 400, "POST /download through '..': 400")
                st, r = await post("/download", {"url": "https://example.com/payload", "folder": "loras", "rel": "nodes.py"})
                check(st == 400 and "model file" in r.get("error", ""), f"POST /download of a .py: 400 ({r.get('error')})")
                st, r = await post("/ext/download-url", {"url": "https://huggingface.co/o/r/blob/main/tool.py", "folder": "loras"})
                check(st == 400 and "model file" in r.get("error", ""), f"POST /ext/download-url of a .py page: 400 ({r.get('error')})")
                st, r = await post("/ext/download-url", {"url": "https://huggingface.co/o/r/blob/main/m.safetensors", "folder": "custom_nodes"})
                check(st == 400, "POST /ext/download-url into custom_nodes: 400")
        finally:
            await runner.cleanup()
    smf.sources.hf_tree = lambda repo: asyncio.sleep(0, [])
    asyncio.run(flows())
    check(comfy_files() == before and "custom_nodes" + os.sep + "SomePack" + os.sep + "__init__.py" in before,
          "nothing was written anywhere in the ComfyUI folder by any of it")
    check(not [p for p in tree(T.MODELS) if p.endswith((".py", ".smf-part", ".src"))], "...nor a stray file in the models folder")
    check(refused(smf.ext.plan, {"type": "LORA"}, {"id": 1}, {"name": "pack.zip", "type": "Model"}), "a CivitAI file that isn't a model file: not planned")
    p = smf.ext.plan({"type": "LORA"}, {"id": 1}, {"name": "..\\..\\custom_nodes\\x.safetensors", "type": "Model"})
    check(p["dest"] == os.path.join(T.LORA, "x.safetensors"), "a CivitAI file name with a path in it: only its name is used")

    # ---- a workflow's own word about where its model goes
    inv = P.Inventory()
    for directory in ("custom_nodes", "../../custom_nodes", "configs", 5, ["loras"]):
        g = smf.scanrefs.group([{"key": "k", "node_type": "SomeLoader", "widget": "lora_name", "value": "w.safetensors",
                                 "embedded": {"directory": directory, "url": "https://example.com/w.safetensors"}}], inv, budget=10 ** 13)[0]
        check(g["folder"] == "loras" and g["dest"] == os.path.join(T.LORA, "w.safetensors"),
              f"a workflow that names {directory!r} as the folder: ignored, the node decides ({g['folder']})")
    g = smf.scanrefs.group([{"key": "k", "node_type": "X", "widget": "name", "value": "w.safetensors", "embedded": {"directory": "upscale_models"}}], inv, budget=10 ** 13)[0]
    check(g["folder"] == "upscale_models" and g["how"] == "workflow", "a workflow that names a model folder is still believed")

    # ---------------------------------------------------------------- an API key inside a pasted link
    N = smf.net
    check(N.split_token(f"{CIV}/5?type=Model&token={KEY}&format=SafeTensor") == (f"{CIV}/5?type=Model&format=SafeTensor", KEY),
          "the key comes out of a link, its other parameters stay as written")
    check(N.split_token(f"{CIV}/5?token={KEY}") == (f"{CIV}/5", KEY), "a link with nothing but the key: no parameters left")
    check(N.strip_token(f"https://civitai.red/api/download/models/5?Token={KEY}") == "https://civitai.red/api/download/models/5"
          and N.strip_token(f"https://www.civitai.com/models/9?modelVersionId=5&token={KEY}") == "https://www.civitai.com/models/9?modelVersionId=5",
          "civitai.red, a page link, and the name in any case")
    same = [f"{CIV}/5?type=Model", f"https://example.com/f.safetensors?token={KEY}", "not a link token", None, 7]
    check([N.strip_token(x) for x in same] == same, "a link without a key, another host's link and anything that isn't a link come back as they are")
    N._link_keys.clear()
    clean = N.hold_token(f"{CIV}/5?token={KEY}")
    check(N.auth_headers(clean, {}) == {"Authorization": f"Bearer {KEY}"} and N.auth_headers(f"{CIV}/6", {}) == {}
          and N.auth_headers("https://files.example.com/5", {}) == {},
          "no key in Settings: the link's own key is sent with that link, and with no other")
    check(N.auth_headers(clean, {"civitai_token": SAVED}) == {"Authorization": f"Bearer {SAVED}"}, "a key saved in Settings comes first")
    check(N.canonical_download_url(f"https://www.civitai.com/api/download/models/5?token={KEY}").startswith(f"{CIV}/5"), "www.civitai.com download links go to civitai.com")
    N._link_keys.clear()

    async def fake_get_json(u, params=None, timeout=30):
        if "/model-versions/" in u:
            vid = int(u.rsplit("/", 1)[-1])
            return {"id": vid, "modelId": 77, "name": "v1", "baseModel": "Pony", "model": {"name": "M", "type": "LORA"},
                    "files": [{"name": f"m{vid}.safetensors", "primary": True, "sizeKB": 1, "hashes": {"SHA256": "AB" * 32},
                               "downloadUrl": f"{CIV}/{vid}"}]}
        return None
    N.get_json = fake_get_json
    c = asyncio.run(smf.sources.from_url(f"{CIV}/701?type=Model&format=SafeTensor&token={KEY}"))
    check(c["url"] == f"{CIV}/701?type=Model&format=SafeTensor" and c["sha256"] is None and KEY not in json.dumps(c),
          "pasted link: the candidate sent back to the browser has no key; a link picking a variant still has no assumed hash")
    c = asyncio.run(smf.sources.from_url(f"{CIV}/701?token={KEY}"))
    check(c["url"] == f"{CIV}/701" and c["sha256"] == "ab" * 32, "a link with only the key is the version's main file: its SHA256 is checked")
    check(N._link_keys.get(f"{CIV}/701") == KEY, "...and the key is held in memory for that link")
    c = asyncio.run(smf.sources.resolve("wf.safetensors", "loras", {"url": f"{CIV}/9?token={OTHER}", "directory": "custom_nodes"}))
    check(len(c) == 1 and c[0]["url"] == f"{CIV}/9" and c[0]["folder"] == "loras" and OTHER not in json.dumps(N._link_keys),
          "a key left in a workflow's own link is dropped, not used; its folder counts only when it is a model folder")

    item = {"kind": "lora", "name": "Probe LoRA", "file": "probe_recipe.safetensors", "version": "", "weight": 1.0, "clip_weight": None,
            "base_model": "", "hash": None, "status": "unavailable", "local": None, "comfy_name": None, "matched_by": None,
            "download": None, "note": "No download source found", "page_url": None}
    got = asyncio.run(smf.recipes.item_from_url(item, f"{CIV}/333?token={KEY}"))
    check(got["download"]["url"] == f"{CIV}/333" and KEY not in json.dumps(got), "Recipes, a link pasted for an item: the planned download has no key")
    rec = smf.links.lookup("lora", ["probe_recipe.safetensors"])
    check(rec and rec["url"] == f"{CIV}/333", "...and the link remembered for it has none")
    check(not holders(T.ROOT, KEY), f"no file holds the key so far ({holders(T.ROOT, KEY) or 'none'})")

    # ---- the downloads themselves (civitai.com and the file host it redirects to are a local server)
    seen = []

    async def downloads():
        from aiohttp import web, ClientSession

        async def civ(request):
            vid = request.match_info["vid"]
            seen.append({"host": "civitai", "vid": vid, "token": request.query.get("token"), "auth": request.headers.get("Authorization")})
            if vid == "222":
                return web.json_response({"error": "Unauthorized"}, status=401)
            raise web.HTTPTemporaryRedirect(f"https://files.cdn.invalid/blob/{vid}.safetensors?sig=abc")

        async def cdn(request):
            rng = request.headers.get("Range")
            seen.append({"host": "cdn", "token": request.query.get("token"), "auth": request.headers.get("Authorization"), "range": rng})
            head = {"Content-Type": "application/octet-stream"}
            if rng:
                at = int(rng.split("=")[1].split("-")[0])
                return web.Response(status=206, body=BODY[at:], headers={**head, "Content-Range": f"bytes {at}-{len(BODY) - 1}/{len(BODY)}"})
            return web.Response(body=BODY, headers=head)

        app = web.Application()
        app.add_routes([web.get("/civitai.com/api/download/models/{vid}", civ), web.get("/files.cdn.invalid/blob/{name}", cdn)])
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        real = ClientSession()

        class Forward:  # what the plugin asks civitai.com and its file host for goes to the local server instead
            closed = False

            def get(self, url, **kw):
                u = urlsplit(url)
                return real.get(f"http://127.0.0.1:{port}/{u.hostname}{u.path}" + (f"?{u.query}" if u.query else ""), **kw)
        N.session = lambda: Forward()
        d = smf.downloader

        async def wait(jid):
            for _ in range(200):
                j = d.get(jid)
                if j["status"] not in ("queued", "downloading", "verifying"):
                    return j
                await asyncio.sleep(0.05)
            return d.get(jid)
        try:
            # 1. no key in Settings: the link's key gets the file, and is kept nowhere
            smf.config.save({"civitai_token": ""})
            job = d.start(url=f"{CIV}/111?type=Model&token={KEY}", folder="loras", rel="keyed.safetensors", source="civitai",
                          page_url=f"https://civitai.com/models/9?modelVersionId=111&token={KEY}")
            check(KEY not in json.dumps(job, default=str), "the job sent back to the browser (POST /download) has no key")
            j = await wait(job["id"])
            check(j["status"] == "done" and open(os.path.join(T.LORA, "keyed.safetensors"), "rb").read() == BODY, f"the download works ({j['status']} {j['error'] or ''})")
            a, b = seen[-2], seen[-1]
            check(a["host"] == "civitai" and a["token"] is None and a["auth"] == f"Bearer {KEY}",
                  "civitai.com gets the key as a header, not in the link")
            check(b["host"] == "cdn" and b["auth"] is None and b["token"] is None, "the file host it redirects to gets no key at all")
            check(KEY not in json.dumps(d.jobs(), default=str), "GET /jobs has no key")
            reg = smf.registry.lookup("keyed.safetensors")
            check(reg["url"] == f"{CIV}/111?type=Model" and reg["page_url"] == "https://civitai.com/models/9?modelVersionId=111",
                  "the download history has the link and the page without the key")
            src = await smf.share.source_for({"value": "keyed.safetensors", "folder": "loras"}, P.Inventory(), {})
            check(src["url"] == f"{CIV}/111?type=Model" and KEY not in json.dumps(src), "Share: the link it gives for that model has no key")

            # 2. a download CivitAI refuses stays listed, with its note next to where the file would be
            job = d.start(url=f"{CIV}/222?token={KEY}", folder="loras", rel="refused.safetensors")
            j = await wait(job["id"])
            tag = os.path.join(T.LORA, "refused.safetensors.smf-part.src")
            check(j["status"] == "error" and KEY not in str(j["error"]) and os.path.isfile(tag), f"refused download: listed with a reason ({j['error']})")
            check(not holders(T.ROOT, KEY), f"after both: no file anywhere holds the key ({holders(T.ROOT, KEY) or 'none'})")

            # 3. a key saved in Settings is the one that is sent
            smf.config.save({"civitai_token": SAVED})
            j = await wait(d.start(url=f"{CIV}/444?token={KEY}", folder="loras", rel="saved.safetensors")["id"])
            a = next(x for x in reversed(seen) if x["host"] == "civitai")
            check(j["status"] == "done" and a["auth"] == f"Bearer {SAVED}" and a["token"] is None, "with a key in Settings: that key is sent, the link's isn't")
            smf.config.save({"civitai_token": ""})

            # 4. what versions before 1.30.5 left behind: links with the key in every place they were kept
            old = f"{CIV}/333?type=Model&token={KEY}"
            shared_dir, local_dir = smf.config.shared_dir(), smf.config.local_dir()
            check(shared_dir and shared_dir != local_dir, "(the data folder is the shared one, with this install's own folder beside it)")

            def put(folder, name, edit):
                p = os.path.join(folder, name)
                try:
                    data = json.load(open(p, encoding="utf-8"))
                except (OSError, ValueError):
                    data = {}
                edit(data)
                json.dump(data, open(p, "w", encoding="utf-8"))
            entry = {"filename": "old.safetensors", "url": old, "source": "manual", "sha256": None, "size": None, "folder": "loras",
                     "page_url": f"https://civitai.com/models/9?token={KEY}", "title": None, "added": 1, "updated": 1}
            for folder in (shared_dir, local_dir):
                put(folder, "registry.json", lambda x: x.setdefault("entries", {}).__setitem__("old.safetensors", dict(entry)))
                put(folder, "model_links.json", lambda x: x.setdefault("links", {}).__setitem__(
                    "lora:name:oldlink", {"file": "old.safetensors", "folder": "loras", "url": old, "updated": 1}))
            check(len(holders(T.ROOT, KEY)) == 4, "(four files hold the key, as an older version left them)")
            check(KEY not in json.dumps([smf.registry.lookup("old.safetensors"), smf.registry.lookup_hash("x"), smf.registry.all_entries()]),
                  "an old history entry is read without its key (GET /registry, Find sources)")
            check(smf.links.lookup("lora", ["oldlink"])["url"] == f"{CIV}/333?type=Model", "an old link made by hand is read without its key")
            open(os.path.join(T.LORA, "old.safetensors"), "wb").write(b"old")
            src = await smf.share.source_for({"value": "old.safetensors", "folder": "loras"}, P.Inventory(), {})
            check(src["url"] == f"{CIV}/333?type=Model" and KEY not in json.dumps(src), "Share gives the old entry's link without the key")
            c = await smf.sources.resolve("old.safetensors", "loras")
            check(c and c[0]["source"] == "registry" and KEY not in json.dumps(c), "Find sources offers the old entry without the key")
            m = smf.registry._merge(None, {"entries": {"old.safetensors": dict(entry)}})
            check(KEY not in json.dumps(m), "an install's own history merged into the shared folder later: without the key")
            n = smf.registry.scrub() + smf.links.scrub()
            check(n == 4 and not holders(T.ROOT, KEY), f"start-up: the files are rewritten without the key, the shared ones and this install's own ({n} files)")
            reg = json.load(open(os.path.join(shared_dir, "registry.json"), encoding="utf-8"))["entries"]
            check(reg["old.safetensors"]["url"] == f"{CIV}/333?type=Model" and reg["old.safetensors"]["filename"] == "old.safetensors"
                  and "keyed.safetensors" in reg, "...and nothing else in them changes")
            stamp = os.path.getmtime(os.path.join(shared_dir, "registry.json"))
            check(smf.registry.scrub() + smf.links.scrub() == 0 and os.path.getmtime(os.path.join(shared_dir, "registry.json")) == stamp,
                  "nothing to take out: the files are not written again")
            e = smf.registry.remember("again.safetensors", old, source="manual", page_url=f"https://civitai.com/models/9?token={KEY}")
            smf.links.link("lora", ["again"], [], "again.safetensors", "loras", old)
            check(KEY not in json.dumps(e) and not holders(T.ROOT, KEY), "a link added by hand with a key in it (Settings, a recipe item): stored without")

            # an unfinished download an older version saved: the list, the note beside the partial file, and Retry
            part = os.path.join(T.LORA, "resume.safetensors.smf-part")
            open(part, "wb").write(BODY[:2000])
            json.dump({"url": old}, open(part + ".src", "w"))
            orphan = os.path.join(T.LORA, "orphan.safetensors.smf-part")
            open(orphan, "wb").write(b"x" * 10)
            json.dump({"url": old}, open(orphan + ".src", "w"))
            # (its SHA256 is known, as for any CivitAI file: an older version's partial file goes on only with one to check the result by)
            json.dump([{"id": "old1", "url": old, "folder": "loras", "rel": "resume.safetensors", "dest": os.path.join(T.LORA, "resume.safetensors"),
                        "shared": True, "sha256": hashlib.sha256(BODY).hexdigest(), "size": len(BODY), "source": "manual", "page_url": f"https://civitai.com/models/9?token={KEY}",
                        "title": None, "meta": None, "status": "downloading", "done": 2000, "total": len(BODY), "error": None, "created": 1,
                        "finished": None, "auto_place": False}], open(d._state_path(), "w"))
            d._restored = False
            d._jobs.clear()
            N._link_keys.clear()
            d.scrub()
            check(KEY not in open(d._state_path()).read() and KEY not in open(part + ".src").read() and KEY not in json.dumps(d.jobs(), default=str),
                  "start-up: the saved list of unfinished downloads and the note beside its partial file lose the key")
            d.partials()
            check(not holders(T.ROOT, KEY), "the Leftovers check cleans the note beside a partial file no download is listed for")
            seen.clear()
            j = await wait(d.retry("old1")["id"])
            a, b = seen[0], seen[-1]
            check(j["status"] == "done" and open(os.path.join(T.LORA, "resume.safetensors"), "rb").read() == BODY and b["range"] == "bytes=2000-",
                  f"Retry resumes the partial file instead of starting over ({j['status']} {j['error'] or ''})")
            check(a["auth"] == f"Bearer {KEY}" and a["token"] is None, "...with the key it was started with, held in memory for this session")
            check(not holders(T.ROOT, KEY) and not holders(T.ROOT, OTHER), "in the end: no file anywhere holds a key from a link")
        finally:
            await real.close()
            await runner.cleanup()
    asyncio.run(downloads())

    print("\nFAILED: %d" % check.failed if check.failed else "\nALL PASSED")
    shutil.rmtree(T.ROOT, ignore_errors=True)
    sys.exit(1 if check.failed else 0)


if __name__ == "__main__":
    main()
