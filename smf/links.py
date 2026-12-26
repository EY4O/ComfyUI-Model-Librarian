"""Models you linked by hand: "this recipe's ILFF7Tifa is my Tifa_IL_v2".

When a recipe names a model Model Librarian can't match (another name, a hash
of a kind it can't compare), you pick the file you have, or paste a link for
it. The link is remembered by name and hash in the shared data folder
(model_links.json), so the next recipe or workflow naming it resolves on its own.
"""
from __future__ import annotations

import re
import time

from . import config, net

FILE = "model_links.json"


def _clean(data) -> bool:
    """Take the API key out of every link in the file's data (versions before 1.30.5 kept a pasted
    CivitAI link whole, ?token= included). -> True when something changed."""
    changed = False
    links = data.get("links") if isinstance(data, dict) else None
    for rec in (links.values() if isinstance(links, dict) else []):
        if isinstance(rec, dict) and net.strip_token(rec.get("url")) != rec.get("url"):
            rec["url"], changed = net.strip_token(rec.get("url")), True
    return changed


def scrub() -> int:
    """Rewrite the file(s) without the keys older versions stored. -> files rewritten."""
    return config.scrub_json(FILE, _clean)


def _merge(shared, local):
    out = shared or {"links": {}}
    for k, v in (local.get("links") or {}).items():
        if (v or {}).get("updated", 0) > ((out["links"].get(k) or {}).get("updated", 0)):
            out["links"][k] = v
    _clean(out)
    return out


config.register_merger(FILE, _merge)


def norm(name: str | None) -> str:
    """Name without folders, extension, case or punctuation."""
    base = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    base = re.sub(r"\.(safetensors|sft|ckpt|pt|pth|bin|gguf)$", "", base, flags=re.I)
    return re.sub(r"[^a-z0-9]", "", base.lower())


def _keys(kind: str, names, hashes) -> list[str]:
    out = [f"{kind}:name:{n}" for n in {norm(x) for x in names if x} if len(n) >= 2]
    out += [f"{kind}:hash:{h}" for h in {str(x).lower() for x in hashes if x} if len(h) >= 8]
    return out


def lookup(kind: str, names=(), hashes=()) -> dict | None:
    """-> {file, folder, ...} for a linked model, or None."""
    data = config.read_json(FILE, None) or {}
    _clean(data)  # a file written by an older version may still hold a key
    links = data.get("links") or {}
    for k in _keys(kind, names, hashes):
        if links.get(k):
            return links[k]
    return None


def files() -> set[str]:
    """Every file you linked something to."""
    return {str(v["file"]) for v in ((config.read_json(FILE, None) or {}).get("links") or {}).values() if isinstance(v, dict) and v.get("file")}


def link(kind: str, names, hashes, file: str, folder: str | None = None, url: str | None = None) -> dict:
    rec = {"file": file, "folder": folder, "url": net.strip_token(url), "updated": time.time()}

    def mut(d):
        for k in _keys(kind, names, hashes):
            d.setdefault("links", {})[k] = rec

    config.update_json(FILE, {"links": {}}, mut)
    return rec


def unlink(kind: str, names=(), hashes=()) -> int:
    gone = []

    def mut(d):
        for k in _keys(kind, names, hashes):
            if d.setdefault("links", {}).pop(k, None):
                gone.append(k)

    config.update_json(FILE, {"links": {}}, mut)
    return len(gone)

