"""Which models are actually used? (for the Library's "Unused" filter)

A model counts as used when this install's saved workflows reference it (by
file name, by LoRA Manager name or <lora:name:...> text), when a recipe of
Model Librarian or LoRA Manager uses it (by SHA256 or name), or when it is the
LoRA of one of your characters. What a loader looks for next to a used model
is used too. Workflows of other ComfyUI installs aren't
visible from here, so "unused" means unused *by this install*.
"""
from __future__ import annotations

import glob
import json
import os
import re

from . import characters, hashing, library, links, paths, recipe_store, workflows

_LORA_SYNTAX = re.compile(r"<lora:([^:>]+):[^>]*>", re.I)


def _stem(name: str) -> str:
    b = paths.norm_rel(name).rsplit("/", 1)[-1].lower()
    return os.path.splitext(b)[0] if paths.is_model_value(b) else b


def _walk(obj, fn, depth=0):
    if depth > 5:
        return
    if isinstance(obj, dict):
        fn(obj)
        for v in obj.values():
            _walk(v, fn, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            _walk(v, fn, depth + 1)
    elif isinstance(obj, str):
        fn(obj)


def referenced() -> dict:
    """-> {"names": stems referenced, "in_workflows": those of saved workflows, "hashes": sha256s, "versions": CivitAI version
    ids, "workflows": n, "recipes": n}"""
    names, hashes, versions = set(), set(), set()
    n_wf = n_rec = 0

    def take(x):
        if isinstance(x, str):
            if paths.is_model_value(x):
                names.add(_stem(x))
            elif "<lora:" in x.lower():
                names.update(_stem(m) for m in _LORA_SYNTAX.findall(x))
        elif isinstance(x, dict) and isinstance(x.get("name"), str) and ("strength" in x or "active" in x):
            names.add(_stem(x["name"]))  # LoRA Manager list entry {name, strength, active}

    def workflow(wf):
        if isinstance(wf, dict) and not wf.get("nodes"):  # (API format: {id: {class_type, inputs}})
            for node in wf.values():
                if isinstance(node, dict) and node.get("class_type"):
                    _walk(node.get("inputs") or {}, take)
        for g in workflows.graphs(wf):
            for node in g.get("nodes") or []:
                if isinstance(node, dict):
                    for values in workflows.copies(node):
                        _walk(values, take)

    for _, p in workflows.workflow_files():
        try:
            with open(p, "r", encoding="utf-8") as f:
                wf = json.load(f)
        except Exception:
            continue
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
    for r in recipe_store.everything():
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
    for c in characters.load()["characters"]:
        if isinstance(c.get("lora"), dict) and c["lora"].get("name"):
            names.add(_stem(str(c["lora"]["name"])))

    for root in library.roots("loras"):
        for p in glob.glob(os.path.join(root, "recipes", "**", "*.recipe.json"), recursive=True):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    rec = json.load(f)
            except Exception:
                continue
            n_rec += 1
            for lora in rec.get("loras") or []:
                if isinstance(lora, dict):
                    if lora.get("hash"):
                        hashes.add(str(lora["hash"]).lower())
                    if lora.get("file_name"):
                        names.add(_stem(lora["file_name"]))
            ck = rec.get("checkpoint")
            if isinstance(ck, str):
                names.add(_stem(ck))
            elif isinstance(ck, dict):
                for k in ("file_name", "name"):
                    if ck.get(k):
                        names.add(_stem(ck[k]))
                if ck.get("hash"):
                    hashes.add(str(ck["hash"]).lower())
    return {"names": names, "in_workflows": in_workflows, "hashes": hashes, "versions": versions, "workflows": n_wf, "recipes": n_rec}


def beside(entries: list[dict]) -> dict[str, str]:
    """The files that loaders look for next to these models: path -> the model's name."""
    from . import fastcache  # late import: it imports most modules
    return {os.path.normcase(p): e["name"] for e in entries for p in fastcache.companions(e["path"])}


def named(e: dict, ref: dict) -> bool:
    """Do these references name this model?"""
    if _stem(e["name"]) in ref["names"] or str(e.get("version_id") or "-") in ref["versions"]:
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
    return {"unused_ids": out, "workflows": ref["workflows"], "recipes": ref["recipes"]}
