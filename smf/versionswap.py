"""Use another version of a model in the saved workflows: after an update, the new file in place of the old one.

plan() says which workflows load the old file and in how many places; apply() changes the ones you picked. Only a
reference that is surely that file is changed: one that could be another file of the same name is left and counted.
Prompts, strengths and everything else stay as they are.

Before anything is written, every file is copied to workflow_backups/<run>/ in this install's data folder (each copy
read back), with swap.json beside them saying what is about to change. undo() puts a file back only while it is still
what this wrote: a workflow you saved since then keeps your changes.
"""
from __future__ import annotations

import glob
import hashlib
import json
import logging
import os
import re
import time

from . import config, hashing, infer, mentions, paths, registry, workflows

NOTE = "swap.json"
_RUN = re.compile(r"\d{8}-\d{6}(-\d+)?")
_SYNTAX = re.compile(r"(<lora:)([^:>]+)(?=[:>])", re.I)
_lock = workflows.WRITING
log = logging.getLogger("Model Librarian")

_norm = lambda p: paths.norm_rel(str(p)).lower()  # noqa: E731
_base = lambda p: _norm(p).rsplit("/", 1)[-1]  # noqa: E731
_sha = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731


class _Swap:
    """One old file and one new one, as ComfyUI lists them now."""

    def __init__(self, section: str, old: str, new: str):
        self.section = paths.model_folder(section)
        if self.section == "embeddings":
            raise ValueError("Embeddings are named inside prompts, which aren't changed.")
        self.inv = inv = paths.Inventory()
        infer.clear_cache()  # (the nodes' own lists of files)
        self.lists = inv._folders_for(self.section) if self.section else []
        self.old, self.new = self._listed(old), self._listed(new)
        if not self.old or not self.new:
            raise ValueError(f"ComfyUI doesn't list {old if not self.old else new} here.")
        self.slash = {paths.norm_rel(n) for n in {n for f in self.lists for n in inv.lists[f]}}
        if _norm(self.old) == _norm(self.new):
            raise ValueError("That is the same file.")
        if self.old.lower().endswith(".gguf") != self.new.lower().endswith(".gguf"):
            raise ValueError("One of the two is a GGUF file, which needs another loader node: change those workflows by hand.")
        names = {n for f in self.lists for n in inv.lists[f]}
        self.same_name = sum(1 for n in {_norm(n) for n in names} if n.rsplit("/", 1)[-1] == _base(self.old))
        stems = [_base(paths.strip_lm_ext(n)) for n in {_norm(n) for n in names} if n.endswith(paths.LM_EXTS)]
        self.old_stem, self.new_stem = (paths.strip_lm_ext(paths.norm_rel(n).rsplit("/", 1)[-1]) for n in (self.old, self.new))
        self.lm_sure = self.section == "loras" and stems.count(self.old_stem.lower()) == 1 and stems.count(self.new_stem.lower()) == 1
        others = {n for f, ns in inv.lists.items() if f not in self.lists and paths.canonical(f) != self.section for n in ns}
        self.elsewhere = {_base(n) for n in others}  # files of other model types
        self.entry = self._entry()

    def _listed(self, name) -> str | None:
        for f in self.lists:
            if isinstance(name, str) and name in self.inv.lists[f]:  # (on Linux two names can differ in capitals only)
                return name
        return next((self.inv.norm[f][_norm(name)] for f in self.lists if _norm(name) in self.inv.norm[f]), None) if isinstance(name, str) else None

    def _entry(self) -> dict | None:
        """The new file's download link, as a workflow carries it: only when it is surely this file's."""
        r = registry.lookup(self.new)
        if not r or not r.get("url"):
            return None
        fp = next((p for p in (self.inv.full_path(f, self.new) for f in self.lists) if p), None)
        have, said = (hashing.cached(fp) or "").lower() if fp else "", (r.get("sha256") or "").lower()
        if have and said:
            if have != said:
                return None
        # not hashed yet: the note goes by the file's name alone, so nothing else may have that name
        elif paths.model_folder(r.get("folder")) != self.section or _base(self.new) in self.elsewhere \
                or len({n.lower() for n in self.slash if _base(n) == _base(self.new)}) > 1:
            return None
        sha = have or said
        return {"url": r["url"], **({"hash": sha, "hash_type": "sha256"} if sha else {})}

    def _new_for(self, v: str, node_type: str, widget: str, at: int | str | None) -> str | bool | None:
        """What this value in a workflow becomes: the new file's name. False: it isn't the old file. None: it may be, it
        can't be told (a sentence, a link or a full path that ends in the file's name too). at: its place in the node's
        values, None inside a value that is a list itself."""
        if _base(v) != _base(self.old):
            return False
        if paths.norm_rel(v) in self.slash and paths.norm_rel(v) != paths.norm_rel(self.old):
            return False  # (another file that is there)
        folder, how = infer.infer_folder(node_type, widget, None, self.inv)
        folder = paths.canonical(folder) if how != "guess" else None  # (a guess from the node's name decides nothing)
        if folder and folder != self.section:
            return False
        exact = _norm(v) == _norm(self.old)
        spec, offers = infer._spec(node_type), infer._combo_options(node_type, widget) if widget else None
        if spec is not None and at is not None and not offers:
            return None  # a node that is known, and this isn't one of its lists of files
        if not folder and (not exact or _base(v) in self.elsewhere):
            return None
        if not exact:  # another path: the old file, if it is the only one of that name and this is a path at all
            if self.same_name != 1 or not _is_path(v):
                return None
            if spec is not None and isinstance(at, int) and infer.widget_names(node_type)[at:at + 1] != [widget]:
                return None
        if not offers:
            return self.new
        return next((o for o in offers if _norm(o) == _norm(self.new)), None)  # as the node itself writes it

    def run(self, wf: dict) -> tuple[int, int]:
        """Changes the workflow (parsed) in place -> (places changed, places left because they can't be told)."""
        done = left = 0
        if not isinstance(wf.get("nodes"), list):  # saved in the API format, which ComfyUI doesn't list as a workflow
            return 0, int(self._named_in([n.get("inputs") for n in wf.values() if isinstance(n, dict) and "class_type" in n]))
        for graph in workflows.graphs(wf):
            for n in workflows.nodes(graph):
                if "Note" not in str(n.get("type", "")):
                    d, x = self._node(n)
                    if d and not x and isinstance(n.get("properties"), dict):
                        self._links(n["properties"].get("models"), _base(self.old))
                    done, left = done + d, left + x
        if done and not left and isinstance(wf.get("models"), list):
            self._links(wf["models"], _base(self.old))
        return done, left

    def _node(self, n: dict) -> tuple[int, int]:
        saved, ntype = workflows.copies(n), str(n.get("type") or "")
        if workflows._LM_NODE.search(ntype):
            if ntype in workflows._LM_SKIP:  # (it picks LoRAs by itself)
                return 0, int(self.section == "loras" and self._named_in(saved, self.old_stem))
            if any(workflows._lm_names(wv if isinstance(wv, list) else list(wv.values())) is not None for wv in saved):
                if self.section == "loras" and self._in_list(saved, self.old_stem) and any(self._in_list(wv, self.new_stem) for wv in saved if self._in_list(wv, self.old_stem)):
                    return 0, 1  # both versions are in the list already: which strength is meant can't be told
                told = [self._lora_manager(wv) for wv in saved]
                return max(d for d, _ in told), max(x for _, x in told)
        done = left = 0
        first: dict[str, set] = {}  # what the first copy's values became: the second one says the same, and isn't counted again
        for at, wv, i, v in [(at, wv, i, v) for at, wv in enumerate(saved) for i, v in (wv.items() if isinstance(wv, dict) else enumerate(wv))]:
            widget = infer.widget_called(ntype, i) if isinstance(i, str) else infer.widget_at(ntype, i)
            slots: list = [(wv, i, v)] if isinstance(v, str) else []
            if isinstance(v, (dict, list)):
                workflows._walk_values(v, lambda c, k, x: slots.append((c, k, x)))
            for c, k, x in slots:
                if paths.is_model_value(x):
                    again = first.get(x) if at else None
                    place = None if c is not wv else -1 if isinstance(i, str) and widget != i else i
                    new = next(iter(again)) if again and len(again) == 1 else self._new_for(x, ntype, widget, place)
                    if new is False and self._among(x):
                        new = None
                    if new:
                        c[k] = new
                    if not at:
                        first.setdefault(x, set()).add(new)
                    if not again:
                        done, left = done + bool(new), left + (new is None)
                elif at and x in first:
                    continue
                elif self._among(x) or self.section == "loras" and any(_base(paths.strip_lm_ext(m.group(2).strip())) == self.old_stem.lower() for m in _SYNTAX.finditer(x)):
                    left += 1  # a <lora:...> in another node's text, or JSON text: what reads it isn't known
                    first.setdefault(x, set()).add(None)
        return done, left

    def _among(self, x: str) -> bool:
        """Is the old file one of several things this text says (JSON text, more than one name)?"""
        return _base(x) != _base(self.old) and paths.norm_rel(x) not in self.slash and any(_base(n) == _base(self.old) for n in mentions.file_names(x))

    def _named_in(self, values, what: str | None = None) -> bool:
        """Is the old file (or this name) one of the texts in here?"""
        what = (what or _base(self.old)).lower()
        hit: list = []
        workflows._walk_values(values, lambda c, k, x: hit.append(1) if _base(x) == what or what == _base(self.old) and self._among(x) else None)
        return bool(hit)

    def _in_list(self, values, stem: str) -> bool:
        """Does a LoRA Manager node name this LoRA, in its list or as <lora:...>?"""
        hit: list = []
        workflows._walk_values(values, lambda c, k, x: hit.extend(m for m in _SYNTAX.findall(x) if _base(paths.strip_lm_ext(m[1].strip())) == stem.lower()))
        return bool(hit) or self._named_in(values, stem)

    def _lora_manager(self, wv) -> tuple[int, int]:
        """LoRA Manager's nodes name LoRAs without an ending, in a list and once more in a text beside it."""
        in_list = in_text = left = 0

        def renamed(name: str) -> str | None:
            nonlocal left
            bare = paths.strip_lm_ext(paths.norm_rel(name))
            if bare.rsplit("/", 1)[-1].lower() != self.old_stem.lower() or self.section != "loras":
                return None
            if not self.lm_sure:
                left += 1
                return None
            return paths.strip_lm_ext(paths.norm_rel(self.new)) if "/" in bare else self.new_stem

        for i, v in list(wv.items() if isinstance(wv, dict) else enumerate(wv)):
            lst = v.get("__value__") if isinstance(v, dict) else v
            if isinstance(lst, list):
                for e in lst:
                    if isinstance(e, dict) and isinstance(e.get("name"), str) and (new := renamed(e["name"])):
                        e["name"] = new
                        in_list += 1
            elif isinstance(v, str) and "<lora:" in v.lower():
                def sub(m):
                    nonlocal in_text
                    new = renamed(m.group(2).strip())
                    in_text += bool(new)
                    return m.group(1) + new if new else m.group(0)
                wv[i] = _SYNTAX.sub(sub, v)
        return max(in_list, in_text), left

    def _links(self, entries, old_base: str) -> None:
        """The download links a workflow carries: the old file's becomes the new one's, or goes when that isn't known."""
        if not isinstance(entries, list):
            return
        for i in range(len(entries) - 1, -1, -1):
            m = entries[i]
            if not isinstance(m, dict) or not isinstance(m.get("name"), str) or _base(m["name"]) != old_base:
                continue
            if m.get("directory") and paths.canonical(str(m["directory"])) != self.section:
                continue
            if self.entry:
                name = self.new if "/" in paths.norm_rel(m["name"]) else os.path.basename(paths.norm_rel(self.new))
                keep = {k: v for k, v in m.items() if k not in ("name", "url", "hash", "hash_type")}
                entries[i] = {"name": name, **self.entry, **keep}
            else:
                del entries[i]


