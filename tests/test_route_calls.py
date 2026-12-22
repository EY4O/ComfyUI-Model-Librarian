"""Every API route is called once with nothing to say, the way a client with an empty request would,
and has to answer without an unhandled error (a 500), without waiting on the network, without giving
a saved key back and without touching a model file. tests/test_routes.py checks the list of routes;
the suite of each area checks what its routes do. Nothing leaves this PC: the plugin's HTTP session
is taken away for the run."""
import asyncio
import json
import os
import re
import sys
import types

import aiohttp
from aiohttp import web

import test_shared as T

check = T.check
KEY, HF = "made-up-civitai-key-1f0e", "made-up-hf-token-77aa"

base, user = T.fake_install("Calls")
os.makedirs(os.path.join(T.LORA, "Illustrious"), exist_ok=True)
for name in ("one.safetensors", os.path.join("Illustrious", "two.safetensors")):
    with open(os.path.join(T.LORA, name), "wb") as f:
        f.write(name.encode() * 50)
sent = []
srv = types.ModuleType("server")  # ComfyUI's own server module: the Gallery route tells its pages through it
srv.PromptServer = types.SimpleNamespace(instance=types.SimpleNamespace(sockets={}, send_sync=lambda ev, data: sent.append(ev)))
sys.modules["server"] = srv
smf = T.load_smf(base, user)
for kind in ("output", "temp", "input"):  # ComfyUI's picture folders, which the stand-in doesn't have
    os.makedirs(os.path.join(base, kind), exist_ok=True)
    setattr(sys.modules["folder_paths"], f"get_{kind}_directory", lambda kind=kind: os.path.join(base, kind))
from smf import config, net  # noqa: E402

asked = []


def no_network(*a, **k):
    asked.append(1)
    raise RuntimeError("no network in tests")


async def no_answer(url, *a, **k):
    asked.append(url)
    raise RuntimeError("no network in tests")
net.session = no_network
net.get_json = no_answer


def tree(root):
    out = []
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d != ".sm_model_fetcher"]  # (the plugin's own data folder)
        out += [(os.path.relpath(os.path.join(dp, fn), root), os.path.getsize(os.path.join(dp, fn))) for fn in fns]
    return sorted(out)


async def main():
    os.chdir(T.ROOT)  # whatever a route does with "the current folder" stays in the throwaway one
    config.save({"civitai_token": KEY, "hf_token": HF})
    smf.library.build("loras")
    lid = next(iter(smf.library._index))
    rid = smf.recipe_store.save({"title": "t", "prompt": {"positive": "x"}})["id"]
    cid = smf.characters.save_import({"name": "Aurelia", "tag": "aurelia"})["character"]["id"]
    fill = {"rid": rid, "cid": cid, "fid": lid, "jid": "nosuchjob", "name": "nosuch.safetensors"}

    table = web.RouteTableDef()
    smf.routes.register(table)
    app = web.Application()
    app.add_routes(table)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    before = tree(T.MODELS)
    bad, slow, leaked, statuses = [], [], [], {}
    try:
        async with aiohttp.ClientSession() as s:
            for r in sorted(table, key=lambda r: (r.path, r.method)):
                path = re.sub(r"\{(\w+)\}", lambda m: fill[m.group(1)], r.path)
                kw = {"json": {}} if r.method in ("POST", "PATCH", "PUT") else {}
                what = f"{r.method} {path.replace(smf.routes.P, '', 1)}"
                try:
                    async with s.request(r.method, f"http://127.0.0.1:{port}{path}", timeout=aiohttp.ClientTimeout(total=30), **kw) as resp:
                        text = (await resp.read()).decode("utf-8", "replace")
                        statuses[what] = resp.status
                        if resp.status >= 500:
                            bad.append(f"{what} -> {resp.status} {text[:90]}")
                        if KEY in text or HF in text:
                            leaked.append(what)
                except asyncio.TimeoutError:
                    slow.append(what)
            for path in ("/identify/cancel", "/updates/cancel", "/archive/cancel", "/fast/cancel"):  # what the empty requests started
                async with s.post(f"http://127.0.0.1:{port}{smf.routes.P}{path}", json={}):
                    pass
            for _ in range(200):  # let the cancelled jobs end before the files are compared
                async with s.get(f"http://127.0.0.1:{port}{smf.routes.P}/duplicates") as resp:
                    if (await resp.json()).get("status") != "running":
                        break
                await asyncio.sleep(0.05)
            async with s.post(f"http://127.0.0.1:{port}{smf.routes.P}/config", json={"archive_after_days": 61}) as resp:
                saved = await resp.text()
            async with s.get(f"http://127.0.0.1:{port}{smf.routes.P}/status") as resp:
                status = await resp.text()
    finally:
        await runner.cleanup()
        try:
            await net.close()
        except Exception:
            pass

    check(len(statuses) + len(slow) == len(table) and len(table) > 90, f"each of the {len(table)} routes was called once")
    check(not bad, f"none ends in an unhandled error {json.dumps(bad[:6])}")
    check(not slow, f"none hangs without the network {slow[:6]}")
    check(not leaked and KEY not in saved and HF not in saved and KEY not in status and HF not in status
          and '"has_civitai_token": true' in saved and '"has_hf_token": true' in status,
          f"no answer holds a saved key: only that one is saved {leaked[:4]}")
    check(tree(T.MODELS) == before, "no model file was moved, changed or deleted by an empty request")
    check(statuses.get("POST /archive/start") == 400 and not os.path.isdir(os.path.join(os.getcwd(), "_ml_archive")),
          f"an image archive isn't started without a folder (it used to take the folder ComfyUI runs in): {statuses.get('POST /archive/start')}")
    for what in ("POST /download", "POST /organize/apply", "POST /duplicates/quarantine", "POST /duplicates/hardlink", "POST /tiering/archive",
                 "POST /tiering/restore", "POST /partials/delete", "POST /fast/add", "POST /fast/remove", "POST /archive/move", "POST /archive/undo-move",
                 "POST /bridge/apply", "POST /workflows/scan", "POST /config", "GET /ext/hello", "POST /ext/lookup", "POST /ext/download", "POST /ext/download-url"):
        check(what in statuses and statuses[what] < 500, f"{what} answers an empty request ({statuses.get(what)})")


asyncio.run(main())
print("\nALL PASSED" if not check.failed else f"\n{check.failed} FAILED")
sys.exit(1 if check.failed else 0)
