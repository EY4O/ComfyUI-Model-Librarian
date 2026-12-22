"""Who the /sm-fetcher routes answer (smf/guard.py): the header sets a browser, the Chrome extension,
the Gallery and a plain program send in each situation, against a small guarded app and then against
the real routes. Every request goes to 127.0.0.1; the Host, Origin and Sec-Fetch-Site headers are set
by hand, the way the audit's probe did (tests/out/audit/security/probe_origin.py)."""
import asyncio
import json
import os
import sys

import aiohttp
from aiohttp import web

import test_shared as T

check = T.check
base, user = T.fake_install("ComfyUI")
smf = T.load_smf(base, user)
from smf import config, downloader, guard  # noqa: E402

os.environ.pop(guard.ENV, None)
EXT = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"
EVIL = "https://evil.example"


def names():
    check(guard.name_of("Example.COM:8188") == "example.com" and guard.name_of("[::1]:8188") == "::1"
          and guard.name_of("https://X.org:8443/a/b") == "x.org" and guard.name_of("pc.lan.") == "pc.lan"
          and guard.name_of("") is None and guard.name_of(None) is None and guard.name_of("bad host:x") is None,
          "a name is read from a Host header, an Origin or what the user typed")
    for ok in ("127.0.0.1", "192.168.1.20", "10.0.0.5", "0.0.0.0", "::1", "fe80::1%eth0", "localhost", "my-pc", "comfyui",
               "desktop-ab12cd3", "pc.local", "box.lan", "comfy.home.arpa", "gpu.internal", "app.localhost", "x.test",
               "my-pc.tail1234.ts.net"):
        check(guard.knows(ok), f"an address of this PC or its network is known: {ok}")
    for no in ("evil.example", "127.0.0.1.nip.io", "localhost.evil.example", "pc.local.evil.example", "comfy.example.com",
               "xn--80ak6aa92e.com", "a.lanx", "x.localx", "1.2.3.4.5", "256.1.1.1.example", "ts.net.evil.example", "xts.net"):
        check(not guard.knows(no), f"a name anybody can register is not: {no}")
    every, exact, ends = guard.allowed_names(["Comfy.Example.com", " https://b.example.org:8443/x ", "*.tunnel.example", ".c.example", "", 5])
    check(not every and exact == {"comfy.example.com", "b.example.org"} and ends == (".tunnel.example", ".c.example"),
          "names added by the user are read as typed: with a scheme, a port or a path, or as *.ending")
    check(guard.allowed_names(["*"])[0] is True, "...and * means every name")


async def serve(app):
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, site._server.sockets[0].getsockname()[1]


