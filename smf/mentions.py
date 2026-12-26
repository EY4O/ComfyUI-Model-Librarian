"""Names of model files inside other texts: a node that keeps its settings as JSON text, several names in one text box, a
model in many files that is loaded by its folder's name, a note. For questions where a name that is overlooked costs a
file; what a workflow surely loads is read in workflows.py.
"""
from __future__ import annotations

import json
import os
import re

from . import paths

_RUN = re.compile(r"[^\W_]+")
_EXTS = "|".join(x[1:] for x in sorted(paths.MODEL_EXTS, key=len, reverse=True))
_ENDS = re.compile(rf"\.(?:{_EXTS})(?![^\W_])")
_GOES_ON = re.compile(r"[\w-]|\.\w")
_APART = re.compile(r"[\r\n,;|\"'<>]+")
_LORA = re.compile(r"<lora:([^:>]+)", re.I)
_QUOTED = re.compile(r'"([^"\\]*(?:\\.[^"\\]*)*)', re.S)
# files that a loader finds by their folder: their own name says nothing
_PART = re.compile(r"-\d{5}-of-\d{5}$|^(?:model|pytorch_model|diffusion_pytorch_model|adapter_model|pytorch_lora_weights)(?:[-_.](?:fp16|fp32|bf16))*$")


def stem(name: str) -> str:
    b = paths.norm_rel(name).rsplit("/", 1)[-1].lower()
    return os.path.splitext(b)[0] if paths.is_model_value(b) else b


def walk(obj):
    """Every text and every dict in here, however deep, and those in a text that is JSON itself."""
    todo = [obj]
    while todo:
        x = todo.pop()
        if isinstance(x, dict):
            yield x
            todo += [*x.keys(), *x.values()]
        elif isinstance(x, (list, tuple)):
            todo += x
        elif isinstance(x, str) and x:
            if x.lstrip()[:1] in ("{", "["):
                try:
                    todo.append(json.loads(x))
                    continue
                except (ValueError, RecursionError):
                    pass
            yield x


def file_names(v: str) -> list[str]:
    """The model files a text names, when names are all it holds: one, several in a row, or JSON text with names in it."""
    out = []
    for s in walk(v):
        if isinstance(s, str):
            out += [p.strip() for p in _APART.split(s) if paths.is_model_value(p.strip())]
    return out


def loras(text: str) -> set[str]:
    """The LoRAs a text turns on: <lora:name:0.8>, also without a strength."""
    return {stem(n.strip()) for n in _LORA.findall(text)}


def torn(raw: bytes) -> list[str]:
    """The texts in a JSON file that can't be read as one, cut short or damaged: the whole, and each text in it."""
    text = raw.decode("utf-8", "replace")
    out = [text]
    for s in _QUOTED.findall(text):
        try:
            out.append(json.loads(f'"{s}"', strict=False))
        except ValueError:  # (cut off inside a \\u....)
            out.append(s)
    return out


def folders(rel: str) -> list[str]:
    """The names a loader may know this file by when it loads the folder: the last two folders on its way."""
    way = paths.norm_rel(rel).lower().split("/")
    return way[:-1][-2:] if _PART.search(stem(way[-1])) else []


class Known:
    """Model files (their paths in the model folders), to be found in texts."""

    def __init__(self, rels):
        self._at: dict[str, dict] = {}  # a name's first word -> (where that is in the name, how long it is) -> the names -> "" and "/"
        self._folders: set[str] = set()
        for rel in rels:
            self._add(stem(rel), "")
            for d in folders(rel):
                self._folders.add(d)
                self._add(d, "/")

    def _add(self, name: str, kind: str) -> None:
        first = _RUN.search(name)
        if first:
            self._at.setdefault(first[0], {}).setdefault((first.start(), len(name)), {}).setdefault(name, set()).add(kind)

    def find(self, text: str) -> set[str]:
        """-> the names (without folder and ending) of the files that this text names, and with a / after it the folders.
        Without its ending a name counts when it can't be a word of a sentence: with a digit or a _ in it, or alone."""
        low, out = text.lower(), set()
        alone = paths.norm_rel(low.strip()).rsplit("/", 1)[-1]
        if alone in self._folders:
            out.add(alone + "/")
        for m in _RUN.finditer(low):
            for (off, size), names in self._at.get(m[0], {}).items():
                at, end = m.start() - off, m.start() - off + size
                name = low[at:end] if at >= 0 else ""
                kinds = names.get(name)
                if not kinds or at and re.match(r"[\w-]", low[at - 1]):
                    continue
                if _ENDS.match(low, end):
                    if "" in kinds:
                        out.add(name)
                elif not _GOES_ON.match(low, end) and len(name) > 2 and re.search(r"[^\W\d_]", name) and (re.search(r"[\d_]", name) or name == alone and not name.isalpha()):
                    out.update(name + k for k in kinds)
        return out
