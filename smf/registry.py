"""Personal source registry: remembers where every model came from.

Keyed by lower-cased file name (and indexed by SHA256), so a renamed or
generically named file resolves instantly the next time a workflow needs it.
"""
from __future__ import annotations

import time

from . import config, net

_FILE = "registry.json"


def _empty() -> dict:
    return {"version": 1, "entries": {}}


def _clean(data) -> bool:
    """Take the API key out of every link in the file's data (versions before 1.30.5 kept a pasted
    CivitAI link whole, ?token= included). -> True when something changed."""
    changed = False
    entries = data.get("entries") if isinstance(data, dict) else None
    for e in (entries.values() if isinstance(entries, dict) else []):
        for k in ("url", "page_url") if isinstance(e, dict) else ():
            v = net.strip_token(e.get(k))
            if v != e.get(k):
                e[k], changed = v, True
    return changed


def _load() -> dict:
    data = config.read_json(_FILE, _empty())
    _clean(data)  # a file written by an older version (here or on another install) may still hold one
    return data


def scrub() -> int:
    """Rewrite the file(s) without the keys older versions stored. -> files rewritten."""
    return config.scrub_json(_FILE, _clean)


def _merge(shared: dict | None, local: dict) -> dict:
    out = shared or _empty()
    for k, e in (local.get("entries") or {}).items():
        cur = out["entries"].get(k)
        if not cur or (e.get("updated") or 0) > (cur.get("updated") or 0):
            out["entries"][k] = e
    _clean(out)
    return out


config.register_merger(_FILE, _merge)


def key(filename: str) -> str:
    """What a file is listed under: its name without folders, in lower case."""
    return filename.replace("\\", "/").rsplit("/", 1)[-1].lower()


def entries() -> dict[str, dict]:
    """{key(file name): entry}, for asking about many files with one reading."""
    return _load()["entries"]


def all_entries() -> list[dict]:
    return sorted(_load()["entries"].values(), key=lambda e: e.get("added", 0), reverse=True)


def lookup(filename: str) -> dict | None:
    return _load()["entries"].get(key(filename))


def lookup_hash(sha256: str) -> dict | None:
    sha256 = (sha256 or "").lower()
    if not sha256:
        return None
    for e in _load()["entries"].values():
        if (e.get("sha256") or "").lower() == sha256:
            return e
    return None


def remember(filename: str, url: str, *, source: str, sha256: str | None = None,
             size: int | None = None, folder: str | None = None, page_url: str | None = None,
             title: str | None = None) -> dict:
    base = filename.replace("\\", "/").rsplit("/", 1)[-1]
    url, page_url = net.strip_token(url), net.strip_token(page_url)  # a key in a link is never stored
    out = {}

    def mut(data):
        prev = data["entries"].get(base.lower(), {})
        out.update({
            "filename": base,
            "url": url,
            "source": source,
            "sha256": (sha256 or prev.get("sha256") or "").lower() or None,
            "size": size or prev.get("size"),
            "folder": folder or prev.get("folder"),
            "page_url": page_url or prev.get("page_url"),
            "title": title or prev.get("title"),
            "added": prev.get("added") or time.time(),
            "updated": time.time(),
        })
        data["entries"][base.lower()] = out

    config.update_json(_FILE, _empty(), mut)
    return out


def forget(filename: str) -> bool:
    removed = []
    config.update_json(_FILE, _empty(),
                       lambda data: removed.append(data["entries"].pop(filename.lower(), None)))
    return removed[0] is not None
