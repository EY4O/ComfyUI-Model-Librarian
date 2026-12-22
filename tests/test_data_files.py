"""The data files (smf/config.py): one that can't be read is never taken for an empty one and written over, and
when the data folder changes the data follows it. Made-up notes, recipes and characters only."""
import base64
import json
import os
import shutil
import sys
import time

import test_shared as T

check = T.check
os.environ["APPDATA"] = os.path.join(T.ROOT, "appdata")  # (no Comfy Desktop config of another suite's making)
for k in ("CIVITAI_API_KEY", "HF_TOKEN"):
    os.environ.pop(k, None)  # the settings tests here read the saved keys, never a real one

TOKEN = "tok-test-not-real"
KEY = "0123456789abcdefnotarealkey"
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 24
pic = "data:image/webp;base64," + base64.b64encode(WEBP).decode()


def plain(name, cfg=None):
    """A ComfyUI by itself: no Stability Matrix, no shared models folder, so its data is in its own user folder."""
    base = os.path.join(T.ROOT, name, "ComfyUI")
    user = os.path.join(base, "user")
    local = os.path.join(user, "sm_model_fetcher")
    os.makedirs(local, exist_ok=True)
    if cfg is not None:
        with open(os.path.join(local, "config.json"), "w", encoding="utf-8") as f:
            json.dump(cfg, f)
    return base, user, local


def start(base, user):
    """A start of ComfyUI: the plugin loaded afresh, then what routes.register does first for the data."""
    smf = T.load_smf(base, user)
    smf.config.migrate_to_shared()
    return smf


def raw(p):
    with open(p, "rb") as f:
        return f.read()


def put(p, data):
    with open(p, "wb") as f:
        f.write(data)


def aside(folder, name):
    return sorted(f for f in os.listdir(folder) if f.startswith(name + ".unreadable-"))


def told(cfg, name):
    return [n for n in cfg.notices(cfg.load()) if n["kind"] == "unreadable" and n["title"].startswith(name)]


def same(a, b):
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


