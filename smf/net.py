"""Shared aiohttp session + host-aware auth headers."""
from __future__ import annotations

import asyncio
import ipaddress
from urllib.parse import unquote, urlparse

import aiohttp
import yarl

from . import config

HF_BASE = "https://huggingface.co"
CIVITAI_BASE = "https://civitai.com"
MANAGER_LIST_URL = "https://raw.githubusercontent.com/Comfy-Org/ComfyUI-Manager/main/model-list.json"
USER_AGENT = "ComfyUI-Model-Librarian/1.2"

_session: aiohttp.ClientSession | None = None


def session() -> aiohttp.ClientSession:
    global _session
    if _session is None or _session.closed:
        _session = aiohttp.ClientSession(
            trust_env=True,  # honour HTTPS_PROXY etc.
            headers={"User-Agent": USER_AGENT},
            timeout=aiohttp.ClientTimeout(total=None, sock_connect=20, sock_read=60),
        )
    return _session


def _host(url: str) -> str:
    return (urlparse(url).hostname or "").lower()


def is_hf(url: str) -> bool:
    # exact hosts only: CDN subdomains get signed URLs and must never see the token
    h = _host(url)
    return h == _host(HF_BASE) or h in ("huggingface.co", "hf.co")


def is_civitai(url: str) -> bool:
    h = _host(url)
    return h == _host(CIVITAI_BASE) or h in ("civitai.com", "civitai.green", "civitai.red")


def canonical_download_url(url: str) -> str:
    """CivitAI's API key authenticates downloads on civitai.com; civitai.red
    download links point at the same files (LoRA Manager rewrites them too)."""
    p = urlparse(url)
    if (p.hostname or "").lower() in ("civitai.red", "www.civitai.com") and p.path.startswith("/api/download/"):
        return p._replace(netloc="civitai.com").geturl()
    return url


# ---------------------------------------------------------------- an API key inside a pasted link
# A CivitAI download link can carry the account's API key (?token=...), and download guides hand
# such links out. The key is never kept: the link is stored, returned to the browser and shared
# without it. Until ComfyUI closes it is held here, in memory, for that one link, so the download
# the link was pasted for still works when no key is saved in Settings.
_CIVITAI_HOSTS = ("civitai.com", "www.civitai.com", "civitai.green", "civitai.red")
_link_keys: dict[str, str] = {}


def split_token(url) -> tuple:
    """A CivitAI link -> (the link without its token, the token or None). Any other link, and
    anything that isn't text, comes back as it is."""
    if not isinstance(url, str) or "token" not in url.lower():
        return url, None
    try:
        p = urlparse(url)
        host = (p.hostname or "").lower()
    except ValueError:
        return url, None
    if host not in _CIVITAI_HOSTS or not p.query:
        return url, None
    kept, token, found = [], None, False
    for part in p.query.split("&"):  # the other parameters stay exactly as they were written
        name, _, val = part.partition("=")
        if unquote(name).strip().lower() == "token":
            found = True
            token = token or unquote(val).strip() or None
        elif part:
            kept.append(part)
    if not found:
        return url, None
    return p._replace(query="&".join(kept)).geturl(), token


def strip_token(url):
    """The link as it may be stored, returned or shared: without an API key in it."""
    return split_token(url)[0]


def hold_token(url):
    """strip_token, and the key is remembered for that link until ComfyUI closes (never written)."""
    clean, token = split_token(url)
    if token:
        if len(_link_keys) >= 200:
            _link_keys.clear()
        _link_keys[clean] = token
    return clean


def auth_headers(url: str, cfg: dict | None = None) -> dict:
    """Credentials are only ever attached to the service they belong to."""
    cfg = cfg or config.load()
    if is_hf(url) and cfg.get("hf_token"):
        return {"Authorization": f"Bearer {cfg['hf_token']}"}
    if is_civitai(url) and cfg.get("civitai_token"):
        return {"Authorization": f"Bearer {cfg['civitai_token']}"}
    if url in _link_keys:  # no key saved: the one that came in this very link, sent to its own host only
        return {"Authorization": f"Bearer {_link_keys[url]}"}
    return {}


