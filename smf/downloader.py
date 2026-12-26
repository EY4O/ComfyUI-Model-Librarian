"""Background download queue with resume, SHA256 verification and progress."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from urllib.parse import urljoin, urlparse

import aiohttp

from . import basemodel, config, hashing, hfmeta, net, paths, registry, smmeta, sources

log = logging.getLogger("Model Librarian")

PART = ".smf-part"
_STATE = "downloads.json"  # local to this install: these jobs run in this process
_ACTIVE = ("queued", "downloading", "verifying")
completed = 0  # downloads finished this session: "what's already here" lookups rebuild after one
_RETRYABLE = ("error", "cancelled", "interrupted")
_jobs: dict[str, dict] = {}
_restored = False
_restoring = threading.RLock()
_held = False  # another program has the saved list open
_tasks: dict[str, asyncio.Task] = {}
_sem: asyncio.Semaphore | None = None
_sem_size = 0
TEST_ALLOW_HTTP = False  # tests set it: their servers are plain http on 127.0.0.1


class DownloadError(Exception):
    pass


def _count_done() -> None:
    global completed
    completed += 1


def _semaphore() -> asyncio.Semaphore:
    global _sem, _sem_size
    n = int(config.load().get("max_concurrent", 2))
    if _sem is None or n != _sem_size:
        _sem, _sem_size = asyncio.Semaphore(n), n
    return _sem


def _state_path() -> str:
    return os.path.join(config.local_dir(), _STATE)


def _save() -> None:
    """Remember unfinished downloads so they survive a ComfyUI restart."""
    _restore()
    if not _restored:
        return  # what is saved there couldn't be read, so it isn't written over
    keep = [{k: v for k, v in j.items() if k != "speed"} for j in _jobs.values() if j["status"] != "done"]
    try:
        tmp = _state_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(keep[-100:], f)
        os.replace(tmp, _state_path())
    except OSError:
        pass


def _restore() -> None:
    with _restoring:  # (nobody saves the list while another thread is still reading it)
        _restore_once()


def _restore_once() -> None:
    global _restored, _held
    if _restored:
        return
    _restored = True
    saved = None
    for wait in (None,) if _held else (0.05, 0.2, None):  # (a sync program or antivirus may hold it for a moment)
        try:
            with open(_state_path(), "r", encoding="utf-8") as f:
                saved = json.load(f)
            break
        except FileNotFoundError:
            break
        except ValueError:  # damaged: put aside, not written over
            try:
                os.replace(_state_path(), _state_path() + ".damaged")
            except OSError:
                pass
            break
        except OSError:
            if wait is None:
                _restored, _held = False, True  # tried again at the next look
                return
            time.sleep(wait)
    keyed = []
    for j in saved if isinstance(saved, list) else []:
        if not isinstance(j, dict) or not j.get("id") or j["id"] in _jobs:
            continue
        # versions before 1.30.5 kept a pasted CivitAI link whole, its API key (?token=) included
        url, page = net.hold_token(j.get("url")), net.strip_token(j.get("page_url"))
        if (url, page) != (j.get("url"), j.get("page_url")):
            j["url"], j["page_url"] = url, page
            keyed.append(j)
        if j.get("status") in _ACTIVE:
            j["status"] = "interrupted"
            j["error"] = "ComfyUI was restarted. Press Retry to go on with the download."
        j["speed"] = 0
        _jobs[j["id"]] = j
    if keyed:  # the list and the notes next to the partial files, written again without the key
        _save()
        for j in keyed:
            if isinstance(j.get("dest"), str):
                _clean_tag(j["dest"] + PART + ".src")


def _read_tag(src_tag: str) -> dict:
    """The note beside a partial file: the link it came from and what the server said about the file
    then ({url, total, etag, modified}). {} when there is none that can be read."""
    try:
        with open(src_tag, "r", encoding="utf-8") as f:
            tag = json.load(f)
        return tag if isinstance(tag, dict) else {}
    except Exception:
        return {}


def _write_tag(src_tag: str, tag: dict) -> None:
    with open(src_tag, "w", encoding="utf-8") as f:
        json.dump(tag, f)


def _clean_tag(src_tag: str) -> None:
    """A partial download's note of the link it came from, rewritten without an API key in it."""
    try:
        tag = _read_tag(src_tag)
        was = tag.get("url")
        clean = net.strip_token(was)
        if clean != was:
            _write_tag(src_tag, {**tag, "url": clean})
    except Exception:
        pass


def scrub() -> None:
    """At start-up: unfinished downloads saved by an older version lose the key in their link."""
    _restore()


def jobs() -> list[dict]:
    _restore()
    return sorted((dict(j) for j in _jobs.values()), key=lambda j: j["created"], reverse=True)


