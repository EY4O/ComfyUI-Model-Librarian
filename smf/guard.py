"""Who may call the /sm-fetcher routes.

ComfyUI's own check stops an ordinary page on another site in the default setup. It doesn't when
ComfyUI is opened by a name (a page whose own name is re-pointed at this PC then counts as ComfyUI's
page: DNS rebinding), when ComfyUI runs with --enable-cors-header, or for a page on another port of
this PC. These routes move and delete model files and change settings, so each of them answers only:

- a request for an address that is this ComfyUI's: an IP address, localhost, a name without a dot,
  a name that exists only on a local network (.local, .lan, ...) or a Tailscale one, a name added in
  Settings, or any name when the browser says the page and the request are one site, or that no
  page is behind the request at all (the extension's worker). It says either only over https:
  ComfyUI behind a tunnel or a proxy;
- a request that doesn't come from another site's page: no Origin at all (a program, the Gallery,
  the Chrome extension on this PC), the page's own Origin, or the extension's;
- a body that is JSON, which a page can't send to another site without asking first. A form upload
  passes only where the route takes a picture.

A request with no body passes the last rule: the extension's Cancel and Retry (0.10.0 to 0.10.4)
send none, and the first two rules already cover it.
"""
from __future__ import annotations

import functools
import ipaddress
import logging
import os
import re
import time
from urllib.parse import urlsplit

from aiohttp import web

from . import config

# names that can't be bought, so nobody outside the local network can point one at this PC
# (.ts.net: Tailscale hands those out, and only for addresses inside its own network)
_LOCAL_SUFFIXES = (".localhost", ".local", ".lan", ".home", ".home.arpa", ".internal", ".localdomain",
                   ".test", ".corp", ".intranet", ".private", ".ts.net")
_EXTENSION = "chrome-extension://"  # (Edge gives its extensions the same scheme)
_CHANGING = {"POST", "PUT", "PATCH", "DELETE"}
UPLOADS = ("/recipe/analyze",)  # routes that take a picture or a video as a form upload
ENV = "SMF_ALLOWED_HOSTS"
_NAME = re.compile(r"[a-z0-9_.:%-]+")  # a host name or an IP address (IPv6 with its colons), nothing else

_extra_cache: tuple[float, bool, frozenset, tuple] = (0.0, False, frozenset(), ())
_told: set[str] = set()


def name_of(hostport) -> str | None:
    """'Example.com:8188' -> 'example.com', '[::1]:8188' -> '::1', 'https://x.org/a' -> 'x.org'.
    None when no name can be read from it."""
    if not isinstance(hostport, str) or not hostport.strip():
        return None
    s = hostport.strip()
    try:
        h = urlsplit(s if "://" in s else "//" + s).hostname
    except ValueError:
        return None
    h = (h or "").rstrip(".").lower()
    return h if _NAME.fullmatch(h) else None


def _is_ip(name: str) -> bool:
    try:
        ipaddress.ip_address(name.split("%")[0])
        return True
    except ValueError:
        return False


def allowed_names(values) -> tuple[bool, frozenset, tuple]:
    """What the user added, as written in Settings -> (everything, names, endings).
    'comfy.example.com', 'https://comfy.example.com:8443/', '*.example.com', '*'."""
    everything, names, endings = False, set(), []
    for v in values or []:
        if not isinstance(v, str):
            continue
        v = v.strip().lower()
        if v == "*":
            everything = True
        elif v.startswith(("*.", ".")):
            n = name_of(v.lstrip("*").lstrip("."))
            if n:
                endings.append("." + n)
        else:
            n = name_of(v)
            if n:
                names.add(n)
    return everything, frozenset(names), tuple(endings)


def _extra() -> tuple[bool, frozenset, tuple]:
    """The names added in Settings (and in SMF_ALLOWED_HOSTS, for an install whose panel can't be
    reached to add one). Read at most every two seconds: the Library asks for hundreds of pictures."""
    global _extra_cache
    now = time.monotonic()
    if now - _extra_cache[0] > 2.0 or not _extra_cache[0]:
        try:
            saved = config.load().get("allowed_hosts") or []
        except Exception:
            saved = []
        if isinstance(saved, str):
            saved = saved.replace(";", ",").replace("\n", ",").split(",")
        env = os.environ.get(ENV, "").replace(";", ",").split(",")
        _extra_cache = (now, *allowed_names(list(saved) + env))
    return _extra_cache[1:]


def forget() -> None:
    """Settings were saved: read the added names again at the next request."""
    global _extra_cache
    _extra_cache = (0.0, False, frozenset(), ())


def _added(name: str) -> bool:
    everything, names, endings = _extra()
    return everything or name in names or name.endswith(endings)


def knows(name: str) -> bool:
    """Is this a name ComfyUI on this PC is opened by? (rule one)"""
    return (_is_ip(name) or "." not in name or name == "localhost" or name.endswith(_LOCAL_SUFFIXES)
            or _added(name))


