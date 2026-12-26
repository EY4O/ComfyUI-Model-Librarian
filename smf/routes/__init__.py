"""HTTP API (mounted on ComfyUI's PromptServer under /sm-fetcher and /api/sm-fetcher).

One module per area (*_routes.py); register() wires them all up. Importing every data module
here registers their shared-data mergers before the migration below runs.
"""
from __future__ import annotations

import logging
import threading

from aiohttp import web

from .. import (bridge, busy, characters, civarchive, config, downloader, ext, fastcache, freeup, gallery_link, guard, hashing, hfmeta, library, notes, organize, paths, recipes, registry, smmeta, sources, recipe_parse, recipe_store, scanrefs, swaps, tiering, updates, usage, videometa, workflows)  # noqa: F401  (mergers)
from . import (archive_routes, characters_routes, core_routes, downloads_routes, ext_routes, fast_routes, freeup_routes, gallery_routes, library_routes, organize_routes, recipes_routes,
               tiering_routes, workflow_routes)
from .common import P, _local_by_sha  # noqa: F401  (used by tests and the bridge)


def _scrub_link_keys() -> None:
    """Versions before 1.30.5 stored a pasted CivitAI link whole, so a link pasted with its API key
    (?token=) left the key in the download history and in the links made by hand. They are taken
    out at every start: an older version on another install sharing the data folder can put one back."""
    from .. import links
    try:
        n = registry.scrub() + links.scrub()
        if n:
            logging.info("[Model Librarian] removed an API key that an older version had kept inside a saved download link")
    except Exception:
        logging.exception("[Model Librarian] couldn't clean the saved links")


def register(routes: web.RouteTableDef) -> None:
    # every data module is imported above, so all their mergers are registered
    try:
        merged = config.migrate_to_shared()
        if merged:
            logging.info("[Model Librarian] merged %s into shared data folder %s", ", ".join(merged),
                         config.data_dir())
    except Exception:
        logging.exception("[Model Librarian] couldn't merge local data into the shared folder")
    try:
        downloader.scrub()  # (this install's own small file: read here, before any request can list it)
        threading.Thread(target=_scrub_link_keys, name="smf-scrub-links", daemon=True).start()
    except Exception:
        logging.exception("[Model Librarian] couldn't check the saved links")
    try:
        tiering.install()  # archive folders visible to ComfyUI + usage tracking hook
    except Exception:
        logging.exception("[Model Librarian] storage tiers unavailable")
    try:
        fastcache.install()  # models with a copy on the fast drive load from it
    except Exception:
        logging.exception("[Model Librarian] the fast drive is unavailable")
    gallery_link.publish_soon(5, 60)  # where the models are, for the Gallery (again once every node pack is loaded)
    # Every route goes on through the guard (guard.py): it answers ComfyUI's own page, the extension and
    # programs on this PC, and not a page of another website that the browser happens to have open.
    guarded = guard.Guarded(routes)
    for area in (core_routes, workflow_routes, tiering_routes, fast_routes, recipes_routes, archive_routes, downloads_routes, library_routes, organize_routes, freeup_routes, ext_routes,
                 gallery_routes, characters_routes):
        area.register(guarded)