# ================================================================ a data file that can't be read
def damaged():
    base, user, local = plain("Damage", {"share_data": False, "civitai_token": TOKEN})
    smf = start(base, user)
    cfg, notes, reg = smf.config, smf.notes, smf.registry
    d = cfg.data_dir()
    check(same(d, local), "a ComfyUI by itself keeps its data in its own user folder")
    for i in range(3):
        notes.save("loras", f"model{i}.safetensors", {"rating": 5, "note": f"my note {i}"})
        reg.remember(f"m{i}.safetensors", f"https://example.invalid/m{i}", source="test", sha256="ab" * 32)
    pn, pr = os.path.join(d, "notes.json"), os.path.join(d, "registry.json")

    # ---- a UTF-8 BOM isn't damage (Notepad, PowerShell 5)
    put(pr, b"\xef\xbb\xbf" + raw(pr))
    check(len(reg.all_entries()) == 3, "a file saved with a BOM reads as it did (before: as empty)")
    reg.remember("new.safetensors", "https://example.invalid/new", source="test")
    check(sorted(json.loads(raw(pr).decode("utf-8-sig"))["entries"]) == ["m0.safetensors", "m1.safetensors", "m2.safetensors", "new.safetensors"]
          and not aside(d, "registry.json"), "...and the next save adds to it (before: only the new entry was left)")

    # ---- each write: on the disk before it takes the file's name, and the old contents kept as <name>.bak
    events = []
    real_fsync, real_replace = os.fsync, os.replace
    os.fsync = lambda fd: (events.append("fsync"), real_fsync(fd))[1]
    os.replace = lambda a, b, **k: (events.append(("replace", os.path.basename(b))), real_replace(a, b, **k))[1]
    try:
        notes.save("loras", "model3.safetensors", {"rating": 3})
    finally:
        os.fsync, os.replace = real_fsync, real_replace
    check(("replace", "notes.json") in events and "fsync" in events[:events.index(("replace", "notes.json"))],
          "a write is flushed to the disk before it takes the file's name")
    check(len(json.loads(raw(pn + ".bak"))["models"]) == 3 and len(json.loads(raw(pn))["models"]) == 4,
          "the file as it was before its last change is kept as <name>.bak")

    # ---- cut short (a power cut, a full disk, a sync tool): put aside, and the copy from before the last change is used
    half = raw(pn)[: len(raw(pn)) // 2]
    put(pn, half)
    got = notes.load()
    kept = aside(d, "notes.json")
    check(len(got) == 3, f"notes.json cut in half: the notes from before its last change are read ({len(got)}; before: 0)")
    check(len(kept) == 1 and raw(os.path.join(d, kept[0])) == half, "...and the damaged file is put aside whole as notes.json.unreadable-<time>")
    notes.save("loras", "another.safetensors", {"rating": 1})
    after = json.loads(raw(pn))["models"]
    check(len(after) == 4 and all(any(f"model{i}" in k for k in after) for i in range(3)),
          f"...and the next save adds to them (before: only the new note was left) ({sorted(after)})")
    n = told(cfg, "notes.json")
    check(len(n) == 1 and kept[0] in n[0]["text"] and d in n[0]["text"] and "copy from before the last change" in n[0]["text"]
          and "ratings, notes and tags" in n[0]["text"], f"...and the panel is told: which file, where it was put, what is used instead ({n and n[0]['text']})")

    # ---- zero-filled, and no earlier copy: starts again, but the file is kept
    chars = smf.characters
    for nm in ("Aurelia", "Lumen"):
        chars.save_import({"name": nm, "tag": nm.lower()})
    pc = os.path.join(d, "characters.json")
    os.remove(pc + ".bak")
    zeros = b"\0" * os.path.getsize(pc)
    put(pc, zeros)
    check(chars.load()["characters"] == [], "characters.json zero-filled, no earlier copy: reads as no characters")
    chars.save_import({"name": "Newcomer", "tag": "newcomer"})
    kept = aside(d, "characters.json")
    check(len(kept) == 1 and raw(os.path.join(d, kept[0])) == zeros and [c["name"] for c in json.loads(raw(pc))["characters"]] == ["Newcomer"],
          "...the list starts again, and the file that couldn't be read is still there, put aside (before: written over)")
    n = told(cfg, "characters.json")
    check(n and "carries on without" in n[0]["text"] and "nothing was deleted" in n[0]["text"], "...and the panel says so")

    # ---- another encoding (saved as ANSI by an editor): not an exception on every read
    put(pn, json.dumps({"models": {"loras:x": {"note": "café"}}}, ensure_ascii=False).encode("cp1252"))
    try:
        got = notes.load()
        check(len(got) == 3 and len(aside(d, "notes.json")) == 2, f"a file in another encoding is put aside too ({len(got)} notes; before: UnicodeDecodeError on every read)")
    except Exception as ex:
        check(False, f"a file in another encoding is put aside too ({ex!r})")

    # ---- valid JSON of another shape
    put(pr, b"[]")
    try:
        n_reg = len(reg.all_entries())
        reg.remember("x.safetensors", "https://example.invalid/x", source="test")
        check(n_reg == 3 and len(aside(d, "registry.json")) == 1 and len(reg.all_entries()) == 4,
              "a list where the registry belongs: put aside, the earlier copy used (before: TypeError)")
    except Exception as ex:
        check(False, f"a list where the registry belongs: put aside ({ex!r})")
    put(os.path.join(d, "organize_log.json"), b"{}")
    check(cfg.read_json("organize_log.json", {"runs": []}) == {"runs": []} and not aside(d, "organize_log.json"),
          "a file holding {} reads like one that isn't there (before: KeyError 'runs' for the undo history)")

    # ---- it can't be read and it can't be moved: the change fails, and nothing is written over it
    pl = os.path.join(d, "model_links.json")
    put(pl, b"{ broken")

    def deny(a, b, **k):
        if os.path.basename(a) == "model_links.json":
            raise PermissionError(13, "in use")
        return real_replace(a, b, **k)
    os.replace = deny
    try:
        try:
            cfg.update_json("model_links.json", {"links": {}}, lambda data: data["links"].update(x={"file": "y"}))
            err = None
        except cfg.Unreadable as ex:
            err = str(ex)
        check(err and "Nothing was changed" in err and raw(pl) == b"{ broken", f"unreadable and unmovable: the change fails and the file is left as it is ({err})")
        check(cfg.read_json("model_links.json", {"links": {}}) == {"links": {}} and raw(pl) == b"{ broken", "...a plain read carries on without it")
        n = told(cfg, "model_links.json")
        check(len(n) == 1 and "couldn't be moved out of the way" in n[0]["text"], "...and the panel says which file it is")
    finally:
        os.replace = real_replace
    os.remove(pl)

    # ---- settings: a hand edit that leaves a trailing comma
    cfgp = os.path.join(local, "config.json")
    cfg.save({"vram_gb": 24, "folder_names": {"SDXL": "XL"}})
    cfg.save({"blur_nsfw": False})
    put(cfgp, raw(cfgp).rstrip().rstrip(b"}") + b",\n}")
    c = cfg.load()
    check(c["civitai_token"] == TOKEN and c["vram_gb"] == 24.0 and c["folder_names"] == {"SDXL": "XL"} and c["share_data"] is False,
          "config.json broken by a hand edit: the settings from before the last save are used (before: the defaults, and the key gone)")
    cfg.save({"nsfw_previews": True})
    after = json.loads(raw(cfgp))
    kept = aside(local, "config.json")
    check(after.get("civitai_token") == TOKEN and after.get("share_data") is False and same(cfg.data_dir(), local),
          "...the next Save keeps the key and doesn't turn sharing back on (before: key lost, data folder switched)")
    check(len(kept) == 1 and TOKEN.encode() in raw(os.path.join(local, kept[0])), "...and the edited file is put aside, not lost")

    # ---- settings written by an older version (no earlier copy): the defaults, but the file with the key is kept and named
    base2, user2, local2 = plain("NoCopy")
    put(os.path.join(local2, "config.json"), json.dumps({"civitai_token": TOKEN, "share_data": False, "vram_gb": 24}).encode()[:-1] + b",}")
    smf2 = start(base2, user2)
    c2 = smf2.config.load()
    kept = aside(local2, "config.json")
    n = told(smf2.config, "config.json")
    check(c2["civitai_token"] == "" and len(kept) == 1 and TOKEN.encode() in raw(os.path.join(local2, kept[0])),
          "config.json unreadable with no earlier copy: default settings, the file itself put aside with what was in it")
    check(n and "your settings" in n[0]["text"] and kept[0] in n[0]["text"], "...and the panel names it")
    smf2.config.save({"blur_nsfw": False})
    check(aside(local2, "config.json") == kept and TOKEN.encode() in raw(os.path.join(local2, kept[0])), "...a Save afterwards leaves it alone")
    smf3 = start(base2, user2)  # the next start: this ComfyUI no longer remembers the event, the file tells
    n = told(smf3.config, "config.json")
    check(len(n) == 1 and kept[0] in n[0]["text"] and "delete that file" in n[0]["text"], "...and it stays listed after a restart, until the file is deleted")

    # ---- the fast drive's list: damaged, it doesn't come out as "no copies"
    smf = start(base, user)
    fc = smf.fastcache
    fd = os.path.join(T.ROOT, "Fast")
    src = os.path.join(T.ROOT, "Library", "a.safetensors")
    os.makedirs(os.path.dirname(src), exist_ok=True)
    put(src, b"x")
    for k in ("checkpoints/a.safetensors", "checkpoints/b.safetensors", "loras/c.safetensors"):
        fc._update(fd, lambda e, k=k: e.__setitem__(k, {"section": k.split("/")[0], "name": k.split("/")[1], "source": src, "size": 1,
                                                       "mtime": 1.0, "sha256": "ab" * 32, "copied": 1.0, "extras": []}))
    pm = os.path.join(fd, "fast-drive.json")
    put(pm, raw(pm)[: len(raw(pm)) // 2])
    got = sorted(fc._read(fd))
    check(got == ["checkpoints/a.safetensors", "checkpoints/b.safetensors"] and len(aside(fd, "fast-drive.json")) == 1,
          f"fast-drive.json damaged: the copies listed before its last change are still listed ({got}; before: none)")
    smf.config.save({"fast_dir": fd})
    n = told(smf.config, "fast-drive.json")
    check(n and "copies on the fast drive" in n[0]["text"] and fd in n[0]["text"], "...and the panel is told, with the fast drive's folder")

    # ---- cleaning a key out of saved links (1.30.5) reaches the earlier copy too
    cfg, reg = smf.config, smf.registry
    data = json.loads(raw(pr))
    data["entries"]["keyed.safetensors"] = {"filename": "keyed.safetensors", "url": f"https://civitai.com/api/download/models/1?token={KEY}", "updated": 1}
    put(pr, json.dumps(data).encode())
    reg.remember("after.safetensors", "https://example.invalid/after", source="test")
    had = KEY.encode() in raw(pr + ".bak")
    n = reg.scrub()
    holders = [f for f in os.listdir(d) if os.path.isfile(os.path.join(d, f)) and KEY.encode() in raw(os.path.join(d, f))]
    check(had and not holders, f"a key in a saved link: gone from the file and from its earlier copy (in the copy before: {had}; still in: {holders}; rewritten: {n})")
    check("keyed.safetensors" in json.loads(raw(pr))["entries"] and "keyed.safetensors" in json.loads(raw(pr + ".bak"))["entries"],
          "...the entries themselves stay, in both")
    smf.hashing.flush()


# ================================================================ the data follows the data folder
def moves():
    # ---- a ComfyUI by itself, some weeks in: the user sets "Models folder" in Settings
    base, user, local = plain("Plain")
    smf = start(base, user)
    cfg, rs, notes, chars = smf.config, smf.recipe_store, smf.notes, smf.characters
    r1 = rs.save({"title": "Local recipe", "prompt": {"positive": "a fox"}})
    put(os.path.join(rs.folder(), r1["id"] + ".webp"), WEBP)
    r0 = rs.save({"title": "Old recipe", "prompt": {"positive": "a hare"}})
    notes.save("loras", "a.safetensors", {"rating": 4, "note": "local note"})
    aurelia = chars.save_import({"name": "Aurelia", "tag": "aurelia"}, pic)["character"]
    cfg.save({"headroom_gb": 2.5})
    check(same(cfg.data_dir(), local) and len(rs.list_recipes()) == 2 and os.path.isfile(chars.picture_file(aurelia["id"])), "to start with, the data is in the install's own folder")

    a_models = os.path.join(T.ROOT, "DriveA", "models")
    os.makedirs(a_models)
    rep = {}
    cfg.save({"models_root": a_models}, rep)
    A = os.path.join(a_models, ".sm_model_fetcher")
    check(same(cfg.data_dir(), A), "a Models folder set in Settings: the data folder is now in it")
    got = rs.list_recipes()
    check(sorted(r["title"] for r in got) == ["Local recipe", "Old recipe"] and os.path.isfile(os.path.join(A, "recipes", r1["id"] + ".webp")),
          f"the saved recipes and their pictures came along ({len(got)}; before: 0)")
    p = chars.picture_file(aurelia["id"])
    check(p and same(os.path.dirname(os.path.dirname(p)), A), "the character's picture came along")
    check(len(notes.load()) == 1 and len(chars.load()["characters"]) == 1 and cfg.load()["headroom_gb"] == 2.5, "the lists and the settings came along, as before")
    m = rep.get("moved") or {}
    check(A in m.get("text", "") and "2 recipes" in m["text"] and "1 character picture" in m["text"] and local in m["text"] and "Nothing was removed" in m["text"],
          f"the notice says where the data lives now and what was brought ({m.get('text')})")
    check(os.path.isfile(os.path.join(local, "recipes", r1["id"] + ".json")) and os.path.isfile(os.path.join(local, "notes.json")), "nothing was removed from the old place")
    check(any(n["kind"] == "moved" for n in cfg.notices()), "the same notice is there for the panel")

    # ---- more is added while shared; one recipe is deleted; then the Models folder is changed to another folder
    rs.save({"title": "Shared recipe", "prompt": {"positive": "a cat"}})
    rs.delete(r0["id"])
    notes.save("loras", "b.safetensors", {"rating": 5, "note": "written while shared"})
    smf.registry.remember("b.safetensors", "https://example.invalid/b", source="test")
    chars.save_import({"name": "Lumen", "tag": "lumen"}, pic)
    cfg.save({"headroom_gb": 3.0})
    b_models = os.path.join(T.ROOT, "DriveB", "models")
    os.makedirs(b_models)
    rep = {}
    cfg.save({"models_root": b_models}, rep)
    B = os.path.join(b_models, ".sm_model_fetcher")
    titles = sorted(r["title"] for r in rs.list_recipes())
    check(same(cfg.data_dir(), B) and titles == ["Local recipe", "Shared recipe"],
          f"Models folder changed: the recipes of the folder that was in use came along; the deleted one didn't come back from the install's old copy ({titles}; before: none)")
    check(len(notes.load()) == 2 and len(smf.registry.all_entries()) == 1 and len(chars.load()["characters"]) == 2,
          f"...and its lists, not the install's older copies (notes {len(notes.load())}, sources {len(smf.registry.all_entries())}, "
          f"characters {len(chars.load()['characters'])}; before: 1, 0, 1)")
    check(all(chars.picture_file(c["id"]) and same(os.path.dirname(os.path.dirname(chars.picture_file(c["id"]))), B) for c in chars.load()["characters"]),
          "...and both characters' pictures")
    check(cfg.load()["headroom_gb"] == 3.0, "...and the settings as they were there")
    m = rep.get("moved") or {}
    check(B in m.get("text", "") and A in m["text"] and "2 recipes" in m["text"] and "2 character pictures" in m["text"], f"...and the notice names both folders ({m.get('text')})")
    check(len([f for f in os.listdir(os.path.join(A, "recipes")) if f.endswith(".json")]) == 2 and os.path.isfile(os.path.join(A, "notes.json")),
          "...nothing was removed from the folder that was in use")

    # ---- the drive with that folder isn't connected at the next start
    notes.save("loras", "c.safetensors", {"note": "written in B"})
    smf.hashing.flush()
    away = b_models + "-unplugged"
    os.rename(b_models, away)
    smf = start(base, user)
    cfg, rs, notes, chars = smf.config, smf.recipe_store, smf.notes, smf.characters
    check(same(cfg.data_dir(), local), "the Models folder isn't there at a start: the data is kept with the install for now")
    n = [x for x in cfg.notices() if x["kind"] == "moved"]
    check(n and "can't be reached" in n[0]["text"] and B in n[0]["text"] and local in n[0]["text"], f"...and the panel says which folder can't be reached ({n and n[0]['text']})")
    rs.save({"title": "Made while away", "prompt": {"positive": "a crow"}})
    notes.save("loras", "d.safetensors", {"note": "written while away"})
    smf.hashing.flush()
    smf = start(base, user)
    check(not [x for x in smf.config.notices() if x["kind"] == "moved"], "...said once, not at every start while it is away")
    os.rename(away, b_models)
    smf = start(base, user)
    cfg, rs, notes, chars = smf.config, smf.recipe_store, smf.notes, smf.characters
    titles = sorted(r["title"] for r in rs.list_recipes())
    keys = sorted(k.split(":")[-1][0] for k in notes.load())
    check(same(cfg.data_dir(), B) and titles == ["Local recipe", "Made while away", "Shared recipe"] and keys == ["a", "b", "c", "d"],
          f"the drive is back: what was there is there, and what was made meanwhile is brought to it ({titles}, notes {keys})")

    # ---- sharing turned off: the data comes back to the install, with the settings
    rep = {}
    cfg.save({"share_data": False, "headroom_gb": 3.5}, rep)
    titles = sorted(r["title"] for r in rs.list_recipes())
    check(same(cfg.data_dir(), local) and titles == ["Local recipe", "Made while away", "Shared recipe"] and len(notes.load()) == 4
          and len(chars.load()["characters"]) == 2 and cfg.load()["headroom_gb"] == 3.5,
          f"sharing off: recipes, lists and settings are with the install again ({titles}, notes {len(notes.load())}; before: the install's old copies)")
    check(os.path.isfile(os.path.join(local, "recipes", "_deleted", r0["id"] + ".json")),
          "...a recipe deleted while sharing stays deleted there too (it goes to the install's _deleted folder)")
    m = rep.get("moved") or {}
    check(local in m.get("text", "") and "this ComfyUI only" in m["text"], f"...and the notice says so ({m.get('text')})")
    smf.hashing.flush()

    # ---- an install that shared its data under an older version: the recipes it left behind are brought, once
    os.makedirs(os.path.join(T.MODELS, "StableDiffusion"), exist_ok=True)
    os.makedirs(T.LORA, exist_ok=True)
    baseS, userS = T.fake_install("OldShare")
    localS = os.path.join(userS, "sm_model_fetcher")
    shared = os.path.join(T.MODELS, ".sm_model_fetcher")
    os.makedirs(os.path.join(localS, "recipes"), exist_ok=True)
    os.makedirs(shared, exist_ok=True)
    put(os.path.join(localS, "recipes", "aaaaaaaaaaaa.json"), json.dumps({"title": "Left behind", "created": 5}).encode())
    put(os.path.join(localS, "registry.json"), json.dumps({"version": 1, "entries": {"old.safetensors": {"filename": "old.safetensors", "url": "https://example.invalid/old", "updated": 1}}}).encode())
    put(os.path.join(shared, "registry.json"), json.dumps({"version": 1, "entries": {}}).encode())  # (the entry was removed there since)
    put(os.path.join(localS, "shared_migrated.json"), json.dumps({os.path.normcase(os.path.abspath(shared)): time.time() - 1000}).encode())
    smf = start(baseS, userS)
    titles = [r["title"] for r in smf.recipe_store.list_recipes()]
    check(same(smf.config.data_dir(), shared) and titles == ["Left behind"], f"after the update: recipes that stayed behind when sharing began are in the shared folder ({titles})")
    check(smf.registry.all_entries() == [], "...the lists, which the older version did bring, are not merged a second time")
    n = [x for x in smf.config.notices() if x["kind"] == "moved"]
    check(n and "stayed behind" in n[0]["text"] and "1 recipe" in n[0]["text"], f"...and the panel says what was brought ({n and n[0]['text']})")
    smf = start(baseS, userS)
    check(not [x for x in smf.config.notices() if x["kind"] == "moved"] and smf.config.migrate_to_shared() == [], "...once: the next start brings nothing")
    smf.hashing.flush()


damaged()
moves()
print("\nFAILED: %d" % check.failed if check.failed else "\nALL PASSED")
shutil.rmtree(T.ROOT, ignore_errors=True)
sys.exit(1 if check.failed else 0)