async def small_app():
    """The guard alone, on four routes of the shapes the real ones have."""
    seen = []
    table = web.RouteTableDef()
    routes = guard.Guarded(table)

    @routes.get("/sm-fetcher/status")
    async def status(request):
        seen.append("GET")
        return web.json_response({"ok": True})

    @routes.post("/sm-fetcher/config")
    async def cfg(request):
        seen.append("POST " + (await request.text()))
        return web.json_response({"ok": True})

    @routes.post("/sm-fetcher/recipe/analyze")
    async def analyze(request):
        seen.append("UPLOAD")
        return web.json_response({"ok": True})

    @routes.delete("/sm-fetcher/registry/{name}")
    async def forget(request):
        seen.append("DELETE")
        return web.json_response({"ok": True})

    check(len(table) == 4 and all(getattr(r.handler, "__wrapped__", None) for r in table) and status.__name__ == "status",
          "every route added through the guarded table is registered behind the guard")
    app = web.Application()
    app.add_routes(table)
    runner, port = await serve(app)
    local = f"127.0.0.1:{port}"
    J = {"Content-Type": "application/json"}

    async with aiohttp.ClientSession() as s:
        async def ask(method, path, host=local, origin=None, site=None, body=None, kind=None, data=None):
            h = {"Host": host}
            if origin is not None:
                h["Origin"] = origin
            if site:
                h["Sec-Fetch-Site"] = site
            if kind:
                h["Content-Type"] = kind
            before = len(seen)
            async with s.request(method, f"http://127.0.0.1:{port}/sm-fetcher{path}", headers=h, data=data if data is not None else body,
                                 skip_auto_headers=[] if data is not None else ["Content-Type"]) as r:  # (a form names its own type)
                try:
                    answer = await r.json()
                except Exception:
                    answer = None
                return r.status, len(seen) > before, answer

        def refused(res, status=403):
            return res[0] == status and not res[1] and isinstance(res[2], dict) and bool(res[2].get("error"))

        def answered(res):
            return res[0] == 200 and res[1]

        body = json.dumps({"models_root": "C:/elsewhere"})

        # ---- ComfyUI's own page, however ComfyUI is opened
        for host, origin, site in ((local, f"http://{local}", "same-origin"), (f"localhost:{port}", f"http://localhost:{port}", "same-origin"),
                                   (f"[::1]:{port}", f"http://[::1]:{port}", "same-origin"), ("192.168.1.20:8188", "http://192.168.1.20:8188", None),
                                   ("my-pc:8188", "http://my-pc:8188", None), ("comfy.local:8188", "http://comfy.local:8188", None),
                                   ("MY-PC:8188", "http://my-pc:8188", None)):
            check(answered(await ask("GET", "/status", host, None, site)) and answered(await ask("POST", "/config", host, origin, site, body, "application/json"))
                  and answered(await ask("POST", "/config", host, origin, site)) and answered(await ask("DELETE", "/registry/x", host, origin, site)),
                  f"ComfyUI's own page is answered at {host}: a GET, a JSON POST, a POST with no body, a DELETE")
        check(answered(await ask("POST", "/config", local, f"http://{local}", "same-origin", body, "application/json; charset=utf-8")),
              "...also when the JSON's type names its character set")
        check(answered(await ask("GET", "/status", local, None, "none")), "an address typed into the browser is answered")

        # ---- behind a proxy
        check(answered(await ask("POST", "/config", "10.0.0.5:8188", "https://comfy.example.com", "same-origin", body, "application/json")),
              "a proxy that gives ComfyUI its own address as Host: the browser says the page is the same site, and that is believed")
        check(refused(await ask("POST", "/config", "10.0.0.5:8188", "http://comfy.example.com", None, body, "application/json")),
              "...without that word from the browser (plain http), a page under another name is refused")

        # ---- programs: the Gallery, a script, the Chrome extension
        check(answered(await ask("GET", "/status")) and answered(await ask("POST", "/config", body=body, kind="application/json")),
              "a program on this PC (the Gallery, a script) is answered: no Origin, JSON")
        check(answered(await ask("GET", "/status", site="none")) and answered(await ask("POST", "/config", site="none", body=body, kind="application/json")),
              "the Chrome extension on this PC is answered (it takes its Origin out)")
        check(answered(await ask("POST", "/config", site="none")) and answered(await ask("POST", "/config")),
              "the extension's Cancel and Retry are answered: a POST with no body and no type (0.10.0 to 0.10.4)")
        for site in ("none", "cross-site", None):
            check(answered(await ask("GET", "/status", "192.168.1.20:8188", EXT, site))
                  and answered(await ask("POST", "/config", "192.168.1.20:8188", EXT, site, body, "application/json"))
                  and answered(await ask("POST", "/config", "192.168.1.20:8188", EXT, site)),
                  f"the extension is answered by a ComfyUI on another PC, where its Origin stays (Sec-Fetch-Site: {site})")
        check(answered(await ask("POST", "/config", local, EXT.replace("abcdefgh", "zzzzzzzz"), "none", body, "application/json")),
              "...whatever its id is (an unpacked install has another one than the store's)")

        # ---- a page on another site (the audit's situations A to H)
        check(refused(await ask("GET", "/status", local, EVIL, "cross-site")) and refused(await ask("POST", "/config", local, EVIL, "cross-site", body, "text/plain"))
              and refused(await ask("GET", "/status", local, None, "cross-site")),
              "A: a page on another site is refused (default setup, current browser)")
        check(refused(await ask("GET", "/status", local, EVIL)) and refused(await ask("POST", "/config", local, EVIL, None, body, "text/plain"))
              and refused(await ask("POST", "/config", local, EVIL)),
              "B: ...and from a browser that doesn't say where a request comes from, by its Origin (also a POST with no body)")
        other = "http://127.0.0.1:3000"
        check(refused(await ask("GET", "/status", local, other, "same-site")) and refused(await ask("GET", "/status", local, None, "same-site"))
              and refused(await ask("POST", "/config", local, other, "same-site", body, "text/plain")) and refused(await ask("GET", "/status", local, other)),
              "C: a page served from another port of this PC is refused, its GETs too")
        check(refused(await ask("POST", "/config", "192.168.1.20:8188", "http://evil.example", None, body, "text/plain"))
              and refused(await ask("POST", "/config", "192.168.1.20:8188", "http://evil.example"))
              and refused(await ask("GET", "/status", "192.168.1.20:8188", "http://evil.example")),
              "E: ComfyUI opened to the network (--listen): a page on another site is refused")
        for host in ("evil.example:8188", "EVIL.example.:8188", "127.0.0.1.nip.io:8188", "localhost.evil.example"):
            mine = "http://" + host.lower().replace(".:", ":")
            # (such a page is plain http: this ComfyUI has no certificate for its name. So the browser sends no Sec-Fetch-Site.)
            check(refused(await ask("GET", "/status", host)) and refused(await ask("POST", "/config", host, mine, None, body, "application/json"))
                  and refused(await ask("DELETE", "/registry/x", host, mine)) and refused(await ask("POST", "/config", host, mine)),
                  f"F: a page whose own name was re-pointed at this PC is refused, although it looks like ComfyUI's page: {host}")
            check(refused(await ask("GET", "/status", host, None, "cross-site")) and refused(await ask("GET", "/status", host, None, "same-site"))
                  and refused(await ask("POST", "/config", host, mine, "none", body, "application/json"))
                  and refused(await ask("POST", "/config", host, mine, "cross-site", body, "application/json")),
                  f"...whatever else it says about where it comes from, as long as a page's Origin is on it: {host}")
        r = await ask("GET", "/status", "evil.example:8188")
        check("evil.example" in r[2]["error"] and "Settings" in r[2]["error"] and "config.json" not in r[2]["error"] and base not in r[2]["error"],
              "...and the answer says which name, and where to add it, without a path of this PC")
        check(refused(await ask("POST", "/config", "0.0.0.0:8188", EVIL, None, body, "text/plain")), "G: the address 0.0.0.0, from another site's page")
        check(refused(await ask("POST", "/config", local, EVIL, "cross-site", body, "application/json")) and refused(await ask("DELETE", "/registry/x", local, EVIL, "cross-site")),
              "H: with --enable-cors-header the browser lets JSON and DELETE through; they are refused here")
        check(refused(await ask("POST", "/config", local, "null", None, body, "application/json")) and refused(await ask("GET", "/status", local, "null")),
              "a page with no address of its own (Origin: null) is refused")
        check(seen.count("DELETE") == 7, "(a refused request never reaches its route: the DELETE ran for the seven own pages only)")

        # ---- what a body may be
        for kind in ("text/plain", "application/x-www-form-urlencoded", "application/octet-stream", None, "application/jsonp", "text/json"):
            check(refused(await ask("POST", "/config", body=body, kind=kind), 415), f"a body that isn't JSON is refused, whoever sends it: {kind}")
        form = aiohttp.FormData()
        form.add_field("file", b"\x89PNG", filename="a.png", content_type="image/png")
        check(answered(await ask("POST", "/recipe/analyze", data=form)), "a picture is uploaded as a form where the route takes one")
        form = aiohttp.FormData()
        form.add_field("models_root", "C:/elsewhere")
        check(refused(await ask("POST", "/config", data=form), 415), "...and nowhere else")
        form = aiohttp.FormData()
        form.add_field("file", b"\x89PNG", filename="a.png", content_type="image/png")
        check(refused(await ask("POST", "/recipe/analyze", local, EVIL, "cross-site", data=form)), "...and not from another site's page")

        # ---- names the user adds
        # ---- ComfyUI behind an https tunnel or proxy (a cloud rental, a Cloudflare tunnel, your own domain with a certificate)
        tunnel = "abc-def.trycloudflare.com"
        check(answered(await ask("GET", "/status", tunnel, None, "same-origin"))
              and answered(await ask("POST", "/config", tunnel, f"https://{tunnel}", "same-origin", body, "application/json"))
              and answered(await ask("DELETE", "/registry/x", tunnel, f"https://{tunnel}", "same-origin")),
              "ComfyUI's own page over https under any name is answered without setting anything up: the browser itself says page and request are one site")
        check(refused(await ask("POST", "/config", tunnel, EVIL, "cross-site", body, "application/json"))
              and refused(await ask("GET", "/status", tunnel, None, "cross-site")),
              "...a page on another site still isn't, under that name either")
        check(refused(await ask("GET", "/status", tunnel)) and refused(await ask("POST", "/config", tunnel, f"http://{tunnel}", None, body, "application/json")),
              "...and without the browser's word (plain http, or a program) that name isn't answered")
        for site in (None, "none", "cross-site"):
            check(answered(await ask("GET", "/status", tunnel, EXT, site))
                  and answered(await ask("POST", "/config", tunnel, EXT, site, body, "application/json"))
                  and answered(await ask("POST", "/config", "comfy.example.com:8188", EXT, site)),
                  f"the extension is answered under any name, a public one included (Sec-Fetch-Site: {site})")
        # The extension's worker as measured (Edge 159, extension 0.10.0 and 0.10.6, 2026-12-22): its POSTs to a
        # name that isn't this PC's carry Origin: chrome-extension://<id>, its GETs carry no Origin at all.
        # Over https both come with Sec-Fetch-Site: none; over plain http the browser sends no Sec-Fetch-Site.
        for name in (tunnel, "comfy.example.com"):
            check(answered(await ask("GET", "/status", name, None, "none")) and answered(await ask("GET", "/status", name + ":443", None, "none")),
                  f"the extension's GET over https (no Origin, Sec-Fetch-Site: none) is answered under a name nobody added: {name}")
            check(answered(await ask("POST", "/config", name, EXT, "none", body, "application/json")) and answered(await ask("POST", "/config", name, EXT, "none")),
                  f"...its POSTs too, with a JSON body and with none: {name}")
            check(refused(await ask("GET", "/status", name + ":8211")) and refused(await ask("GET", "/status", name)),
                  f"the extension's GET over plain http (no Origin, no Sec-Fetch-Site) is not: a re-pointed page's own GET looks the same ({name})")
            check(answered(await ask("POST", "/config", name + ":8211", EXT, None, body, "application/json")),
                  f"...its POST there is, the extension's Origin is on it ({name})")
        check((await ask("POST", "/config", tunnel, None, "none", body, "text/plain"))[0] == 415,
              "...a body that isn't JSON is refused under that name as anywhere, whatever the browser says")
        check(refused(await ask("POST", "/config", tunnel, EVIL, "none", body, "application/json"))
              and refused(await ask("GET", "/status", tunnel, f"http://{tunnel}", "none"))
              and refused(await ask("GET", "/status", tunnel, None, "same-site")) and refused(await ask("GET", "/status", tunnel, None, "nonesuch")),
              "...\"none\" counts only with no Origin, and nothing that isn't exactly none or same-origin does")
        check(refused(await ask("GET", "/status", tunnel, "https://chrome-extension.evil.example"))
              and refused(await ask("POST", "/config", tunnel, "http://evil.example/chrome-extension://x", None, body, "application/json")),
              "...an Origin that only looks like the extension's isn't")

        # ---- names the user adds
        check(refused(await ask("GET", "/status", "comfy.example.com")) and refused(await ask("GET", "/status", "abc.tunnel.example")),
              "ComfyUI opened over plain http by a public name isn't answered until the name is added")
        os.environ[guard.ENV] = "comfy.example.com; *.tunnel.example"
        guard.forget()
        check(answered(await ask("GET", "/status", "comfy.example.com")) and answered(await ask("GET", "/status", "abc.tunnel.example:443"))
              and answered(await ask("POST", "/config", "comfy.example.com", "https://comfy.example.com", None, body, "application/json"))
              and refused(await ask("GET", "/status", "evil.example")) and refused(await ask("GET", "/status", "tunnel.example.evil.example")),
              f"...a name in {guard.ENV} is answered, others still aren't")
        check(answered(await ask("POST", "/config", "10.0.0.5:8188", "http://comfy.example.com", None, body, "application/json")),
              "...and a page under an added name is answered through a proxy that changes Host")
        os.environ.pop(guard.ENV)
        guard.forget()
        check(refused(await ask("GET", "/status", "comfy.example.com")), "(taken out again, it isn't)")
        config.save({"allowed_hosts": ["https://Comfy.Example.com:8443/", "*.tunnel.example"]})
        guard.forget()
        check(answered(await ask("GET", "/status", "comfy.example.com")) and answered(await ask("GET", "/status", "x.tunnel.example"))
              and refused(await ask("GET", "/status", "evil.example")),
              "a name added in Settings is answered, as typed there (with https:// and a port)")
        check(config.public().get("allowed_hosts") == ["https://Comfy.Example.com:8443/", "*.tunnel.example"], "...and Settings shows it back as typed")
        config.save({"allowed_hosts": []})
        guard.forget()
        check(refused(await ask("GET", "/status", "comfy.example.com")), "...and removed there, it isn't answered any more")
    await runner.cleanup()


