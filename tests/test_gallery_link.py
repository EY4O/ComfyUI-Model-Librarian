"""What the Gallery is told: where the models are (folders.json, GET /gallery/where)."""
import json
import os
import shutil
import types

import test_shared as T

check = T.check
FILE = os.path.join(T.MODELS, ".sm_model_fetcher", "folders.json")
SM = os.path.join(T.MODELS, "StableDiffusion")


def load(name, **more):
    """A ComfyUI with its own folders besides the shared ones -> (smf, its own loras folder)"""
    base, user = T.fake_install(name)
    smf = T.load_smf(base, user)
    own = os.path.join(base, "models", "loras")
    os.makedirs(own, exist_ok=True)
    fp = smf.paths.folder_paths
    fp.folder_names_and_paths = {"loras": ([own, T.LORA], set()), "checkpoints": ([SM], set()), "Lora": ([T.LORA], set()),
                                 "unet": ([os.path.join(base, "models", "unet")], set()), "vae": ([os.path.join(base, "models", "vae")], set()), **more}
    fp.get_folder_paths = lambda k: list(fp.folder_names_and_paths[k][0])
    fp.add_model_folder_path = lambda k, p, is_default=False: fp.folder_names_and_paths.setdefault(k, ([], set()))[0].append(p)
    return smf, own