def _is_path(v: str) -> bool:
    """A plain folder/file: not a sentence, a link or a full path."""
    try:
        return "," not in v and not v.startswith(("/", "\\")) and len(paths.safe_rel_path(v)) <= 250
    except ValueError:
        return False


def _load(p: str) -> tuple[bytes, dict]:
    with open(p, "rb") as f:
        raw = f.read()
    wf = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(wf, dict):
        raise ValueError("not a workflow")
    return raw, wf


def _text(wf: dict, raw: bytes) -> bytes:
    """The changed workflow as it was laid out before (one line, or indented; its line ends)."""
    bom = raw.startswith(b"\xef\xbb\xbf")
    lines = b"\n" in raw.strip()
    step = re.match(rb"[\xef\xbb\xbf\s]*\{\r?\n([ \t]+)", raw)
    kw = {"indent": step[1].decode() if step else 2} if lines else {} if b'": ' in raw[:2000] else {"separators": (",", ":")}

    def once(pairs):
        d = dict(pairs)
        if len(d) != len(pairs):
            raise ValueError("it can't be written the way it was read")
        return d
    json.loads(raw.decode("utf-8-sig"), object_pairs_hook=once)  # (a name given twice: one of the two would be lost)
    try:
        out = json.dumps(wf, ensure_ascii=False, **kw).encode("utf-8")
    except UnicodeEncodeError:  # (half an emoji, cut off by some node)
        out = json.dumps(wf, **kw).encode("ascii")
    if json.dumps(json.loads(out.decode("utf-8"))) != json.dumps(wf):
        raise ValueError("it can't be written the way it was read")
    if b"Infinity" in out and b"Infinity" not in raw:  # (a number too big for Python)
        raise ValueError("it can't be written the way it was read")
    tail = raw[len(raw.rstrip()):]
    if b"\r\n" in raw:
        out = out.replace(b"\n", b"\r\n")
    return (b"\xef\xbb\xbf" if bom else b"") + out + tail