async def real_routes():
    """The plugin's own routes, registered the way ComfyUI does it."""
    table = web.RouteTableDef()
    smf.routes.register(table)
    bare = [f"{r.method} {r.path}" for r in table if not getattr(r.handler, "__wrapped__", None)]
    check(len(table) > 90 and not bare, f"every one of the {len(table)} routes is behind the guard {bare[:3]}")
    app = web.Application(client_max_size=64 * 1024 * 1024)
    app.add_routes(table)
    runner, port = await serve(app)
    url = f"http://127.0.0.1:{port}/sm-fetcher"
    local = f"127.0.0.1:{port}"
    async with aiohttp.ClientSession() as s:
        async def ask(method, path, headers=None, **kw):
            async with s.request(method, url + path, headers=headers or {}, **kw) as r:
                try:
                    return r.status, await r.json()
                except Exception:
                    return r.status, None

        before = config.load()["archive_dir"]
        page = {"Host": "192.168.1.20:8188", "Origin": "http://evil.example", "Content-Type": "text/plain"}
        st, _ = await ask("POST", "/config", page, data=json.dumps({"archive_dir": "C:/taken"}))
        check(st == 403 and config.load()["archive_dir"] == before, "a page on another site can't change a setting (the audit's case E: 200 and changed)")
        st, _ = await ask("POST", "/config", {"Content-Type": "text/plain"}, data=json.dumps({"archive_dir": "C:/taken"}))
        check(st == 415 and config.load()["archive_dir"] == before, "...nor a body sent as text, with no Origin at all")
        rebound = {"Host": "evil.example:8188", "Origin": "http://evil.example:8188"}  # (plain http: no Sec-Fetch-Site)
        st, a = await ask("GET", "/status", {"Host": "evil.example:8188"})
        check(st == 403 and "destinations" not in (a or {}), "a page whose name was re-pointed at this PC can't read /status (case F)")
        st, _ = await ask("POST", "/config", rebound, json={"archive_dir": "C:/taken"})
        check(st == 403 and config.load()["archive_dir"] == before, "...nor change a setting")
        st, _ = await ask("POST", "/download", rebound, json={"url": "https://example.com/a.safetensors", "folder": "loras", "rel": "a.safetensors"})
        check(st == 403 and not downloader.jobs(), "...nor start a download")
        st, _ = await ask("DELETE", "/registry/a.safetensors", {"Host": local, "Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
        check(st == 403, "a DELETE from another site's page is refused (case H)")

        own = {"Host": local, "Origin": f"http://{local}", "Sec-Fetch-Site": "same-origin"}
        st, a = await ask("GET", "/status", {"Host": local, "Sec-Fetch-Site": "same-origin"})
        check(st == 200 and "destinations" in a, "ComfyUI's own page reads /status")
        st, a = await ask("POST", "/config", own, json={"archive_after_days": 61})
        check(st == 200 and config.load()["archive_after_days"] == 61.0, "...and saves a setting")
        st, _ = await ask("POST", "/jobs/clear", own)
        check(st == 200, "...and its buttons that send no body work (Clear list)")
        st, a = await ask("POST", "/jobs/nosuchjob/cancel")
        st2, a2 = await ask("POST", "/jobs/nosuchjob/retry", {"Sec-Fetch-Site": "none"})
        check(st not in (403, 415) and st2 not in (403, 415), f"the extension's Cancel and Retry reach their routes with no body ({st}, {st2})")
        st, a = await ask("GET", "/ext/hello", {"Sec-Fetch-Site": "none"})
        check(st == 200, "the extension's hello is answered")
        st, a = await ask("POST", "/ext/lookup", {"Origin": "chrome-extension://abcdefghijklmnopabcdefghijklmnop", "Host": "192.168.1.20:8188"}, json={"model_ids": []})
        check(st == 200, "...and its JSON POSTs, with its Origin on a ComfyUI on another PC")
        # under a public name, as measured: over https its GETs say "none" and carry no Origin; over plain http they say nothing
        public = "comfy.example.com"
        st, a = await ask("GET", "/ext/hello", {"Host": public, "Sec-Fetch-Site": "none"})
        st2, a2 = await ask("GET", "/ext/jobs", {"Host": public, "Sec-Fetch-Site": "none"})
        check(st == 200 and st2 == 200, f"the extension connects and polls its jobs over https under a name nobody added ({st}, {st2})")
        st, a = await ask("POST", "/ext/lookup", {"Host": public, "Origin": "chrome-extension://abcdefghijklmnopabcdefghijklmnop", "Sec-Fetch-Site": "none"},
                          json={"model_ids": []})
        check(st == 200, "...and looks models up there")
        st, a = await ask("GET", "/ext/hello", {"Host": public + ":8188"})
        st2, a2 = await ask("GET", "/ext/jobs", {"Host": public + ":8188"})
        check(st == 403 and st2 == 403 and "Other addresses" in a["error"] and public in a["error"],
              "over plain http under such a name its GETs get the 403 that names the remedy, like ComfyUI's own page there")
        os.environ[guard.ENV] = public
        guard.forget()
        st, a = await ask("GET", "/ext/hello", {"Host": public + ":8188"})
        os.environ.pop(guard.ENV)
        guard.forget()
        check(st == 200, "...and are answered once the name is added")
        st, a = await ask("POST", "/gallery/open", json={"workflow": {"nodes": []}})
        check(st not in (403, 415), f"the Gallery's POST reaches its route ({st})")
        form = aiohttp.FormData()
        form.add_field("file", b"not a picture", filename="a.png", content_type="image/png")
        st, a = await ask("POST", "/recipe/analyze", own, data=form)
        check(st not in (403, 415), f"a picture dropped into Recipes reaches its route ({st})")
    await runner.cleanup()


names()
asyncio.run(small_app())
asyncio.run(real_routes())
print("\nALL PASSED" if not check.failed else f"\n{check.failed} FAILED")
sys.exit(1 if check.failed else 0)
