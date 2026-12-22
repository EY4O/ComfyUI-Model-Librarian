"""Settings, the server's side: the VRAM the advice is worked out for (the GPU's own figure unless one was typed),
what a Save answers when a setting doesn't take effect, the reason the data stays with one install, and keys set
outside ComfyUI. The Settings tab itself: tests/test_settings_tab.mjs. Made-up keys and a stand-in GPU only."""
import asyncio
import json
import os
import shutil
import sys
import types

import aiohttp
from aiohttp import web

import test_shared as T

check = T.check
GB = 1024 ** 3
os.environ["APPDATA"] = os.path.join(T.ROOT, "appdata")  # (no Comfy Desktop config of another suite's making)
for k in ("CIVITAI_API_KEY", "HF_TOKEN"):
    os.environ.pop(k, None)
KEY, HF, ENVKEY = "made-up-civitai-key-17aa", "made-up-hf-token-17bb", "made-up-key-from-the-environment-17cc"


def gpu(gb, name="cuda:0 Stand-in GPU : native"):
    """ComfyUI's word on the GPU, as smf/ext.py asks for it. gb None: a ComfyUI that says nothing."""
    for m in ("comfy.model_management", "comfy"):
        sys.modules.pop(m, None)
    if gb is None:
        return
    comfy, mm = types.ModuleType("comfy"), types.ModuleType("comfy.model_management")
    dev = types.SimpleNamespace(type="cuda")
    mm.get_torch_device = lambda: dev
    mm.get_torch_device_name = lambda d: name
    mm.get_total_memory = lambda d=None: int(gb * GB)
    comfy.model_management = mm
    sys.modules["comfy"], sys.modules["comfy.model_management"] = comfy, mm


def plain(name, cfg=None):
    """A ComfyUI by itself (no shared models folder), with these saved settings."""
    base = os.path.join(T.ROOT, name, "ComfyUI")
    user = os.path.join(base, "user")
    local = os.path.join(user, "sm_model_fetcher")
    os.makedirs(local, exist_ok=True)
    if cfg is not None:
        with open(os.path.join(local, "config.json"), "w", encoding="utf-8") as f:
            json.dump(cfg, f)
    return base, user, local