def _files() -> list[tuple[str, str]]:
    """[(name as shown, path)] of the saved workflows, one that is reached by two names once."""
    out, seen = [], set()
    for root, p in workflows.workflow_files():
        real = os.path.normcase(os.path.realpath(p))
        if real not in seen:
            seen.add(real)
            out.append((os.path.relpath(p, root).replace("\\", "/"), p))
    return out


def plan(section: str, old: str, new: str) -> dict:
    s = _Swap(section, old, new)
    files, unreadable, unsure = [], 0, 0
    for rel, p in _files():
        try:
            _raw, wf = _load(p)
            done, left = s.run(wf)
        except (OSError, ValueError, RecursionError, AttributeError, TypeError):
            unreadable += 1
            continue
        unsure += bool(left)
        if done:
            user, _, path = rel.partition("/")
            files.append({"file": rel, "user": user, "path": path, "places": done})
    return {"old": s.old, "new": s.new, "section": s.section, "files": sorted(files, key=lambda f: f["file"].lower()),
            "unsure": unsure, "unreadable": unreadable, "link": s.entry, "lora_manager": s.lm_sure, "only": s.same_name == 1}


def _write(p: str, data: bytes, was: bytes | None = None) -> None:
    """was: only while the file still holds this, looked at right before every try (it can take seconds to get in when
    another program has the file open, and ComfyUI can save it in that time)."""
    tmp = f"{p}.{os.getpid()}.smf-tmp"
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        for i in range(10):
            try:
                if was is not None:
                    with open(p, "rb") as f:
                        if f.read() != was:
                            raise ValueError("it was saved again just now")
                os.replace(tmp, p)
                return
            except PermissionError:
                if i == 9:
                    raise
                time.sleep(0.05 * (i + 1))
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _runs_dir() -> str:
    return os.path.join(config.local_dir(), "workflow_backups")