def get(job_id: str) -> dict | None:
    return _jobs.get(job_id)


def clear_finished() -> None:
    _restore()
    for k in [k for k, j in _jobs.items() if j["status"] in ("done",) + _RETRYABLE]:
        _jobs.pop(k, None)
    _save()


def retry(job_id: str) -> dict:
    """Start a failed / cancelled / interrupted download again (a partial file resumes)."""
    _restore()
    j = _jobs.get(job_id)
    if not j or j["status"] not in _RETRYABLE:
        raise ValueError("Only failed, cancelled or interrupted downloads can be retried")
    _jobs.pop(job_id, None)
    try:
        job = start(url=j["url"], folder=j["folder"], rel=j["rel"], sha256=j.get("sha256"), size=j.get("size"),
                    source=j.get("source", "manual"), page_url=j.get("page_url"), title=j.get("title"),
                    meta=j.get("meta"), auto_place=bool(j.get("auto_place")))
    except ValueError:
        _jobs[job_id] = j  # (not started, so it stays in the list for another try)
        raise
    # the numbers it had before: whoever waits for one of those (the workflow to be pointed at the file) finds it
    job["was"] = [*job.get("was", []), *j.get("was", []), job_id][-20:]
    _save()
    return job


def running_at(dest: str, url: str | None, sha256: str | None = None, size: int | None = None) -> dict | None:
    """The running download of this very file to this place. ValueError when another file is on its way there:
    that one's job isn't an answer to somebody who asked for this one."""
    for j in _jobs.values():
        if j["status"] not in _ACTIVE or os.path.normcase(j["dest"]) != os.path.normcase(dest):
            continue
        a, b = (sha256 or "").lower(), (j.get("sha256") or "").lower()
        if a and b:
            same = a == b
        else:  # no SHA256 to go by: the same link, or a link to a file of exactly that size
            same = bool(url) and net.canonical_download_url(net.strip_token(url)) == net.canonical_download_url(net.strip_token(j["url"])) \
                or bool(size) and size == j.get("size")
        if same:
            return j
        raise ValueError(f"Another file named {os.path.basename(dest)} is on its way into {j['folder']}. "
                         "Try again when it's there and has another name, or cancel it first.")
    return None


def start(*, url: str, folder: str, rel: str, sha256: str | None = None, size: int | None = None,
          source: str = "manual", page_url: str | None = None, title: str | None = None,
          meta: dict | None = None, auto_place: bool = False) -> dict:
    """auto_place: a 'checkpoint' that turns out to be UNet-only (no VAE / text
    encoder inside) is moved to diffusion_models after download."""
    _restore()
    if not isinstance(url, str) or not (url.startswith("https://") or (TEST_ALLOW_HTTP and url.startswith("http://127.0.0."))):
        raise ValueError("Only https:// downloads are allowed")
    # an API key inside the link (?token=) is used for this download and never kept with it
    url, page_url = net.hold_token(net.canonical_download_url(url)), net.strip_token(page_url)
    dest, shared = paths.dest_path(folder, rel)
    j = running_at(dest, url, sha256, size)
    if j:
        return j
    jid = uuid.uuid4().hex[:12]
    job = {
        "id": jid, "url": url, "folder": paths.canonical(folder), "rel": paths.safe_rel_path(rel),
        "dest": dest, "shared": shared, "sha256": (sha256 or "").lower() or None, "size": size,
        "source": source, "page_url": page_url, "title": title, "meta": meta,
        "status": "queued", "done": 0, "total": size or 0, "speed": 0, "error": None,
        "created": time.time(), "finished": None, "auto_place": bool(auto_place),
    }
    _jobs[jid] = job
    _save()
    _tasks[jid] = asyncio.ensure_future(_run(job))
    return job


_fits: dict[str, int] = {}  # job id -> its size: the running downloads that were found to fit, whose room is theirs
_fits_lock = threading.Lock()


def _take_room(job: dict, have: int) -> None:
    """Room on the drive for the rest of this download, kept for it from here on. DownloadError when there isn't
    enough beside what the other downloads that fit still need; one that doesn't fit takes nothing from the others.
    Looked at and taken in one step, so of two that answer together the first is counted by the second."""
    total, d = job["total"], os.path.dirname(job["dest"])
    with _fits_lock:
        drive, others = os.stat(d).st_dev, 0
        for jid, size in list(_fits.items()):
            j = _jobs.get(jid)
            if j is None or j is job or j["status"] != "downloading":
                continue
            try:
                if os.stat(os.path.dirname(j["dest"])).st_dev == drive:
                    others += max(0, size - (j.get("done") or 0))
            except OSError:
                pass
        free = shutil.disk_usage(d).free
        if total - have > free - others:
            def say(n):
                return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"
            raise DownloadError(f"Not enough disk space: need {say(total - have)}, have {say(free)}"
                                + (f", of which the other downloads that are running need {say(others)}" if others else ""))
        _fits[job["id"]] = total


