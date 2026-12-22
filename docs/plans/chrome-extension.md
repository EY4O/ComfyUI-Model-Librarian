# Brief: Model Librarian for Chrome

*Status: built and published. Drafted 2026-10-16, built from 2026-10-20 in its own repo, [EY4O/Chrome-Model-librarian](https://github.com/EY4O/Chrome-Model-librarian), and on the [Chrome Web Store](https://chromewebstore.google.com/detail/model-librarian/dnopofnpaeindcbbgfhfjkbnjmmjjkcc) since late October 2026. All four phases shipped. This page keeps the brief and says how it turned out: what was built, what changed, what was left out and what was added. Last checked against the extension on 2026-12-22.*

*For how each feature works today, read the extension's [README](https://github.com/EY4O/Chrome-Model-librarian#readme). The routes it uses in Model Librarian are listed in [DEVELOPMENT.md](../DEVELOPMENT.md#routes-for-the-chrome-extension).*

## Why

Stability Matrix's Chrome extension (about 10K users) puts **Download with Stability Matrix** on CivitAI model pages and hands the download to the desktop app via a deep link. It was the one thing keeping Stability Matrix in the loop once Model Librarian downloaded, sorted, verified and tracked models inside ComfyUI. The Model Librarian extension replaces it and uses what Model Librarian knows about your library.

## Goal

One click on CivitAI (or HuggingFace, or CivArchive) downloads the exact file into the right ComfyUI folder, sorted by base model and SHA256-verified, with preview and metadata, and every model page tells you whether you already have it.

## What was planned, and how it turned out

Versions are the extension's unless they say Model Librarian.

| Planned | Outcome |
|---|---|
| A download button on CivitAI model pages (civitai.com, .red, .green), per version and per file | Built (0.1.0): the **Download with Model Librarian** panel |
| The right folder for the type and base model, SHA256 check, resume, metadata and preview | Built (0.1.0): Model Librarian does the download, the way its Recipes tab does |
| Download progress in the popup | Built (0.1.0). **Cancel** and **Retry** act in Model Librarian since 0.5.0 |
| A queue that waits while ComfyUI is closed | Built (0.1.0) |
| A pairing code from Model Librarian's Settings | Dropped: see **No pairing** below |
| Badges on model pages and cards: you have this, newer version, removed from CivitAI | **✓ Have** and **↑ Get update** built (0.4.0); one click on the badge gets the update since 0.5.0. No badge for *removed from CivitAI* |
| *Get all models* on an image or post, saved as a recipe, sent to Prompto | Built (0.4.0). Model Librarian reads the image, with the reader its Recipes tab uses |
| HuggingFace file pages, with license and gating | Built (0.4.0), without the license or the gating |
| CivArchive pages | Built (0.4.0) |
| Several ComfyUIs, one of them on another PC | Built (0.4.0) |
| Notifications | Built (0.4.0) |
| Download a CivitAI collection | Built (0.4.0); it runs in the background since 0.5.0 |
| Save for later: bookmark a model into Model Librarian | Built (0.4.0) as a starred list kept in the extension, not in Model Librarian |
| Storage-aware: warn when the SSD is below the free-space goal and offer the storage tiers | Not built. The popup shows the free space in the models folder |
| Keys stay in Model Librarian | Built. A model CivitAI only shows to signed-in users is looked up through Model Librarian, with your key (0.5.0, Model Librarian 1.21.0) |

## Added along the way

None of this was in the brief.

- **Best file for your PC** (0.2.0, Model Librarian 1.12.0): every file rated against the GPU, its VRAM and the formats this ComfyUI runs at full speed.
- **Text encoders and VAE** (0.3.0, Model Librarian 1.13.0): what a diffusion model also needs, from ComfyUI's workflow templates, marked when you have them.
- **Paid and early access** (0.4.1 and 0.4.2, Model Librarian 1.15.2): named on the model page, with a button that starts the download by itself on the day the version is free.
- **Get update**, and **Download with Model Librarian** on a right-click of any CivitAI model link (0.5.0).
- **Pictures for Model Librarian Gallery** (0.6.0): a **Save** button on Pixiv, X, DeviantArt, the boorus and Pawchive, and a right-click on any picture. Each is saved into `Downloads\Model Librarian Gallery` with a note of its page, artist and tags, for the Gallery to file.
- **Characters from the boorus** (0.7.0 to 0.9.0, Model Librarian 1.24.0 to 1.27.0): **+ Character** on Danbooru, Gelbooru, Safebooru and e621 files a character into Model Librarian's character list, the one Character Select and the Gallery use. A LoRA you have can be linked to a character from its CivitAI page.
- **Save for the Gallery** (0.10.0): on a CivitAI image page with ComfyUI closed, the image's link is left for Model Librarian Gallery, which saves its recipe.
- **The Chrome Web Store.** The brief said unpacked first, and for a while the store wasn't planned at all.

## How it fits together

```
CivitAI / HuggingFace / CivArchive page ── content script (panel, badges)
            │
     extension service worker (queue, which ComfyUI, progress)
            │
   direct HTTP to ComfyUI   (fallback: the request runs inside an open ComfyUI tab)
            │
   Model Librarian routes in ComfyUI → its downloader, Organize's folders, the update check, CivArchive

Pixiv / X / DeviantArt / booru page ── content script (Save, + Character)
            │
     extension service worker
            ├─ pictures → Downloads\Model Librarian Gallery → the Gallery's New downloads
            └─ characters → Model Librarian's character list
                            (ComfyUI closed: a file in that folder, for the Gallery to add)
```

- **Talking to ComfyUI:** ComfyUI refuses requests from another origin when it listens on 127.0.0.1 or localhost, unless it's started with `--enable-cors-header`. The brief planned to go through an open ComfyUI tab, as Prompto does. Instead the service worker talks to ComfyUI directly: a `declarativeNetRequest` rule drops the `Origin` header on the extension's own requests to 127.0.0.1 and localhost, so they pass with no tab open. Comfy Desktop needs that, since it has no browser tab. Running the request inside an open ComfyUI tab is the fallback. The extension does that by itself: Model Librarian ships no bridge script.
- **Finding ComfyUI:** ports 8188, 8000 (Comfy Desktop) and 8189 are tried without any setup. Another address, such as another PC over Tailscale, is set in the popup, and Chrome asks for permission to reach it.
- **No pairing:** the brief had a one-time code shown in Model Librarian's Settings. It was dropped in phase 1. ComfyUI's origin check already keeps websites out (unless ComfyUI is started with `--enable-cors-header`, which opens every route to them), and Model Librarian's other routes carry no token either, so one here would add a setup step without adding safety.
- **Model Librarian's routes:** `ext/hello`, `ext/lookup`, `ext/download` and `ext/jobs` as planned, then `ext/model`, `ext/companions`, `ext/companion-download`, `ext/civarchive`, `ext/download-url` and `ext/characters`, all under `/sm-fetcher`. Image and post pages use the Recipes routes. The table is in [DEVELOPMENT.md](../DEVELOPMENT.md#routes-for-the-chrome-extension).
- **Versions:** the extension needs Model Librarian 1.15.2 or newer and refuses an older one. Some features need more: 1.21.0 for models CivitAI only shows to signed-in users, 1.24.0 for characters, 1.26.0 to link a LoRA to a character, 1.27.0 to link a booru character to one of yours, and 1.30.2 (with the extension's 0.10.4) for a CivArchive page to say that CivArchive is turned off.
- **Reads CivitAI through its API, not its markup:** model and version ids come from addresses and CivitAI's API, so a redesign doesn't break it. The picture sites have no such guarantee: when a post can't be read, the picture is still saved, as the page shows it.

## Phases, as shipped

1. **Parity:** 0.1.0, 2026-10-20, with Model Librarian 1.11.0. Direct to ComfyUI instead of through a tab, and no pairing.
2. **Library-aware:** 0.4.0, 2026-10-20, with Model Librarian 1.15.0.
3. **More sources and targets:** 0.4.0.
4. **Bulk and extras:** 0.4.0 (collections, save for later, Send to Prompto), finished in 0.5.0 on 2026-10-22.

Outside the brief, 0.2.0 and 0.3.0 came between phases 1 and 2, and 0.6.0 to 0.10.0 (2026-10-25 to 2026-10-30) added the Gallery and character features. The store listing went up in that same week.

## Decisions, as they stand

- **A separate extension in its own repo**, started from Prompto's code: its CivitAI page handling (civitai.com, .red and .green), its way of running a request inside a ComfyUI tab (now the fallback), and later its character import from booru posts. The shared `recipe/1` helpers weren't needed: Model Librarian reads the image itself.
- **ComfyUI has to be running for downloads**, and a queue is enough. Clicks are stored in the extension (`chrome.storage`) and sent when a Model Librarian answers: every 30 seconds, when a ComfyUI tab finishes loading, and right after a click. No background helper app. Pictures and characters don't need ComfyUI at all: they reach Model Librarian Gallery through the Downloads folder.
- **Published on the Chrome Web Store.** A push to the extension's `main` that changes the version in `manifest.json` uploads that version and submits it for review. Loading it unpacked still works, and Edge installs it from the same store page.
- **The contract between the two repos** is the route table in DEVELOPMENT.md and `MIN_ML` in the extension's `lib/comfy.js`. A route that changes incompatibly means raising `MIN_ML`.

## Risks

- CivitAI page or API changes: lean on the API and keep the page code small.
- ComfyUI's origin rules may change: the request through an open ComfyUI tab doesn't depend on them.
- Paid and early-access versions are named before the download and can wait for the day they're free. A model that needs a login needs the CivitAI key in Model Librarian, and the extension says when no key is set.
- Every download starts from a click (no scraping), within CivitAI's API terms. A collection's downloads, and one waiting for its free day, start from the click that asked for them.
- The picture sites change their pages: a post that can't be read is saved as the page shows it, and the button says so.