def _new_run() -> str:
    at, n = time.strftime("%Y%m%d-%H%M%S"), 1
    while True:
        d = os.path.join(_runs_dir(), at + (f"-{n}" if n > 1 else ""))
        try:
            os.makedirs(d)
            return d
        except FileExistsError:
            n += 1


def _why(ex: Exception) -> str:
    return "another program has it open, or it can't be written" if isinstance(ex, PermissionError) else str(ex)


def apply(section: str, old: str, new: str, files: list) -> dict:
    """Changes these workflows (as plan() named them) -> {id, changed: [file], places, skipped: [{file, why}]}."""
    with _lock:
        s = _Swap(section, old, new)
        wanted = {f for f in files if isinstance(f, str)} if isinstance(files, list) else set()
        todo, skipped = [], []
        for rel, p in _files():
            if rel not in wanted:
                continue
            wanted.discard(rel)
            try:
                raw, wf = _load(p)
                done, _left = s.run(wf)
                if done:
                    todo.append({"file": rel, "path": os.path.realpath(p), "raw": raw, "out": _text(wf, raw), "places": done})
                else:
                    skipped.append({"file": rel, "why": "it doesn't use the old version any more"})
            except Exception as ex:
                skipped.append({"file": rel, "why": _why(ex)})
        skipped += [{"file": f, "why": "it isn't there any more"} for f in sorted(wanted)]
        if not todo:
            return {"id": None, "changed": [], "places": 0, "skipped": skipped}
        # the copies and the list first: from here on, whatever happens can be taken back
        run = _new_run()
        for t in todo:
            copy = os.path.join(run, *t["file"].split("/"))
            try:
                os.makedirs(os.path.dirname(copy), exist_ok=True)
                with open(copy, "wb") as f:
                    f.write(t["raw"])
                    f.flush()
                    os.fsync(f.fileno())
                with open(copy, "rb") as f:
                    if f.read() != t["raw"]:
                        raise OSError("it reads back differently")
            except OSError as ex:
                raise OSError(f"the backup of {t['file']} couldn't be written ({ex.strerror or ex})") from None
        note = {"v": 1, "id": os.path.basename(run), "at": time.time(), "section": s.section, "old": s.old, "new": s.new,
                "files": [{"file": t["file"], "path": t["path"], "before": _sha(t["raw"]), "after": _sha(t["out"])} for t in todo]}
        _save_note(run, note)
        changed, places = [], 0
        for t in todo:
            try:
                _write(t["path"], t["out"], t["raw"])
                changed.append(t["file"])
                places += t["places"]
            except (OSError, ValueError) as ex:
                skipped.append({"file": t["file"], "why": _why(ex)})
        if len(changed) < len(todo):  # (from here on the list says what was changed, not what was going to be)
            note["files"] = [f for f in note["files"] if f["file"] in changed]
            if not changed:
                note["undone"] = time.time()
            try:
                _save_note(run, note)
            except OSError:
                pass  # (undo tells by itself which files were never written)
        return {"id": note["id"] if changed else None, "changed": changed, "places": places, "skipped": skipped}


