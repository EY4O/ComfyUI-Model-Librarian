"""ComfyUI's page and queue go on while a slow drive is being asked, and the smaller faults of 1.30.10: two models of
one name moved together, a Retry that keeps what it was for, downloads that share a drive, copies cut short, and
lookups that say in words why they failed. Nothing goes out to the internet."""
import asyncio
import json
import os
import shutil
import sys
import threading
import time
import traceback

import test_no_loss as N
import test_shared as T

check = T.check


def the_page_goes_on():
    d, loras = N.new("waits")
    N.put(os.path.join(loras, "a.safetensors"), b"a" * 100)
    smf = N.load("Waits", {"loras": [loras]})
    loop_thread = []

    def slow(fn, nap=0.5):
        def f(*a, **k):
            if threading.get_ident() in loop_thread:
                on_loop.append(fn.__name__)
            time.sleep(nap)
            return fn(*a, **k)
        return f
    on_loop = []

    async def go():
        import aiohttp
        from aiohttp import web
        loop_thread.append(threading.get_ident())
        table = web.RouteTableDef()
        smf.routes.register(table)
        app = web.Application()
        app.add_routes(table)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}{smf.routes.P}"
        gap = [0.0]

        async def tick():
            while True:
                t = time.perf_counter()
                await asyncio.sleep(0.01)
                gap[0] = max(gap[0], time.perf_counter() - t)
        try:
            async with aiohttp.ClientSession() as s:
                async with s.get(url + "/library?section=loras") as r:
                    fid = (await r.json())["entries"][0]["id"]
                names = [(smf.paths, "sm_info"), (smf.config, "save"), (smf.library, "build"), (smf.registry, "all_entries"), (smf.registry, "remember"),
                         (smf.registry, "forget"), (smf.swaps, "budget_bytes"), (smf.tiering, "register_folders")]
                real = [getattr(m, n) for m, n in names]
                for (m, n), fn in zip(names, real):
                    setattr(m, n, slow(fn))
                ticking = asyncio.ensure_future(tick())
                for how, path, body in (("get", "/status", None), ("post", "/config", {"blur_nsfw": True}), ("post", "/scan", {"refs": []}), ("get", "/library?section=loras", None),
                                        ("get", "/registry", None), ("post", "/registry", {"filename": "x.safetensors", "url": "https://example.com/x.safetensors"}),
                                        ("delete", "/registry/x.safetensors", None)):
                    gap[0] = 0.0
                    async with getattr(s, how)(url + path, **({"json": body} if body is not None else {})) as r:
                        ans = await r.json()
                        check(r.status == 200 and isinstance(ans, dict) and gap[0] < 0.4,
                              f"{how.upper()} {path} with slow drives: answered, and nothing else had to wait ({r.status}, longest wait {gap[0]:.2f} s)")
                ticking.cancel()
                for (m, n), fn in zip(names, real):
                    setattr(m, n, fn)
                async with s.get(url + f"/preview/{fid}") as r:
                    check(r.status == 404, "a model without a preview: 404")

                async def down(*a, **k):
                    raise aiohttp.ClientConnectionError("getaddrinfo failed")
                smf.net.get_json = down
                async with s.post(url + "/resolve-url", json={"url": "https://civitai.com/models/123"}) as r:
                    said = (await r.json()).get("error", "")
                    check(r.status == 502 and "getaddrinfo" not in said and said, f"a pasted link while offline: a reason in words, not an HTTP 500 ({r.status}: {said})")
        finally:
            await runner.cleanup()
    asyncio.run(go())
    check(not on_loop, f"none of the slow answers were waited for on ComfyUI's own thread ({sorted(set(on_loop))})")

    # an archive drive that doesn't answer: start-up goes on without it
    real, gate = smf.tiering.connected, threading.Event()
    smf.tiering.connected = lambda: gate.wait(20) or True
    t = time.perf_counter()
    said = smf.tiering._there(d, limit=0.3)
    check(said is False and time.perf_counter() - t < 2, "an archive drive that doesn't answer counts as not there yet")
    gate.set()
    check(smf.tiering._there(d, limit=5) is True, "...and as there once it does")
    smf.tiering.connected = real


def one_reading_of_the_registry():
    d, loras = N.new("links")
    smf = N.load("Links", {"loras": [loras]})
    for i in range(30):
        smf.registry.remember(f"m{i}.safetensors", f"https://huggingface.co/owner/repo{i}/resolve/main/m{i}.safetensors", sha256=f"{i:064x}", source="huggingface")
    entries = [{"name": f"m{i}.safetensors", "sha256": None} for i in range(20)] + [{"name": f"renamed{i}.safetensors", "sha256": f"{i:064x}".upper()} for i in range(20, 30)]
    real, reads = smf.registry._load, []
    smf.registry._load = lambda: reads.append(1) or real()
    due = smf.hfmeta._due(entries)
    smf.hfmeta.annotate(entries)
    smf.registry._load = real
    check(sorted(due) == sorted(f"owner/repo{i}" for i in range(30)) and all(e.get("hf") for e in entries), "HuggingFace repos are found by name and by SHA256")
    check(len(reads) == 2, f"...with one reading of the registry each time, not one per model ({len(reads)})")
    p = os.path.join(d, "big.json")
    big = {"models": {str(i): {"name": f"é {i}", "versions": [1, 2]} for i in range(3000)}}
    smf.config._write_path(p, big, keep=False)
    raw = N.read(p).decode("utf-8")
    check(json.loads(raw) == big and "\n" not in raw, "a big data file is written without indentation")
    smf.config._write_path(p, {"a": 1}, keep=False)
    check(N.read(p).decode("utf-8").splitlines() == ["{", '  "a": 1', "}"], "...a small one stays readable")