# ---------------------------------------------------------------- addresses taken on somebody else's word
def public_https(url) -> bool:
    """Is this a public https address? An address that comes out of a web page, CivitAI's data or a
    redirect is fetched by this PC, so it must never be plain http, this PC itself or something on
    the local network. `url` is a link or an already parsed one."""
    try:
        u = urlparse(url) if isinstance(url, str) else url
        host = (u.hostname or "").lower()
        scheme = u.scheme
    except (ValueError, AttributeError):
        return False
    if scheme != "https" or not host or host == "localhost" or host.endswith((".local", ".localhost", ".internal")):
        return False
    try:
        ip = ipaddress.ip_address(host)
        return not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast)
    except ValueError:
        return True  # a hostname


async def fetch_image(url: str, limit: int) -> bytes | None:
    """A picture, whole, or None: never more than `limit` bytes, and only what its server calls an image.
    Redirects are followed by hand so each hop is checked too (a public link mustn't lead to this PC
    or the local network). The link itself is the caller's to check with public_https."""
    try:
        for _hop in range(6):
            async with session().get(url, allow_redirects=False) as r:
                if r.status in (301, 302, 303, 307, 308) and r.headers.get("Location"):
                    url = str(r.url.join(yarl.URL(r.headers["Location"])))
                    if not public_https(url):
                        return None
                    continue
                if r.status != 200 or not r.headers.get("Content-Type", "").startswith("image"):
                    return None
                # the whole body: read(n) returns as soon as some of it has arrived (a cut-off image
                # decodes as a mostly grey picture in ComfyUI, which allows truncated images)
                data = bytearray()
                async for chunk in r.content.iter_chunked(1 << 16):
                    data += chunk
                    if len(data) > limit:
                        return None
                # Content-Length is the compressed size when the body was sent compressed
                if r.content_length is not None and not r.headers.get("Content-Encoding") and len(data) != r.content_length:
                    return None
                return bytes(data)
        return None
    except Exception:
        return None


RETRY_STATUS = (429, 502, 503, 504)
MAX_TRIES = 4


def _retry_delay(r, attempt: int) -> float:
    try:
        return min(30.0, max(0.5, float(r.headers.get("Retry-After", ""))))
    except ValueError:
        return min(30.0, 2.0 * 2 ** attempt)  # 2, 4, 8 s


async def _fetch_json(url: str, params, timeout: float):
    """-> (data, rel=next url). 404 -> (None, None). Rate limits / gateway errors
    are retried with backoff (Retry-After honoured) before giving up."""
    for attempt in range(MAX_TRIES):
        async with session().get(
            url, params=params, headers=auth_headers(url), timeout=aiohttp.ClientTimeout(total=timeout)
        ) as r:
            if r.status == 404:
                return None, None
            if r.status in RETRY_STATUS and attempt < MAX_TRIES - 1:
                delay = _retry_delay(r, attempt)
            else:
                r.raise_for_status()
                data = await r.json(content_type=None)
                try:
                    nxt = str(r.links.get("next", {}).get("url") or "") or None
                except Exception:
                    nxt = None
                return data, nxt
        await asyncio.sleep(delay)


async def get_json(url: str, params: dict | None = None, timeout: float = 30):
    return (await _fetch_json(url, params, timeout))[0]


async def get_json_with_links(url: str, params: dict | None = None, timeout: float = 30):
    """Like get_json but also returns the rel=next URL (HF pagination)."""
    return await _fetch_json(url, params, timeout)


def why(ex: BaseException) -> str:
    """Why a request to a site failed, in words for a notice ("CivitAI wasn't asked: ..."). A lookup that
    failed is not a "not found", so what the user reads has to say which of the two it was."""
    if isinstance(ex, asyncio.TimeoutError):
        return "no answer in time"
    if isinstance(ex, aiohttp.ClientResponseError):
        if ex.status == 429:
            return "too many requests for now (429): try again in a while"
        if ex.status in (401, 403):
            return f"the request was refused ({ex.status}): check your API key in Settings"
        if ex.status >= 500:
            return f"the site has a problem at its end ({ex.status})"
        return f"the site answered {ex.status}"
    if isinstance(ex, (aiohttp.ClientConnectionError, ConnectionError)):
        return "the site couldn't be reached: is this PC online?"
    return str(ex) or type(ex).__name__


async def close():
    global _session
    if _session is not None and not _session.closed:
        await _session.close()
    _session = None
