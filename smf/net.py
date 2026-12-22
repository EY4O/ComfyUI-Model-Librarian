"""Shared aiohttp session + host-aware auth headers."""
from __future__ import annotations

import asyncio
from urllib.parse import unquote, urlparse

import aiohttp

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


async def close():
    global _session
    if _session is not None and not _session.closed:
        await _session.close()
    _session = None
