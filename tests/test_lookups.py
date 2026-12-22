"""A lookup that failed is not a "not found": when CivitAI, HuggingFace or ComfyUI-Manager's list
can't be asked (offline, rate-limited, refused), Fetch metadata and Find source say so, with the
reason, and nothing is recorded as missing. No request leaves this PC: the network is faked."""
import asyncio
import json
import os
import sys

import aiohttp
from aiohttp import web
from multidict import CIMultiDict, CIMultiDictProxy
from yarl import URL

import test_shared as T

check = T.check

base, user = T.fake_install("Lookups")
os.makedirs(T.LORA, exist_ok=True)
for i in range(8):
    with open(os.path.join(T.LORA, f"model_{i}.safetensors"), "wb") as f:
        f.write(f"model {i}".encode() * 40)
smf = T.load_smf(base, user)
from smf import config, library, net, sources  # noqa: E402

config.save({"use_civarchive": False, "write_sm_metadata": False, "download_previews": False})
asked = []


def no_session(*a, **k):
    raise RuntimeError("a test asked the real network")
net.session = no_session


def refused(status):
    at = URL("https://civitai.com/api/v1/models")
    return aiohttp.ClientResponseError(aiohttp.RequestInfo(at, "GET", CIMultiDictProxy(CIMultiDict()), at), (), status=status, message="x")


async def run_identify():
    await library.identify(["loras"])
    while library.job_status()["status"] == "running":
        await asyncio.sleep(0.01)
    return library.job_status()


def not_found_list():
    return config.read_json("civitai_not_found.json", {})


# ---------------------------------------------------------------- the reason, in words
check("online" in net.why(aiohttp.ClientConnectionError("x")) and "online" in net.why(ConnectionResetError()),
      f"a site that can't be reached: \"{net.why(aiohttp.ClientConnectionError('x'))}\"")
check("429" in net.why(refused(429)) and "API key" in net.why(refused(401)) and "API key" in net.why(refused(403))
      and "503" in net.why(refused(503)) and "418" in net.why(refused(418)),
      f"what the site answered: \"{net.why(refused(429))}\" / \"{net.why(refused(401))}\" / \"{net.why(refused(503))}\"")
check("in time" in net.why(asyncio.TimeoutError()) and net.why(RuntimeError("as it is")) == "as it is" and net.why(ValueError()) == "ValueError",
      "no answer in time; anything else is passed on as it is")


# ---------------------------------------------------------------- Fetch metadata
async def offline(url, params=None, timeout=30):
    asked.append(url)
    raise aiohttp.ClientConnectionError("Cannot connect to host civitai.com")
net.get_json = offline
st = asyncio.run(run_identify())
check(st["status"] == "done" and st["total"] == 8 and st.get("stopped_early") is True and st["errors"] == 5 == st["done"] and len(asked) == 5,
      f"offline: Fetch metadata stops after five models, not after hashing the whole library ({st.get('done')} of {st.get('total')}, {len(asked)} asked)")
check("online" in (st.get("why") or "") and st["found"] == 0 and st["not_found"] == 0,
      f"...and says why ({st.get('why')!r}), with nothing counted as not on CivitAI")
check(not_found_list() == {} and all(not e["lookup_failed"] for e in library.build("loras")),
      "...and no model is recorded as not on CivitAI, so the next run looks them up")

turn = {"n": 0}


async def flaky(url, params=None, timeout=30):
    asked.append(url)
    turn["n"] += 1
    if turn["n"] % 2:
        raise refused(429)
    return None  # CivitAI's 404: it doesn't know this file
net.get_json = flaky
asked.clear()
st = asyncio.run(run_identify())
check(st["status"] == "done" and not st.get("stopped_early") and st["done"] == 8 and st["errors"] == 4 and st["not_found"] == 4 and "429" in st["why"],
      f"rate-limited half of the time: it goes on, and counts the two apart ({st.get('errors')} couldn't be asked, {st.get('not_found')} not on CivitAI)")
nf = not_found_list()
check(len(nf) == 4 and sum(1 for e in library.build("loras") if e["lookup_failed"]) == 4,
      f"...only the four CivitAI answered for are recorded as not found ({len(nf)})")


async def all_404(url, params=None, timeout=30):
    asked.append(url)
    return None
