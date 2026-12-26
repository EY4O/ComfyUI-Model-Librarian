"""The Chrome extension's routes: hello, a CivitAI version's file planned into the right folder and
downloaded (SHA256-verified), nothing downloaded twice, and library lookups. CivitAI is faked."""
import asyncio
import hashlib
import os

import test_shared as T

check = T.check


def main():
    base, user = T.fake_install("EXT")
    for d in ("StableDiffusion", "Lora", "Embeddings", "DiffusionModels"):
        os.makedirs(os.path.join(T.MODELS, d), exist_ok=True)
    with open(os.path.join(base, "extra_model_paths.yaml"), "w") as f:
        f.write(f"stability_matrix:\n  base_path: {T.MODELS}\n  loras: Lora\n  checkpoints: StableDiffusion\n"
                f"  embeddings: Embeddings\n  diffusion_models: DiffusionModels\n")
    smf = T.load_smf(base, user)
    smf.downloader.TEST_ALLOW_HTTP = True  # the fake CivitAI is plain http on 127.0.0.1
    ext = smf.ext
    lora_bytes, pruned_bytes, emb_bytes = b"L" * 6000, b"P" * 3000, b"E" * 700
    sha = lambda b: hashlib.sha256(b).hexdigest().upper()  # noqa: E731

    from aiohttp import web
    files = {"/lora": lora_bytes, "/pruned": pruned_bytes, "/emb": emb_bytes}

    async def serve(request):
        data = files.get(request.path)
        if request.path.startswith("/slow"):
            data = files["/te"]
            await asyncio.sleep(0.6)
        return web.Response(body=data, headers={"Content-Type": "application/octet-stream"}) if data else web.Response(status=404)

    async def run():
        app = web.Application()
        app.router.add_get("/{name}", serve)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        u = lambda n: f"http://127.0.0.1:{port}/{n}"  # noqa: E731

        def fl(fid, name, data, url, primary=True, fmt="SafeTensor"):
            return {"id": fid, "name": name, "primary": primary, "sizeKB": len(data) / 1024, "downloadUrl": url,
                    "hashes": {"SHA256": sha(data)}, "metadata": {"format": fmt}}
        versions = {
            "1": {"id": 1, "description": "<p>A <b>paper cut</b> LoRA.</p>"},  # /api/v1/models/1: the model page's description
            "11": {"id": 11, "modelId": 1, "name": "v1", "baseModel": "Illustrious", "images": [],
                   "model": {"name": "Paper Cut", "type": "LORA"}, "files": [fl(101, "paper_cut.safetensors", lora_bytes, u("lora"))]},
            "21": {"id": 21, "modelId": 2, "name": "v4", "baseModel": "SDXL 1.0", "images": [],
                   "model": {"name": "Aurora", "type": "Checkpoint"},
                   "files": [fl(201, "aurora_full.safetensors", b"F" * 9000, u("full")), fl(202, "aurora_pruned.safetensors", pruned_bytes, u("pruned"), primary=False),
                             {**fl(203, "aurora_vae.safetensors", b"V", u("vae"), primary=False), "type": "VAE"},
                             {**fl(204, "dataset.zip", b"D", u("zip"), primary=False), "type": "Training Data"}]},
            "31": {"id": 31, "modelId": 3, "name": "v1", "baseModel": "SD 1.5", "images": [],
                   "model": {"name": "Neg", "type": "TextualInversion"}, "files": [fl(301, "easyneg.safetensors", emb_bytes, u("emb"))]},
            "41": {"id": 41, "modelId": 4, "name": "v1", "baseModel": "Flux.1 D", "images": [],
                   "model": {"name": "Flux Q8", "type": "Checkpoint"}, "files": [fl(401, "flux_q8.gguf", b"G" * 10, u("gguf"), fmt="GGUF")]},
            "61": {"id": 61, "modelId": 6, "name": "v4.0 INT4", "baseModel": "Krea 2 Turbo", "images": [],
                   "model": {"name": "Muse", "type": "Checkpoint"},
                   "files": [{**fl(601, "muse_v40INT4.safetensors", b"I", u("i4")), "type": "Diffusion Model"},
                             {**fl(602, "muse_txt.safetensors", b"T", u("te"), primary=False), "type": "Text Encoder"}]},
            "51": {"id": 51, "modelId": 5, "name": "v1", "baseModel": "Other", "images": [],
                   "model": {"name": "Comfy flow", "type": "Workflows"}, "files": [fl(501, "flow.zip", b"Z", u("zip"))]},
        }

        async def fake_get_json(url, params=None, timeout=30):
            vid = url.rstrip("/").split("/")[-1]
            return versions.get(vid)
        smf.net.get_json = fake_get_json

        async def wait(jid):
            for _ in range(200):
                j = smf.downloader.get(jid)
                if j["status"] not in ext.ACTIVE:
                    return j
                await asyncio.sleep(0.05)
            return smf.downloader.get(jid)

        try:
            h = ext.hello()
            check(h["app"] == "model-librarian" and h["version"] == ext.plugin_version() != "?" and h["civitai_key"] is False,
                  f"hello: who's there, its version, no key set ({h['version']})")

            fam = smf.organize.folder_for(smf.basemodel.from_text("Illustrious"))
            p = await ext.download(11, dry_run=True)
            check(p["status"] == "planned" and p["folder"] == "loras" and p["rel"] == f"{fam}/paper_cut.safetensors"
                  and p["dest"] == os.path.join(T.LORA, fam, "paper_cut.safetensors"), f"a LoRA is planned into its base-model folder ({p['rel']})")
            p = await ext.download(31, dry_run=True)
            check(p["folder"] == "embeddings" and p["rel"] == "easyneg.safetensors", "embeddings aren't sorted into subfolders")
            p = await ext.download(41, dry_run=True)
            check(p["folder"] == "diffusion_models", "a GGUF 'checkpoint' goes to diffusion_models")
            p = await ext.download(21, 202, dry_run=True)
            check(p["file"] == "aurora_pruned.safetensors" and p["folder"] == "checkpoints", "file_id picks the pruned file, not the primary")
            p = await ext.download(61, dry_run=True)
            check(p["folder"] == "diffusion_models", f"a 'Diffusion Model' file on a Checkpoint page goes to diffusion_models ({p['folder']}/{p['rel']})")
            p = await ext.download(61, 602, dry_run=True)
            check(p["folder"] == "text_encoders" and p["rel"] == "muse_txt.safetensors", "a bundled text encoder goes to text_encoders, unsorted")
            sysinfo = h["system"]
            check(set(sysinfo) >= {"gpu", "vram_total", "budget", "fast", "formats", "loaders"} and sysinfo["budget"] == int((12.0 - 1.5) * 1024 ** 3),
                  f"hello describes the system (no GPU here: budget from Settings) ({sysinfo['budget']})")
            p = await ext.download(21, 203, dry_run=True)
            check(p["folder"] == "vae" and p["rel"] == "aurora_vae.safetensors", "a checkpoint's bundled VAE file goes to vae")
            for bad, label in (((51,), "a workflow isn't a model"), (("abc",), "a non-number version"), ((21, 204), "training data")):
                try:
                    await ext.download(*bad, dry_run=True)
                    check(False, label + " is refused")
                except ValueError:
                    check(True, label + " is refused")
            try:
                await ext.download(999, dry_run=True)
                check(False, "an unknown version -> LookupError (404)")
            except LookupError:
                check(True, "an unknown version -> LookupError (404)")

            check(ext.lookup([11, "31", "x"])["versions"] == {"11": {"status": "missing"}, "31": {"status": "missing"}}, "lookup before downloading: missing (junk ids dropped)")
            r = await ext.download(11)
            check(r["status"] == "started" and r["job"]["id"], "download started")
            again = await ext.download(11)
            check(again["status"] in ("downloading", "have"), f"clicking again doesn't start a second download ({again['status']})")
            j = await wait(r["job"]["id"])
            dest = os.path.join(T.LORA, fam, "paper_cut.safetensors")
            check(j["status"] == "done" and open(dest, "rb").read() == lora_bytes, f"downloaded and verified ({j['status']} {j.get('error')})")
            cmi = smf.smmeta.read_cm_info(dest) or {}
            check(cmi.get("ModelDescription") == "<p>A <b>paper cut</b> LoRA.</p>", f"the model's CivitAI description is saved next to the download ({cmi.get('ModelDescription')!r})")
            lk = ext.lookup([11])["versions"]["11"]
            check(lk["status"] == "have", f"lookup after: have ({lk})")
            check((await ext.download(11))["status"] == "have", "a file that's there isn't downloaded again")
            ext._owned["at"] = 0
            lm = ext.lookup([], [], [1, 999])["models"]
            check(lm["1"]["status"] == "have" and lm["1"]["files"] == 1 and lm["999"]["status"] == "missing", f"lookup by model id, for listing badges ({lm})")
            smf.config.write_json(smf.updates.CACHE, {"models": {"1": {"name": "Paper Cut", "versions": [
                {"id": 12, "name": "v2", "base_model": "Illustrious"}, {"id": 11, "name": "v1", "base_model": "Illustrious"}]}}})
            lm = ext.lookup([], [], [1])["models"]["1"]
            check(lm["status"] == "update" and lm["update"] == {"version_id": 12, "name": "v2"}, f"a newer version shows as an update ({lm})")

            check(any(x["id"] == r["job"]["id"] and x["status"] == "done" for x in ext.jobs([r["job"]["id"]])) and "meta" not in ext.jobs([])[0],
                  "jobs by id, without the metadata blob")

            # already in the library under another name: found by SHA256
            other = os.path.join(T.MODELS, "Embeddings", "renamed_neg.safetensors")
            open(other, "wb").write(emb_bytes)
            smf.hashing.store(other, sha(emb_bytes).lower())
            ext._owned["at"] = 0
            r = await ext.download(31)
            check(r["status"] == "have" and r["rel"] == "renamed_neg.safetensors", f"a file you have under another name isn't downloaded ({r.get('rel')})")
            check(ext.lookup([], [sha(emb_bytes)])["hashes"][sha(emb_bytes).lower()]["status"] == "have", "lookup by SHA256")

            # ---- what a diffusion model needs besides itself, from ComfyUI's workflow templates
            import json as _json
            import sys as _sys
            import tempfile as _tf
            pkg_root = _tf.mkdtemp(prefix="smf_tpl_")
            tdir = os.path.join(pkg_root, "comfyui_workflow_templates_json", "templates")
            os.makedirs(tdir)
            open(os.path.join(pkg_root, "comfyui_workflow_templates_json", "__init__.py"), "w").close()
            HF = "https://huggingface.co/Comfy-Org"

            def tpl(name, models, sub=False):
                nodes = [{"type": "X", "properties": {"models": [{"name": n, "directory": d, "url": f"{HF}/{d}/{n}"}]}} for d, n in models]
                body = {"nodes": [], "definitions": {"subgraphs": [{"nodes": nodes}]}} if sub else {"nodes": nodes}
                _json.dump(body, open(os.path.join(tdir, name + ".json"), "w"))
            tpl("image_krea2_turbo_t2i", [("diffusion_models", "krea2_turbo_fp8_scaled.safetensors"), ("text_encoders", "qwen3vl_4b_fp8_scaled.safetensors"),
                                          ("vae", "qwen_image_vae.safetensors"), ("loras", "krea2_darkbrush.safetensors")], sub=True)
            tpl("image_krea2_turbo_t2i_int8", [("diffusion_models", "krea2_turbo_int8_convrot.safetensors"), ("text_encoders", "qwen3vl_4b_fp8_scaled.safetensors"),
                                               ("vae", "qwen_image_vae.safetensors")])
            tpl("flux_dev_full_text_to_image", [("diffusion_models", "flux1-dev.safetensors"), ("text_encoders", "clip_l.safetensors"),
                                                ("text_encoders", "t5xxl_fp16.safetensors"), ("vae", "ae.safetensors")])
            tpl("audio_ace_step1_5_xl_sft", [("diffusion_models", "acestep_v1.5_xl_sft.safetensors"), ("vae", "ace_1.5_vae.safetensors")])
            tpl("api_krea2_t2i", [("diffusion_models", "krea2_api.safetensors"), ("text_encoders", "nope.safetensors")])
            _sys.path.insert(0, pkg_root)
            import importlib as _il
            _il.invalidate_caches()
            from smf import companions as comp
            check(sorted(t["template"] for t in comp.index()) == ["flux_dev_full_text_to_image", "image_krea2_turbo_t2i", "image_krea2_turbo_t2i_int8"],
                  "templates indexed (subgraphs read; api_ and audio templates and LoRAs left out)")

            class Inv:
                base = {"text_encoders": {"qwen3vl_4b_fp8_scaled.safetensors": "qwen3vl_4b_fp8_scaled.safetensors",
                                          "t5xxl_fp8_e4m3fn_scaled.safetensors": "t5xxl_fp8_e4m3fn_scaled.safetensors"},
                        "vae": {"qwen_image_vae.safetensors": "Qwen\qwen_image_vae.safetensors"}}
            r = comp.for_model("Krea 2 Turbo", "museByStableYogi_v40INT4Extended.safetensors", Inv())
            by = {c["name"]: c for c in r["companions"]}
            check(r["family"] == "Krea 2" and set(by) == {"qwen3vl_4b_fp8_scaled.safetensors", "qwen_image_vae.safetensors"},
                  f"Krea 2 needs its Qwen3-VL text encoder and the Qwen image VAE ({r['source']}: {sorted(by)})")
            check(all("size" in c for c in r["companions"]), "each companion says its size (from disk when installed; None here, no ComfyUI)")
            check(by["qwen_image_vae.safetensors"]["have"] == "Qwen\qwen_image_vae.safetensors" and by["qwen3vl_4b_fp8_scaled.safetensors"]["have"],
                  "found in your library, in a subfolder too")
            check(comp.for_model("Krea 2", "krea2_turbo_int8_whatever.safetensors", Inv())["source"] == "image_krea2_turbo_t2i_int8",
                  "the template whose model file is most like this one")
            r = comp.for_model("Flux.1 D", "myFluxMerge_fp8.safetensors", Inv())
            fb = {c["name"]: c for c in r["companions"]}
            check(fb["t5xxl_fp16.safetensors"]["have"] is None and fb["t5xxl_fp16.safetensors"]["alt"] == "t5xxl_fp8_e4m3fn_scaled.safetensors"
                  and fb["clip_l.safetensors"]["have"] is None and fb["clip_l.safetensors"]["alt"] is None,
                  "another precision of the same encoder counts as an alternative; a missing one is missing")
            check(comp.for_model("SDXL 1.0", "x.safetensors", Inv())["companions"] == [], "SDXL: nothing suggested (an audio template whose name has 'xl' in it doesn't count)")

            # companion download: only listed files; HuggingFace's SHA256 is checked
            vae_bytes = b"VAE!" * 100
            files["/vae"] = vae_bytes

            async def fake_from_url(url):
                return {"url": u("vae"), "sha256": sha(vae_bytes).lower(), "size": len(vae_bytes), "source": "huggingface", "page_url": url}
            smf.sources.from_url = fake_from_url
            os.makedirs(os.path.join(T.MODELS, "VAE"), exist_ok=True)
            try:
                await ext.companion_download("Flux.1 D", "myFlux.safetensors", "evil.safetensors")
                check(False, "a file the model doesn't need is refused")
            except LookupError:
                check(True, "a file the model doesn't need is refused")
            r = await smf.sources.from_templates("Qwen\QWEN_IMAGE_VAE.safetensors")
            check(len(r) == 1 and r[0]["source"] == "template" and r[0]["confidence"] == "high" and r[0]["folder"] == "vae"
                  and "image_krea2_turbo_t2i" in r[0]["title"] and r[0]["sha256"], f"the missing-model finder knows the templates' official links ({r[:1]})")
            lr = await smf.sources.from_templates("krea2_darkbrush.safetensors")
            check(lr and lr[0]["folder"] == "loras", "LoRAs and diffusion models from the templates too")
            check(await smf.sources.from_templates("nothing_like_it.safetensors") == [], "unknown files: nothing")
            r = await ext.companion_download("Flux.1 D", "myFlux.safetensors", "ae.safetensors")
            j = await wait(r["job"]["id"])
            check(r["status"] == "started" and j["status"] == "done" and j["folder"] == "vae" and open(j["dest"], "rb").read() == vae_bytes,
                  f"a missing VAE downloads into vae, verified ({j['status']} {j.get('error')})")

            # ---- CivArchive: a file by SHA256 -> yours, or its live copies planned into the right folder
            gone_sha = "ab" * 32
            async def fake_by_hash(sha, force=False):
                if sha != gone_sha:
                    return None
                return {"sha256": gone_sha, "filename": "gone_style.safetensors", "size": 1234, "page_url": "https://civarchive.com/sha256/" + gone_sha,
                        "deleted_on_civitai": True, "meta": {"modelName": "Gone Style", "versionName": "v2", "type": "LORA", "baseModel": "Illustrious"},
                        "files": [{"live": True, "paid": False, "url": "https://huggingface.co/x/y/resolve/main/gone_style.safetensors", "host": "huggingface.co",
                                   "filename": "gone_style.safetensors", "gated": False},
                                  {"live": True, "paid": False, "url": "https://example-host.com/gone", "host": "example-host.com", "filename": "gone_style.safetensors", "gated": False},
                                  {"live": False, "paid": False, "url": "https://civitai.com/api/download/models/5", "host": "civitai.com", "filename": "gone_style.safetensors", "gated": False}]}
            smf.civarchive.by_hash = fake_by_hash
            cr = await ext.civarchive_copies(gone_sha)
            d0 = (cr.get("downloads") or [{}])[0]
            check(cr["status"] == "copies" and cr["removed"] and len(cr["downloads"]) == 1 and d0["folder"] == "loras"
                  and d0["rel"] == f"{fam}/gone_style.safetensors" and d0["sha256"] == gone_sha and cr["links"] == [{"url": "https://example-host.com/gone", "via": "example-host.com"}],
                  f"a removed model's live copy is planned into loras/{fam}/; other hosts are links ({cr.get('downloads')}, {cr.get('links')})")
            check((await ext.civarchive_copies("cd" * 32))["status"] == "unknown", "CivArchive doesn't know it: unknown")
            check((await ext.civarchive_copies(sha(emb_bytes).lower()))["status"] == "have", "a file you have: have")
            try:
                await ext.civarchive_copies("nope")
                check(False, "a bad hash is refused")
            except ValueError:
                check(True, "a bad hash is refused")

            check("available_at" not in ext.slim_job({"status": "downloading", "meta": {"accessUntil": "2999-01-01T00:00:00Z"}}) and "available_at" not in ext.slim_job(
                {"status": "error", "meta": {"accessUntil": "2000-01-01T00:00:00Z"}}), "only refused jobs with a future date carry available_at")
            check(smf.sources.is_future("2999-01-01T00:00:00") and smf.sources.access_until({"earlyAccessEndsAt": "2999-01-01T00:00:00"}),
                  "a date without a timezone is read as UTC, not a crash")
            check(ext.lookup("12345", None, "7")["versions"] == {}, "ids that aren't lists are ignored, not split into digits")

            # ---- a HuggingFace file page into the folder you pick
            te_bytes = b"TE" * 300
            files["/te"] = te_bytes
            async def fake_from_url2(url):
                return {"url": u("te"), "filename": "umt5_xxl_fp8.safetensors", "sha256": sha(te_bytes).lower(), "size": len(te_bytes), "source": "huggingface",
                        "page_url": "https://huggingface.co/Comfy-Org/wan", "title": "Comfy-Org/wan/umt5_xxl_fp8.safetensors"}
            smf.sources.from_url = fake_from_url2
            os.makedirs(os.path.join(T.MODELS, "TextEncoders"), exist_ok=True)
            for bad_folder in ("", "../etc", "workflows"):
                try:
                    await ext.download_url("https://huggingface.co/a/b/blob/main/x.safetensors", bad_folder)
                    check(False, f"folder {bad_folder!r} refused")
                except ValueError:
                    pass
            pl = await ext.download_url("https://huggingface.co/Comfy-Org/wan/blob/main/umt5_xxl_fp8.safetensors", "text_encoders", dry_run=True)
            check(pl["status"] == "planned" and pl["rel"] == "umt5_xxl_fp8.safetensors" and pl["sha256"], f"planned with HF's SHA256 ({pl['status']})")
            st = await ext.download_url("https://huggingface.co/Comfy-Org/wan/blob/main/umt5_xxl_fp8.safetensors", "text_encoders")
            j = await wait(st["job"]["id"])
            check(j["status"] == "done" and j["folder"] == "text_encoders" and open(j["dest"], "rb").read() == te_bytes, f"downloaded into text_encoders, verified ({j['status']})")
            check((await ext.download_url("https://huggingface.co/Comfy-Org/wan/blob/main/umt5_xxl_fp8.safetensors", "text_encoders"))["status"] == "have", "and not twice")
            async def fake_from_url3(url):
                return {"url": u("te"), "filename": "qwen_image_vae.safetensors", "sha256": None, "size": 10, "source": "huggingface"}
            smf.sources.from_url = fake_from_url3
            real_inv = smf.paths.Inventory

            class InvWithVae:
                base = {"vae": {"qwen_image_vae.safetensors": "Qwen\qwen_image_vae.safetensors"}}
            smf.paths.Inventory = InvWithVae
            try:
                hv = await ext.download_url("https://huggingface.co/Comfy-Org/Krea-2/blob/main/vae/qwen_image_vae.safetensors", "vae", dry_run=True)
            finally:
                smf.paths.Inventory = real_inv
            check(hv["status"] == "have" and hv["rel"] == "Qwen/qwen_image_vae.safetensors", f"the same file name in a subfolder counts as yours, even unhashed ({hv['status']} {hv.get('rel')})")
            check(hv.get("by_name") is True, "and the answer says that only the name is known to be the same")

            # ---- another file with the same name isn't the one asked for
            offer = {}

            async def fake_from_url4(url):
                return {"filename": "twin.safetensors", "source": "huggingface", **offer}
            smf.sources.from_url = fake_from_url4
            hf, enc = "https://huggingface.co/a/b/blob/main/twin.safetensors", os.path.dirname(j["dest"])

            async def refused(coro):
                try:
                    return f"not refused: {await coro}"
                except ValueError as ex:
                    return str(ex)
            twin = os.path.join(enc, "twin.safetensors")
            other = bytes(reversed(te_bytes))
            taken = "text_encoders already has a different file named twin.safetensors. Rename or move that one, then try again."
            with open(twin, "wb") as f:
                f.write(other)
            offer.update(url=u("te"), sha256=sha(te_bytes), size=len(te_bytes))
            for dry in (True, False):
                got = await refused(ext.download_url(hf, "text_encoders", dry_run=dry))
                check(got == taken, f"a different file with that name, same size: said, not called yours (dry_run {dry}: {got})")
            check(smf.hashing.cached_strict(twin) == sha(other).lower(), "the file read for that is known by its SHA256 from then on")
            offer.update(size=len(te_bytes) + 5000)
            got = await refused(ext.download_url(hf, "text_encoders"))
            check(got == taken, f"another size is enough to tell ({got})")
            offer.update(url=u("te"), sha256=sha(other), size=len(other))
            r = await ext.download_url(hf, "text_encoders")
            check(r["status"] == "have" and "by_name" not in r, f"the very file: have ({r['status']})")
            offer.update(sha256=None)
            r = await ext.download_url(hf, "text_encoders")
            check(r["status"] == "have" and r.get("by_name") is True, "no SHA256 listed: have, by its name")
            keep, ext.READ_NOW = ext.READ_NOW, 1
            with open(twin, "wb") as f:
                f.write(b"another one" + other[11:])
            os.utime(twin, (1, 1))
            offer.update(sha256=sha(te_bytes), size=len(te_bytes))
            r = await ext.download_url(hf, "text_encoders")
            ext.READ_NOW = keep
            check(r["status"] == "have" and r.get("by_name") is True, "a file too big to read while the browser waits: have, by its name")
            os.remove(twin)
            sub = os.path.join(enc, "Sub", "twin.safetensors")
            os.makedirs(os.path.dirname(sub), exist_ok=True)
            with open(sub, "wb") as f:
                f.write(other)

            class InvWithTwin:
                base = {"text_encoders": {"twin.safetensors": "Sub/twin.safetensors"}}
            real_full, smf.paths.Inventory, smf.paths.full_path = smf.paths.full_path, InvWithTwin, lambda *a: sub
            try:
                r = await ext.download_url(hf, "text_encoders", dry_run=True)
                check(r["status"] == "planned", f"a different file of that name in a subfolder isn't in the way ({r['status']})")
            finally:
                smf.paths.Inventory, smf.paths.full_path = real_inv, real_full
            os.remove(sub)

            # ---- two files with one name on their way to one folder
            way = "Another file named twin.safetensors is on its way into text_encoders. Try again when it's there and has another name, or cancel it first."
            offer.update(url=u("slow1"), sha256=sha(te_bytes), size=len(te_bytes))
            first = await ext.download_url(hf, "text_encoders")
            again = await ext.download_url(hf, "text_encoders")
            check(first["status"] == "started" and again["status"] == "downloading" and again["job"]["id"] == first["job"]["id"], "the same file asked for twice: its one download")
            offer.update(url=u("slow2"), sha256=sha(other))
            for dry in (True, False):
                got = await refused(ext.download_url(hf, "text_encoders", dry_run=dry))
                check(got == way, f"another file of that name while the first is on its way: said (dry_run {dry}: {got})")
            before = len(smf.downloader.jobs())
            try:
                smf.downloader.start(url=u("slow2"), folder="text_encoders", rel="twin.safetensors", sha256=sha(other))
                got = "started"
            except ValueError as ex:
                got = str(ex)
            check(got == way and len(smf.downloader.jobs()) == before, "the window's own downloads and recipes hear the same")
            check(smf.downloader.start(url=u("slow1"), folder="text_encoders", rel="twin.safetensors")["id"] == first["job"]["id"], "the same link without a SHA256 is the same file")
            smf.downloader._jobs["old"] = {**smf.downloader._jobs[first["job"]["id"]], "id": "old", "url": u("slow2"), "sha256": sha(other).lower(), "status": "error"}
            try:
                smf.downloader.retry("old")
                got = "started"
            except ValueError as ex:
                got = str(ex)
            check(got == way and "old" in smf.downloader._jobs, "Retry of the other one meanwhile: said, and it stays in the list")
            j = await wait(first["job"]["id"])
            check(j["status"] == "done" and open(twin, "rb").read() == te_bytes, f"the first one arrives as asked ({j['status']})")

            # ---- the same for a CivitAI page
            new = b"N" * 800
            versions["71"] = {"id": 71, "modelId": 7, "name": "v1", "baseModel": "SD 1.5", "images": [],
                              "model": {"name": "New", "type": "TextualInversion"}, "files": [fl(701, "newneg.safetensors", new, u("emb"))]}
            clash = (await ext.download(71, dry_run=True))["dest"]
            with open(clash, "wb") as f:
                f.write(b"!" * len(new))
            got = await refused(ext.download(71))
            check(got == "embeddings already has a different file named newneg.safetensors. Rename or move that one, then try again.", f"a CivitAI page's file: said too ({got})")
            with open(clash, "wb") as f:
                f.write(new)
            os.utime(clash, (1, 1))  # (not the file that was read a moment ago)
            r = await ext.download(71)
            check(ext.lookup([], [sha(new)])["hashes"][sha(new).lower()]["status"] == "have", "and the lookup the browser asks knows it at once")
            check(r["status"] == "have" and "by_name" not in r, f"the very file, not hashed before: have ({r['status']})")
            os.remove(clash)

            # ---- paid / early access: told before the click, and the refusal says why
            an = smf.sources.access_note
            check(an({"paidAccess": {"permanent": False, "endsAt": "2999-10-25T15:05:35.501Z"}}).startswith("Paid early access on CivitAI until 25 Oct 2999"),
                  "paid early access is named with its end date")
            check(an({"paidAccess": {"permanent": True}}).startswith("A paid model") and an({"paidAccess": {"endsAt": "2000-01-01T00:00:00Z"}}) is None
                  and an({"earlyAccessEndsAt": "2999-01-01T00:00:00Z"}).startswith("Early access") and an({}) is None, "paid for good, ended, early access, free")
            ex = smf.downloader._explain
            u_civ = "https://civitai.com/api/download/models/1"
            check("Add your CivitAI API key" in ex(401, u_civ, ""), "no key set: asks for one")
            smf.config.save({"civitai_token": "test-not-a-real-key"})
            try:
                m1 = ex(401, u_civ, "", {"access": "Paid early access on CivitAI until 25 Oct 2026: until then the download needs a purchase there"})
                m2 = ex(401, u_civ, "", {"nsfwLevel": 7})
                m3 = ex(401, u_civ, "", None)
            finally:
                smf.config.save({"civitai_token": ""})
            check("even with your API key" in m1 and "25 Oct 2026" in m1 and "Add your CivitAI API key" not in m1, f"key set + paid access: says it needs a purchase ({m1})")
            check("mature content" in m2 and "mature content" not in m3 and "even with your API key" in m3, "key set + mature model: says to turn on mature content")
            # a plan made before access was recorded: the refusal looks it up and remembers when it's free
            versions["77"] = {"id": 77, "paidAccess": {"permanent": False, "endsAt": "2999-10-25T15:05:35.501Z"}, "nsfwLevel": 1}
            old_job = {"url": "https://civitai.com/api/download/models/77", "status": "error", "meta": {"versionId": 77, "modelName": "Ed"}}
            smf.config.save({"civitai_token": "test-not-a-real-key"})
            try:
                err = await smf.downloader._refusal(old_job, 401, "")
            finally:
                smf.config.save({"civitai_token": ""})
            check("25 Oct 2999" in str(err) and old_job["available_at"].startswith("2999-10-25") and ext.slim_job(old_job)["available_at"].startswith("2999"),
                  f"an old plan's refusal finds the paid-access end date and reports it ({err})")
            # the extension's fallback: CivitAI's own answer for a model, asked here (with the key, which stays here)
            versions["9001"] = {"id": 9001, "name": "Mature model", "type": "LORA", "modelVersions": [{"id": 1, "files": []}]}
            raw = await ext.civitai_model_raw("9001")
            check(raw["name"] == "Mature model" and raw["modelVersions"][0]["id"] == 1, "raw model: CivitAI's whole answer for the extension")
            for bad, kind in (("x", ValueError), ("424242", LookupError)):
                try:
                    await ext.civitai_model_raw(bad)
                    check(False, f"raw model: {bad!r} refused")
                except kind:
                    check(True, f"raw model: {bad!r} refused ({kind.__name__})")
        finally:
            await smf.net.close()
            await runner.cleanup()

    asyncio.run(run())
    print("\nFAILED: %d" % check.failed if check.failed else "\nALL PASSED")
    return 1 if check.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
