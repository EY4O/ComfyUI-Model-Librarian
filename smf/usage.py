"""Which models are actually used? (for the Library's "Unused" filter)

A model counts as used when this install's saved workflows name it anywhere
(mentions.py: also inside JSON text, a note, or by its folder), when a recipe of
Model Librarian or LoRA Manager uses it (by SHA256 or name), or when it is the
LoRA of one of your characters. What a loader looks for next to a used model
is used too. Workflows of other ComfyUI installs aren't
visible from here, so "unused" means unused *by this install*.
"""
from __future__ import annotations

import glob
import json
import os

from . import characters, charstore, config, hashing, library, links, mentions, paths, recipe_store, workflows

_stem = mentions.stem


def _lm_recipes() -> list[str]:
    return [p for root in library.roots("loras") for p in glob.glob(os.path.join(root, "recipes", "**", "*.recipe.json"), recursive=True)]


def stamp() -> frozenset:
    """Changes when anything that referenced() reads does."""
    own = recipe_store.folder()
    files = [p for _, p in workflows.workflow_files()] + [os.path.join(own, n) for n in os.listdir(own) if n.endswith(".json")]
    out = set()
    for p in files + _lm_recipes() + [config.data_path(charstore.FILE), config.data_path(links.FILE)]:
        try:
            st = os.stat(p)
            out.add((p, st.st_mtime_ns, st.st_size))
        except OSError:
            continue
    return frozenset(out)


def referenced() -> dict:
    """-> {"names": stems referenced (with a / after it: a folder's name), "in_workflows": those of saved workflows, "hashes":
    sha256s, "versions": CivitAI version ids, "workflows": n, "unreadable": workflows and recipes that couldn't be read, "recipes": n}"""
    names, hashes, versions, seen = set(), set(), set(), set()
    n_wf = n_rec = unreadable = 0
    known = mentions.Known(rel for s in library.SECTIONS for _, rel, _, _ in library.walk(s))

    def take(x):
        if isinstance(x, str):
            if x in seen:
                return
            seen.add(x)
            names.update(known.find(x))
            names.update(mentions.loras(x))
            if paths.is_model_value(x):
                names.add(_stem(x))
        elif isinstance(x, dict) and isinstance(x.get("name"), str) and ("strength" in x or "active" in x):
            names.add(_stem(x["name"]))  # LoRA Manager list entry {name, strength, active}

    def workflow(wf):  # (whatever its layout is: a name that is overlooked here can cost the file)
        for x in mentions.walk(wf):
            take(x)

    def torn(raw):  # (the names in it are all there is to go by: here any text may be one, whatever it looks like)
        nonlocal unreadable
        unreadable += 1
        for s in mentions.torn(raw):
            workflow(s)
            if len(s) < 300:
                names.add(_stem(s))

    for _, p in workflows.workflow_files():
        raw = b""
        try:
            with open(p, "rb") as f:
                raw = f.read()
            wf = json.loads(raw)
        except (OSError, ValueError, RecursionError):
            torn(raw)
        else:
            n_wf += 1
            workflow(wf)
    in_workflows = set(names)

    def part(x):  # a model of a recipe: {name, file, hash, civitai_version_id}
        for k in ("file", "file_name", "name"):
            if isinstance(x.get(k), str) and x[k]:
                names.add(_stem(x[k]))
        if x.get("hash"):
            hashes.add(str(x["hash"]).lower())
        if x.get("civitai_version_id"):
            versions.add(str(x["civitai_version_id"]))

    names.update(_stem(f) for f in links.files())
    damaged: list[bytes] = []
    for r in recipe_store.everything(damaged):
        n_rec += 1
        loras = r.get("loras")
        for x in [r.get("model"), r.get("vae"), *(loras if isinstance(loras, list) else [])]:
            if isinstance(x, str) and x:
                names.add(_stem(x))
            elif isinstance(x, dict):
                part(x)
        comfy = r.get("comfy")
        for x in (comfy.get("workflow"), comfy.get("prompt")) if isinstance(comfy, dict) else ():
            workflow(x)
    for raw in damaged:
        torn(raw)
    for c in characters.load()["characters"]:
        if isinstance(c.get("lora"), dict) and c["lora"].get("name"):
            names.add(_stem(str(c["lora"]["name"])))

    for p in _lm_recipes():
        raw = b""
        try:
            with open(p, "rb") as f:
                raw = f.read()
            rec = json.loads(raw)
        except (OSError, ValueError, RecursionError):
            torn(raw)
            continue
        if not isinstance(rec, dict):
            continue
        n_rec += 1
        for lora in rec["loras"] if isinstance(rec.get("loras"), list) else []:
            if isinstance(lora, dict):
                if lora.get("hash"):
                    hashes.add(str(lora["hash"]).lower())
                if lora.get("file_name"):
                    names.add(_stem(str(lora["file_name"])))
        ck = rec.get("checkpoint")
        if isinstance(ck, str):
            names.add(_stem(ck))
        elif isinstance(ck, dict):
            for k in ("file_name", "name"):
                if ck.get(k):
                    names.add(_stem(str(ck[k])))
            if ck.get("hash"):
                hashes.add(str(ck["hash"]).lower())
    return {"names": names, "in_workflows": in_workflows, "hashes": hashes, "versions": versions, "workflows": n_wf, "unreadable": unreadable, "recipes": n_rec}


def beside(entries: list[dict]) -> dict[str, str]:
    """The files that loaders look for next to these models: path -> the model's name."""
    from . import fastcache  # late import: it imports most modules
    return {os.path.normcase(p): e["name"] for e in entries for p in fastcache.companions(e["path"])}


def called(e: dict, names: set) -> bool:
    """Is it one of these names, or in a folder that is?"""
    return _stem(e["name"]) in names or any(d + "/" in names for d in mentions.folders(e["rel"]))


def queued() -> list[dict]:
    """The prompts of the runs that wait, and of the one going on."""
    from . import runs  # late import
    q = runs._queue()
    if q is None:
        return []
    now, waiting = getattr(q, "get_current_queue_volatile", q.get_current_queue)()
    return [x[2] for x in [*now, *waiting] if len(x) > 2]


def in_prompt(prompt, rels) -> list[str]:
    """Which of these files a prompt names in whatever way."""
    known, names = mentions.Known(rels), set()
    for x in mentions.walk(prompt):
        if isinstance(x, str):
            names |= known.find(x) | mentions.loras(x)
        elif isinstance(x.get("name"), str) and "strength" in x and x.get("active", True):  # (LoRA Manager's list)
            names.add(_stem(x["name"]))
    return [r for r in rels if called({"name": r, "rel": r}, names)]


def named(e: dict, ref: dict) -> bool:
    """Do these references name this model?"""
    if called(e, ref["names"]) or str(e.get("version_id") or "-") in ref["versions"]:
        return True
    sha = (e.get("sha256") or hashing.cached(e["path"]) or "").lower()
    return bool(sha) and (sha in ref["hashes"] or any(len(h) < 64 and sha.startswith(h) for h in ref["hashes"]))


def unused(section: str, ref: dict | None = None, also=None) -> dict:
    """also(entry): whether something else says that this model is used."""
    ref = ref or referenced()
    entries = library.build(section)
    idle = [e for e in entries if not (named(e, ref) or also and also(e))]
    ids = {e["id"] for e in idle}
    needed = beside([e for e in entries if e["id"] not in ids])
    out = [e["id"] for e in idle if os.path.normcase(e["path"]) not in needed]
    return {"unused_ids": out, "workflows": ref["workflows"], "unreadable": ref["unreadable"], "recipes": ref["recipes"]}