def same(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def on_disk(folder, needle):
    out = []
    for dp, _, fns in os.walk(folder):
        for fn in fns:
            with open(os.path.join(dp, fn), "rb") as f:
                if needle.encode() in f.read():
                    out.append(fn)
    return out


# ================================================================ (a) the VRAM the advice uses
def vram():
    gpu(24)
    base, user, local = plain("Fresh")
    smf = T.load_smf(base, user)
    cfg, swaps, ext = smf.config, smf.swaps, smf.ext
    head = float(cfg.load()["headroom_gb"])
    v = swaps.vram()
    check(cfg.load()["vram_set"] is False and v["source"] == "gpu" and v["gb"] == 24 and v["detected_gb"] == 24 and "Stand-in GPU" in v["gpu"],
          f"nothing typed in Settings: the GPU's own figure is the one used ({v})")
    check(swaps.budget_bytes() == int((24 - head) * GB) == ext.system()["budget"],
          f"the Workflow tab's budget is the Library's ({swaps.budget_bytes() / GB:.1f} GB and {ext.system()['budget'] / GB:.1f} GB; before: 12 less the headroom, whatever the GPU)")
    big, small = int(20 * GB), int(23 * GB)
    check(swaps.too_big("flux1-dev.safetensors", big, ["UNETLoader"], swaps.budget_bytes()) is None
          and swaps.too_big("big.safetensors", small, ["UNETLoader"], swaps.budget_bytes()) == "model",
          "a 20 GB model on a 24 GB card isn't called too big (before: it was, against a 12 GB guess); a 23 GB one is")

    cfg.save({"vram_gb": 16})
    v = swaps.vram()
    check(v["source"] == "settings" and v["gb"] == 16 and v["detected_gb"] == 24 and swaps.budget_bytes() == int((16 - head) * GB),
          f"a figure typed in Settings wins over the GPU's ({v})")
    check(ext.system()["budget"] == int((16 - head) * GB),
          f"...for the Library's and the extension's fit advice too, so every tab agrees ({ext.system()['budget'] / GB:.1f} GB)")
    try:
        cfg.save({"vram_gb": ""})
        cfg.save({"vram_gb": None})
        ok = True
    except ValueError:
        ok = False
    saved = json.load(open(os.path.join(local, "config.json"), encoding="utf-8"))
    v = swaps.vram()
    check(ok and saved["vram_set"] is False and saved["vram_gb"] == 16 and v["source"] == "gpu" and v["gb"] == 24,
          f"the field left blank: back to the GPU's figure (before: a blank field couldn't be saved) ({v})")
    check(saved["vram_gb"] == 16, "...the old number stays in the file, for a ComfyUI on an older version that shares these settings")
    cfg.save({"vram_gb": 12})
    v = swaps.vram()
    check(v["source"] == "settings" and v["gb"] == 12, f"12 typed and saved counts as typed, on a 24 GB card too ({v})")
    try:
        cfg.save({"vram_gb": "lots"})
        check(False, "a VRAM that isn't a number is refused")
    except ValueError:
        check(True, "a VRAM that isn't a number is refused")

    # ---- settings saved by a version that wrote 12 for everyone
    base, user, local = plain("Legacy12", {"vram_gb": 12.0, "headroom_gb": 1.5, "share_data": False})
    smf = T.load_smf(base, user)
    v = smf.swaps.vram()
    check(smf.config.load()["vram_set"] is False and v["source"] == "gpu" and v["gb"] == 24,
          f"saved settings from an older version holding the old default 12: the GPU's figure is used ({v})")
    smf.config.save({"blur_nsfw": False})
    saved = json.load(open(os.path.join(local, "config.json"), encoding="utf-8"))
    check(saved.get("vram_set") is False and smf.swaps.vram()["gb"] == 24, "...and it stays that way after a Save of something else")
    base, user, local = plain("Legacy16", {"vram_gb": 16.0, "share_data": False})
    smf = T.load_smf(base, user)
    v = smf.swaps.vram()
    check(smf.config.load()["vram_set"] is True and v["source"] == "settings" and v["gb"] == 16,
          f"...any other saved number was typed by the user, and still wins ({v})")

    # ---- a ComfyUI that reports no GPU figure
    gpu(None)
    base, user, local = plain("NoGpu")
    smf = T.load_smf(base, user)
    v = smf.swaps.vram()
    check(v["source"] == "guess" and v["gb"] == 12 and v["detected_gb"] is None, f"no figure from the GPU and none typed: 12 GB is assumed, and said to be a guess ({v})")
    smf.config.save({"vram_gb": 8})
    v = smf.swaps.vram()
    check(v["source"] == "settings" and v["gb"] == 8, f"...a typed figure is used ({v})")


# ================================================================ (c) (d) what Settings is told
async def routes():
    gpu(24)
    base, user, local = plain("Api")
    smf = T.load_smf(base, user)
    cfg = smf.config
    cfg.migrate_to_shared()
    table = web.RouteTableDef()
    smf.routes.register(table)
    app = web.Application()
    app.add_routes(table)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}{smf.routes.P}"
    try:
        async with aiohttp.ClientSession() as s:
            async def get():
                async with s.get(url + "/status") as r:
                    return await r.json()

            async def post(body):
                async with s.post(url + "/config", json=body) as r:
                    return r.status, await r.json()

            st = await get()
            v = st.get("vram") or {}
            check(v.get("source") == "gpu" and v.get("gb") == 24 and st["config"].get("vram_set") is False and isinstance(st.get("notices"), list),
                  f"/status says which VRAM figure is used and where it is from ({v})")
            check(st["config"].get("data_local_why") == "none" and st["config"]["data_shared"] is False,
                  f"a ComfyUI by itself: the data stays here because no shared models folder was found ({st['config'].get('data_local_why')!r})")
            code, r = await post({"vram_gb": ""})
            check(code == 200 and r["config"]["vram_set"] is False, f"Save with the VRAM field blank is accepted ({code}; before: 400)")

            # ---- (c) a Models folder that isn't there
            await post({"civitai_token": KEY, "hf_token": HF, "headroom_gb": 2.5})
            gone = os.path.join(T.ROOT, "NoSuchDrive", "models")
            before = (await get())["sm"]["models_root"]
            code, r = await post({"models_root": gone})
            w = r.get("warnings") or []
            check(code == 200 and len(w) == 1 and gone in w[0] and "isn't there" in w[0] and "ignored until it is" in w[0] and "Check the spelling" in w[0],
                  f"a Models folder that doesn't exist: the answer carries a warning in plain words ({w}; before: nothing but 'saved')")
            st = await get()
            check(r["config"].get("models_root_missing") is True and st["sm"]["models_root"] == before and same(st["config"]["data_dir"], local),
                  "...the setting is kept and marked as not there; the folder in use and the data folder are as they were")
            there = os.path.join(T.ROOT, "RealDrive", "models")
            os.makedirs(there)
            code, r = await post({"models_root": there})
            st = await get()
            check(r.get("warnings") == [] and r["config"].get("models_root_missing") is False and same(st["sm"]["models_root"], there),
                  "a Models folder that is there: no warning, and it is the one in use")
            m = r.get("moved") or {}
            check(m.get("kind") == "moved" and os.path.join(there, ".sm_model_fetcher") in m.get("text", "") and r["config"]["data_shared"] is True
                  and r["config"]["data_local_why"] == "",
                  f"...and the answer says where the data lives now ({m.get('text', '')[:150]})")
            check(r["config"]["headroom_gb"] == 2.5 and r["config"]["has_civitai_token"] is True, "...with the settings and the key as they were")

            # ---- (b) Remove beside a key, the server's side: that key and nothing else
            code, r = await post({"civitai_token": ""})
            own = json.load(open(os.path.join(local, "config.json"), encoding="utf-8"))
            check(r["config"]["has_civitai_token"] is False and r["config"]["has_hf_token"] is True and r["config"]["headroom_gb"] == 2.5
                  and not own.get("civitai_token") and own.get("hf_token") == HF and same(own.get("models_root"), there),
                  "removing one key removes that key and nothing else")
            held = on_disk(os.path.join(T.ROOT, "Api"), KEY) + on_disk(os.path.join(there, ".sm_model_fetcher"), KEY)
            check(not held and on_disk(local, HF), f"...and the removed key is in no file any more, the settings' copy from before the change included ({held})")

            for odd in ("nan", "inf", "-inf", "1e999"):
                code, r = await post({"headroom_gb": odd})
                kept = json.load(open(os.path.join(there, ".sm_model_fetcher", "config.json"), encoding="utf-8"), parse_constant=lambda c: 1 / 0)
                if code != 400 or kept.get("headroom_gb") != 2.5:
                    break
            check(code == 400 and "must be a number" in r.get("error", "") and kept.get("headroom_gb") == 2.5,
                  f"a number that isn't one (nan, inf) is refused, and the settings file stays one every reader takes ({odd}: {code} {r.get('error', '')[:50]})")
            code, r = await post({"allowed_hosts": "Comfy.Example.com, *.trycloudflare.com\nhttps://box.example.net:8443/"})
            own = json.load(open(os.path.join(local, "config.json"), encoding="utf-8"))
            shared_cfg = json.load(open(os.path.join(there, ".sm_model_fetcher", "config.json"), encoding="utf-8"))
            check(code == 200 and r["config"]["allowed_hosts"] == ["Comfy.Example.com", "*.trycloudflare.com", "https://box.example.net:8443/"]
                  and own.get("allowed_hosts") == r["config"]["allowed_hosts"] and "allowed_hosts" not in shared_cfg,
                  f"the other addresses this ComfyUI is opened by are saved for this install only, as typed ({r.get('config', {}).get('allowed_hosts')})")
            await post({"allowed_hosts": []})

            # ---- (d) a key from an environment variable
            os.environ["CIVITAI_API_KEY"] = ENVKEY
            try:
                c = (await get())["config"]
                check(c.get("civitai_token_env") == "CIVITAI_API_KEY" and c.get("hf_token_env") == "" and c["has_civitai_token"] is True,
                      f"a key set by an environment variable: Settings is told which variable ({c.get('civitai_token_env')!r}; before: 'saved', with a Remove that did nothing)")
                code, r = await post({"blur_nsfw": False})
                code2, r2 = await post({"civitai_token": ""})
                check(r2["config"]["has_civitai_token"] is True and r2["config"]["civitai_token_env"] == "CIVITAI_API_KEY",
                      "...removing the saved key doesn't hide that the variable's key is still in use")
                held = on_disk(os.path.join(T.ROOT, "Api"), ENVKEY) + on_disk(os.path.join(there, ".sm_model_fetcher"), ENVKEY)
                check(not held and ENVKEY not in json.dumps(r) and ENVKEY not in json.dumps(await get()),
                      f"...and that key is never written to a file or sent to the browser ({held})")
            finally:
                os.environ.pop("CIVITAI_API_KEY", None)
            c = (await get())["config"]
            check(c["civitai_token_env"] == "" and c["has_civitai_token"] is False, "without the variable: no key, and Settings shows its field again")

            # ---- sharing unticked
            code, r = await post({"share_data": False})
            check(r["config"]["data_local_why"] == "off" and same(r["config"]["data_dir"], local), "sharing unticked: the data stays here, and that is the reason given")

            # ---- settings that can't be read and can't be moved: not written over, and the answer says so
            await post({"headroom_gb": 3})  # the last change before the damage: the one the earlier copy doesn't have
            p = os.path.join(local, "config.json")
            good = open(p, "rb").read()
            with open(p, "wb") as f:
                f.write(good[:-2] + b",}")
            broken = open(p, "rb").read()
            real = os.replace

            def deny(a, b, **k):
                if os.path.basename(a) == "config.json":
                    raise PermissionError(13, "in use")
                return real(a, b, **k)
            os.replace = deny
            try:
                code, r = await post({"blur_nsfw": True})
            finally:
                os.replace = real
            check(code == 500 and "config.json can't be read" in r.get("error", "") and "Nothing was changed" in r["error"] and open(p, "rb").read() == broken,
                  f"a settings file that can't be read or moved aside: Save fails in plain words, and the file is left as it is ({code} {r.get('error', '')[:80]})")
            code, r = await post({"blur_nsfw": True})
            aside = [f for f in os.listdir(local) if f.startswith("config.json.unreadable-")]
            check(code == 200 and len(aside) == 1 and open(os.path.join(local, aside[0]), "rb").read() == broken and r["config"]["has_hf_token"] is True
                  and r["config"]["data_local_why"] == "off" and r["config"]["headroom_gb"] == 2.5 and r["config"]["blur_nsfw"] is True,
                  f"...once it can be moved: put aside whole, and the settings from before its last change are the ones saved onto "
                  f"({code}, {aside}, sharing {r.get('config', {}).get('data_local_why')!r}, headroom {r.get('config', {}).get('headroom_gb')})")
            st = await get()
            n = [x for x in st["notices"] if x["kind"] == "unreadable"]
            check(len(n) == 1 and aside[0] in n[0]["text"] and local in n[0]["text"], "...and /status carries the notice for the panel")
    finally:
        await runner.cleanup()
        try:
            await smf.net.close()
        except Exception:
            pass
    smf.hashing.flush()