def _standing(path: str) -> str:
    """The nearest folder of this path that exists: a model folder is only made when the first download arrives."""
    d = os.path.dirname(path)
    while not os.path.isdir(d) and os.path.dirname(d) != d:
        d = os.path.dirname(d)
    return d


def _drive_name(d: str) -> str:
    drive = os.path.splitdrive(os.path.abspath(d))[0]
    if drive:
        return drive
    d = os.path.realpath(d)
    while not os.path.ismount(d) and os.path.dirname(d) != d:
        d = os.path.dirname(d)
    return d


def preview(files: list) -> dict:
    """Where these downloads ({folder, rel, size}) would land, before any is started: {"files": [{dest, drive,
    exists, running} or {error}], "drives": {number: {name, free, waiting}}}. free: bytes free now; waiting: what the
    running downloads still take of that. Looks at the drives, so never on ComfyUI's own thread."""
    drives: dict[str, dict] = {}
    out = []

    def drive_of(path: str) -> str:
        d = _standing(path)
        k = str(os.stat(d).st_dev)
        if k not in drives:
            drives[k] = {"name": _drive_name(d), "free": shutil.disk_usage(d).free, "waiting": 0}
        return k
    for f in files:
        try:
            dest, shared = paths.dest_path(f["folder"], f["rel"])
            out.append({"dest": dest, "shared": shared, "drive": drive_of(dest), "exists": os.path.exists(dest),
                        "running": any(j["status"] in _ACTIVE and os.path.normcase(j["dest"]) == os.path.normcase(dest) for j in list(_jobs.values()))})
        except OSError:
            out.append({"error": "That folder's drive can't be reached"})
        except (KeyError, TypeError, ValueError) as ex:
            out.append({"error": str(ex) or "That can't be saved there"})
    for j in list(_jobs.values()):
        if j["status"] in _ACTIVE:
            try:
                k = str(os.stat(_standing(j["dest"])).st_dev)
            except OSError:
                continue
            if k in drives:
                drives[k]["waiting"] += max(0, (j.get("total") or j.get("size") or 0) - (j.get("done") or 0))
    return {"files": out, "drives": drives}


def cancel(job_id: str) -> bool:
    t = _tasks.get(job_id)
    if t and not t.done():
        t.cancel()
        return True
    return False


def _may_follow(url: str) -> bool:
    """Where a link may send a download on to: a public https address only. A plain http link is
    refused when it is given directly, so it isn't accepted by way of a redirect either, and nobody
    chose an address on this PC or the local network. (The tests' servers are plain http on 127.0.0.1.)"""
    return net.public_https(url) or (TEST_ALLOW_HTTP and url.startswith("http://127.0.0."))


async def _open(url: str, headers: dict) -> aiohttp.ClientResponse:
    """GET with manual redirects so auth headers never leak to a CDN host."""
    s = net.session()
    cur = url
    for _ in range(10):
        h = dict(headers)
        h.update(net.auth_headers(cur))
        r = await s.get(cur, headers=h, allow_redirects=False)
        if r.status in (301, 302, 303, 307, 308):
            loc = r.headers.get("Location")
            r.release()
            if not loc:
                raise DownloadError("Redirect without Location")
            cur = urljoin(cur, loc)
            if not _may_follow(cur):
                to = urlparse(cur)
                raise DownloadError(f"The link passes the download on to {to.scheme}://{to.hostname or '?'}, which isn't a public "
                                    "https address. It wasn't followed, and nothing was downloaded from there.")
            continue
        return r
    raise DownloadError("Too many redirects")


# ---------------------------------------------------------------- continuing a partial file
# A partial file is continued only when something says the file behind the link is still the one its
# first part came from: the server's own mark for the file (ETag, or its last-changed date), sent back
# with If-Range, or a SHA256 that the finished file is checked against. Otherwise it starts again.
_CHANGED = "The file at this link has changed since the first part was downloaded, so the download started again from the beginning."
_WHOLE_AGAIN = "The server sent the whole file again instead of the rest, so the download started again from the beginning."
_NO_CHECK = ("There was no way to check that the part already downloaded still belongs to the file at this link, "
             "so the download started again from the beginning.")
_OTHER_LINK = "The part already downloaded came from another link, so the download started again from the beginning."
_BAD_ANSWER = "The server's answer didn't fit the part already downloaded, so the download started again from the beginning."
_CONTENT_RANGE = re.compile(r"\s*bytes\s+(?:(\d+)\s*-\s*(\d+)|\*)\s*/\s*(\d+|\*)\s*$", re.I)