def _save_note(d: str, note: dict) -> None:
    _write(os.path.join(d, NOTE), json.dumps(note, ensure_ascii=False, indent=1).encode("utf-8", "surrogatepass"))


def _read_note(d: str) -> dict | None:
    try:
        with open(os.path.join(d, NOTE), encoding="utf-8", errors="surrogatepass") as f:
            n = json.load(f)
        return n if isinstance(n, dict) and isinstance(n.get("files"), list) and n.get("id") == os.path.basename(d) else None
    except (OSError, ValueError):
        return None


def _open_notes() -> list[dict]:
    """What can still be taken back, newest first."""
    notes = [_read_note(os.path.dirname(p)) for p in glob.glob(os.path.join(glob.escape(_runs_dir()), "*", NOTE))]
    return sorted((n for n in notes if n and not n.get("undone")), key=lambda n: n.get("at") or 0, reverse=True)


def runs() -> list[dict]:
    """The changes that can still be taken back, newest first: [{id, at, old, new, files: [file]}]."""
    return [{"id": n["id"], "at": n.get("at"), "old": n.get("old"), "new": n.get("new"), "files": [f["file"] for f in n["files"] if not f.get("done")]}
            for n in _open_notes()[:20]]


def undo(run: str) -> dict:
    """Puts the workflows of one change back -> {restored: [file], kept: [{file, why}]}. A file that isn't what the change
    wrote any more (saved since, moved, deleted) is left alone; its copy stays in the backup folder. The change is
    offered again for the files that can still be put back later: in use now, away, or changed once more since."""
    if not isinstance(run, str) or not _RUN.fullmatch(run):
        raise ValueError("Unknown change.")
    with _lock:
        d = os.path.join(_runs_dir(), run)
        note = _read_note(d)
        if not note:
            raise ValueError("The list of that change isn't there any more.")
        if note.get("undone"):
            raise ValueError("That change was taken back already.")
        later = {}
        for n in _open_notes():
            if n["id"] != run and (n.get("at") or 0) >= (note.get("at") or 0):
                later.update({(os.path.normcase(f["path"]), f["after"]): 1 for f in n["files"] if not f.get("done")})
        restored, kept = [], []
        for f in note["files"]:
            if f.get("done"):
                continue
            try:
                with open(f["path"], "rb") as x:
                    there = x.read()
                now = _sha(there)
                if now == f["before"]:  # (it was never written)
                    f["done"] = True
                    continue
                if now != f["after"]:
                    if (os.path.normcase(f["path"]), now) in later:
                        kept.append({"file": f["file"], "why": "it was changed to yet another version after this: undo that change first"})
                    else:
                        kept.append({"file": f["file"], "why": "it was saved again since, so it keeps your changes"})
                        f["done"] = True
                    continue
                with open(os.path.join(d, *f["file"].split("/")), "rb") as x:
                    raw = x.read()
                if _sha(raw) != f["before"]:
                    raise ValueError("its backup is damaged")
                _write(f["path"], raw, there)
                f["done"] = True
                restored.append(f["file"])
            except FileNotFoundError:
                kept.append({"file": f["file"], "why": "it, or its backup, isn't there any more"})
            except (OSError, ValueError) as ex:
                kept.append({"file": f["file"], "why": _why(ex)})
        if all(f.get("done") for f in note["files"]):
            note["undone"] = time.time()
        try:
            _save_note(d, note)
        except OSError:
            log.warning("[Model Librarian] couldn't note that a change of workflows was taken back (%s)", d)
        return {"restored": restored, "kept": kept, "backup": d if kept else None}