def two_models_of_one_name():
    for only_one in (False, True):
        d, loras = N.new("pair")
        smf = N.load(f"Pair{only_one}", {"loras": [loras]})
        files = {"twin.safetensors": b"S" * 50, "twin.gguf": b"G" * 60, "twin.preview.png": b"P" * 9, "twin.txt": b"notes"}
        for n, data in files.items():
            N.put(os.path.join(loras, n), data)
        es = {e["name"]: e for e in smf.library.build("loras")}
        items = [{"id": es[n]["id"], "to_rel": "Sorted/" + n} for n in (["twin.gguf"] if only_one else ["twin.gguf", "twin.safetensors"])]
        r = smf.organize.apply(items)
        there = sorted(os.listdir(os.path.join(loras, "Sorted")))
        if only_one:
            check(r["moved"] == 1 and there == ["twin.gguf"] and os.path.exists(os.path.join(loras, "twin.preview.png")),
                  f"one of two models with the same name moves: what they share stays with the other ({there})")
            continue
        check(r["moved"] == 2 and there == sorted(files) and not [f for f in os.listdir(loras) if f.startswith("twin")],
              f"both move in one run: the preview and the text they share go along ({there})")
        smf.organize.undo(r["run_id"])
        check({n: N.read(os.path.join(loras, n)) for n in files} == files, "...and Undo puts all four back")
        real = smf.organize._move_one

        def in_use(src, dst, pairs=None):
            if src.endswith(".gguf"):
                raise PermissionError("in use")
            return real(src, dst, pairs)
        smf.organize._move_one = in_use
        es = {e["name"]: e for e in smf.library.build("loras")}
        r = smf.organize.apply([{"id": es[n]["id"], "to_rel": "Again/" + n} for n in ("twin.gguf", "twin.safetensors")])
        smf.organize._move_one = real
        check(r["moved"] == 1 and sorted(os.listdir(loras)) == ["Again", "twin.gguf", "twin.preview.png", "twin.txt"],
              f"one of the two can't be moved: what they share stays with it ({sorted(os.listdir(loras))})")


def downloads_retry_and_room():
    d, loras = N.new("dl")
    smf = N.load("Dl", {"loras": [loras]})
    dl = smf.downloader

    async def go():
        real = dl._run

        async def fails(job):
            job["status"], job["error"] = "error", "no"
        dl._run = fails
        a = dl.start(url="https://example.com/a.safetensors", folder="loras", rel="a.safetensors")
        await asyncio.sleep(0.01)
        b = dl.retry(a["id"])
        await asyncio.sleep(0.01)
        c = dl.retry(b["id"])
        check(c["was"] == [a["id"], b["id"]] and c["id"] not in c["was"], "a Retry keeps the numbers the download had before")
        dl._run = real
    asyncio.run(go())
    dest = os.path.join(loras, "b.safetensors")
    job = {"id": "x", "dest": dest, "status": "downloading", "total": 5, "done": 0}
    dl._jobs.clear()
    dl._jobs.update(x=job, y={"id": "y", "dest": os.path.join(loras, "c.safetensors"), "status": "downloading", "total": 1000, "done": 400},
                    z={"id": "z", "dest": os.path.join(loras, "e.safetensors"), "status": "error", "total": 9000, "done": 0},
                    q={"id": "q", "dest": os.path.join(d, "gone", "f.safetensors"), "status": "downloading", "total": 9000, "done": 0})
    free, others = dl._room(job)
    check(free > 0 and others == 600, f"the room for a download leaves out what the others on that drive still need ({others})")
    dl._jobs.clear()