def _validators(headers) -> tuple[str | None, str | None]:
    """What a server gives to tell one file from another -> (strong ETag, Last-Modified). A weak ETag
    (W/"...") can't be used to continue a download, so it isn't kept."""
    etag = (headers.get("ETag") or "").strip()
    if not (len(etag) >= 2 and etag[0] == '"' and etag[-1] == '"'):
        etag = ""
    return etag or None, (headers.get("Last-Modified") or "").strip() or None


def _content_range(value) -> tuple[int | None, int | None]:
    """'bytes 100-299/300' -> (100, 300); 'bytes */300' -> (None, 300); a total of '*' -> None;
    a missing or unreadable header -> (None, None)."""
    m = _CONTENT_RANGE.match(value or "")
    if not m:
        return None, None
    return (int(m.group(1)) if m.group(1) else None), (int(m.group(3)) if m.group(3) != "*" else None)


def _tag_total(tag: dict) -> int | None:
    t = tag.get("total")
    return t if type(t) is int and t > 0 else None


def _why_not_continue(job: dict, tag: dict) -> str | None:
    """Why the partial file isn't continued, before anything is asked of the server (None: it may be)."""
    if net.strip_token(tag.get("url")) != job["url"]:  # (a note from before 1.30.5 may hold the link's key)
        return _OTHER_LINK
    if not (_if_range(tag) or job.get("sha256")):
        return _NO_CHECK
    return None


def _if_range(tag: dict) -> str | None:
    for k in ("etag", "modified"):
        if isinstance(tag.get(k), str) and tag[k].strip():
            return tag[k].strip()
    return None


def _differs(tag: dict, etag: str | None, modified: str | None, size: int) -> bool:
    """Does what the server says now show another file than the one the partial file's note describes?"""
    if _tag_total(tag) and size and _tag_total(tag) != size:
        return True
    if isinstance(tag.get("etag"), str) and etag:
        return tag["etag"].strip() != etag
    return bool(isinstance(tag.get("modified"), str) and modified and tag["modified"].strip() != modified)


def _explain(status: int, url: str, body: str, meta: dict | None = None) -> str:
    if status in (401, 403):
        if net.is_hf(url):
            return ("HuggingFace refused the download (gated or private repo). Accept the model's "
                    "license on its HuggingFace page and add a HuggingFace token in Settings.")
        if net.is_civitai(url):
            meta = meta or {}
            if not config.load().get("civitai_token"):
                return "CivitAI requires an API key for this file. Add your CivitAI API key in Settings."
            if meta.get("access"):  # paid / early access: the key is fine, the version isn't free yet
                return f"CivitAI refused it even with your API key. {meta['access']}."
            mature = (meta.get("nsfwLevel") or 0) >= 4 or meta.get("nsfw")
            return ("CivitAI refused it even with your API key. "
                    + ("It's a mature model: your CivitAI account needs mature content turned on (CivitAI settings). " if mature else "")
                    + "It may also be paid or early access (check the model page), or the key may be expired.")
    if status == 404:
        return "File not found at source (404)."
    return f"HTTP {status}: {body[:200]}"


def _needs(status: int, url: str, meta: dict) -> str | None:
    """What would let a refused download through, when it is something you can do from here: "civitai_token" or
    "hf_token" (no key set), "license" (HuggingFace refused it although there is a key)."""
    if status not in (401, 403):
        return None
    cfg = config.load()
    if net.is_hf(url):
        return "license" if cfg.get("hf_token") else "hf_token"
    if net.is_civitai(url) and not cfg.get("civitai_token"):
        return "civitai_token"
    return None


async def _refusal(job: dict, status: int, body: str) -> "DownloadError":
    """CivitAI said no: find out whether the version is paid / early access for now (plans made before
    this was recorded don't say), remember when it becomes free, and explain."""
    meta = job.get("meta") or {}
    if status in (401, 403) and net.is_civitai(job["url"]) and meta.get("versionId"):
        try:
            v = await net.get_json(f"{net.CIVITAI_BASE}/api/v1/model-versions/{int(meta['versionId'])}")
            if v:
                meta = {**meta, "access": sources.access_note(v), "accessUntil": sources.access_until(v), "nsfwLevel": v.get("nsfwLevel")}
                job["meta"] = meta
        except Exception:
            pass
    job.pop("available_at", None)
    needs = _needs(status, job["url"], meta)
    if needs:
        job["needs"] = needs
    if meta.get("accessUntil") and sources.is_future(meta["accessUntil"]):
        job["available_at"] = meta["accessUntil"]
    return DownloadError(_explain(status, job["url"], body, meta))


