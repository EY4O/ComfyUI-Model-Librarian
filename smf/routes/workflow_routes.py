"""The open workflow (scan, sources) and saved workflows (health, repair, embedded sources)."""
from __future__ import annotations

import asyncio

from aiohttp import web

from .. import fastcache, hashing, net, paths, share, sources, scanrefs, swaps, versionswap, workflows
from .common import P, _err, _body, _local_by_sha, off


def register(routes: web.RouteTableDef) -> None:
    @routes.post(P + "/scan")
    async def scan(request):
        body = await _body(request)
        return web.json_response(await off(_scan, body.get("refs", [])))

    def _scan(refs: list) -> dict:
        inv = paths.Inventory()
        budget = swaps.budget_bytes()
        items = scanrefs.group(refs, inv, budget)
        scanrefs.add_trigger_words(items, inv)
        fast = fastcache.annotate(items)  # which are on the fast drive, which can go there
        return {"items": items, "budget": budget, "fast": fast, "sm_mode": paths.sm_info()["mode"]}

    @routes.post(P + "/resolve")
    async def resolve(request):
        b = await _body(request)
        if not b.get("value"):
            return _err("value required")
        # unasked: the sources that couldn't be asked this time ({site: why}), so "nothing found" isn't said for "CivitAI didn't answer"
        cands, unasked = await sources.resolve_report(b["value"], b.get("folder"), b.get("embedded"))
        # Flag candidates you already have (same file name or same SHA256), so the UI
        # offers "Use local file" instead of downloading a second copy. local_sure: by SHA256.
        # Many different models are called pytorch_lora_weights.safetensors, so a name alone is only an offer,
        # and none at all when that file is known to be another one.
        inv = await asyncio.to_thread(paths.Inventory)
        by_sha = await asyncio.to_thread(_local_by_sha, b.get("folder"), inv)

        def sha_here(folder, name):
            fp = inv.full_path(folder, name)
            return (hashing.cached(fp) or "").lower() if fp else ""
        for c in cands:
            sha = (c.get("sha256") or "").lower()
            hit = by_sha.get(sha) if sha else None
            sure = bool(hit)
            if not hit and c.get("filename"):
                st, f, name, _h = inv.find(c["filename"], b.get("folder"))
                if st in ("present", "elsewhere"):
                    known = await off(sha_here, f, name) if sha else ""
                    if not known or known == sha:
                        hit, sure = name, bool(known)
            c["local"], c["local_sure"] = hit, sure
        return web.json_response({"candidates": cands, "unasked": unasked})

    @routes.post(P + "/resolve-url")
    async def resolve_url(request):
        b = await _body(request)
        url = str(b.get("url") or "").strip()
        if not url.startswith("https://"):
            return _err("Paste an https:// link")
        try:
            return web.json_response({"candidate": await sources.from_url(url)})
        except ValueError as ex:
            return _err(str(ex))
        except Exception as ex:  # the site didn't answer, or answered with an error
            return _err(f"Couldn't look up that link: {net.why(ex)}", 502)

    @routes.post(P + "/workflows/sources")
    async def wf_sources(request):
        """Download links, pages and SHA256s for the models the open workflow uses (to share it)."""
        b = await _body(request)
        rows = await share.sources_for(b.get("items") or [])
        return web.json_response({"sources": rows, "markdown": share.markdown(rows, b.get("title"))})

    @routes.get(P + "/workflows/health")
    async def wf_health(request):
        """Missing / moved models across every saved workflow."""
        paths.invalidate()
        return web.json_response(await asyncio.to_thread(workflows.health))

    @routes.post(P + "/workflows/scan")
    async def wf_scan(request):
        b = await _body(request)
        paths.invalidate()
        return web.json_response(await asyncio.to_thread(workflows.scan, bool(b.get("apply"))))

    # ---- another version of a model in the saved workflows (versionswap.py)
    @routes.post(P + "/workflows/version/plan")
    async def version_plan(request):
        """{section, old, new} -> which saved workflows load the old file, and in how many places"""
        b = await _body(request)
        paths.invalidate()
        try:
            return web.json_response(await off(versionswap.plan, b.get("section"), b.get("old"), b.get("new")))
        except ValueError as ex:
            return _err(str(ex))

    @routes.post(P + "/workflows/version/use")
    async def version_use(request):
        """{section, old, new, files} -> those workflows load the new file (backed up first)"""
        b = await _body(request)
        try:
            return web.json_response(await off(versionswap.apply, b.get("section"), b.get("old"), b.get("new"), b.get("files")))
        except ValueError as ex:
            return _err(str(ex))
        except OSError as ex:
            return _err(f"Nothing was changed: {ex}", 500)

    @routes.get(P + "/workflows/version/runs")
    async def version_runs(request):
        return web.json_response({"runs": await off(versionswap.runs)})

    @routes.post(P + "/workflows/version/undo")
    async def version_undo(request):
        try:
            return web.json_response(await off(versionswap.undo, (await _body(request)).get("id")))
        except ValueError as ex:
            return _err(str(ex))