def at_the_same_time():
    d, loras = N.new("same")
    smf = N.load("Same", {"loras": [loras]})
    dl, cfg = smf.downloader, smf.config
    # two saves of the settings, read and written side by side
    real, lost = cfg._saved, 0

    def slower(local):
        out = real(local)
        time.sleep(0.02)
        return out
    cfg._saved = slower
    for i in range(5):
        ts = [threading.Thread(target=cfg.save, args=(x,)) for x in ({"civitai_token": f"made-up-{i}"}, {"headroom_gb": i + 1.0})]
        [t.start() for t in ts], [t.join() for t in ts]
        now = cfg.load()
        lost += now["civitai_token"] != f"made-up-{i}" or now["headroom_gb"] != i + 1.0
    cfg._saved = real
    check(not lost, f"two changes to the settings at once: both are kept ({lost} of 5 lost)")

    dl.TEST_ALLOW_HTTP = True
    size, have = 60000, 56000
    usage, remember = dl.shutil.disk_usage, smf.registry.remember

    async def go():
        from aiohttp import web

        async def serve(q):
            await asyncio.sleep(0.05 if q.match_info["n"] == "a" else 0.4)
            at = int(q.headers["Range"].split("=")[1].rstrip("-")) if "Range" in q.headers else 0
            head = {"ETag": '"v1"', **({"Content-Range": f"bytes {at}-{size - 1}/{size}"} if at else {})}
            return web.Response(status=206 if at else 200, headers=head, body=b"\0" * (size - at))
        app = web.Application()
        app.router.add_get("/f/{n}", serve)
        r = web.AppRunner(app)
        await r.setup()
        s = web.TCPSite(r, "127.0.0.1", 0)
        await s.start()
        port = s._server.sockets[0].getsockname()[1]
        try:
            # two downloads that lack 4 kB each, 10 kB free
            for n in "ab":
                dest, url = os.path.join(loras, n + ".safetensors"), f"http://127.0.0.1:{port}/f/{n}"
                N.put(dest + ".smf-part", b"\0" * have)
                dl._write_tag(dest + ".smf-part.src", {"url": url, "total": size, "etag": '"v1"', "modified": None})
                dl._jobs[n] = {"id": n, "url": url, "folder": "loras", "rel": n + ".safetensors", "dest": dest, "size": size, "status": "interrupted", "created": 1,
                               "done": have, "total": size}
            dl.shutil.disk_usage = lambda p: type("U", (), {"free": 10000, "total": 1, "used": 1})
            js = [dl.retry(n) for n in "ab"]
            while any(j["status"] in dl._ACTIVE for j in js):
                await asyncio.sleep(0.02)
            dl.shutil.disk_usage = usage
            check([j["status"] for j in js] == ["done", "done"], f"two nearly finished downloads retried together: each counts only what the other still lacks ({[j['error'] for j in js]})")

            smf.registry.remember = lambda *a, **k: (time.sleep(0.3), remember(*a, **k))[1]
            j = dl.start(url=f"http://127.0.0.1:{port}/f/a", folder="loras", rel="late.safetensors")
            while not os.path.exists(j["dest"]):
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.05)
            dl.cancel(j["id"])
            while j["status"] in dl._ACTIVE:
                await asyncio.sleep(0.02)
            smf.registry.remember = remember
            check(j["status"] == "done" and smf.registry.lookup("late.safetensors"), f"Cancel after the file has its name comes too late: the download is done ({j['status']})")
        finally:
            dl.shutil.disk_usage = usage
            await r.cleanup()
            await smf.net.close()
    asyncio.run(go())


def copies_cut_short():
    d, loras = N.new("cut")
    arch = os.path.join(d, "arch")
    nv = os.path.join(d, "nv")
    smf = N.load("Cut", {"loras": [loras]}, archive_dir=arch, fast_dir=nv)
    old = time.time() - 3 * 86400
    names = [os.path.join(loras, "a.safetensors.smf-copy"), os.path.join(arch, "loras", "b.safetensors.smf-copy"), os.path.join(nv, "loras", "c.safetensors.smf-copy")]
    for p in names:
        N.put(p, b"half", old)
    N.put(os.path.join(arch, "loras", "keep.crdownload"), b"not ours to judge", old)
    N.put(os.path.join(arch, "holiday", "d.safetensors.smf-copy"), b"not a model folder", old)
    dl = smf.downloader
    check(not dl.partials(), "a copy that was begun within a day may still be running: it isn't offered")
    part = N.put(os.path.join(arch, "loras", "e.safetensors.smf-part"), b"part", old)
    smf.tiering.register_folders()
    check(sorted(os.path.basename(x["path"]) for x in dl.partials())
          == ["e.safetensors.smf-part", "keep.crdownload"], "an archive folder ComfyUI lists is searched for every kind of leftover, as before")
    os.remove(part)
    os.remove(os.path.join(arch, "loras", "keep.crdownload"))
    real, dl.COPY_QUIET = dl.COPY_QUIET, -1
    got = {x["path"]: x["kind"] for x in dl.partials()}
    check(got == {p: "leftover" for p in names}, f"copies cut short are offered, on the archive and the fast drive too ({sorted(map(os.path.basename, got))})")
    with smf.busy.operation("Moving models"):
        check(not dl.partials(), "...not while files are being moved")
    r = dl.delete_partials(names)
    check(r["deleted"] == 3 and not any(map(os.path.exists, names)), "...and can be deleted")
    dl.COPY_QUIET = real


def main():
    for part in (the_page_goes_on, one_reading_of_the_registry, two_models_of_one_name, downloads_retry_and_room, at_the_same_time, copies_cut_short):
        try:
            part()
        except Exception:
            traceback.print_exc()
            check(False, f"{part.__name__} ran to its end")
    print("\nFAILED: %d" % check.failed if check.failed else "\nALL PASSED")
    shutil.rmtree(T.ROOT, ignore_errors=True)
    return 1 if check.failed else 0


if __name__ == "__main__":
    sys.exit(main())