def _same_place(origin, host: str | None) -> bool:
    """The page's Origin is the address the request is for (ComfyUI's own page)."""
    try:
        o = urlsplit(origin)
        h = urlsplit("//" + host) if host else None
        if not o.hostname or not h or not h.hostname or o.scheme not in ("http", "https"):
            return False
        if o.hostname.rstrip(".").lower() != h.hostname.rstrip(".").lower():
            return False
        return o.port is None or h.port is None or o.port == h.port  # (a port left out is the scheme's own)
    except ValueError:
        return False


def _tell(key: str, msg: str, *args) -> None:
    if key not in _told and len(_told) < 50:  # once each: a page that keeps asking doesn't fill the log
        _told.add(key)
        logging.warning(msg, *args)


def refusal(request) -> tuple[int, str] | None:
    """-> (status, what to tell the caller) for a request these routes don't answer, else None."""
    host = request.headers.get("Host")
    name = name_of(host) if host else None
    site = (request.headers.get("Sec-Fetch-Site") or "").lower()
    # Another name is answered when the browser itself says the page and the request are one site.
    # A browser sends Sec-Fetch-Site only over a secure connection (https) or to this PC by its own
    # names, and a page can't set it. A name re-pointed at this PC can only be reached over plain http
    # (this ComfyUI has no certificate for it), so that request comes without the header. What does
    # come with it is ComfyUI behind an https tunnel or proxy somebody set up for it.
    # The extension is answered under any name as well: only the browser writes Origin, a page can't
    # make it say chrome-extension://, and an extension reaches whatever address it likes anyway.
    # Its GETs carry no Origin, though (measured with 0.10.0 and 0.10.6). Over https they come with
    # Sec-Fetch-Site: none, the browser's word that no page is behind the request: an extension's
    # worker, or an address the user typed or bookmarked. No page's script can make a request say
    # "none", and like same-origin it is never sent to a re-pointed name over plain http. So "none"
    # with no Origin passes too. Over plain http the extension's GET to an unknown name looks exactly
    # like a re-pointed page's own GET (no Origin, no Sec-Fetch-Site): that one stays refused until
    # the name is added, as ComfyUI's own page does there.
    origin = request.headers.get("Origin")
    by_extension = isinstance(origin, str) and origin.strip().lower().startswith(_EXTENSION)
    by_browser = site == "same-origin" or (site == "none" and origin is None)
    if host and (name is None or not knows(name)) and not by_browser and not by_extension:
        shown = name or host[:80]
        _tell("host " + shown,
              "[Model Librarian] didn't answer a request for the address %s: it isn't one Model Librarian knows for "
              "this ComfyUI. If you open ComfyUI by that name, add it in Model Librarian's Settings (Other addresses "
              "for this ComfyUI), or add it to \"allowed_hosts\" in %s, or set %s=%s before starting ComfyUI.",
              shown, os.path.join(config.local_dir(), "config.json"), ENV, shown)
        return 403, (f"Model Librarian doesn't know the address {shown} for this ComfyUI, so it didn't answer. "
                     "Open ComfyUI by its IP address (for example http://127.0.0.1:8188) and add this name in "
                     "Model Librarian's Settings, under Other addresses for this ComfyUI, or open ComfyUI over https. "
                     "ComfyUI's log says how to add the name without the panel.")

    if origin is not None:
        o = origin.strip().lower()
        ours = (o.startswith(_EXTENSION) or site == "same-origin" or _same_place(o, host)
                or _added(name_of(o) or ""))
    else:  # (a browser leaves Origin out of a plain GET, and says where it comes from in Sec-Fetch-Site)
        ours = site not in ("cross-site", "same-site")
    if not ours:
        _tell("origin " + str(origin)[:80],
              "[Model Librarian] didn't answer a request from another page (%s). Only ComfyUI's own page and the "
              "Model Librarian extension are answered.", str(origin)[:80] if origin else "another site")
        return 403, ("Model Librarian only answers ComfyUI's own page and the Model Librarian extension. "
                     "This request came from another page.")

    if request.method in _CHANGING and request.body_exists:
        kind = (request.content_type or "").lower()
        upload = kind == "multipart/form-data" and request.path.endswith(UPLOADS)
        if kind != "application/json" and not upload:
            return 415, "Send this as JSON (Content-Type: application/json)."
    return None


def protect(handler):
    """The handler, answering only the callers refusal() lets through."""
    @functools.wraps(handler)
    async def guarded(request):
        no = refusal(request)
        if no:
            return web.json_response({"error": no[1]}, status=no[0])
        return await handler(request)
    return guarded


class Guarded:
    """A route table that registers every handler through protect(). Used in place of the
    RouteTableDef the route modules register on, so no route can be added without the guard."""

    _METHODS = ("get", "post", "put", "patch", "delete", "head", "options", "view", "route")

    def __init__(self, routes):
        self._routes = routes

    def __getattr__(self, attr):
        real = getattr(self._routes, attr)
        if attr not in self._METHODS:
            return real

        def method(*args, **kwargs):
            register = real(*args, **kwargs)

            def decorator(handler):
                register(protect(handler))
                return handler
            return decorator
        return method
