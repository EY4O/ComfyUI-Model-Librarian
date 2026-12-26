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
    A.config.save({"archive_dir": arch + "2"})
    A.tiering.reset_cache()
    d = L.publish()
    check(d["archive"]["checkpoints"] == [os.path.join(arch + "2", "checkpoints")] and len(d["archive"]["loras"]) == 1, "another archive that is away: its folders, not the old one's")
    A.tiering._there = there
    os.rename(arch + "-away", arch)
    A.config.save({"archive_dir": arch})
    A.tiering.reset_cache()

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
    A, _ = load("ComfyA")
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
    print("ALL PASSED" if not check.failed else f"FAILED: {check.failed}")
    raise SystemExit(1 if check.failed else 0)


if __name__ == "__main__":
    main()
