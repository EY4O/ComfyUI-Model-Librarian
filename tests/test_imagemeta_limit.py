"""The size limit for metadata read from a PNG is a real limit: a compressed value is unpacked up to
the limit and dropped when there is more, so a picture of a few KB can't fill the memory.

smf/imagemeta.py is shared byte for byte with the Gallery, so it is loaded here by itself, the way
the Gallery's copy runs: it must not need anything else of Model Librarian. Every picture is made here."""
import ast
import importlib.util
import json
import os
import struct
import time
import tracemalloc
import zlib

import test_shared as T

check = T.check
SIG = b"\x89PNG\r\n\x1a\n"
MB = 1024 * 1024


def chunk(kind: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)


def png(*chunks: bytes) -> bytes:
    return SIG + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)) + b"".join(chunks) + chunk(b"IEND", b"")


def packed(byte: bytes, n: int) -> bytes:
    """n times one byte, compressed, without ever holding the n bytes."""
    c, out, block = zlib.compressobj(9), [], byte * MB
    for _ in range(n // MB):
        out.append(c.compress(block))
    out.append(c.compress(byte * (n % MB)))
    return b"".join(out) + c.flush()


def text(key: str, value: bytes) -> bytes:
    return chunk(b"tEXt", key.encode() + b"\0" + value)


def ztxt(key: str, stream: bytes) -> bytes:
    return chunk(b"zTXt", key.encode() + b"\0\0" + stream)


def itxt(key: str, value: bytes, compressed: bool = True) -> bytes:
    return chunk(b"iTXt", key.encode() + b"\0" + (b"\1" if compressed else b"\0") + b"\0\0\0" + value)


def main():
    path = os.path.join(T.PLUGIN, "smf", "imagemeta.py")
    tree = ast.parse(open(path, encoding="utf-8").read())
    imports = [(n.level if isinstance(n, ast.ImportFrom) else 0, n.module if isinstance(n, ast.ImportFrom) else a.name)
               for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names]
    check(all(level == 0 and not str(mod).startswith("smf") for level, mod in imports),
          f"imagemeta.py imports nothing of Model Librarian, so the Gallery can use the same file ({sorted({m for _, m in imports})})")
    spec = importlib.util.spec_from_file_location("imagemeta_alone", path)
    im = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(im)
    LIMIT = im.MAX_TEXT
    check(LIMIT == 32 * MB, "one metadata value may be up to 32 MB")

    # ---- what pictures really hold is read as before
    wf = json.dumps({"nodes": [{"id": i, "type": "KSampler", "widgets_values": [i, "fixed", 28]} for i in range(400)]})
    got = im.read(png(text("parameters", b"a red fox, Steps: 20"), ztxt("workflow", zlib.compress(wf.encode("latin-1"))),
                      itxt("prompt", zlib.compress("café, 東京".encode())), itxt("note", "plain ünïcode".encode(), compressed=False)))
    check(got["format"] == "png" and got["text"] == {"parameters": "a red fox, Steps: 20", "workflow": wf, "prompt": "café, 東京", "note": "plain ünïcode"},
          "plain and compressed values (tEXt, zTXt, iTXt) are read as before")

    # ---- a small picture whose value unpacks to far more than the limit
    bomb = packed(b"a", 200 * MB)
    pic = png(ztxt("workflow", bomb), text("parameters", b"still here"))
    tracemalloc.start()
    t0 = time.time()
    got = im.read(pic)["text"]
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    check("workflow" not in got, f"a {len(pic) // 1024} KB picture whose value unpacks to 200 MB: the value is dropped "
          f"({'dropped' if 'workflow' not in got else 'kept, %d MB of text' % (len(got['workflow']) // MB)})")
    # (unpacking keeps the blocks and the joined result for a moment: twice the limit and a little more with plain zlib,
    # as in ComfyUI's Python, less with the zlib-ng of Python 3.14 and later. Without a limit it would be 200 MB and more.)
    check(peak < 3 * LIMIT, f"...and reading it never took more than the limit allows ({peak / MB:.1f} MB at most, {time.time() - t0:.1f} s)")
    check(got.get("parameters") == "still here", "...while the picture's other values are still read")
    del got
    got = im.read(png(itxt("prompt", bomb), text("parameters", b"still here")))["text"]
    check("prompt" not in got and got.get("parameters") == "still here", "the same for the other kind of compressed value (iTXt)")
    del got, bomb, pic

    # ---- exactly at the limit, and one byte over
    got = im.read(png(ztxt("workflow", packed(b"w", LIMIT))))["text"]
    check(len(got.get("workflow") or "") == LIMIT, "a value of exactly 32 MB is kept whole")
    del got
    got = im.read(png(ztxt("workflow", packed(b"w", LIMIT + 1))))["text"]
    check("workflow" not in got, "one byte more and it is dropped, not cut short")
    del got

    # ---- many values in one picture: together they have a limit too
    total = getattr(im, "MAX_UNPACKED", None)
    check(total == 2 * LIMIT, "all the compressed values of one picture together may be up to 64 MB")
    part = packed(b"p", 24 * MB)
    got = im.read(png(*[ztxt(f"k{i}", part) for i in range(6)], text("parameters", b"still here")))["text"]
    kept = sum(len(v) for k, v in got.items() if k.startswith("k"))
    check(kept == 48 * MB and sorted(got) == ["k0", "k1", "parameters"],
          f"six values of 24 MB each: the first two are kept, and the rest isn't unpacked ({kept // MB} MB kept: {sorted(got)})")
    del got
    got = im.read(png(ztxt("workflow", part), *[ztxt("workflow", part) for _ in range(8)], ztxt("prompt", part)))["text"]
    check(sorted(got) == ["prompt", "workflow"], f"a name that comes again isn't unpacked again: the first one counts ({sorted(got)})")
    del got, part

    # ---- broken streams are skipped, as before
    whole = zlib.compress(wf.encode())
    got = im.read(png(ztxt("cut", whole[:len(whole) // 2]), ztxt("junk", b"not zlib at all"), ztxt("empty", b""), itxt("cut2", whole[:-5]),
                      chunk(b"zTXt", b"nokey"), chunk(b"iTXt", b"k\0"), ztxt("workflow", whole)))["text"]
    check(got == {"workflow": wf}, f"a value cut short or not compressed data at all is skipped, and the next one is read ({sorted(got)})")
    got = im.read(png(ztxt("workflow", whole[:len(whole) // 2]), ztxt("workflow", whole)))["text"]
    check(got == {"workflow": wf}, "a broken value doesn't stand in the way of a good one with the same name")

    print("\nFAILED: %d" % check.failed if check.failed else "\nALL PASSED")
    return 1 if check.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
