"""A partial download is continued only while it is still part of the file behind its link, a
download isn't passed on to plain http or to this PC or the local network, and the SHA256 a workflow
gives beside its own link is checked.

Every host here is a local server and every key is made up: nothing goes out to the internet."""
import asyncio
import hashlib
import json
import os
import shutil
import traceback
from urllib.parse import urlsplit

import test_shared as T

check = T.check
KEY = "FAKEtoken0123456789abcdef0123456789"  # the ?token= of a pasted link
A, B = os.urandom(10000), os.urandom(10000)  # two files of the same length
LONG = os.urandom(12000)
DATE = "Mon, 21 Dec 2026 10:00:00 GMT"
ACTIVE = ("queued", "downloading", "verifying")
sha = lambda data: hashlib.sha256(data).hexdigest()  # noqa: E731


def main():
    base, user = T.fake_install("Resume")
    os.makedirs(T.LORA, exist_ok=True)
    smf = T.load_smf(base, user)
    d, N, S = smf.downloader, smf.net, smf.sources
    d.TEST_ALLOW_HTTP = True  # the test server is plain http on 127.0.0.1
    files = {}  # name -> {data, etag, modified, and how the stand-in server behaves for it}
    seen = []   # every request the server got: {host, name, range, if_range, auth, token}

    async def run():
        from aiohttp import web, ClientSession

        async def serve_file(request, host, name):
            f = files.get(name)
            rng, cond = request.headers.get("Range"), request.headers.get("If-Range")
            seen.append({"host": host, "name": name, "range": rng, "if_range": cond,
                         "auth": request.headers.get("Authorization"), "token": request.query.get("token")})
            if f is None:
                return web.Response(status=404)
            data = f["data"]
            head = {"Content-Type": "application/octet-stream"}
            if f.get("etag"):
                head["ETag"] = f["etag"]
            if f.get("modified"):
                head["Last-Modified"] = f["modified"]
            start = None
            if rng and f.get("ranges", True):
                start = int(rng.split("=")[1].split("-")[0])
                if cond is not None and f.get("if_range", True) and cond not in (f.get("etag"), f.get("modified")):
                    start = None  # If-Range: "the rest if it is still that file, otherwise all of it"
            if start is not None and (start >= len(data) or f.get("always416")):
                if f.get("always416") != "bare":
                    head["Content-Range"] = f"bytes */{len(data)}"
                return web.Response(status=416, headers=head)
            if start is None:
                status, body = 200, data
            else:
                status, body = 206, data[start:]
                how = f.get("content_range", "right")
                if how == "right":
                    head["Content-Range"] = f"bytes {start}-{len(data) - 1}/{len(data)}"
                elif how == "shifted":  # the rest of the file from one byte further on
                    body = data[start + 1:]
                    head["Content-Range"] = f"bytes {start + 1}-{len(data) - 1}/{len(data)}"
                if f.get("short"):      # only the next few bytes, and it says so
                    body = body[:f["short"]]
                    head["Content-Range"] = f"bytes {start}-{start + len(body) - 1}/{len(data)}"
                if f.get("long"):       # more than it says
                    body += b"x" * 1000
            hold = f.get("hold")
            if hold and status == 200:  # the first bytes, then nothing: the test stops the download there
                resp = web.StreamResponse(status=200, headers=head)
                resp.content_length = len(body)
                await resp.prepare(request)
                await resp.write(body[:hold])
                for _ in range(500):
                    if not f.get("hold"):
                        break
                    await asyncio.sleep(0.02)
                return resp
            return web.Response(status=status, body=body, headers=head)

        async def serve(request):
            parts = request.path.strip("/").split("/")
            if parts[0] == "f" and len(parts) == 2:                         # a direct link: http://127.0.0.1:port/f/<name>
                return await serve_file(request, "direct", parts[1])
            if parts[0] == "hop" and len(parts) == 2:                       # a direct link that passes on
                seen.append({"host": "hop", "name": parts[1]})
                raise web.HTTPFound(hops[parts[1]])
            if parts[0] == "civitai.com" and parts[1:4] == ["api", "download", "models"]:
                seen.append({"host": "civitai", "name": parts[4], "auth": request.headers.get("Authorization"), "token": request.query.get("token"),
                             "range": request.headers.get("Range")})
                raise web.HTTPTemporaryRedirect(hops[parts[4]])
            if len(parts) == 3 and parts[1] == "blob":                      # any other host: <host>/blob/<name>
                return await serve_file(request, parts[0], parts[2])
            return web.Response(status=404)

        app = web.Application()
        app.router.add_get("/{tail:.*}", serve)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        url = lambda name: f"http://127.0.0.1:{port}/f/{name}"  # noqa: E731
        hops = {}

        async def wait(job_id):
            for _ in range(400):
                j = d.get(job_id)
                if j["status"] not in ACTIVE:
                    return j
                await asyncio.sleep(0.02)
            return d.get(job_id)

        def spot(rel):
            """-> (where the model goes, its partial file, the note beside the partial file)"""
            dest = smf.paths.dest_path("loras", rel)[0]
            return dest, dest + ".smf-part", dest + ".smf-part.src"

        def note(rel):
            try:
                return json.load(open(spot(rel)[2], encoding="utf-8"))
            except (OSError, ValueError):
                return None

        def content(rel):
            try:
                return open(spot(rel)[0], "rb").read()
            except OSError:
                return None

        async def stopped(link, rel, at, name, **kw):
            """Starts a download and stops it (Cancel) once `at` bytes are saved -> the job."""
            files[name]["hold"] = at
            j = d.start(url=link, folder="loras", rel=rel, **kw)
            for _ in range(400):
                if j["done"] >= at or j["status"] not in ACTIVE:
                    break
                await asyncio.sleep(0.02)
            d.cancel(j["id"])
            j = await wait(j["id"])
            files[name]["hold"] = None
            return j

        async def again(job):
            """Retry -> (the new job, the requests the file's server got for it)"""
            del seen[:]
            try:
                j = await wait(d.retry(job["id"])["id"])
            except ValueError:  # (it neither stopped nor failed, so there is nothing to retry: the checks that follow fail)
                j = job
            return j, [x for x in seen if x["host"] not in ("civitai", "hop")]

        async def left(rel, name, data, tag, **kw):
            """A partial file and its note as an earlier run left them, then the download -> (job, requests)"""
            dest, part, src = spot(rel)
            open(part, "wb").write(data)
            if tag is not None:
                json.dump(tag, open(src, "w"))
            del seen[:]
            j = await wait(d.start(url=url(name), folder="loras", rel=rel, **kw)["id"])
            return j, list(seen)

        good = lambda name, **more: {"url": url(name), "total": len(files[name]["data"]), "etag": files[name].get("etag"),  # noqa: E731
                                     "modified": files[name].get("modified"), **more}
        try:
            # ---- still the same file: it goes on where it stopped
            files["same"] = {"data": A, "etag": '"v1"', "modified": DATE}
            j = await stopped(url("same"), "same.safetensors", 3000, "same")
            part = spot("same.safetensors")[1]
            check(j["status"] == "cancelled" and os.path.getsize(part) == 3000, f"(set-up: a download stopped after 3,000 bytes: {j['status']} {j['error'] or ''})")
            check(note("same.safetensors") == {"url": url("same"), "total": 10000, "etag": '"v1"', "modified": DATE},
                  f"the note beside a partial file says which file it is part of: link, size and the server's mark for it ({note('same.safetensors')})")
            j, asked = await again(j)
            check(j["status"] == "done" and content("same.safetensors") == A, f"Retry finishes it ({j['status']} {j['error'] or ''})")
            check(len(asked) == 1 and asked[0]["range"] == "bytes=3000-" and asked[0]["if_range"] == '"v1"',
                  f"...asking for the rest only if it is still that file (Range and If-Range: {asked})")
            check(not j.get("restarted") and not os.path.exists(part) and note("same.safetensors") is None, "...without a note about starting again, and nothing is left beside the model")

            # ---- the file behind the link was replaced by another of the same length
            files["swap"] = {"data": A, "etag": '"v1"'}
            j = await stopped(url("swap"), "swap.safetensors", 3000, "swap")
            files["swap"].update(data=B, etag='"v2"')
            j, asked = await again(j)
            got = content("swap.safetensors")
            check(j["status"] == "done" and got == B, "a file replaced meanwhile is downloaded whole: "
                  + ("yes" if got == B else "NO, the model is the old file's start and the new file's end" if got == A[:3000] + B[3000:] else f"no ({j['status']} {j['error']})"))
            check("has changed" in (j.get("restarted") or "") and "started again from the beginning" in j["restarted"], f"...and the download says so ({j.get('restarted')})")

            # ...also from a server that sends "the rest" without looking at If-Range
            files["deaf"] = {"data": A, "etag": '"v1"', "if_range": False}
            j = await stopped(url("deaf"), "deaf.safetensors", 3000, "deaf")
            files["deaf"].update(data=B, etag='"v2"')
            j, asked = await again(j)
            check(j["status"] == "done" and content("deaf.safetensors") == B and [x["range"] for x in asked] == ["bytes=3000-", None]
                  and "has changed" in (j.get("restarted") or ""), f"...also when the server ignores If-Range: its new mark is noticed ({j['status']}, {j.get('restarted')})")
            files["grown"] = {"data": LONG, "if_range": False}
            j, asked = await left("grown.safetensors", "grown", A[:3000], {"url": url("grown"), "total": 10000, "etag": '"v1"'})
            check(j["status"] == "done" and content("grown.safetensors") == LONG and "has changed" in (j.get("restarted") or ""),
                  f"...or only its size is another ({j['status']}, {j.get('restarted')})")

            # ---- nothing to tell the file by
            files["nomark"] = {"data": A}
            j = await stopped(url("nomark"), "nomark.safetensors", 3000, "nomark")
            check(note("nomark.safetensors") == {"url": url("nomark"), "total": 10000, "etag": None, "modified": None}, "(set-up: a server that gives no mark for its file)")
            j, asked = await again(j)
            check(j["status"] == "done" and content("nomark.safetensors") == A and [x["range"] for x in asked] == [None],
                  f"no mark from the server and no SHA256: Retry downloads the whole file again ({[x['range'] for x in asked]})")
            check("no way to check" in (j.get("restarted") or ""), f"...and says why ({j.get('restarted')})")
            j = await stopped(url("nomark"), "nomark_sha.safetensors", 3000, "nomark", sha256=sha(A))
            j, asked = await again(j)
            check(j["status"] == "done" and content("nomark_sha.safetensors") == A and [(x["range"], x["if_range"]) for x in asked] == [("bytes=3000-", None)]
                  and not j.get("restarted"), f"no mark, but a SHA256 to check the finished file against: it goes on ({j['status']}, {asked})")
            j = await stopped(url("nomark"), "nomark_swap.safetensors", 3000, "nomark", sha256=sha(A))
            files["nomark"]["data"] = B
            j, asked = await again(j)
            dest, part, src = spot("nomark_swap.safetensors")
            check(j["status"] == "error" and "SHA256 mismatch" in j["error"] and not os.path.exists(dest) and not os.path.exists(part),
                  f"...and a file replaced meanwhile fails that check and is deleted ({j['status']} {j['error']})")
            files["nomark"]["data"] = A

            # ---- "nothing after that" (416) means finished only when the part is the whole of that file
            files["whole"] = {"data": A, "etag": '"v1"'}
            j, asked = await left("whole.safetensors", "whole", A, good("whole"))
            check(j["status"] == "done" and content("whole.safetensors") == A and len(asked) == 1 and asked[0]["range"] == "bytes=10000-",
                  f"a partial file that is already the whole file is accepted as it is ({j['status']} {j['error'] or ''})")
            files["no416"] = {"data": A, "etag": '"v1"', "always416": True}
            j, asked = await left("no416.safetensors", "no416", A[:3000], good("no416"))
            got = content("no416.safetensors")
            check(j["status"] == "done" and got == A, "a server that answers 'nothing after that' for 3,000 of 10,000 bytes: "
                  + ("the whole file is downloaded" if got == A else f"NO, a {len(got or b'')}-byte file became the model" if got else f"no ({j['status']} {j['error']})"))
            check("didn't fit" in (j.get("restarted") or ""), f"...and the download says it started again ({j.get('restarted')})")
            files["bare416"] = {"data": A, "etag": '"v1"', "always416": "bare"}
            j, asked = await left("bare416.safetensors", "bare416", A[:3000], {"url": url("bare416"), "etag": '"v1"'})
            check(j["status"] == "done" and content("bare416.safetensors") == A, "...also when neither the server nor the note gives a size")
            j, asked = await left("bare416b.safetensors", "bare416", A, good("bare416"))
            check(j["status"] == "done" and content("bare416b.safetensors") == A and len(asked) == 1, "...while a part as long as the size in its note is finished")

            # ---- the answer to "the rest, please" has to be the rest
            files["mute"] = {"data": A, "etag": '"v1"', "content_range": "none"}
            j, asked = await left("mute.safetensors", "mute", A[:3000], good("mute"))
            check(j["status"] == "done" and content("mute.safetensors") == A and "didn't fit" in (j.get("restarted") or "") and len(asked) == 2,
                  f"a partial answer that doesn't say which bytes it holds isn't added to the file: it starts again ({j['status']}, {j.get('restarted')})")
            files["shift"] = {"data": A, "etag": '"v1"', "content_range": "shifted"}
            j, asked = await left("shift.safetensors", "shift", A[:3000], good("shift"))
            check(j["status"] == "done" and content("shift.safetensors") == A, f"...nor one that starts at another byte than asked ({j['status']} {j['error'] or ''})")
            files["short"] = {"data": A, "etag": '"v1"', "short": 2000}
            j, asked = await left("short.safetensors", "short", A[:3000], good("short"))
            dest, part, src = spot("short.safetensors")
            check(j["status"] == "error" and "stopped before the end" in j["error"] and "5,000 of 10,000" in j["error"] and "Retry" in j["error"]
                  and not os.path.exists(dest) and os.path.exists(part) and os.path.getsize(part) == 5000,
                  f"an answer that ends early isn't taken for the file ({j['status']}: {j['error']})")
            files["short"]["short"] = None
            j, asked = await again(j)
            check(j["status"] == "done" and content("short.safetensors") == A and [x["range"] for x in asked] == ["bytes=5000-"], "...and Retry goes on from there")
            files["long"] = {"data": A, "etag": '"v1"', "long": True}
            j, asked = await left("long.safetensors", "long", A[:3000], good("long"))
            dest, part, src = spot("long.safetensors")
            check(j["status"] == "error" and "More arrived" in j["error"] and not os.path.exists(dest) and not os.path.exists(part) and not os.path.exists(src),
                  f"more bytes than the server said the file holds: deleted, with the reason ({j['status']}: {j['error']})")

            # ---- notes that don't allow going on
            j, asked = await left("other.safetensors", "same", B[:3000], good("swap"))
            check(j["status"] == "done" and content("other.safetensors") == A and [x["range"] for x in asked] == [None] and "another link" in (j.get("restarted") or ""),
                  f"a partial file from another link is never continued ({j.get('restarted')})")
            j, asked = await left("oldnote.safetensors", "same", A[:3000], {"url": url("same")})
            check(j["status"] == "done" and content("oldnote.safetensors") == A and [x["range"] for x in asked] == [None] and "no way to check" in (j.get("restarted") or ""),
                  "a partial file from an earlier version (its note has only the link) and no SHA256: it starts again once")
            j, asked = await left("oldnote_sha.safetensors", "same", A[:3000], {"url": url("same")}, sha256=sha(A))
            check(j["status"] == "done" and content("oldnote_sha.safetensors") == A and [x["range"] for x in asked] == ["bytes=3000-"],
                  "...and with a SHA256 it goes on, checked at the end")
            j, asked = await left("nonote.safetensors", "same", B[:3000], None)
            check(j["status"] == "done" and content("nonote.safetensors") == A and [x["range"] for x in asked] == [None], "a partial file with no note at all starts again")
            files["weak"] = {"data": A, "etag": 'W/"v1"'}
            j = await stopped(url("weak"), "weak.safetensors", 3000, "weak")
            check((note("weak.safetensors") or {}).get("etag") is None, "a weak ETag (W/...) can't prove it is the same file, so it isn't kept")
            j, asked = await again(j)
            check(j["status"] == "done" and content("weak.safetensors") == A and [x["range"] for x in asked] == [None], "...and such a download starts again")
            files["dated"] = {"data": A, "etag": 'W/"v1"', "modified": DATE}
            j = await stopped(url("dated"), "dated.safetensors", 3000, "dated")
            j, asked = await again(j)
            check(j["status"] == "done" and content("dated.safetensors") == A and [(x["range"], x["if_range"]) for x in asked] == [("bytes=3000-", DATE)],
                  "a server that only gives the file's date: that is what If-Range carries")
            files["dated"]["hold"] = None
            j = await stopped(url("dated"), "dated2.safetensors", 3000, "dated")
            files["dated"].update(data=B, modified="Tue, 22 Dec 2026 10:00:00 GMT")
            j, asked = await again(j)
            check(j["status"] == "done" and content("dated2.safetensors") == B and "has changed" in (j.get("restarted") or ""), "...and a newer date means the whole file again")
            # ---- the file changed, and the drive has no room at that moment: the old part and the new file's note never lie side by side
            files["full"] = {"data": A, "etag": '"v1"'}
            j = await stopped(url("full"), "full.safetensors", 3000, "full")
            files["full"].update(data=B, etag='"v2"')
            usage, d.shutil.disk_usage = d.shutil.disk_usage, lambda p: type("U", (), {"free": 10, "total": 1, "used": 1})
            try:
                j, _ = await again(j)
            finally:
                d.shutil.disk_usage = usage
            check(j["status"] == "error" and "Not enough" in j["error"] and not os.path.exists(spot("full.safetensors")[1]),
                  f"the file changed and there is no room for it: it stops, and the old part is gone ({j['status']} {j['error']})")
            j, asked = await again(j)
            check(j["status"] == "done" and content("full.safetensors") == B, "...so the next Retry gets the new file whole, not two files joined")
            j = await wait(d.start(url=url("same"), folder="loras", rel="fresh.safetensors")["id"])
            check(j["status"] == "done" and content("fresh.safetensors") == A and "restarted" not in j, "a download with no partial file says nothing about starting again")

            # ---- the note never holds an API key (1.30.5), and cleaning one keeps the rest of it
            src = os.path.join(T.LORA, "keyed.safetensors.smf-part.src")
            json.dump({"url": f"https://civitai.com/api/download/models/9?type=Model&token={KEY}", "total": 10000, "etag": '"v1"', "modified": None}, open(src, "w"))
            d._clean_tag(src)
            check(json.load(open(src)) == {"url": "https://civitai.com/api/download/models/9?type=Model", "total": 10000, "etag": '"v1"', "modified": None},
                  f"cleaning an older note's link of its key keeps what the note says about the file ({open(src).read()})")
            os.remove(src)

            # ---- where a link may pass a download on to (civitai.com and its file hosts are the local server)
            real = ClientSession()

            class Forward:  # https://host/path -> the local server's /host/path
                closed = False

                def get(self, link, **kw):
                    u = urlsplit(link)
                    if u.hostname == "127.0.0.1":
                        return real.get(link, **kw)
                    return real.get(f"http://127.0.0.1:{port}/{u.hostname}{u.path}" + (f"?{u.query}" if u.query else ""), **kw)
            real_session, N.session = N.session, lambda: Forward()
            try:
                hops.update({"1": "https://files.cdn.invalid/blob/same?sig=abc", "2": "http://files.cdn.invalid/blob/same", "3": "https://192.168.1.10/blob/same",
                             "4": "https://localhost:8443/blob/same", "5": "https://files.cdn.invalid/blob/keyed?sig=abc", "6": f"http://127.0.0.1:{port}/f/same",
                             "7": "https://[::1]/blob/same", "8": "https://nas.local/blob/same", "9": "ftp://files.cdn.invalid/blob/same",
                             "local": f"http://127.0.0.1:{port}/f/same", "out": "http://files.cdn.invalid/blob/same"})
                civ = lambda n: f"https://civitai.com/api/download/models/{n}"  # noqa: E731

                async def get(link, rel):
                    del seen[:]
                    j = await wait(d.start(url=link, folder="loras", rel=rel)["id"])
                    return j, [x["host"] for x in seen]
                d.TEST_ALLOW_HTTP = False
                j, asked = await get(civ(1), "hop1.safetensors")
                check(j["status"] == "done" and content("hop1.safetensors") == A and asked == ["civitai", "files.cdn.invalid"],
                      f"a link that passes the download on to another public https address is followed ({j['status']} {j['error'] or ''})")
                for n, where in (("2", "plain http"), ("3", "an address on the local network"), ("4", "this PC (localhost)"), ("6", "this PC (127.0.0.1)"),
                                 ("7", "this PC (::1)"), ("8", "a .local name"), ("9", "something that isn't http at all")):
                    j, asked = await get(civ(n), f"hop{n}.safetensors")
                    check(j["status"] == "error" and asked == ["civitai"] and content(f"hop{n}.safetensors") is None,
                          f"...but not to {where}: nothing is asked there ({j['status']}, asked: {asked})")
                    if n == "2":
                        check("http://files.cdn.invalid" in (j["error"] or "") and "isn't a public https address" in j["error"] and "nothing was downloaded" in j["error"],
                              f"...and the download says where the link wanted to send it ({j['error']})")

                # a key pasted inside the link: used for its own host, never beside the partial file, and Retry still has it
                files["keyed"] = {"data": A, "etag": '"k1"'}
                j = await stopped(civ(5) + f"?token={KEY}", "keyed.safetensors", 3000, "keyed")
                kept = note("keyed.safetensors")
                check(j["status"] == "cancelled" and kept == {"url": civ(5), "total": 10000, "etag": '"k1"', "modified": None},
                      f"the note beside a partial file holds the link without its key ({kept})")
                held = [os.path.relpath(os.path.join(dp, fn), T.ROOT) for dp, _, fns in os.walk(T.ROOT) for fn in fns
                        if KEY.encode() in open(os.path.join(dp, fn), "rb").read()]
                check(not held and KEY not in json.dumps(d.jobs(), default=str), f"...and no file and no listed download holds it ({held or 'none'})")
                del seen[:]
                j = await wait(d.retry(j["id"])["id"])
                first, last = seen[0], seen[-1]
                check(j["status"] == "done" and content("keyed.safetensors") == A and first["auth"] == f"Bearer {KEY}" and first["token"] is None
                      and last["host"] == "files.cdn.invalid" and last["auth"] is None and (last["range"], last["if_range"]) == ("bytes=3000-", '"k1"'),
                      f"Retry goes on with the key held in memory, sent to civitai.com only ({j['status']} {j['error'] or ''})")

                # the tests' own stand-ins: plain http on 127.0.0.1, and nothing wider
                d.TEST_ALLOW_HTTP = True
                j, asked = await get(f"http://127.0.0.1:{port}/hop/local", "standin.safetensors")
                check(j["status"] == "done" and content("standin.safetensors") == A, "with the tests' switch on, a local stand-in may pass on to a local stand-in")
                j, asked = await get(f"http://127.0.0.1:{port}/hop/out", "standin2.safetensors")
                check(j["status"] == "error" and asked == ["hop"], f"...and still not to plain http anywhere else ({j['status']}, asked: {asked})")
            finally:
                N.session = real_session
                d.TEST_ALLOW_HTTP = True
                await real.close()

            # ---- the SHA256 a workflow gives beside its own link
            async def nobody(*a, **kw):
                return []

            async def nothing(*a, **kw):
                return None
            for name in ("from_templates", "from_manager", "from_huggingface", "from_civitai", "from_civarchive"):
                setattr(S, name, nobody)   # (no source is asked: nothing here goes out)
            S.civitai_by_hash = nothing
            link = "https://example.invalid/models/emb.safetensors"
            c = (await S.resolve("emb.safetensors", "loras", {"url": link, "hash": sha(A).upper(), "hash_type": "SHA256", "directory": "loras"}))[0]
            check(c["source"] == "workflow" and c["url"] == link and c["sha256"] == sha(A), f"a workflow's own link carries the SHA256 the workflow gives beside it ({c['sha256']})")
            c = (await S.resolve("emb.safetensors", "loras", {"url": link, "hash": sha(A), "directory": "loras"}))[0]
            check(c["sha256"] == sha(A), "...also when the workflow doesn't say which kind of hash it is (SHA256 is what ComfyUI writes)")
            for bad in ({"hash": sha(A), "hash_type": "blake3"}, {"hash": "abc123"}, {"hash": sha(A) + "00"}, {"hash": None}, {}):
                c = (await S.resolve("emb.safetensors", "loras", {"url": link, "directory": "loras", **bad}))[0]
                check(c["source"] == "workflow" and c["sha256"] is None, f"...and nothing that isn't a SHA256 is passed on as one: {bad}")
            files["emb"] = {"data": A, "etag": '"e1"'}
            j = await wait(d.start(url=url("emb"), folder="loras", rel="emb_ok.safetensors", sha256=sha(A), source="workflow")["id"])
            check(j["status"] == "done" and content("emb_ok.safetensors") == A, "the file at the workflow's link is the one it names: downloaded")
            files["emb"]["data"] = B
            j = await wait(d.start(url=url("emb"), folder="loras", rel="emb_bad.safetensors", sha256=sha(A), source="workflow")["id"])
            dest, part, src = spot("emb_bad.safetensors")
            check(j["status"] == "error" and "isn't the one the workflow names" in j["error"] and "Deleted" in j["error"]
                  and not os.path.exists(dest) and not os.path.exists(part), f"another file at that link is refused and deleted, with the reason ({j['status']}: {j['error']})")
        finally:
            await N.close()
            await runner.cleanup()

    try:
        asyncio.run(run())
    except Exception:
        traceback.print_exc()
        check(False, "every check ran")
    shutil.rmtree(T.ROOT, ignore_errors=True)
    print("\nFAILED: %d" % check.failed if check.failed else "\nALL PASSED")
    return 1 if check.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
