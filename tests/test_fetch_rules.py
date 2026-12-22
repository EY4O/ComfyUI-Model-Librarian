"""What Model Librarian fetches or looks at on somebody else's word: a model's preview picture, the
lines of an image archive's move log and index, and a LoRA path a workflow names.

Nothing here leaves this PC. Every web host is stood in for by a local server, and a network path
(\\\\server\\share) is never really asked: see Watch. All files are made here."""
import asyncio
import builtins
import json
import os
import shutil
import traceback
from urllib.parse import urlsplit

import test_shared as T
from test_archive import make_png

check = T.check
# A network path as a file would name it. Its "server" is this PC, so even a look that got past Watch
# would stay on this machine.
UNC = "\\\\127.0.0.1\\ml-test-share"
UNC2, UNC3 = "\\\\127.0.0.2\\ml-test-share", "\\\\127.0.0.3\\ml-test-share"  # two more "machines": this PC again
WINDOWS = os.name == "nt"  # only Windows has \\server\share paths; elsewhere a network folder is mounted like any other
NOT_HERE = "(not on this system: the checks of \\\\server\\share paths in an archive's files are for Windows)"
PNG =b"\x89PNG\r\n\x1a\n" + os.urandom(900)


class Watch:
    """While it is on, the functions that look at a path answer for a network path themselves ("not
    there") and note that they were asked. So a test learns whether the plugin would have gone to that
    server, and nothing is sent to one."""

    def __init__(self):
        self.asked = []

    @staticmethod
    def _net(p) -> bool:
        try:
            s = os.fspath(p)
        except TypeError:
            return False
        s = s.decode("utf-8", "replace") if isinstance(s, bytes) else s
        return s.replace("/", "\\").startswith("\\\\")

    def __enter__(self):
        self._real = []

        def swap(obj, name, answer):
            real = getattr(obj, name)

            def fn(*a, **kw):
                p = a[0] if a else None
                if p is not None and self._net(p):
                    self.asked.append((name, str(p)))
                    if answer is OSError:
                        raise FileNotFoundError(2, "a network path, not asked in a test", str(p))
                    return answer
                return real(*a, **kw)
            setattr(obj, name, fn)
            self._real.append((obj, name, real))
        for n in ("isfile", "exists", "isdir", "lexists", "islink"):
            swap(os.path, n, False)
        for n in ("getsize", "getmtime"):
            swap(os.path, n, OSError)
        for n in ("stat", "lstat", "listdir", "scandir", "makedirs", "rename", "replace", "remove"):
            swap(os, n, OSError)
        swap(builtins, "open", OSError)
        return self

    def __exit__(self, *a):
        for obj, name, real in reversed(self._real):
            setattr(obj, name, real)


def put(*parts, data=b"x"):
    p = os.path.join(*parts)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)
    return p