def main():
    for d in (T.LORA, SM):
        os.makedirs(d, exist_ok=True)
    A, ownA = load("ComfyA")
    L = A.gallery_link
    d = L.publish()
    on_disk = json.load(open(FILE, encoding="utf-8"))
    check(d == on_disk, "the file and the answer say the same")
    check((d["v"], d["ml"], os.path.normcase(d["data_dir"])) == (1, A.ext.plugin_version(), os.path.normcase(os.path.dirname(FILE))), "version, plugin and data folder")
    check(d["folders"]["loras"] == [ownA, T.LORA] and d["folders"]["checkpoints"] == [SM], f"every folder of a type once, ComfyUI's own too ({d['folders']})")
    check([os.path.basename(p) for p in d["folders"]["diffusion_models"]] == ["unet"] and "vae" not in json.dumps(d["folders"]), "a type under its older name counts; other types aren't listed")
    check(d["archive"] == {"checkpoints": [], "diffusion_models": [], "loras": []}, "no archive: empty lists")

    # ---- written only when something changed
    was = os.stat(FILE).st_mtime_ns
    check(L.publish()["at"] == d["at"] and os.stat(FILE).st_mtime_ns == was, "nothing changed: the file isn't written again")

    # ---- the archive: connected, then away
    arch = os.path.join(T.ROOT, "Archive")
    os.makedirs(os.path.join(arch, "Lora"))  # (an archive with Stability Matrix's names)
    A.config.save({"archive_dir": arch})
    A.tiering.register_folders()
    d = L.publish()
    check(d["archive"] == {"checkpoints": [], "diffusion_models": [], "loras": [os.path.join(arch, "Lora")]}, f"connected: the archive's folders that are there ({d['archive']})")
    check(not any(p.startswith(arch) for p in d["folders"]["loras"]), "...and they aren't listed as folders in use")
    there, A.tiering._there = A.tiering._there, lambda *a: False
    os.rename(arch, arch + "-away")
    A.tiering.reset_cache()
    d = L.publish()
    check(d["archive"]["loras"] == [os.path.join(arch, "Lora")], "away: still listed, under the name it has there")
    A.config.update_json(L.FILE, {}, lambda x: x["installs"][next(iter(x["installs"]))]["archive"].update(loras=5))
    check(L.publish()["archive"]["loras"], "away, and what was said about it can't be read: the archive's own folder")
    A.config.save({"archive_dir": arch + "2"})
    A.tiering.reset_cache()
    d = L.publish()
    check(d["archive"]["checkpoints"] == [os.path.join(arch + "2", "checkpoints")] and len(d["archive"]["loras"]) == 1, "another archive that is away: its folders, not the old one's")
    A.tiering._there = there
    os.rename(arch + "-away", arch)
    A.config.save({"archive_dir": arch})
    A.tiering.reset_cache()

    # ---- the first model of a type goes to the archive: told without a restart
    os.makedirs(os.path.join(T.MODELS, "StableDiffusion"), exist_ok=True)
    told = []
    real, A.gallery_link.publish_soon = A.gallery_link.publish_soon, lambda *a: told.append(1)
    A.tiering._run_job("archive", [])
    A.gallery_link.publish_soon = real
    check(told == [1], "after models went to the archive or came back, the Gallery is told")

    # ---- the fast drive's copies are copies
    fast = os.path.join(T.ROOT, "Fast")
    os.makedirs(os.path.join(fast, "loras"))
    A.config.save({"fast_dir": fast})
    A.fastcache.reset()
    A.paths.folder_paths.add_model_folder_path("loras", os.path.join(fast, "loras"))
    check(fast not in json.dumps(L.publish()).replace("\\\\", "\\"), "the fast drive isn't listed")

    # ---- two ComfyUIs on one data folder
    B, ownB = load("ComfyB")
    d = B.gallery_link.publish()
    check(d["folders"]["loras"] == [ownB, T.LORA, ownA], f"a second ComfyUI: both ones' folders ({d['folders']['loras']})")
    check(d["archive"]["loras"] == [os.path.join(arch, "Lora")], "...and the archive they share")
    # B isn't started again: what it said about the archive is old once the setting they share is changed
    A, _ = load("ComfyA")
    A.config.save({"archive_dir": ""})
    A.tiering.reset_cache()  # (as the Settings route does)
    check(A.gallery_link.publish()["archive"]["loras"] == [], "the archive turned off in one: gone, whatever the other said last")
    A.config.save({"archive_dir": arch})
    A.tiering.reset_cache()
    A.gallery_link.publish()
    was = os.stat(FILE).st_mtime_ns
    B, _ = load("ComfyB")
    B.gallery_link.publish()
    A, _ = load("ComfyA")
    A.gallery_link.publish()
    check(os.stat(FILE).st_mtime_ns == was, "two that take turns don't write the same thing over and over")
    # a folder inside the archive that only one of the two lists
    extra = os.path.join(arch, "mine")
    os.makedirs(extra)
    A.paths.folder_paths.add_model_folder_path("loras", extra)
    A.gallery_link.publish()
    B, _ = load("ComfyB")
    check(extra in B.gallery_link.publish()["archive"]["loras"], "a folder in the archive that only the other ComfyUI lists stays")
    d = json.load(open(FILE))
    for x in d["installs"].values():
        x["folders"]["loras"].append(None)
    json.dump(d, open(FILE, "w"))
    A, _ = load("ComfyA")
    check(None not in A.gallery_link.publish()["folders"]["loras"], "a damaged entry in the file is left out, and the file is put right")
    os.rmdir(extra)
    A.gallery_link.publish()
    check(set(A.gallery_link.publish()["folders"]["loras"]) == {ownA, ownB, T.LORA}, "neither takes the other's out")
    shutil.rmtree(os.path.join(T.ROOT, "SM", "Data", "Packages", "ComfyB"))
    check(A.gallery_link.publish()["folders"]["loras"] == [ownA, T.LORA], "a ComfyUI that was removed goes from the list")

    # ---- a file nobody can use, and a folder that can't be written
    open(FILE, "w").write("[1, 2")
    check(A.gallery_link.publish()["folders"]["loras"] == [ownA, T.LORA] and json.load(open(FILE))["v"] == 1, "a damaged file is made again")
    json.dump({"installs": {"x": 5, "y": {"folders": {"loras": [7, "rel/ative"]}}}, "archive": 3}, open(FILE, "w"))
    check(A.gallery_link.publish()["folders"]["loras"] == [ownA, T.LORA], "...and so is one with odd things in it")
    os.remove(FILE)
    upd = A.config.update_json
    A.config.update_json = lambda *a: (_ for _ in ()).throw(PermissionError("read-only"))
    check(A.gallery_link.publish()["folders"]["loras"] == [ownA, T.LORA] and not os.path.exists(FILE), "a data folder that can't be written: the answer is still right")
    A.config.update_json = upd

    # ---- who is answered
    req = lambda ip, **h: types.SimpleNamespace(remote=ip, headers=h)  # noqa: E731
    ok = A.gallery_link.from_this_pc
    check(all(ok(req(ip)) for ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1", "127.8.8.8")), "a program on this PC is answered")
    check(not any(ok(req(ip)) for ip in ("192.168.1.20", "::ffff:192.168.1.20", "10.0.0.2", "", None, "unix")), "another PC isn't")
    check(not ok(req("127.0.0.1", **{"X-Forwarded-For": "8.8.8.8"})) and not ok(req("127.0.0.1", **{"CF-Connecting-IP": "8.8.8.8"})), "nor one that comes through a proxy or tunnel on this PC")
    # ---- your pictures with a model (gallery_use.json, the Gallery's)
    L, use = A.gallery_link, os.path.join(os.path.dirname(FILE), "gallery_use.json")
    lora = lambda n: {"section": "loras", "name": n}  # noqa: E731
    put = lambda d: open(use, "w", encoding="utf-8").write(d if isinstance(d, str) else json.dumps(d))  # noqa: E731
    check(L.pictures("loras", "ink.safetensors") is None and L.annotate([lora("ink.safetensors")]) == [lora("ink.safetensors")] and L._with([{"folder": "loras", "rel": "ink.safetensors"}]) == {}, "no file: nothing is said")
    put({"v": 1, "at": 1, "gallery": "1.41.0", "models": {"lora": {"ink v1.5": {"n": 340, "last": 1766600000, "s": [[0.7, 210, 4.1], [1.0, 130, 4.5], [0.5, 3, None]]}, "two": {"n": 5, "last": 9, "s": []}},
         "checkpoint": {"flux": {"n": 9, "last": 1766600001, "s": []}}}})
    check(L.pictures("loras", "Ink v1.5.safetensors") == {"n": 340, "last": 1766600000, "s": 0.7, "best": 1.0}, "how many, when, the usual strength and the best rated")
    check(L.pictures("diffusion_models", "Flux.gguf") == {"n": 9, "last": 1766600001, "s": None, "best": None}, "a diffusion model counts as a checkpoint; no strengths")
    check(L.pictures("loras", "nope")["at"] == 1, "in none: with when the Gallery counted")
    both = [{"folder": "diffusion_models", "rel": "flux.safetensors"}, {"folder": "diffusion_models", "rel": "flux.gguf"}]
    check(L._with(both)["pictures"]["n"] == 9, "two files of one name with different endings share their count: said once")
    check(L.pictures("loras", "flux.safetensors")["n"] == 0 and L.pictures("vae", "flux.safetensors") is None, "no entry: in none; a type the Gallery doesn't count: nothing")
    two = [{"folder": "loras", "rel": "Pony\\ink v1.5.safetensors"}, {"folder": "loras", "rel": "two.safetensors"}, {"folder": "loras", "rel": "x/two.safetensors"}]
    check(L._with(two) == {"pictures": {"n": 345, "last": 1766600000, "s": 0.7}}, f"a model in several files: together, one name counted once ({L._with(two)})")
    for bad in ("{", "[]", {"v": 2, "models": {"lora": {}}}, {"v": 1, "models": 5}, "[" * 100000):
        put(bad)
        check(L.pictures("loras", "two.safetensors") is None and os.path.exists(use), f"a file that can't be used says nothing, and stays as the Gallery left it: {str(bad)[:30]}")
    put({"v": 1, "models": {"lora": {"a": 5, "b": {"n": "x"}, "c": {"n": 2, "last": "y", "s": [[1], None, ["a", 2, 3], [0.6, 2, "z"]]}, "d": {"n": True}, "e": {"n": int("9" * 400)}, "f": {"n": float("inf")}}, "checkpoint": None}})
    check([L.pictures("loras", x)["n"] for x in "abdef"] == [0] * 5 and L.pictures("loras", "c") == {"n": 2, "last": None, "s": 0.6, "best": None} and L.pictures("checkpoints", "a")["n"] == 0, "odd entries are left out")

    # ---- the Gallery's own words for it, when its repository is beside this one
    there = os.path.join(T.PLUGIN, "..", "Model-Librarian-Gallery")
    if os.path.isfile(os.path.join(there, "mlgallery", "modeluse.py")):
        src = open(os.path.join(there, "mlgallery", "mllink.py"), encoding="utf-8").read()
        check(all(e in src.split("MODEL_EXTS = ")[1].split(")")[0] for e in L._ENDINGS), "the same file endings are left off as in the Gallery")

    print("ALL PASSED" if not check.failed else f"FAILED: {check.failed}")
    raise SystemExit(1 if check.failed else 0)


if __name__ == "__main__":
    main()