def _rm(p: str) -> None:
    try:
        os.remove(p)
    except OSError:
        pass


async def _retry(fn, *args, tries: int = 12, delay: float = 0.5):
    for i in range(tries):
        try:
            return fn(*args)
        except PermissionError:
            if i == tries - 1:
                raise
            await asyncio.sleep(delay)


def _take_name(part: str, dest: str) -> None:
    """Give a finished download its name, never over a file that has it."""
    if os.path.lexists(dest):
        raise FileExistsError(dest)
    os.rename(part, dest)  # (Windows refuses a name that was taken this very moment, too)


async def _run(job: dict) -> None:
    dest = job["dest"]
    part = dest + PART
    loop = asyncio.get_running_loop()
    hasher = None
    try:
        async with _semaphore():
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            if os.path.exists(dest):
                raise DownloadError("A file with this name already exists at the destination")
            job["status"] = "downloading"
            _save()
            # a partial file is continued only while it is still part of the file behind the link
            src_tag = part + ".src"
            job.pop("restarted", None)
            have = os.path.getsize(part) if os.path.exists(part) else 0
            tag = _read_tag(src_tag) if have else {}
            why = _why_not_continue(job, tag) if have else None
            if why:
                os.remove(part)
                have, job["restarted"] = 0, why
            job["done"] = have
            if not have:
                tag = {"url": job["url"]}
                _write_tag(src_tag, tag)
            headers = {}
            if have:
                headers["Range"] = f"bytes={have}-"
                if _if_range(tag):  # "the rest, if it is still that file; otherwise all of it"
                    headers["If-Range"] = _if_range(tag)
            r = await _open(job["url"], headers)
            expect = None  # the size the finished file must have, where the server says
            try:
                if have and r.status in (206, 416):
                    at, total_now = _content_range(r.headers.get("Content-Range"))
                    known = _tag_total(tag)
                    # another size, or (for a server that sends the rest without looking at If-Range) another mark
                    changed = (None not in (known, total_now) and known != total_now) \
                        or (r.status == 206 and _differs(tag, *_validators(r.headers), 0))
                    if r.status == 416:  # "nothing after that": true only when the part is the whole of that same file
                        fits = have == (total_now if total_now is not None else known)
                    else:  # the rest must start where the part ends, in a file longer than the part
                        fits = at == have and (total_now is None or total_now > have)
                    if changed or not fits:
                        r.release()
                        await _retry(os.remove, part)
                        have, tag = 0, {"url": job["url"]}
                        _write_tag(src_tag, tag)
                        job["restarted"] = _CHANGED if changed else _BAD_ANSWER
                        r = await _open(job["url"], {})
                if r.status == 416 and have:  # already complete
                    job["done"] = job["total"] = expect = have
                elif r.status not in (200, 206):
                    body = (await r.text(errors="replace"))[:500]
                    raise await _refusal(job, r.status, body)
                else:
                    ctype = r.headers.get("Content-Type", "")
                    if ctype.startswith("text/html"):
                        if net.is_civitai(job["url"]):
                            raise await _refusal(job, 401, "")
                        raise DownloadError("Source returned a web page instead of a file (login required?)")
                    if r.status == 206 and not have:
                        raise DownloadError("The source sent a part of the file where the whole file was asked for. Nothing was kept.")
                    clen = int(r.headers.get("Content-Length") or 0)
                    etag, modified = _validators(r.headers)
                    plain = not r.headers.get("Content-Encoding")  # (else Content-Length counts the packed bytes)
                    if r.status == 200 and have:
                        # the whole file again: it changed (If-Range), or the server doesn't continue downloads
                        differs = _differs(tag, etag, modified, clen if plain else 0)
                        # the old part goes before the note below names the new file: if this stops in between (no room),
                        # a Retry would add the new file's rest to the old one's start
                        await _retry(os.remove, part)
                        have, job["restarted"] = 0, _CHANGED if differs else _WHOLE_AGAIN
                    if not have:
                        # what the server says about this file goes beside the partial file, for a later Retry
                        tag = {"url": job["url"], "total": clen if clen and plain else None, "etag": etag, "modified": modified}
                        _write_tag(src_tag, tag)
                        expect = tag["total"]
                    else:
                        expect = _content_range(r.headers.get("Content-Range"))[1] or (have + clen if clen and plain else None)
                    total = expect or (have + clen if clen else (job["size"] or 0))
                    job["total"] = total
                    job["done"] = have
                    if total:
                        await loop.run_in_executor(None, _take_room, job, have)
                    hasher = hashlib.sha256() if not have else None
                    mode = "ab" if have else "wb"
                    t0, b0 = time.time(), have
                    with open(part, mode) as f:
                        async for chunk in r.content.iter_chunked(1024 * 1024):
                            await loop.run_in_executor(None, f.write, chunk)
                            if hasher:
                                hasher.update(chunk)
                            job["done"] += len(chunk)
                            dt = time.time() - t0
                            if dt >= 1:
                                job["speed"] = (job["done"] - b0) / dt
                                t0, b0 = time.time(), job["done"]
            finally:
                r.release()

            # the file is as long as its server said, or it isn't the file
            got = os.path.getsize(part)
            if expect and got < expect:
                raise DownloadError(f"The download stopped before the end: {got:,} of {expect:,} bytes arrived. "
                                    "Press Retry to go on with it.")
            if expect and got > expect:
                await _retry(os.remove, part)
                _rm(part + ".src")
                raise DownloadError(f"More arrived than the server said the file holds ({got:,} bytes, not {expect:,}), "
                                    "so what was saved isn't that file. It was deleted: press Retry to start again.")

            # verify
            job["status"] = "verifying"
            if hasher is not None and os.path.getsize(part) == job["done"]:
                digest = hasher.hexdigest()
            else:
                digest = await loop.run_in_executor(None, hashing._sha256_sync, part, None)
            if job["sha256"] and digest != job["sha256"]:
                await _retry(os.remove, part)
                _rm(part + ".src")
                if job.get("source") == "workflow":  # the SHA256 came from the workflow, beside its link
                    raise DownloadError("SHA256 mismatch — the file at this link isn't the one the workflow names "
                                        "(the workflow gives its SHA256, and this file's is different). Deleted.")
                raise DownloadError("SHA256 mismatch — the downloaded file is corrupt or different "
                                    "from what the source advertises. Deleted.")
            try:
                await _retry(_take_name, part, dest)  # antivirus may still hold the fresh file
            except FileExistsError:
                raise DownloadError(f"{os.path.basename(dest)} appeared in the folder while this was downloading. It was left "
                                    "alone, and the download is kept: move or rename that file, then press Retry.") from None
            _rm(part + ".src")
            if job.get("auto_place") and job["folder"] == "checkpoints" and _is_unet_only(dest):
                dest = await _to_its_end(loop.run_in_executor(None, _relocate, job, "diffusion_models"))
            hashing.store(dest, digest)
            job["sha256"] = digest

            await _to_its_end(_bookkeeping(job, dest, digest))
            hf = hfmeta.repo_of(job["url"])
            if hf:  # license, tags and model card for the Library; never holds up the download
                asyncio.ensure_future(_hf_details(hf["repo"]))
            paths.invalidate()
            job["status"] = "done"
            _count_done()
    except asyncio.CancelledError:
        job["status"] = "cancelled"
        # keep .smf-part so a retry resumes
    except DownloadError as e:
        job["status"], job["error"] = "error", str(e)
    except Exception as e:  # network etc.
        job["status"], job["error"] = "error", f"{type(e).__name__}: {e}"
    finally:
        job["finished"] = time.time()
        job["speed"] = 0
        _fits.pop(job["id"], None)
        _tasks.pop(job["id"], None)
        _save()


