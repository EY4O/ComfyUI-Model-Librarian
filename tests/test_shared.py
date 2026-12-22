"""Behavioural tests for shared data + LoRA Manager matching (fake ComfyUI installs)."""
import atexit
import importlib
import json
import multiprocessing as mp
import os
import shutil
import sys
import tempfile
import time
import types

PLUGIN = os.environ.get("SMF_PLUGIN") or os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

# A suite run by itself keeps to the repository too (tests/run_all.py does this for a whole run):
# throwaway folders go into tests/out (ignored by git) unless the temp folder already points
# there, and a real API key in the environment never reaches a test.
_OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "out")


def _in_out(path: str) -> bool:
    try:
        return os.path.commonpath([os.path.abspath(path), _OUT]) == _OUT
    except ValueError:  # another drive
        return False


if not _in_out(tempfile.gettempdir()):
    tempfile.tempdir = os.path.join(_OUT, "tmp")
    os.makedirs(tempfile.tempdir, exist_ok=True)
    for _k in ("TEMP", "TMP", "TMPDIR"):  # (worker processes, and whatever the plugin itself puts in the temp folder)
        os.environ[_k] = tempfile.tempdir
for _k in ("CIVITAI_API_KEY", "HF_TOKEN", "SMF_ALLOWED_HOSTS"):
    os.environ.pop(_k, None)

ROOT = tempfile.mkdtemp(prefix="smf_test_")
atexit.register(lambda: getattr(globals().get("check"), "failed", 1) or shutil.rmtree(ROOT, ignore_errors=True))  # kept after a failure, to look at
MODELS = os.path.join(ROOT, "SM", "Data", "Models")
LORA = os.path.join(MODELS, "Lora")


def fake_install(name):
    base = os.path.join(ROOT, "SM", "Data", "Packages", name)
    user = os.path.join(base, "user")
    os.makedirs(user, exist_ok=True)
    with open(os.path.join(base, "extra_model_paths.yaml"), "w") as f:
        f.write(f"stability_matrix:\n  loras: {LORA}\n  checkpoints: {os.path.join(MODELS, 'StableDiffusion')}\n")
    return base, user


def load_smf(base, user):
    """Fresh import of the plugin modules for a given fake install."""
    fp = types.ModuleType("folder_paths")
    fp.base_path = base
    fp.__file__ = os.path.join(base, "folder_paths.py")
    fp.get_user_directory = lambda: user
    fp.folder_names_and_paths = {"loras": ([LORA], set())}
    fp.get_folder_paths = lambda k: [LORA] if k == "loras" else []

    def names(k):
        out = []
        for dp, _, fns in os.walk(LORA):
            for fn in fns:
                out.append(os.path.relpath(os.path.join(dp, fn), LORA))
        return out if k == "loras" else []
    fp.get_filename_list = names
    fp.get_full_path = lambda k, n: os.path.join(LORA, n)
    sys.modules["folder_paths"] = fp
    for m in [m for m in sys.modules if m == "smf" or m.startswith("smf.")]:
        del sys.modules[m]
    if PLUGIN not in sys.path:
        sys.path.insert(0, PLUGIN)
    import smf.routes  # noqa: F401  (registers every merger)
    return importlib.import_module("smf")


def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        check.failed += 1
check.failed = 0


def seed_legacy(user, tag, model_path):
    d = os.path.join(user, "sm_model_fetcher")
    os.makedirs(d, exist_ok=True)
    w = lambda n, o: json.dump(o, open(os.path.join(d, n), "w"))
    w("config.json", {"civitai_token": f"tok-{tag}", "vram_gb": 8.0 if tag == "A" else 24.0})
    w("registry.json", {"version": 1, "entries": {
        f"{tag.lower()}.safetensors": {"filename": f"{tag}.safetensors", "url": "https://x/" + tag, "updated": 1},
        "both.safetensors": {"filename": "both.safetensors", "url": "https://x/both-" + tag,
                             "updated": 5 if tag == "B" else 2}}})
    st = os.stat(model_path)
    w("hash_cache.json", {os.path.abspath(model_path): {"size": st.st_size, "mtime": st.st_mtime, "sha256": "ab" * 32}})
    w("organize_log.json", {"runs": [{"id": "run" + tag, "kind": "organize", "time": 10 if tag == "A" else 20, "moves": []}]})
    w("civitai_not_found.json", {"dead" + tag: 1})


def worker(args):
    base, user, n, tag = args
    smf = load_smf(base, user)
    for i in range(n):
        smf.registry.remember(f"{tag}{i}.safetensors", f"https://x/{tag}{i}", source="test")
    return True