def previews(smf):
    """A model's preview picture: public https only, every redirect checked, an image, not too large."""
    N, M = smf.net, smf.smmeta
    for u, want in (("https://civitai.com/x.png", True), ("https://image.civitai.com/a/b.jpeg?width=450", True),
                    ("http://civitai.com/x.png", False), ("https://localhost/x.png", False), ("https://127.0.0.1/x.png", False),
                    ("https://192.168.1.1/x.png", False), ("https://10.1.2.3:8443/x.png", False), ("https://[::1]/x.png", False),
                    ("https://169.254.169.254/latest", False), ("https://nas.local/x.png", False), ("https://db.internal/x.png", False),
                    ("https://pc.localhost/x.png", False), ("ftp://civitai.com/x.png", False), ("file:///C:/x.png", False),
                    ("https:///x.png", False), ("", False), (None, False), (5, False), ("https://[bad", False)):
        check(hasattr(N, "public_https") and N.public_https(u) is want, f"public https? {u!r}: {'yes' if want else 'no'}")

    hits = []

    async def run():
        from aiohttp import web, ClientSession

        async def serve(request):
            path = request.path
            hits.append(path)
            if path == "/secret/router.png":  # something only this PC can reach
                return web.Response(body=b"SECRET" + PNG, content_type="image/png")
            if path in ("/img.example.invalid/ok.png", "/cdn.example.invalid/real.png"):
                return web.Response(body=PNG, content_type="image/png")
            if path == "/img.example.invalid/page.png":
                return web.Response(text="<html>sign in</html>", content_type="text/html")
            if path == "/img.example.invalid/file.png":
                return web.Response(body=PNG, content_type="application/octet-stream")
            if path == "/img.example.invalid/big.png":
                return web.Response(body=PNG * 7, content_type="image/png")
            if path == "/img.example.invalid/hop-local.png":
                raise web.HTTPFound(f"http://127.0.0.1:{port}/secret/router.png")
            if path == "/img.example.invalid/hop-lan.png":
                raise web.HTTPFound("https://192.168.1.1/admin.png")
            if path == "/img.example.invalid/hop-http.png":
                raise web.HTTPFound("http://plain.example.invalid/x.png")
            if path == "/img.example.invalid/hop-ok.png":
                raise web.HTTPFound("https://cdn.example.invalid/real.png")
            if path == "/files/model.safetensors":
                return web.Response(body=b"M" * 3000, content_type="application/octet-stream")
            return web.Response(status=404)
        app = web.Application()
        app.router.add_get("/{tail:.*}", serve)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        real = ClientSession()

        class Forward:  # every host the plugin asks is the local server: https://host/path -> /host/path
            closed = False

            def get(self, url, **kw):
                u = urlsplit(url)
                if u.hostname == "127.0.0.1":
                    return real.get(url, **kw)
                return real.get(f"http://127.0.0.1:{port}/{u.hostname}{u.path}", **kw)
        N.session = lambda: Forward()
        n = [0]

        async def preview(url):
            """-> (the preview file made for a fresh model or None, its bytes, the requests the server got for it)"""
            n[0] += 1
            model = put(T.LORA, f"p{n[0]}.safetensors")
            del hits[:]
            try:
                got = await M.download_preview(model, url)
            except Exception as ex:  # (counted as a failed check by the caller, and the rest still runs)
                return f"it stopped with {ex!r}", None, list(hits)
            made =[f for f in os.listdir(T.LORA) if f.startswith(f"p{n[0]}.") and f != f"p{n[0]}.safetensors"]
            return (got if made else None), (open(got, "rb").read() if got and made else None), list(hits)
        try:
            M.MAX_PREVIEW = 5000
            got, data, asked = await preview("https://img.example.invalid/ok.png")
            check(got and got.endswith(".preview.png") and data == PNG, "a preview picture at a public https address is saved next to the model")
            got, data, asked = await preview("https://img.example.invalid/hop-ok.png")
            check(data == PNG and asked == ["/img.example.invalid/hop-ok.png", "/cdn.example.invalid/real.png"],
                  "...also when it is passed on to another public https address")
            secret = f"http://127.0.0.1:{port}/secret/router.png"
            got, data, asked = await preview(secret)
            check(got is None and not asked, f"an address on this PC is not fetched as a preview (saved: {bool(got)}, asked: {asked})")
            for u in ("http://img.example.invalid/ok.png", "https://192.168.1.1/ok.png", "https://localhost/ok.png", "https://nas.local/ok.png",
                      "file:///C:/Windows/win.ini", ["https://img.example.invalid/ok.png"], 7):
                got, data, asked = await preview(u)
                check(got is None and not asked, f"not fetched as a preview: {u!r} (asked: {asked})")
            got, data, asked = await preview("https://img.example.invalid/hop-local.png")
            check(got is None and "/secret/router.png" not in asked, f"a preview address that passes on to this PC isn't followed (asked: {asked})")
            got, data, asked = await preview("https://img.example.invalid/hop-lan.png")
            check(got is None and asked == ["/img.example.invalid/hop-lan.png"], "...nor to the local network")
            got, data, asked = await preview("https://img.example.invalid/hop-http.png")
            check(got is None and asked == ["/img.example.invalid/hop-http.png"], "...nor to plain http")
            got, data, asked = await preview("https://img.example.invalid/big.png")
            check(got is None, "a preview larger than the limit isn't saved")
            got, data, asked = await preview("https://img.example.invalid/page.png")
            check(got is None, "a web page isn't saved as a preview")
            got, data, asked = await preview("https://img.example.invalid/file.png")
            check(got is None, "nor is a file its server doesn't call an image")
            has = put(T.LORA, "has.safetensors")
            put(T.LORA, "has.preview.jpeg", data=b"mine")
            del hits[:]
            check(await M.download_preview(has, "https://img.example.invalid/ok.png") is None and not hits
                  and open(os.path.join(T.LORA, "has.preview.jpeg"), "rb").read() == b"mine", "a model that has a preview keeps it")

            # a recipe's picture, when its address comes out of CivitAI's data for an image
            del hits[:]
            got = await smf.recipes._civitai_picture({"id": 1, "url": secret})
            check(got is None and not hits, f"a recipe picture whose address in CivitAI's data is on this PC isn't fetched (asked: {hits})")
            del hits[:]
            try:
                await smf.recipes._civitai_picture({"id": 1, "url": "https://img.example.invalid/ok.png"})
            except Exception:
                pass  # (the stand-in's bytes are no real picture: only the request matters here)
            check(hits == ["/img.example.invalid/ok.png"], "...and one at a public https address still is")

            # the same through a download: the request names the preview's address (meta.preview)
            d = smf.downloader
            d.TEST_ALLOW_HTTP = True

            async def download(rel, preview_url):
                del hits[:]
                job = d.start(url=f"http://127.0.0.1:{port}/files/model.safetensors", folder="loras", rel=rel, meta={"preview": preview_url})
                for _ in range(200):
                    if d.get(job["id"])["status"] not in ("queued", "downloading", "verifying"):
                        break
                    await asyncio.sleep(0.05)
                stem = rel[:-len(".safetensors")]
                return d.get(job["id"]), [f for f in os.listdir(T.LORA) if f.startswith(stem + ".preview.")], list(hits)
            j, made, asked = await download("dl_local.safetensors", secret)
            check(j["status"] == "done" and not made and "/secret/router.png" not in asked,
                  f"a download whose request names a preview on this PC: the model arrives, the preview isn't fetched ({j['status']}, {made}, {asked})")
            j, made, asked = await download("dl_ok.safetensors", "https://img.example.invalid/ok.png")
            check(j["status"] == "done" and made == ["dl_ok.preview.png"], f"...and a preview at a public https address still is ({made})")
        finally:
            await real.close()
            await runner.cleanup()
    asyncio.run(run())