async def _to_its_end(work):
    """Waits for something Cancel comes too late for, however often it is pressed: the file is whole and has its name."""
    work = asyncio.ensure_future(work)
    while not work.done():
        try:
            await asyncio.shield(work)
        except asyncio.CancelledError:
            if work.cancelled():
                raise
    return work.result()


async def _bookkeeping(job: dict, dest: str, digest: str) -> None:
    """What goes with a finished download: its line in the registry, its details and its preview."""
    await asyncio.to_thread(registry.remember, job["rel"], job["url"], source=job["source"], sha256=digest,
                            size=os.path.getsize(dest), folder=job["folder"], page_url=job["page_url"], title=job["title"])
    cfg = config.load()
    meta = job.get("meta")
    if meta and cfg.get("write_sm_metadata"):
        meta = await sources.with_description(meta)  # the model page's text follows the file
        try:
            await asyncio.to_thread(smmeta.write_cm_info, dest, meta)
        except Exception:
            pass
    if meta and cfg.get("download_previews"):
        await smmeta.download_preview(dest, meta.get("preview"))


async def _hf_details(repo: str) -> None:
    try:
        await hfmeta.fetch(repo)
    except Exception:
        pass


# Key prefixes that only exist in an all-in-one checkpoint (VAE / text encoders)
_BUNDLED = ("first_stage_model.", "vae.", "cond_stage_model.", "conditioner.", "text_encoders.",
            "text_encoder.", "text_model.", "clip_l.", "clip_g.", "t5xxl.")


