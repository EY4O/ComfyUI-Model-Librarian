# Development

The repository root is the extension (that's how ComfyUI-Manager and the Comfy Registry install it).

```
__init__.py, pyproject.toml   extension entry point and registry metadata
smf/                          Python backend (downloads, library, organizer, tiers, recipes …)
smf/routes/                   the HTTP API: one *_routes.py module per area, wired up in __init__.py
js/                           frontend (ComfyUI extension UI)
example_workflows/            workflows ComfyUI lists under Templates → comfyui-model-librarian (made by tools/example_workflows.py)
tests/                        test suites (fake ComfyUI installs, local HTTP servers, no network)
tools/install.py              installs/updates the extension into local ComfyUI installs
tools/make-icon.py            draws the logo (docs/images/icon.png, js/assets/logo-64.png)
tools/example_workflows.py    builds example_workflows/ (the Templates browser's workflows) and their thumbnails
tools/readme_media/           rebuilds the README screenshots and GIFs (also the UI smoke test's driver)
docs/                         this file, the guide (GUIDE.md), the README's and the guide's images
backups/                      copies of installs replaced by the installer, newest 5 per install (git-ignored)
```

`tests/`, `tools/`, `docs/` and the design notes (`DESIGN.md`, `PRODUCT.md`, `.impeccable/`) are excluded from the registry package (`.comfyignore`).

## Install into your own ComfyUI installs

Change code here, never in an installed copy, then run:

```
python tools/install.py "<ComfyUI folder or custom_nodes folder>" [more targets…]
```

The installer copies only the extension files and records a SHA256 manifest. If an installed copy was edited in place since, it stops and lists the changes instead of overwriting them (copy the fixes here first, or pass `--force`; the old copy is backed up to `backups/` either way). An install under the old folder name (`comfyui-sm-model-fetcher`) is retired the same way. `--dry-run` shows what would happen. Restart ComfyUI afterwards.

## Tests

Needs a Python with aiohttp and PyYAML (any ComfyUI venv) and Node 20+:

```
<ComfyUI venv>/Scripts/python.exe tests/run_all.py
```

The run keeps to the repository: the suites' throwaway folders go into `tests/out/run/` (ignored by git), their temp, app-data and home folders point there, and `CIVITAI_API_KEY`, `HF_TOKEN` and `SMF_ALLOWED_HOSTS` are taken out of their environment, so a real key never reaches a test. A suite that hasn't ended after 15 minutes (`SMF_TEST_TIMEOUT`, in seconds; the browser test gets twice that) counts as failed. The last line is `ALL SUITES PASSED`, followed by the suites that were skipped, if any: the browser test without Edge or with `SMF_SKIP_UI` set, the JavaScript suites without Node (on GitHub a missing Node fails the run).

| Suite | Covers |
|---|---|
| `test_shared.py` | shared data folder (also asked for by several threads at once), migration, cross-process locking, hash cache, LoRA Manager name matching |
| `test_fixes.py` | cm-info merge, sidecar ownership, operation lock, not-found expiry, rate-limit retry |
| `test_bridge.py` | LoRA Manager ↔ Stability Matrix metadata sync: only empty fields are filled (LoRA Manager's placeholders count as empty), tags are added and never removed, a file that can't be read is never replaced |
| `test_workflows.py` | saved-workflow repair, embedding model sources (through the HTTP route), the all-workflows health check (widget names from node inputs, subgraphs, LoRA Manager, node-provided models) |
| `test_versionswap.py` | another version of a model in the saved workflows (`smf/versionswap.py`): plain, rgthree, LoRA Manager and subgraph loaders, what is left alone, download links, layout, backups written first, undo, a file saved since, stopped halfway |
| `test_hfmeta.py` | HuggingFace details: repo links from the registry, license/tags/model card parsing and clean-up, caching, the Fetch metadata pass, the details route |
| `test_updates.py` | update alerts: the once-a-day check off until it's turned on (saved settings that have it on keep it), newer same-base, same-variant CivitAI versions, caching, dismissals, kept older copies, the candidate route; a check that nothing answered stops after five models, says why and isn't recorded as today's |
| `test_dedupe_usage.py` | hard-link dedupe safety, unused-models report |
| `test_freeup.py` | Free up space (`smf/freeup.py`, `smf/recyclebin.py`): what is listed, one copy always stays, files that changed or were used since the list, names inside other texts (`smf/mentions.py`), one folder for two types, a bin that refuses or doesn't keep; a folder stands in for the Recycle Bin |
| `test_recipes.py` | recipe planning against mocked CivitAI |
| `test_recipe_parse.py` | image metadata (PNG/JPEG/WebP) from every supported generator, the `tests/fixtures/recipe1.json` cases, which sampler and prompts a ComfyUI graph is read from (two passes, switches, a positive that isn't in the file), node packs (Efficiency Nodes, Easy-Use, Impact Pack, WanVideoWrapper, Nunchaku, LoRA stacks), LoRA tags and their commas, malformed recipes through `normalize`, CivitAI items, planning, link analysis, recipe store, analyze and plan routes |
| `test_downloads_vram.py` | UNet relocation, download persistence/retry, partial cleanup, pasted links, VRAM advice |
| `test_download_safety.py` | where a download may land: model folders and model file types only, never `custom_nodes`, `..` or a folder a workflow made up (the functions, the routes, Retry, the extension's routes); an API key inside a pasted CivitAI link (`?token=`) used for that download and kept nowhere, and taken out of what older versions saved |
| `test_tiering.py` | SSD/HDD tiers: usage tracking, suggestions, the free-space goal, verified archive/restore, restore after use, in-use cleanup (a listed archive copy is removed only while the same file is on the SSD), undo, Undo between drives, no room on the SSD, back to the folder it came from, an archive drive plugged in after start |
| `test_fastcache.py` | the fast drive: verified copies, ComfyUI loading from them while Model Librarian keeps to the originals, the free-space floor, taking copies off, a copy that may be the only one left (original changed or gone) kept until told, an original moved or its drive unplugged, a copy still open, the mmproj beside a GGUF text encoder, the routes |
| `test_no_loss.py` | the only file of its kind is still there afterwards: folders that became links to each other (Undo, storage tiers, duplicates), a model trained again under its name, wrong hashes an older version left, what's copied beside a model, Copy over a kept copy, a download whose name was taken, moves between drives that arrive damaged or whose source changes meanwhile, Cancel at the end of a download, a picture archive that can't be read or whose pictures are away, LoRA Manager's notes |
| `test_waits.py` | a slow drive doesn't hold up ComfyUI's own thread (every route that looks at files is called with slowed-down answers while a clock ticks), one reading of the registry for all models, two models of one name moved together, Retry keeps the numbers a download had, room shared by downloads, copies cut short, offline in words |
| `test_retry.mjs` | after a Retry the workflow is pointed at the file, unless the loader names something else by then or another workflow is open; "Get what's missing" searches once, ticks only exact matches, says when the drive has no room, and uses a file you have only when its SHA256 is the one asked for |
| `test_getmissing.mjs` | which match counts as the very file (`judge`), what each line of the sheet would do (`line`), and the sums and room per drive (`sum`) |
| `test_getmissing_sheet.mjs` | the sheet of "Get what's missing" on a stand-in page: what you picked, typed and unticked stays, another workflow isn't changed, focus, a window closed during the search |
| `test_desktop.py` | ComfyUI Desktop folder-key handling |
| `test_video.py` | recipes from videos written like ComfyUI does (Save Video MP4, Video Helper Suite comment, WebM tags, animated WebP), streamed uploads |
| `test_notes.py` | your ratings, notes and tags; use counts; the Library routes |
| `test_characters.py` | the shared character list (`smf/charstore.py`): an import checked and capped, an outfit added to a character you have, a separate copy, pictures, the merge into the shared folder, the extension's character routes |
| `test_character_node.py` | Character Select: the prompt (escaping, parts and tags left out, before / after), finding the character, its outfit, its LoRA through a faked LoraLoader with its trigger words, a rerun after an edit, the picker's route |
| `test_character_picker.mjs` | Character Select's picker without a browser: the tags shown, turning one off, the outfit a character starts with, searching |
| `test_routes.py` | every API route registered once; the route package doesn't shadow the data modules |
| `test_ui.py` | UI smoke test: every README walkthrough runs against the real frontend in headless Edge, and a tab whose answer comes late doesn't draw over the tab you moved to (skipped without Edge) |
| `test_civarchive.py` | CivArchive fallback (only when CivitAI has nothing), nothing asked while it's turned off in Settings (the lookups and both routes), removed models, Share's download list, leftover downloads and cut-short models |
| `test_links.py` | recipe models you have under another name: name / similar-name matching, links made by hand, pasted links |
| `test_history.py` | storage history samples, daily moves, version comparison |
| `test_thumbs.py` | small WebP thumbnails of large previews for the Library cards |
| `test_desktop_root.py` | the shared models folder without Stability Matrix: Comfy Desktop's default folder, missing SM-named folders skipped, a folder set by hand |
| `test_archive.py` | Archive: prompt families and diffs, report / CSV / recipes / workflows, WebP thumbnails carrying their workflow, incremental re-runs, no archive started without a folder (synthetic images only) |
| `test_example_workflows.py` | `example_workflows/` matches its generator, every link holds at both ends, the Model Librarian nodes' saved values fit their inputs, model loaders carry HuggingFace links with a SHA256, each has a thumbnail, and the installer ships them |
| `test_install_backups.py` | `tools/install.py` keeps the newest backups of each install and leaves other folders in `backups/` alone |
| `test_lm.mjs` | LoRA Manager widget parsing (frontend) |
| `test_storehist.mjs` | storage history chart data (frontend) |
| `test_fast.mjs` | the fast drive: what a workflow's scan offers to copy, and a finished job's notice (frontend) |
| `test_share.mjs` | model links written into a saved copy of a workflow, none with an API key in it; Find source's sentence for the sources it couldn't ask (frontend) |
| `test_libview.mjs` | Library filters and sorting; which models fit the open workflow (`js/lib/family.js`); what Fetch metadata and Check for updates say when lookups failed (frontend) |
| `test_fill_subgraph.mjs` | filling a workflow with subgraphs, wired settings and switches (`js/lib/source.js`), as in ComfyUI's own templates; a recipe's own workflow with the names of your files (`js/lib/yours.js`) |
| `test_recipe_apply.mjs` | filling a workflow with a recipe (adding LoRA loaders), building a txt2img graph, LoRA Manager mirror metadata |
| `test_compat.mjs` | the Impact Pack safety nets (`js/lib/compat.js`): node ids given to `connect`, longer stack traces while a workflow loads, installed once, other extensions' wrappers kept (frontend) |
| `test_guard.py` | who the routes answer (`smf/guard.py`): ComfyUI's own page under any address it is opened by, the extension (Cancel and Retry with no body included), the Gallery and programs on this PC; not a page of another website, a name re-pointed at this PC, or a body that isn't JSON; the extension's requests under a public name with the headers measured from the real extension (answered over https, its GETs over plain http only once the name is added); every route registered behind the guard |
| `test_route_calls.py` | every route called once with an empty request: no unhandled error, no waiting on the network, no saved key in an answer, no model file touched |
| `test_data_files.py` | a data file that can't be read is put aside and its copy from before the last change used (never overwritten), a BOM, the write on the disk before the rename, the fast drive's list, the key cleanup reaching `.bak`; lists, recipes and character pictures following the data folder when it changes, an old folder that can't be reached brought along later |
| `test_settings.py` | the VRAM the advice uses (typed, the GPU's, or a guess; settings saved by older versions), what a Save answers for a Models folder that isn't there, why the data stays with one install, keys from environment variables, a removed key gone from every file, numbers that aren't numbers, the other addresses for the guard, a settings file that can't be read |
| `test_settings_tab.mjs` | the Settings tab drawn without a browser: the blank VRAM field, Remove asking first and redrawing only its row, the warning in place of "Settings saved", the reasons shown, the notices (frontend) |
| `test_ext.py` | the Chrome extension's routes: hello, a CivitAI version's file planned into the right folder and downloaded (SHA256-verified), nothing downloaded twice, library lookups |
| `test_runs.py` | recipes from what a run made (`smf/runs.py`): ComfyUI's run history, image paths kept inside its folders, a recipe from the image's data or from the run itself, a kept full-size copy |
| `test_descriptions.py` | CivitAI descriptions: saved in `.cm-info.json`, read from any tool's sidecar, synced with LoRA Manager, shown as plain text |
| `test_gallery_node.py` | the Gallery Info node: its entry, the caps, the folder pattern, how it reaches the saved file; the Gallery's "Open in ComfyUI" route |
| `test_gallery_link.py` | where the models are, for the Gallery (`smf/gallery_link.py`): every folder of a type once, the archive connected and away, several ComfyUIs on one data folder, a damaged or read-only `folders.json`, who is answered; the Gallery's counts (`gallery_use.json`): read as they are, odd entries left out |
| `test_junction_names.py` | Stability Matrix's folder names left as junctions to ComfyUI-named folders: downloads go to the real folder |
| `test_fit.mjs` | "does it fit my GPU" (`js/lib/fit.js`), and that the file is byte for byte the extension's `lib/fit.js` (skipped when the extension's repo isn't beside this one) |
| `test_tidy.mjs` | Arrange → Tidy in place on crowded sample graphs (frontend) |
| `test_reorganize.mjs` | Arrange → Rebuild from connections: a layered layout (frontend) |
| `test_triggers.mjs` | trigger words: finding the positive prompt, checking and adding words (frontend) |
| `test_uselora.mjs` | "Use in this workflow" (`js/lib/uselora.js`): where a LoRA is wired in (plain, model only, split wires, two models, subgraphs), LoRA Manager's and rgthree's lists, what is refused before anything changes, one undo step |
| `test_useversion.mjs` | the window for "Use the new version in my workflows" (`js/lib/useversion.js`): workflows open in a tab, other versions you have, its sentences |
| `test_freeup_ui.mjs` | the Free up space list (`js/lib/freeup.js`): what is ticked to begin with, its questions and results |
| `test_compare.mjs` | Compare a LoRA's strengths: copies of everything after the LoRA, one per strength (frontend) |
| `test_organize.py` | Organize, Undo and duplicates: the plan, moves with sidecars, refusals, an Undo that can't finish keeps the run, the history written before the first move, ComfyUI closed mid-run and mid-copy, moves between drives (stand-in, verified copy), duplicate requests the server refuses, the keeper, the two routes |
| `test_organize.mjs` | the Duplicates selection and keeper, the Undo question and notice, the Storage tab's background notices (frontend) |
| `test_download_resume.py` | a partial download is continued only while it is still the same file (If-Range, Content-Range, 416, the final size), redirects to plain http or private addresses are refused, a workflow's SHA256 goes with its link (local stand-ins only) |
| `test_fetch_rules.py` | preview pictures under the recipe-picture rule; image-archive Undo and index rows that stay inside the folder and its destination; network paths never touched unasked; absolute LoRA paths only inside LoRA folders |
| `test_imagemeta_limit.py` | PNG text chunks are unpacked up to the limit and dropped beyond it (made-up pictures only) |
| `test_lookups.py` | a lookup that failed isn't a "not found": Fetch metadata stops when nothing answers and counts failures apart, nothing recorded as missing, Find source names the sources it couldn't ask, ComfyUI-Manager's list not kept empty, the reasons in words |

## Who the routes answer (`smf/guard.py`)

Every `/sm-fetcher` route is registered through `guard.Guarded` (`smf/routes/__init__.py`), so none can be added without it. `guard.refusal` answers 403 or 415 unless the request passes three rules:

- **The address is this ComfyUI's.** The `Host` header names an IP address, `localhost`, a name without a dot, a name that exists only on a local network (`.local`, `.lan`, `.home.arpa`, `.internal` …) or on Tailscale (`.ts.net`), or a name the user added (**Settings → Other addresses for this ComfyUI**, the `allowed_hosts` setting, kept per install; or the `SMF_ALLOWED_HOSTS` environment variable, comma separated, for an install whose panel can't be reached to add one). Any other name passes only with `Sec-Fetch-Site: same-origin`. A browser sends that header only over https (or to this PC by its own names) and a page can't set it, while a page whose own name was re-pointed at this PC (DNS rebinding) can only reach ComfyUI over plain http, so it comes without it. That is how ComfyUI behind an https tunnel or proxy (a cloud rental, a Cloudflare tunnel, a domain with a certificate) works with nothing to set up. A request with a `chrome-extension://` Origin passes under any name too (only the browser writes that header, and an extension reaches any address it likes anyway). The extension's GETs carry no Origin, though: over https they come with `Sec-Fetch-Site: none`, which no page's script can produce and which is never sent to a re-pointed name over plain http either, so `none` with no Origin passes as well. What still needs its name added: ComfyUI opened over plain http by a public name (its own page, and the extension's GETs, which look exactly like a re-pointed page's there), and a program that calls it by one. The answer and ComfyUI's log say so.
- **It doesn't come from another site's page.** No `Origin` (a program, the Gallery, the extension on this PC, which removes it), ComfyUI's own page (`Sec-Fetch-Site: same-origin`, or an `Origin` with the same host and port as `Host`), a `chrome-extension://` origin (the extension, on a ComfyUI on another PC), or a page under a name the user added. A request the browser marks `cross-site` or `same-site` (a page on another port of this PC) is refused, a plain GET included.
- **A body is JSON** (`Content-Type: application/json`), which a page can't send to another site without asking first. A form upload passes only on the routes in `guard.UPLOADS` (`/recipe/analyze`). A request with no body passes this rule: the extension's Cancel and Retry (0.10.0 to 0.10.4) send none, and the first two rules cover it.

A new route that takes an upload goes into `guard.UPLOADS`; a client that posts sends JSON. Tests: `tests/test_guard.py` (the header sets a browser, the extension, the Gallery and a script send in each situation; not a real browser).

## Slow drives and ComfyUI's own thread

Every route and background job shares one thread with ComfyUI's page, queue and previews. A drive that sleeps, or a network share that is away, can take many seconds over one `os.path.isfile`, so nothing in an `async def` looks at files, reads or writes a data file, or waits for a data file's lock by itself: routes hand that to `off(...)` (`smf/routes/common.py`, eight threads of our own), background jobs to `asyncio.to_thread`. At start-up `tiering._there` gives the archive drive eight seconds; without an answer it counts as not there yet, and `catch_up` registers its folders once it is.

## Routes for the Chrome extension

The Model Librarian Chrome extension (a separate repo, `EY4O/Chrome-Model-librarian`) uses `smf/ext.py` through `smf/routes/ext_routes.py`:

| Route | Does |
|---|---|
| `GET /sm-fetcher/ext/hello` | Who's there: app name, version, models folder, free space, whether a CivitAI key is set, and (1.12.0+) `system`: the GPU, its VRAM and budget, the quantized formats this ComfyUI runs at full speed (`comfy.model_management.supports_*_compute`), the formats it loads (`comfy.quant_ops.QUANT_ALGOS`) and the GGUF / Nunchaku loaders |
| `POST /sm-fetcher/ext/lookup` | `{version_ids, hashes, model_ids}` -> `have` / `downloading` / `missing` for each; model ids (card badges) -> `have` / `update` / `missing` |
| `POST /sm-fetcher/ext/download` | `{version_id, file_id?, dry_run?}` -> planned like Recipes downloads (type folder, base-model subfolder), started with the downloader; never twice |
| `POST /sm-fetcher/ext/companions` | `{base_model, file_name}` -> the text encoders, VAE and CLIP vision a diffusion model needs (`smf/companions.py`: from ComfyUI's installed workflow templates, matched by base family and model file name), each with `have` / `alt` from the inventory |
| `POST /sm-fetcher/ext/companion-download` | `{base_model, file_name, name}` -> downloads one of those from the template's link (SHA256 from HuggingFace); anything not on the list is refused |
| `GET /sm-fetcher/ext/jobs?ids=` | Those downloads' progress |
| `GET /sm-fetcher/ext/model?id=` | A CivitAI model's versions and files, slimmed (the Library's "find a better fit"); `&raw=1`: CivitAI's whole answer, asked with your key (the extension's fallback when CivitAI's public API won't show a model) |
| `POST /sm-fetcher/ext/civarchive` | `{sha256}` -> yours, or CivArchive's live copies planned into the right folder (other hosts as links). 409 with `{error}` when asking CivArchive is turned off in Settings (1.30.2+; a file you have is still answered). The extension (0.10.4+) reads a 409 here as only that and stops retrying, so the route must not answer 409 for anything else |
| `POST /sm-fetcher/ext/download-url` | `{url, folder, dry_run?}` -> a HuggingFace file page into the folder picked (SHA256 from the repo). A same-named file in the folder is compared by size and SHA256 (read then and there up to 1 GB): the same one is `have`, a different one at that very place is a 400 with `{error}`, and where it can't tell the answer is `have` with `by_name: true` (1.30.12+). `ext/download` does the same. Both also answer 400 while a different file of that name is on its way to the same place |
| `GET /sm-fetcher/ext/characters` | Your characters (1.24.0+): `{characters: [{id, name, series, tag, outfits, has_image}]}`, so **+ Character** knows the ones you have |
| `POST /sm-fetcher/ext/characters` | `{character, picture?}` -> `{character, created}`: one character from a booru post filed into `characters.json` (JSON only) |
| `GET /sm-fetcher/characters/{id}/picture` | A character's picture |
| `GET /sm-fetcher/characters` | Every character, whole, for Character Select's picker (1.25.0+) |
| `POST /sm-fetcher/characters/{id}/lora` | `{name, trigger?}` -> `{character}`: the LoRA Character Select loads for it (a name ComfyUI's loaders take, `/` or `\`; empty: none), its trigger words from the LoRA's metadata unless given (1.26.0+; JSON only) |
| `GET /sm-fetcher/characters/loras` | The LoRAs ComfyUI has, for linking one |

Image and post pages use the Recipes routes (`/recipe/analyze`, `/recipes`) and `/download`.

The extension needs Model Librarian 1.15.2 or newer (`MIN_ML` in its `lib/comfy.js`); raise `MIN_ML` there if these routes change incompatibly. Tests: `tests/test_ext.py` (CivitAI faked).

## The fast drive (`smf/fastcache.py`)

Copies of the models a workflow uses, in a folder on a fast drive (`fast_dir` in the settings; `fast_keep_free_gb` is the free space copying stops short of). It's a cache: the originals are only ever read.

- **Not a model folder.** `misplaced()` refuses a folder in, around or the same as one models are listed from, by the paths as written and by where they really lead (links). The folder isn't registered with ComfyUI, so nothing is listed twice and no download lands in it. `install()` wraps `folder_paths.get_full_path` instead (`get_full_path_or_raise` goes through it): ComfyUI finds the file as usual, and when that file has a current copy the copy's path is returned (`fast_path`). Any error returns ComfyUI's own answer. A loader that resolves paths another way (LoRA Manager's) loads the original. `misplaced()` refuses a folder that is a model folder, is inside one, or has one inside it (`_model_folders()`: `folder_paths.models_dir`, every folder of every type, the shared models folder, the archive): a copy there would be found by ComfyUI itself, which never asks whether its original is still the same file.
- **Model Librarian wants the originals** (sidecars, hashes, moves), so its own lookups go through `paths.full_path`, which turns a copy's path back into its original's (`fastcache.original`). Use that, not `folder_paths.get_full_path`, in new code.
- **The list** is `<fast_dir>/fast-drive.json`: key `<ComfyUI folder>/<name>` (the copy is at that path under the folder) -> the original's path, size, modified time and SHA256, and the files copied beside it (`extras`: what `companions()` finds, today the `mmproj` ComfyUI-GGUF pairs with a text encoder by folder). It's rewritten under its lock file, and only files it lists are ever replaced or deleted: `_add_one` refuses when a file that isn't listed (`_listed`) is at the copy's path or at a companion's, and `_copy_verified` replaces a file only when told it's listed. The list may not be this ComfyUI's own, so it's believed only where it stays inside the folder: `_entries` leaves out keys `_key_for` wouldn't make (`_safe_key`), originals without a full path and `extras` that aren't bare file names; nothing is copied or deleted through a link that leads out of the folder (`_within`); Put back writes only under a model folder.
- **Current** means the copy is there with the entry's size and the original still has the entry's size and modified time (`_current`); nothing is hashed at load time.
- **States** (`_state`): `ok`; `moved` (the same SHA256 is elsewhere in the library, by the hash cache: the copy is deleted by `sweep`, once `_may_go` has a SHA256 read from that very file); `stale` (the original is another file now) and `orphan` (it's gone): `LONE`, kept until a request says `lone: "delete"` or, for an orphan, `"put_back"`; `offline` (the original's folder isn't reachable: nothing is done, unless a request says `lone: "delete"`); `removing` (ComfyUI had the copy open: no longer loaded, deleted by a later `sweep`; an entry marked `removing` has this state only while it would be `ok` or `moved`, so if the original goes or changes while the copy waits, it's `orphan`, `stale` or `offline` and kept); `gone`. `sweep` runs at startup and with every status request (there with `read=False`: it doesn't read a whole model while somebody waits). What was copied beside a model (`extras`) counts too: `_extras_state` makes the entry `orphan` or `stale` when one of those would be lost. Keep the rule: a copy is deleted unasked only when the same bytes are provably somewhere else. Before "there's another copy" is a reason to delete anything, here or elsewhere, ask `paths.one_file` (two names of one file, through a link, are one copy) and compare their SHA256 as `hashing.sure` or `cached_strict` give it: only a hash read from that very file counts (an entry's `read` is the file's modified time when it was read; versions before 1.30.10 left hashes on files that had been written over, and those have no `read`). `hashing.cached` is for showing and looking up, never for deleting. Reading can take minutes, so look again right before the delete, under `busy` when the file is in the library (`tiering.retry_cleanup`).
- **Routes** (`smf/routes/fast_routes.py`): `GET /fast/status`, `POST /fast/add` `{models: [{folder, name}]}`, `POST /fast/remove` `{keys, lone?}`, `POST /fast/cancel`, `GET /fast/job`. `/scan` marks each item `fast: "on" | "can" | "kept"` and returns `fast: {dir, connected, job}`. Frontend: `js/lib/fast.js` (the Workflow tab's button, the Storage tab's section).

Tests: `tests/test_fastcache.py` (two folders stand in for the two drives, through the `_device` seam), `tests/test_fast.mjs`. Loading through the wrapper is tested against a stand-in `folder_paths`, not a running ComfyUI.

## For the Gallery: where the models are (`folders.json`)

`smf/gallery_link.py` writes `folders.json` in the data folder at start-up, after Settings are saved and when the archive drive comes back, only when something changed, and `GET /sm-fetcher/gallery/where` answers the same to programs on this PC (a loopback address, no proxy headers: it holds full paths): `{v: 1, ml, at, data_dir, folders: {checkpoints, diffusion_models, loras}, archive: {the same}, installs}`. Several ComfyUIs can share the data folder, so each keeps its own part under `installs` and `folders` / `archive` are all of them together. An archive that is away stays listed; one that is connected lists only the folders it has. The fast drive's copies are left out.

The other way, the Gallery leaves `gallery_use.json` there: `{v: 1, at, gallery, models: {lora: {"<file name, no folder or ending, lower case>": {n, last, s: [[strength, pictures, average rating or null], ...]}}, checkpoint: {...}}}` (`checkpoint` has the diffusion models too). `gallery_link.pictures()` reads it for the Library, the Storage plan and `/ext/lookup` (`"pictures": {n, last, s}`); the file is never repaired or moved, being the Gallery's.

## Characters (`characters.json`)

One character list for the suite, in the shared data folder: `characters.json`, each character's picture in `characters/<id>.webp`. `smf/charstore.py` holds its format, checks what the Chrome extension sends and merges an import (a character you have, by its booru tag, gets the post as another outfit and any appearance tags it lacked; `mode: "new"` makes a separate one). Model Librarian Gallery has the same file as `mlgallery/charstore.py` and writes the list too (characters the extension left for it while ComfyUI was off), under the same lock file (`characters.json.lock`): keep the two copies identical (the Gallery's tests compare them). `smf/characters.py` reads and writes it here. Tests: `tests/test_characters.py`.

Each character records when each part changed (`changed`, `charstore.PARTS`), and the list remembers deletions (`deleted`): the Gallery (1.16.0+) keeps its own characters in step with the list both ways, each part from the side that changed it last (`charstore.merge_parts`), and a character deleted on one side is deleted on the other.

**Character Select** (`smf/character_node.py`, node `MLCharacterSelect`) reads it at run time: the character by `character_id`, else by name, else by tag (`resolve`), the prompt built by `build` (brackets escaped; a LoRA's trigger words kept as trained), its LoRA through ComfyUI's own `LoraLoader`; `IS_CHANGED` is the character itself, so an edit reruns it, and `VALIDATE_INPUTS` stops a run whose character is gone. `random_character` / `random_outfit` draw from `seed` (`pick`). A LoRA is linked with `characters.set_lora` (the node's LoRA row, the Library's 👤 / **Use for character…**, the Chrome extension's CivitAI panel, the Gallery's Prompt card). Its face on the canvas is `js/lib/characters.js` (a DOM widget: the picker, the outfit, the tags clicked off into the hidden `off_tags`; the pure parts tested in `tests/test_character_picker.mjs`), fed by `GET /sm-fetcher/characters` (`smf/routes/characters_routes.py`). Tests: `tests/test_character_node.py`.

## Example workflows

`example_workflows/` holds the workflows ComfyUI's **Templates** browser lists under the pack's folder name (`/api/workflow_templates`), each with a `.jpg` thumbnail of the same name. They're made by `tools/example_workflows.py`, not saved from the editor, so a change to a node's inputs is one edit there:

```
<ComfyUI venv>/Scripts/python.exe tools/example_workflows.py                          # rewrite every .json
<ComfyUI venv>/Scripts/python.exe tools/example_workflows.py --thumb "Character Portrait" render.png
```

The model loaders carry their download links (`properties.models`, with SHA256), so the missing-model notice fetches them on a fresh install. Thumbnails are renders of the workflow itself, made in a sandbox ComfyUI with a character list of its own: run the test package on a spare port with `--user-directory`, `--output-directory` and `--input-directory` in a scratch folder and `{"share_data": false}` in `<user directory>/sm_model_fetcher/config.json`, add characters with `POST /sm-fetcher/ext/characters`, open each template, pick a character and run it. `--thumb` makes a 512 px JPEG with no metadata. Keep `<…>` out of the notes: the Markdown note reads it as HTML and drops it. Tests: `tests/test_example_workflows.py`.

## The logo

`docs/images/icon.png` (README header and Registry listing) and `js/assets/logo-64.png` (window header and toolbar button) are drawn by a script rather than edited by hand:

```
python tools/make-icon.py
```

It needs Pillow and NumPy, and shares Prompto's holographic gradient, orb and tile so the two tools match. Change the drawing there and rerun it; both files are rewritten.

## README screenshots and GIFs

`tools/readme_media/` runs the real UI (`js/`) against a scripted fake backend (`ext/scripts/api.js`) with abstract sample previews, drives headless Edge through each walkthrough and writes the PNGs and GIFs to `docs/images/`:

```
<ComfyUI venv>/Scripts/python.exe tools/readme_media/make_media.py                  # everything
<ComfyUI venv>/Scripts/python.exe tools/readme_media/make_media.py recipe updates   # some scenes
```

Scenes: `workflow`, `health`, `recipe`, `updates`, `stills`, `more`, `archive`, `fast` (the fast drive: `index.html?fast=1` has the fake scan offer it). Add `--backdrop http://127.0.0.1:8188/` to recapture the ComfyUI page shown behind the window. The pictures in `docs/images/` now were made at twice the size with the website's sample pictures and cropped to the window (except the two fast drive ones); a run of this tool replaces them with the plainer 1280 px ones, so use `--out <folder>` unless you mean to. When the UI changes, update the fake backend so the scenes still run; `sheet.py <gif> <png>` makes a contact sheet for checking a GIF.

## Tidy and Re-organize screenshots

`tools/readme_media/layout_capture.py [--url http://127.0.0.1:8199] [--mode tidy|reorganize|both]` loads sample workflows into a running test ComfyUI's real frontend (in its own headless Edge) and checks each result: for Tidy no overlaps, groups kept, the pinned node untouched, undo and a second Tidy changing nothing; for Re-organize also the preview moving nothing (Cancel and Esc), every wire running left to right after Apply, Ctrl+Z, and a selection moving only those nodes. It writes `docs/images/tidy-before.png` / `tidy-after.png`, `reorganize-before.png` / `reorganize-after.png` and `reorganize-preview.png`, turning wires and full-detail rendering on for the shots and restoring those settings after. The layout logic is pure and tested without a browser: `js/lib/tidy.js` (`tests/test_tidy.mjs`) and `js/lib/reorganize.js` (`tests/test_reorganize.mjs`); `js/lib/tidyComfy.js` reads and writes the canvas. Trigger words and strength comparisons are pure too: `js/lib/triggers.js` (`tests/test_triggers.mjs`) and `js/lib/compare.js` (`tests/test_compare.mjs`); `js/lib/compareComfy.js` opens a comparison, through `loadInNewTab`, which opens a blank tab before loading so ComfyUI's loader can never leave the open workflow holding the new graph.

## Publishing to the Comfy Registry

`.github/workflows/publish.yml` publishes when a push to `main` changes the `version` in `pyproject.toml` (another edit to that file publishes nothing), or when it is run by hand from the Actions tab. Either way it runs the test workflow first (`tests.yml`, on Python 3.10, 3.12 and 3.13) and publishes only when that passes. The Linux job in `tests.yml` is shown but doesn't stop a release yet. To release:

1. Run `tests/run_all.py` here, browser test included: GitHub doesn't run that one.
2. Bump `version` in `pyproject.toml`.
3. Commit and push to `main`. Everything else on `main` goes out with it.

On such a push the tests run twice, once on their own and once as the gate for publishing.

One-time setup:

- `[tool.comfy] PublisherId` in `pyproject.toml` must match your publisher on [registry.comfy.org](https://registry.comfy.org).
- Add the publisher's API key as a repository secret named `REGISTRY_ACCESS_TOKEN` (Settings → Secrets and variables → Actions). Without it the workflow skips publishing with a notice.