def archive_logs(smf):
    """An image archive's move log and index are files in the scanned folder, and a folder can be somebody else's."""
    ar = smf.archive
    home = os.path.join(T.ROOT, "received")  # a picture folder from somebody else, with an _ml_archive in it
    moves = os.path.join(home, "_ml_archive", "moves")
    os.makedirs(moves)
    away = os.path.join(T.ROOT, "away")      # stands for any other place on this PC

    def log(name, rows):
        with open(os.path.join(moves, name), "w", encoding="utf-8") as f:
            f.write("".join(json.dumps(r) + "\n" for r in rows))
        return name

    def undo(name):
        """-> (Undo's result, what it said about the lines it left)"""
        try:
            r = ar.undo_move(home, name)
        except Exception as ex:  # (a version that trips over such a line: counted as a failed check, and the rest still runs)
            return {"restored": 0, "failed": [], "failed_count": -1}, f"it stopped with {ex!r}"
        return r, " | ".join(x["error"] for x in r["failed"])

    # a line that would carry a file of the folder to another place
    put(home, "payload.png", data=b"not a picture at all")
    target = os.path.join(away, "Startup", "run-me.bat")
    r, why = undo(log("20260101-000001.jsonl", [{"file": "payload.png", "from": target, "to": os.path.join(home, "payload.png"), "size": 20}]))
    check(not os.path.exists(target) and os.path.isfile(os.path.join(home, "payload.png")),
          "Undo of a prepared move log can't put a file of the folder somewhere else on the PC")
    check(r["restored"] == 0 and r["failed_count"] == 1 and "left alone" in why and [x["log"] for x in ar.move_logs(home)] == ["20260101-000001.jsonl"],
          f"...it says the line was left alone and keeps the log ({why})")
    target2 = os.path.join(away, "copy", "payload.png")
    r, why = undo(log("20260101-000002.jsonl", [{"file": "payload.png", "from": target2, "to": os.path.join(home, "payload.png"), "size": 20}]))
    check(not os.path.exists(target2) and os.path.isfile(os.path.join(home, "payload.png")) and r["failed_count"] == 1,
          "...nor when the line gives the file its own name at the other place")
    # a line that would fetch a file that isn't a picture, or reach through ".."
    notes = put(away, "private", "notes.txt", data=b"my notes")
    r, why = undo(log("20260101-000003.jsonl", [{"file": "notes.txt", "from": os.path.join(home, "notes.txt"), "to": notes, "size": 8}]))
    check(os.path.isfile(notes) and not os.path.exists(os.path.join(home, "notes.txt")) and r["failed_count"] == 1,
          "Undo doesn't fetch a file that isn't a picture or a video into the folder")
    victim = put(away, "far", "victim.png")
    r, why = undo(log("20260101-000004.jsonl", [{"file": "../victim.png", "from": os.path.join(home, "..", "victim.png"),
                                                 "to": os.path.join(away, "far", "dest", "..", "victim.png"), "size": 1}]))
    check(os.path.isfile(victim) and not os.path.exists(os.path.join(T.ROOT, "victim.png")) and r["failed_count"] == 1,
          "a line that reaches out of the folder with .. is left alone")
    for bad in ("not a line", ["a.png"], {"file": "a.png"}, {"file": 5, "to": 6}, {"file": "a.png", "to": "relative\\a.png"},
                {"file": "a.png", "to": os.path.join(away, "b.png")}, {"file": "a.png", "to": os.path.splitdrive(home)[0] + os.sep + "a.png"},
                {"file": "sub/a.png", "to": os.path.join(home, "sub", "a.png")}, {"file": "a.png", "to": os.path.join(os.path.dirname(home), "a.png")}):
        r, why = undo(log("20260101-000005.jsonl", [bad]))
        check(r["restored"] == 0 and r["failed_count"] == 1, f"left alone: {json.dumps(bad)[:70]}")
    check(isinstance(ar.move_logs(home), list), "the list of moves that can be undone survives such logs")
    # two places in one log: a move goes to one folder
    one, two = put(away, "d1", "one.png"), put(away, "d2", "two.png")
    r, why = undo(log("20260101-000006.jsonl", [{"file": "one.png", "from": os.path.join(home, "one.png"), "to": one, "size": 1},
                                                 {"file": "two.png", "from": os.path.join(home, "two.png"), "to": two, "size": 1}]))
    check(r["restored"] == 1 and r["failed_count"] == 1 and os.path.isfile(one) != os.path.isfile(two), "a log that names two places is believed for one of them")

    def typed(dest):
        """What typing a folder into "Move the originals to" and pressing Check does."""
        try:
            with Watch():
                ar.move_plan(home, dest)
        except ValueError:
            pass  # (nothing is archived in this folder, so there is no plan to show: the folder was still given)

    # a network place named by the log: not even looked at
    if WINDOWS:
        rows = [{"file": "n.png", "from": os.path.join(home, "n.png"), "to": UNC + "\\outputs\\received\\n.png", "size": 1}]
        with Watch() as w:
            r, why = undo(log("20260101-000007.jsonl", rows))
        check(not w.asked, f"a move log that names a network folder: that server isn't asked ({w.asked[:2]})")
        check(r["failed_count"] == 1 and "network folder" in why and "wasn't contacted" in why and "press Check" in why, f"...and Undo says why, and what to do ({why})")
        real_archive_dir = smf.tiering.archive_dir
        smf.tiering.archive_dir = lambda: "\\\\127.0.0.1\\ml-archive"
        with Watch() as w:
            r, why = undo("20260101-000007.jsonl")
        check(w.asked and "connected" in why, "...unless the archive folder set in Settings is on that machine: then it is looked at")
        smf.tiering.archive_dir = real_archive_dir
        with Watch() as w:
            r, why = undo("20260101-000007.jsonl")
        check(not w.asked, "(set-up: not asked again once that setting is gone)")
        typed(UNC + "\\somewhere\\else")
        with Watch() as w:
            r, why = undo("20260101-000007.jsonl")
        check(w.asked and "connected" in why, "...or the user typed a folder on that machine as a place for originals")
        places = os.path.join(smf.config.local_dir(), "archive_places.json")
        check(os.path.isfile(places) and json.load(open(places)) == {"servers": ["127.0.0.1"]},
              "the machines the user gave are this install's own list, not a file in the picture folder")
        if hasattr(ar, "_own_place"):
            op = ar._own_place
            check(op("C:\\pictures\\a.png") and op("\\\\?\\C:\\pictures\\a.png") and op("relative\\a.png"), "a path on this PC is always looked at")
            check(not op(UNC2 + "\\a") and not op("//127.0.0.2/ml-test-share/a") and not op("\\\\?\\UNC\\127.0.0.2\\share\\a") and not op("\\\\\\127.0.0.2\\a"),
                  "a path on a machine nobody gave isn't, however it is written")
            check(op(UNC2 + "\\a", UNC2 + "\\pictures") and op("\\\\?\\UNC\\127.0.0.1\\x\\a") and op("//127.0.0.1/y"),
                  "one on the machine of the folder the user is working in, or of a folder given before, is")
        else:
            check(False, "one rule for a network path (archive._own_place)")
    else:
        print(NOT_HERE)
        check(ar._own_place("//server/share/pictures/a.png") and ar.may_look("//server/share/pictures"),
              "off Windows a path that starts with two slashes is a folder like any other")

    # the index: where it says an original was moved to
    arch = os.path.join(T.ROOT, "indexed")
    make_png(os.path.join(arch, "a.png"), "a lighthouse at dusk", 1, (10, 20, 30))
    make_png(os.path.join(arch, "b.png"), "a lighthouse at dawn", 2, (30, 20, 10))
    make_png(os.path.join(arch, "c.png"), "a harbour in fog", 3, (20, 20, 20))
    ar.run(arch)
    ipath = os.path.join(arch, "_ml_archive", "index.json")
    idx = json.load(open(ipath, encoding="utf-8"))
    other = put(away, "private", "other.png")
    gone = ["b.png", "c.png"]
    if WINDOWS:
        idx["files"]["a.png"]["moved"] = UNC2 + "\\outputs\\indexed2\\a.png"  # a network place nobody here chose
        gone.append("a.png")
    idx["files"]["b.png"]["moved"] = other                               # another file altogether
    idx["files"]["c.png"]["moved"] = os.path.join(away, "kept", "c.png")  # a real move
    put(away, "kept", "c.png")
    json.dump(idx, open(ipath, "w", encoding="utf-8"))
    for n in gone:
        os.remove(os.path.join(arch, n))
    with Watch() as w:
        s = ar.run(arch)
    after = json.load(open(ipath, encoding="utf-8"))["files"]
    if WINDOWS:
        check(not w.asked, f"an index that says an original is on a network folder: that server isn't asked ({w.asked[:2]})")
        check("a.png" in after and s["moved"] == 2, f"...the entry stays, like one whose drive isn't connected ({sorted(after)}, {s['moved']} moved)")
    check((after.get("c.png") or {}).get("moved") == os.path.join(away, "kept", "c.png"), "an original that really was moved stays in the archive")
    check("b.png" not in after, "an index line that points a picture at another file isn't believed")

    # the routes that only read: a GET can be made by any web page
    async def gets():
        from aiohttp import web, ClientSession
        routes = web.RouteTableDef()
        smf.routes.archive_routes.register(routes)
        app = web.Application()
        app.add_routes(routes)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        base = f"http://127.0.0.1:{port}/sm-fetcher/archive"
        shared = UNC3 + "\\pictures"
        try:
            async with ClientSession() as s:
                async def ask(folder):
                    q = {"folder": folder}
                    a = await (await s.get(base + "/summary", params=q)).json()
                    b = await (await s.get(base + "/moves", params=q)).json()
                    c = await s.get(base + "/thumb", params={**q, "name": "0123456789abcdef.webp"})
                    return a["summary"], b["logs"], c.status
                if WINDOWS:
                    with Watch() as w:
                        got = await ask(shared)
                    check(not w.asked and got == (None, [], 404), f"GET for a folder on a network machine nobody gave: not asked, nothing answered ({w.asked[:2]}, {got})")
                    with Watch() as w:
                        await ask(shared.replace("\\", "/"))
                    check(not w.asked, "...written with forward slashes too")
                    typed(UNC3 + "\\originals\\set1")
                    with Watch() as w:
                        await ask(shared)
                    check(len(w.asked) >= 3, "...once the user gave a folder on that machine, it is read like any folder")
                got = await ask(os.path.join(T.ROOT, "no-such-folder"))
                check(got == (None, [], 404), f"a folder that isn't there: nothing to show, as before ({got})")
                got = await ask(arch)
                check(got[0] and got[0]["images"] == 2, "a folder on this PC is answered for as before")
        finally:
            await runner.cleanup()
    asyncio.run(gets())

    # a real move, and the folder renamed afterwards: Undo brings the pictures back into the folder it is run for
    real = os.path.join(T.ROOT, "mine")
    make_png(os.path.join(real, "day1", "a.png"), "a red fox in snow", 1, (40, 10, 10))
    make_png(os.path.join(real, "b.png"), "a red fox in rain", 2, (10, 40, 10))
    ar.run(real)
    dest = os.path.join(T.ROOT, "drive2", "outputs", "mine")
    ar.MOVE_MIN_AGE = 0
    try:
        mv = ar.move_originals(real, dest)
    finally:
        ar.MOVE_MIN_AGE = 600
    renamed = os.path.join(T.ROOT, "mine-2026")
    os.rename(real, renamed)
    u = ar.undo_move(renamed, mv["log"])
    check(mv["moved"] == 2 and u["restored"] == 2 and not u["failed"] and os.path.isfile(os.path.join(renamed, "day1", "a.png"))
          and os.path.isfile(os.path.join(renamed, "b.png")) and not os.path.exists(real) and not ar.move_logs(renamed),
          f"a real move is undone into the folder Undo is run for, also after that folder was renamed ({mv['moved']} moved, {u})")
    shutil.rmtree(os.path.join(T.ROOT, "drive2"), ignore_errors=True)


