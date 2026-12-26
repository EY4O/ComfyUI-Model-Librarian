"""Free up space: the list, and what is ticked in it to the Recycle Bin (freeup.py)."""
from __future__ import annotations

from aiohttp import web

from .. import freeup
from .common import P, _body, _busy_ok, off


def register(routes: web.RouteTableDef) -> None:
    @routes.get(P + "/freeup")
    async def freeup_plan(request):
        return web.json_response(await off(freeup.plan, [i for i in request.query.get("keep", "").split(",") if i]))

    @routes.post(P + "/freeup/bin")
    @_busy_ok
    async def freeup_bin(request):
        b = await _body(request)
        return web.json_response(await freeup.start(b.get("ids"), b.get("leftovers"), b.get("list")))

    @routes.get(P + "/freeup/job")
    async def freeup_job(request):
        return web.json_response(freeup.job_status())
