"""The fast drive: copies of the models a workflow uses, on your fastest drive."""
from __future__ import annotations

import asyncio

from aiohttp import web

from .. import fastcache
from .common import P, _busy_ok, _body, _err


def register(routes: web.RouteTableDef) -> None:
    @routes.get(P + "/fast/status")
    async def fast_status(request):
        """The folder, its free space, and every model on it with its state."""
        return web.json_response(await asyncio.to_thread(fastcache.status))

    @routes.post(P + "/fast/add")
    @_busy_ok
    async def fast_add(request):
        """{models: [{folder, name}]} (as ComfyUI names them: a scan item's found_folder and found_as)
        -> the job. Each is copied and verified; its original isn't touched."""
        b = await _body(request)
        models = [{"folder": m["folder"], "name": m["name"]} for m in b.get("models") or []
                  if isinstance(m, dict) and isinstance(m.get("folder"), str) and isinstance(m.get("name"), str)]
        if not models:
            return _err("No models to copy.")
        return web.json_response(await fastcache.start("add", models))

    @routes.post(P + "/fast/remove")
    @_busy_ok
    async def fast_remove(request):
        """{keys, lone?} -> the job. A copy is deleted while its original is there, unchanged. One that may
        be the only copy of its file (the original is gone, or is another file now) is kept, unless lone
        says "put_back" (copied to where the original was first, verified) or "delete"."""
        b = await _body(request)
        keys = [k for k in b.get("keys") or [] if isinstance(k, str)]
        if not keys:
            return _err("Nothing to take off the fast drive.")
        lone = b.get("lone") if b.get("lone") in ("put_back", "delete") else None
        return web.json_response(await fastcache.start("remove", keys, lone))

    @routes.post(P + "/fast/cancel")
    async def fast_cancel(request):
        fastcache.cancel()
        return web.json_response(fastcache.job_status())

    @routes.get(P + "/fast/job")
    async def fast_job(request):
        return web.json_response(fastcache.job_status())