def lora_paths(smf):
    """A LoRA Manager node can name a LoRA by its full path, and the workflow can be somebody else's."""
    S = smf.scanrefs
    put(T.LORA, "sub", "inside.safetensors")
    outside = put(T.ROOT, "away", "loras", "outside.safetensors")
    inv = smf.paths.Inventory()
    with Watch() as w:
        g = S.lm_group(UNC + "\\loras\\style", inv)
        g2 = S.lm_group("//127.0.0.1/ml-test-share/loras/style.safetensors", inv)
        items = S.group([{"key": "7:0", "node_type": "Lora Loader (LoraManager)", "widget": "loras", "value": UNC + "\\x\\y", "lm": True},
                         {"key": "8:0", "node_type": "LoraLoader", "widget": "lora_name", "value": UNC + "\\x\\z.safetensors"},
                         {"key": "9:0", "node_type": "CheckpointLoaderSimple", "widget": "ckpt_name", "value": "//127.0.0.1/ml-test-share/c.safetensors",
                          "embedded": {"url": "https://example.invalid/c.safetensors", "directory": UNC + "\\checkpoints"}}], inv, budget=10 ** 12)
        S.add_trigger_words(items, inv)
    check(not w.asked, f"a workflow that names a LoRA on a network path: that server isn't asked ({w.asked[:2]})")
    by = {tuple(i["refs"])[0]: i["status"] for i in items}
    check(g["status"] == "missing" and g2["status"] == "missing" and by["7:0"] == "missing" and g["search_name"] == "style.safetensors",
          "...the LoRA is looked up by its file name, like any other")
    inside = os.path.normcase(os.path.abspath(T.ROOT)) + os.sep
    dests = [i.get("dest") for i in items if i.get("dest")]
    check(by["8:0"] in ("missing", "invalid") and by["9:0"] in ("missing", "invalid") and all(os.path.normcase(os.path.abspath(x)).startswith(inside) for x in dests),
          f"...and for an ordinary loader that names a network path, unasked too, a download would go into the model folders ({by}, {[x[len(T.ROOT):] for x in dests]})")
    g = S.lm_group(outside[:-len(".safetensors")], inv)
    check(g["status"] == "missing", "a full path outside the LoRA folders isn't checked on disk (the scan doesn't say which files exist elsewhere)")
    g = S.lm_group(os.path.join(T.LORA, "..", "..", "..", "..", "away", "loras", "outside"), inv)
    check(g["status"] == "missing", "...also when it is written as a LoRA folder followed by ..")
    g = S.lm_group(os.path.join(T.LORA, "sub", "inside"), inv)
    check(g["status"] == "present", "a full path inside a LoRA folder is found as before")
    g = S.lm_group(os.path.join(T.LORA, "sub", "INSIDE.safetensors").replace("\\", "/"), inv)
    check(g["status"] == "present", "...with its extension and forward slashes too")
    g = S.lm_group("X:/somewhere/else/inside", inv)
    check(g["status"] == "present" and g["found_as"], "a full path to another place still finds the LoRA of that name in the LoRA folders")
    g = S.lm_group("sub/inside", inv)
    check(g["status"] == "present", "names without a full path work as before")


def main():
    base, user = T.fake_install("Rules")
    os.makedirs(T.LORA, exist_ok=True)
    smf = T.load_smf(base, user)
    for part in (previews, archive_logs, lora_paths):
        try:
            part(smf)
        except Exception:
            traceback.print_exc()
            check(False, f"{part.__name__}: every check ran")
    shutil.rmtree(T.ROOT, ignore_errors=True)
    print("\nFAILED: %d" % check.failed if check.failed else "\nALL PASSED")
    return 1 if check.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