# ================================================================ (d) a shared folder that can't be written
def unwritable():
    gpu(None)
    os.makedirs(T.LORA, exist_ok=True)
    base, user = T.fake_install("ReadOnly")
    local = os.path.join(user, "sm_model_fetcher")
    blocked = os.path.join(T.MODELS, ".sm_model_fetcher")
    with open(blocked, "w") as f:  # a file where the data folder would go: it can't be made or written, like a read-only drive
        f.write("x")
    smf = T.load_smf(base, user)
    smf.config.migrate_to_shared()
    c = smf.config.public()
    check(c["data_shared"] is False and same(c["data_dir"], local), "a shared models folder that can't be written: the data stays with this install")
    check(c.get("data_local_why") == "unwritable" and same(c.get("data_local_folder") or ".", T.MODELS),
          f"...and Settings is given that reason and the folder ({c.get('data_local_why')!r}, {c.get('data_local_folder')}; before: 'no shared models folder was found')")
    os.remove(blocked)
    smf = T.load_smf(base, user)
    smf.config.migrate_to_shared()
    c = smf.config.public()
    check(c["data_shared"] is True and c.get("data_local_why") == "" and c.get("data_local_folder") == "", "once it can be written: shared, and no reason to give")
    smf.hashing.flush()


vram()
asyncio.run(routes())
unwritable()
print("\nFAILED: %d" % check.failed if check.failed else "\nALL PASSED")
shutil.rmtree(T.ROOT, ignore_errors=True)
sys.exit(1 if check.failed else 0)