def main():
    os.makedirs(os.path.join(LORA, "Illustrious"), exist_ok=True)
    os.makedirs(os.path.join(MODELS, "StableDiffusion"), exist_ok=True)
    model = os.path.join(LORA, "Illustrious", "styleX.safetensors")
    open(model, "wb").write(b"\0" * 1024)
    open(os.path.join(LORA, "loose.ckpt"), "wb").write(b"\0" * 10)
    open(os.path.join(LORA, "notalora.gguf"), "wb").write(b"\0" * 10)

    baseA, userA = fake_install("ComfyA")
    baseB, userB = fake_install("ComfyB")
    seed_legacy(userA, "A", model)
    seed_legacy(userB, "B", model)
    shared = os.path.join(MODELS, ".sm_model_fetcher")

    # ---- install A starts: detects SM, migrates
    smf = load_smf(baseA, userA)
    smf.routes.register(type("R", (), {"get": lambda *a: (lambda f: f), "post": lambda *a: (lambda f: f),
                                       "patch": lambda *a: (lambda f: f), "delete": lambda *a: (lambda f: f)})())
    check(smf.config.shared_dir() and os.path.samefile(smf.config.shared_dir(), shared), "shared dir = Data/Models/.sm_model_fetcher")
    cfg = smf.config.load()
    check(cfg["civitai_token"] == "tok-A" and cfg["vram_gb"] == 8.0, "A: token local, settings seeded from A")
    shared_cfg = json.load(open(os.path.join(shared, "config.json")))
    check("civitai_token" not in shared_cfg and "share_data" not in shared_cfg, "no secrets in shared config.json")
    check(smf.hashing.cached(model) == "ab" * 32, "legacy abspath hash entry rekeyed and still hits")

    # ---- install B starts: merges into existing shared data
    smf = load_smf(baseB, userB)
    smf.routes.register(type("R", (), {"get": lambda *a: (lambda f: f), "post": lambda *a: (lambda f: f),
                                       "patch": lambda *a: (lambda f: f), "delete": lambda *a: (lambda f: f)})())
    cfg = smf.config.load()
    check(cfg["civitai_token"] == "tok-B", "B keeps its own token")
    check(cfg["vram_gb"] == 8.0, "B sees shared settings (first install's settings win)")
    reg = json.load(open(os.path.join(shared, "registry.json")))["entries"]
    check({"a.safetensors", "b.safetensors", "both.safetensors"} <= set(reg), "registry union of A and B")
    check(reg["both.safetensors"]["url"].endswith("both-B"), "registry conflict -> newest 'updated' wins")
    log = json.load(open(os.path.join(shared, "organize_log.json")))["runs"]
    check([r["id"] for r in log] == ["runA", "runB"], "undo history union, time ordered")
    nf = json.load(open(os.path.join(shared, "civitai_not_found.json")))
    check({"deadA", "deadB"} <= set(nf), "not-found cache union")
    check(len(smf.config.migrate_to_shared()) == 0, "migration runs once per install")

    # ---- settings save in shared mode
    smf.config.save({"vram_gb": 16, "civitai_token": "new-B"})
    check(json.load(open(os.path.join(shared, "config.json")))["vram_gb"] == 16.0, "save writes settings to shared")
    check(json.load(open(os.path.join(userB, "sm_model_fetcher", "config.json")))["civitai_token"] == "new-B", "save writes token locally")
    try:
        smf.config.save({"vram_gb": "lots"})
        check(False, "a VRAM that isn't a number rejected")
    except ValueError:
        check(True, "a VRAM that isn't a number -> ValueError (400), not a crash")

    # ---- hash cache batching + rename
    smf.hashing.store(model, "cd" * 32)
    smf.hashing.flush()
    hc = json.load(open(os.path.join(shared, "hash_cache.json")))
    check(hc["version"] == 2 and any(e["sha256"] == "cd" * 32 for e in hc["entries"].values()), "hash flush writes v2 format")
    newp = os.path.join(LORA, "Illustrious", "styleY.safetensors")
    os.rename(model, newp)
    smf.hashing.rename(model, newp)
    smf.hashing.flush()
    check(smf.hashing.cached(newp) == "cd" * 32, "hash follows a rename")
    os.rename(newp, model)
    smf.hashing.rename(newp, model)
    smf.hashing.flush()

    # ---- another process changes the file: reload picked up
    hc = json.load(open(os.path.join(shared, "hash_cache.json")))
    for e in hc["entries"].values():
        e["sha256"] = "ef" * 32
    time.sleep(0.05)  # a later write: not inside the same clock tick as our own flush
    json.dump(hc, open(os.path.join(shared, "hash_cache.json"), "w"))
    time.sleep(3.2)
    got = smf.hashing.cached(model)
    check(got == "ef" * 32, "external hash cache change reloaded")

    # ---- concurrent writers from four processes (two installs each)
    tags = ("pa", "pb", "pc", "pd")
    with mp.Pool(4) as pool:
        pool.map(worker, [(baseA, userA, 30, t) if i % 2 == 0 else (baseB, userB, 30, t) for i, t in enumerate(tags)])
    reg = json.load(open(os.path.join(shared, "registry.json")))["entries"]
    n = sum(1 for k in reg if k.startswith(tags))
    check(n == 120, f"no lost registry updates across processes ({n}/120)")
    check(not [f for f in os.listdir(shared) if f.endswith((".lock", ".tmp", ".stale"))], "no stray lock/tmp files")

    # ---- lock edge cases
    cfg, real_open = smf.config, os.open
    p = os.path.join(shared, "locktest.json")
    lock = p + ".lock"
    denied = []

    def delete_pending_open(path, flags, *a):  # Windows: the lock file is still being deleted
        if str(path).endswith(".lock") and len(denied) < 3:
            denied.append(path)
            raise PermissionError(13, "Permission denied")
        return real_open(path, flags, *a)
    os.open = delete_pending_open
    try:
        with cfg.file_lock(p):
            held = os.path.exists(lock)
    finally:
        os.open = real_open
    check(len(denied) == 3 and held, "PermissionError creating the lock = busy, not 'go ahead unlocked'")
    check(not os.path.exists(lock), "lock released")

    open(lock, "w").write("12345")
    os.utime(lock, (time.time() - 100,) * 2)
    t = time.time()
    with cfg.file_lock(p, stale=30):
        held = os.path.getmtime(lock) > time.time() - 5
    check(held and time.time() - t < 2, "lock left by a crashed process is taken over")
    check(not [f for f in os.listdir(shared) if f.startswith("locktest")], "stale lock cleaned up")

    open(lock, "w").write("777")  # looked stale to a waiter, but it's fresh by the time it acts
    cfg._break_stale(lock, 30)
    check(open(lock).read() == "777" and not [f for f in os.listdir(shared) if f.endswith(".stale")],
          "a fresh lock is put back untouched")
    os.remove(lock)

    with cfg.file_lock(p, timeout=0.6, stale=30):
        os.utime(lock, (time.time() - 10,) * 2)
        time.sleep(0.6)
        age = time.time() - os.path.getmtime(lock)
    check(age < 1, "holder keeps its lock fresh (heartbeat), so it never looks stale")

    open(lock, "w").write("12345")  # a live holder that never lets go
    t = time.time()
    with cfg.file_lock(p, timeout=0.5, stale=30):
        waited = time.time() - t
    check(0.4 < waited < 3 and os.path.exists(lock), "hung holder: give up after timeout, leave its lock alone")
    os.remove(lock)

    # ---- toggle sharing off -> local, back on -> shared
    smf.config.save({"share_data": False})
    check(not smf.config.shared_dir() and smf.config.load()["vram_gb"] == 16.0, "sharing off keeps current settings locally")
    smf.config.save({"share_data": True})
    check(bool(smf.config.shared_dir()), "sharing back on")

    # ---- many threads asking where the shared folder is at the same moment (a background job and a request)
    import threading
    want, wrong = smf.config.shared_dir(), []
    for _ in range(40):
        smf.config.reset_shared()
        gate = threading.Barrier(8)

        def ask():
            gate.wait()
            got = smf.config.shared_dir()
            if got != want:
                wrong.append(got)
        ts = [threading.Thread(target=ask) for _ in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        if smf.config.shared_dir() != want:
            wrong.append(smf.config.shared_dir())
    check(not wrong, f"asked by 8 threads at once, 40 times over: every one gets the shared folder ({len(wrong)} got {set(wrong) or 'it'})")
    check(not [f for f in os.listdir(want) if f.startswith(".probe.")], "...and no probe file is left in it")

    # ---- LoRA Manager name resolution
    inv = smf.paths.Inventory()
    check(inv.find_lm("styleX")[0] == "present", "LM: bare stem in a subfolder resolves")
    check(inv.find_lm("Illustrious/styleX")[0] == "present", "LM: folder/stem resolves")
    check(inv.find_lm("Pony/styleX")[0] == "present", "LM: wrong folder falls back to basename (like LM)")
    check(inv.find_lm("loose")[0] == "present", "LM: .ckpt LoRA resolves")
    check(inv.find_lm("notalora")[0] == "missing", "LM: .gguf isn't an LM LoRA")
    check(inv.find_lm("nope")[0] == "missing", "LM: missing name")
    g = smf.scanrefs.lm_group("Pony/newOne", inv)
    check(g["status"] == "missing" and g["dest"].replace("\\", "/").endswith("Lora/Pony/newOne.safetensors"),
          "LM missing -> dest keeps requested name + .safetensors")
    check(g["search_name"] == "newOne.safetensors", "LM search name has an extension")
    check(smf.scanrefs.lm_group(model[:-12], inv)["status"] == "present", "LM absolute path that exists")
    check(smf.net.is_civitai("https://civitai.red/api/download/models/1"), "civitai.red gets the CivitAI key")

    print("\nFAILED: %d" % check.failed if check.failed else "\nALL PASSED")
    shutil.rmtree(ROOT, ignore_errors=True)
    sys.exit(1 if check.failed else 0)


if __name__ == "__main__":
    main()