def _is_unet_only(path: str) -> bool:
    if not path.lower().endswith((".safetensors", ".sft")):
        return False
    header = basemodel.read_safetensors_header(path)
    keys = [k for k in (header or {}) if k != "__metadata__"]
    return bool(keys) and not any(k.startswith(_BUNDLED) for k in keys)


def _relocate(job: dict, folder: str) -> str:
    """Move a finished download to another model folder (same relative path). When that is on another drive,
    the copy is read back and compared before the first one goes. If it can't be moved it stays where it is."""
    from . import organize  # late import: organize imports the library
    try:
        new, shared = paths.dest_path(folder, job["rel"])
    except ValueError:
        return job["dest"]
    if os.path.exists(new):
        return job["dest"]
    try:
        os.makedirs(os.path.dirname(new), exist_ok=True)
        organize._mv(job["dest"], new)
    except OSError as ex:
        log.warning("[Model Librarian] %s stays in %s: %s", os.path.basename(new), os.path.dirname(job["dest"]), ex)
        return job["dest"]
    job.update(dest=new, folder=folder, shared=shared, relocated=folder)
    return new


# ---------------------------------------------------------------- leftovers
# Partial files other downloaders leave behind, and which app usually writes them.
FOREIGN = {".crdownload": "Chrome / Edge", ".part": "Firefox or a download manager", ".partial": "a download manager",
           ".download": "Safari", ".incomplete": "HuggingFace", ".aria2": "aria2", ".downloading": "a download manager"}
MODEL_EXTS = (".safetensors", ".sft", ".ckpt", ".pt", ".pth", ".bin", ".gguf")
COPY = ".smf-copy"  # what a move or copy to another drive writes to until it is checked
COPY_QUIET = 24 * 3600  # (another ComfyUI may be at it, and a big file takes hours on a slow drive)
QUIET = 30 * 60  # other apps' files untouched this long aren't still downloading
_trunc_cache: dict[str, list] = {}   # path -> [size, mtime, truncated], kept across restarts
_trunc_loaded = False
_trunc_dirty = False
_TRUNC_FILE = "truncation_cache.json"  # this install's data folder: header checks of big HDD libraries are slow


def _trunc_load() -> None:
    global _trunc_loaded
    if _trunc_loaded:
        return
    _trunc_loaded = True
    try:
        with open(os.path.join(config.local_dir(), _TRUNC_FILE), encoding="utf-8") as f:
            data = json.load(f)
        _trunc_cache.update({k: v for k, v in data.items() if isinstance(v, list) and len(v) == 3})
    except (OSError, ValueError, AttributeError):
        pass


def _trunc_save(seen: set) -> None:
    global _trunc_dirty
    gone = [k for k in _trunc_cache if k not in seen]
    for k in gone:  # files that aren't there any more
        del _trunc_cache[k]
    if not (_trunc_dirty or gone):
        return
    p = os.path.join(config.local_dir(), _TRUNC_FILE)
    try:
        with open(p + ".tmp", "w", encoding="utf-8") as f:
            json.dump(_trunc_cache, f)
        os.replace(p + ".tmp", p)
        _trunc_dirty = False
    except OSError:
        pass


def truncated(path: str, size: int) -> bool:
    """A .safetensors file shorter than its own header says: an unfinished copy
    (another app's failed download, a full disk). Headers we can't read aren't judged."""
    try:
        with open(path, "rb") as f:
            head = f.read(8)
            if len(head) < 8:
                return True
            n = int.from_bytes(head, "little")
            if n <= 1 or n > 100_000_000:
                return False
            if 8 + n > size:
                return True
            hdr = json.loads(f.read(n))
    except (OSError, ValueError, UnicodeDecodeError):
        return False
    if not isinstance(hdr, dict):
        return False
    ends = [v["data_offsets"][1] for k, v in hdr.items()
            if k != "__metadata__" and isinstance(v, dict) and isinstance(v.get("data_offsets"), list) and len(v["data_offsets"]) == 2
            and type(v["data_offsets"][1]) is int]  # (not bool, not null: a header we can't judge)
    return bool(ends) and 8 + n + max(ends) > size


def _truncated_cached(path: str, st) -> bool:
    global _trunc_dirty
    hit = _trunc_cache.get(path)
    if hit and hit[0] == st.st_size and hit[1] == st.st_mtime:
        return hit[2]
    res = truncated(path, st.st_size)
    _trunc_cache[path] = [st.st_size, st.st_mtime, res]
    _trunc_dirty = True
    return res


def _leftover_kind(fn: str) -> tuple[str, str | None] | None:
    low = fn.lower()
    if low.endswith(PART):
        return "partial", None
    if low.endswith(".smf-link"):
        return "leftover", "Model Librarian (hard link)"
    if low.endswith(COPY):
        return "leftover", "Model Librarian (unfinished copy)"
    ext = os.path.splitext(low)[1]
    if ext in FOREIGN:
        return "other", FOREIGN[ext]
    if ext == ".tmp" and low[:-4].endswith(MODEL_EXTS):
        return "other", "another app"
    return None