net.get_json = all_404
asked.clear()
st = asyncio.run(run_identify())
check(st["status"] == "done" and st["total"] == 4 and st["errors"] == 0 and st["not_found"] == 4 and len(not_found_list()) == 8 and "why" not in st,
      f"the next run asks only about the four that couldn't be asked ({st.get('total')}), and has nothing to explain")


# ---------------------------------------------------------------- Find source
async def find(name="unheard_of_model.safetensors", embedded=None):
    return await sources.resolve_report(name, "loras", embedded)

sources._manager_cache = None
net.get_json = offline


async def offline_links(url, params=None, timeout=30):
    asked.append(url)
    raise aiohttp.ClientConnectionError("x")
net.get_json_with_links = offline_links
asked.clear()
cands, unasked = asyncio.run(find())
check(cands == [] and set(unasked) == {"ComfyUI-Manager's list", "HuggingFace", "CivitAI"} and all("online" in w for w in unasked.values()),
      f"offline: Find source finds nothing and names the sources it couldn't ask ({sorted(unasked)})")
check(sources._manager_cache == {} and not os.path.exists(config.data_path("manager_model_list.json")),
      "...and ComfyUI-Manager's list, which didn't arrive, isn't saved as an empty list")

LIST = {"models": [{"name": "Unheard Of", "type": "lora", "filename": "unheard_of_model.safetensors", "save_path": "default",
                    "url": "https://example.com/unheard_of_model.safetensors", "reference": "https://example.com/"}]}


async def back_online(url, params=None, timeout=30):
    asked.append(url)
    if url == net.MANAGER_LIST_URL:
        return LIST
    return {"items": []} if "civitai" in url else []
net.get_json = back_online
asked.clear()
sources._manager_cache_t -= 601  # ten minutes later
cands, unasked = asyncio.run(find())
check([c["source"] for c in cands] == ["manager"] and unasked == {} and net.MANAGER_LIST_URL in asked,
      f"ten minutes later the list is asked for again (before: an empty list was kept for a day), and the model is found ({[c['source'] for c in cands]})")
asked.clear()
cands, unasked = asyncio.run(find("something_else.safetensors"))
check(cands == [] and unasked == {} and net.MANAGER_LIST_URL not in asked,
      "a search every source answered, with nothing found, has no source to name: that one is a real \"no source found\"")


async def civitai_down(url, params=None, timeout=30):
    asked.append(url)
    if "civitai" in url:
        raise refused(503)
    return []
net.get_json = civitai_down
cands, unasked = asyncio.run(find("another_one.safetensors", {"hash": "ab" * 32, "hash_type": "SHA256"}))
check(cands == [] and list(unasked) == ["CivitAI"] and "503" in unasked["CivitAI"],
      f"one site down: only that one is named, with what it answered ({unasked})")
got = asyncio.run(sources.resolve("another_one.safetensors", "loras"))
check(got == [], "resolve() itself answers as before for its other callers (recipes)")
net.get_json = back_online
for odd in (5, ["ab" * 32], {"x": 1}, True):
    for kind in ("sha256", 7, None):
        try:
            got = asyncio.run(sources.resolve("another_one.safetensors", "loras", {"hash": odd, "hash_type": kind}))
        except Exception as ex:
            got = ex
        check(got == [], f"a workflow whose hash isn't text ({odd!r}, type {kind!r}) is searched for by name, without an error ({got!r})")
net.get_json = civitai_down


# ---------------------------------------------------------------- through the route
async def route():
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
            async with s.post(url + "/resolve", json={"value": "another_one.safetensors", "folder": "loras"}) as r:
                down = await r.json()
            net.get_json = back_online
            async with s.post(url + "/resolve", json={"value": "unheard_of_model.safetensors", "folder": "loras"}) as r:
                fine = await r.json()
            async with s.get(url + "/identify") as r:
                job = await r.json()
    finally:
        await runner.cleanup()
    return down, fine, job

down, fine, job = asyncio.run(route())
check(down["candidates"] == [] and list(down.get("unasked") or {}) == ["CivitAI"],
      f"POST /resolve carries the sources that couldn't be asked ({json.dumps(down.get('unasked'))})")
check(len(fine["candidates"]) == 1 and fine.get("unasked") == {}, "...and an empty list when all of them answered")
check(job["status"] == "done" and "errors" in job and "_task" not in job, "GET /identify carries the count of failed lookups")

smf.hashing.flush()
print("\nALL PASSED" if not check.failed else f"\n{check.failed} FAILED")
sys.exit(1 if check.failed else 0)