def partials(ours: bool = False) -> list[dict]:
    """Leftovers from unfinished downloads in the model folders: our .smf-part files
    (ones still behind a retryable download are flagged; active downloads are excluded),
    copies to another drive that were cut short, other apps' partial files, and .safetensors files cut short.
    ours: the library operation that runs now is the one that asks, and it copies nothing.
    -> [{path, size, age_days, kind: partial|leftover|other|truncated, app, retryable}]"""
    from . import busy, fastcache, library, tiering  # late import: they import nothing from here
    _restore()
    active = {os.path.normcase(j["dest"] + PART) for j in _jobs.values() if j["status"] in _ACTIVE}
    active |= {os.path.normcase(j["dest"]) for j in _jobs.values() if j["status"] in _ACTIVE}
    retryable = {os.path.normcase(j["dest"] + PART) for j in _jobs.values() if j["status"] in _RETRYABLE}
    roots = []
    for s in library.SECTIONS:
        roots += library.roots(s)
    # the other places copies are written to; nothing else of what is in there is looked at
    kinds = sorted({*library.SECTIONS, *paths.COMFY_TO_SM})
    fast = fastcache.fast_dir()
    only_copies = [os.path.join(fast, *k.split("/")) for k in kinds] if fast else []
    only_copies += [d for d in map(tiering.archive_root, kinds) if d]
    known = {os.path.normcase(os.path.normpath(r)) for r in roots}  # (an archive folder ComfyUI lists is a model folder like any other)
    only_copies = [d for d in only_copies if os.path.normcase(os.path.normpath(d)) not in known]
    copying = bool(busy.current()) and not ours or fastcache.job_status().get("status") == "running" or bool(active)
    out, seen, checked = [], set(), set()
    now = time.time()
    _trunc_load()
    for root in roots + only_copies:
        for dp, dns, fns in os.walk(root):
            dns[:] = [d for d in dns if not d.startswith(".")]
            for fn in fns:
                kind = _leftover_kind(fn)
                low = fn.lower()
                if low.endswith(COPY) and copying or root in only_copies and not low.endswith(COPY):
                    continue
                if low.endswith(PART + ".src"):  # an older version's note may hold a pasted link's API key
                    _clean_tag(os.path.join(dp, fn))
                if not kind and not low.endswith((".safetensors", ".sft")):
                    continue
                p = os.path.join(dp, fn)
                k = os.path.normcase(os.path.realpath(p))
                if k in seen or os.path.normcase(p) in active:
                    continue
                seen.add(k)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                if not kind:
                    checked.add(p)
                    if now - st.st_mtime < QUIET or not _truncated_cached(p, st):
                        continue
                    kind = ("truncated", None)
                elif low.endswith(COPY) and now - max(st.st_mtime, st.st_ctime) < COPY_QUIET:
                    continue
                elif kind[0] == "other" and now - st.st_mtime < QUIET:
                    continue  # may still be downloading
                out.append({"path": p, "size": st.st_size, "age_days": round((now - st.st_mtime) / 86400, 1),
                            "kind": kind[0], "app": kind[1], "retryable": os.path.normcase(p) in retryable})
    _trunc_save(checked)
    return sorted(out, key=lambda x: -x["size"])


def partials_summary() -> dict:
    items = partials()
    return {"count": len(items), "size": sum(x["size"] for x in items),
            "truncated": sum(1 for x in items if x["kind"] == "truncated"),
            "resumable": sum(1 for x in items if x["retryable"])}


def forget_gone() -> None:
    """After leftovers were removed: downloads whose half is gone start over when they are tried again."""
    for j in [j for j in _jobs.values() if j["status"] in _RETRYABLE and not os.path.exists(j["dest"] + PART)]:
        j["partial_gone"] = True
    _save()


def delete_partials(selected: list[str]) -> dict:
    """Delete leftover files; only paths partials() reports are accepted."""
    allowed = {os.path.normcase(x["path"]): x for x in partials()}
    deleted, freed, errors = 0, 0, []
    for p in selected:
        x = allowed.get(os.path.normcase(str(p)))
        if not x:
            errors.append(f"{os.path.basename(str(p))}: not a leftover partial download")
            continue
        try:
            os.remove(x["path"])
            _rm(x["path"] + ".src")
            deleted += 1
            freed += x["size"]
        except OSError as ex:
            errors.append(f"{os.path.basename(x['path'])}: {ex}")
    forget_gone()
    return {"deleted": deleted, "freed": freed, "errors": errors}
