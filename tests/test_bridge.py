"""Metadata bridge: LoRA Manager .metadata.json <-> Stability Matrix .cm-info.json."""
import json
import os
import shutil
import sys

import test_shared as T

check = T.check


def mk(name, data=b"\0" * 32):
    p = os.path.join(T.LORA, name)
    open(p, "wb").write(data)
    return p


def main():
    os.makedirs(T.LORA, exist_ok=True)
    base, user = T.fake_install("Bridge")
    smf = T.load_smf(base, user)
    stem = lambda p: os.path.splitext(p)[0]  # noqa: E731
    sha_a = "a1" * 32

    # 1) LM has CivitAI data, no SM info; LM has a .webp preview
    a = mk("fromLM.safetensors", b"\1" * 40)
    open(stem(a) + ".webp", "wb").write(b"RIFFwebp")
    json.dump({"file_name": "fromLM", "model_name": "From LM", "file_path": a.replace("\\", "/"), "sha256": sha_a,
               "base_model": "Illustrious", "preview_url": (stem(a) + ".webp").replace("\\", "/"),
               "civitai": {"id": 11, "modelId": 1, "name": "v1", "baseModel": "Illustrious", "trainedWords": ["tw1"],
                           "model": {"name": "From LM", "type": "LORA", "tags": ["style"]},
                           "creator": {"username": "maker"},
                           "files": [{"name": "fromLM.safetensors", "id": 5, "primary": True,
                                      "hashes": {"SHA256": sha_a.upper(), "AutoV2": "A1A1A1A1A1"}}],
                           "images": [{"url": "https://img/1.jpg", "type": "image"}]}},
              open(stem(a) + ".metadata.json", "w"))

    # 2) SM has CivitAI data, LM entry is bare (LM hashed it but never fetched)
    b = mk("fromSM.safetensors", b"\2" * 40)
    json.dump({"ModelId": 2, "ModelName": "From SM", "VersionId": 22, "VersionName": "v2", "BaseModel": "Pony",
               "ModelType": "LORA", "Tags": ["char"], "TrainedWords": ["tw2"], "AuthorUsername": "smuser",
               "Hashes": {}, "ThumbnailImageUrl": "https://img/2.jpg"}, open(stem(b) + ".cm-info.json", "w"))
    json.dump({"file_name": "fromSM", "model_name": "fromSM", "file_path": b.replace("\\", "/"), "sha256": "b2" * 32,
               "base_model": "", "preview_url": "", "civitai": {}, "from_civitai": False, "favorite": True},
              open(stem(b) + ".metadata.json", "w"))

    # 3) SM data, no LM file, hashed by us -> new LM entry; 4) same but not hashed -> skipped
    c = mk("newLM.safetensors", b"\3" * 40)
    smf.hashing.store(c, "c3" * 32)
    json.dump({"ModelId": 3, "VersionId": 33, "ModelName": "New", "Hashes": {"SHA256": ("c3" * 32).upper()}},
              open(stem(c) + ".cm-info.json", "w"))
    d = mk("unhashed.safetensors", b"\4" * 40)
    json.dump({"ModelId": 4, "VersionId": 44, "ModelName": "Unhashed"}, open(stem(d) + ".cm-info.json", "w"))
    # 5) SM hash disagrees with the file -> never create LM metadata from it
    e = mk("mismatch.safetensors", b"\5" * 40)
    smf.hashing.store(e, "e5" * 32)
    json.dump({"ModelId": 5, "VersionId": 55, "Hashes": {"SHA256": "FF" * 32}}, open(stem(e) + ".cm-info.json", "w"))

    p = smf.bridge.plan(["loras"])
    acts = {it["name"]: it["actions"] for it in p["items"]}
    check(acts.get("fromLM.safetensors") == ["to_sm", "preview"], f"LM-only model: write SM info + copy preview ({acts.get('fromLM.safetensors')})")
    check(acts.get("fromSM.safetensors") == ["sha_to_sm", "to_lm"], f"SM-only CivitAI data: fill LM + SHA to SM ({acts.get('fromSM.safetensors')})")
    check(acts.get("newLM.safetensors") == ["new_lm"], "hashed LoRA with SM data: create LM entry")
    skipped = {s["name"]: s["why"] for s in p["skipped"]}
    check("unhashed.safetensors" in skipped and "unhashed.safetensors" not in acts, "unhashed: skipped, not trusted")
    check("mismatch.safetensors" in skipped and "doesn't match" in skipped["mismatch.safetensors"], "SHA mismatch: skipped with reason")

    r = smf.bridge.apply([it["id"] for it in p["items"]])
    check(r["failed"] == 0 and r["lm_sections"] == ["loras"], "apply ok; LM rebuild requested for loras")

    cm = json.load(open(stem(a) + ".cm-info.json"))
    check(cm["ModelId"] == 1 and cm["VersionId"] == 11 and cm["BaseModel"] == "Illustrious", "SM info from LM: ids + base model")
    check(cm["Hashes"] == {"SHA256": sha_a.upper()}, "SM info: SHA256 (SM's format has no AutoV2 field)")
    check(cm["TrainedWords"] == ["tw1"] and cm["AuthorUsername"] == "maker", "SM info: trigger words + author")
    check(os.path.isfile(stem(a) + ".preview.webp"), "preview copied as <stem>.preview.webp")

    lm = json.load(open(stem(b) + ".metadata.json"))
    check(lm["civitai"]["id"] == 22 and lm["civitai"]["modelId"] == 2 and lm["from_civitai"], "LM filled from SM: ids")
    check(lm["model_name"] == "From SM" and lm["base_model"] == "Pony" and lm["civitai"]["trainedWords"] == ["tw2"], "LM: name, base model, triggers")
    check(lm["favorite"] is True and lm["sha256"] == "b2" * 32, "LM's own fields (favorite, sha256) untouched")
    check(json.load(open(stem(b) + ".cm-info.json"))["Hashes"]["SHA256"] == ("b2" * 32).upper(), "SM gets LM's SHA256")

    new = json.load(open(stem(c) + ".metadata.json"))
    check(new["sha256"] == "c3" * 32 and new["civitai"]["id"] == 33 and new["hash_status"] == "completed", "new LM entry with verified hash")
    check(new["file_path"] == c.replace("\\", "/") and new["file_name"] == "newLM", "new LM entry: path + stem")
    check(not os.path.exists(stem(d) + ".metadata.json") and not os.path.exists(stem(e) + ".metadata.json"), "nothing created from untrusted hashes")

    p2 = smf.bridge.plan(["loras"])
    check(not p2["items"], f"second run: already in sync ({[i['actions'] for i in p2['items']]})")

    # ---- "Only missing information is added; nothing is deleted" (the confirm text) is true
    # 6) the user gave the model a name, a base model and tags in LoRA Manager; SM has the CivitAI data
    k = mk("keep.safetensors", b"\6" * 40)
    json.dump({"ModelId": 6, "VersionId": 66, "ModelName": "CivitAI Name", "VersionName": "v6", "BaseModel": "Pony", "ModelType": "LORA",
               "Tags": ["style", "anime"], "TrainedWords": ["tw6", "mine"], "ThumbnailImageUrl": "https://img/6.jpg",
               "Hashes": {"SHA256": ("d6" * 32).upper()}}, open(stem(k) + ".cm-info.json", "w"))
    json.dump({"file_name": "keep", "model_name": "My own name", "file_path": k.replace("\\", "/"), "sha256": "d6" * 32, "base_model": "Illustrious",
               "tags": ["mine", "style"], "notes": "my notes", "favorite": True, "from_civitai": False, "preview_url": "",
               "civitai": {"trainedWords": ["mine"], "model": {"name": "Named here", "tags": ["a"]}, "images": [{"url": "https://img/own.jpg", "type": "image"}]}},
              open(stem(k) + ".metadata.json", "w"))
    # 7) what LoRA Manager puts in by itself for a model it knows nothing about counts as empty
    ph = mk("placeholder.safetensors", b"\7" * 40)
    json.dump({"ModelId": 7, "VersionId": 77, "ModelName": "Real Name", "BaseModel": "SDXL 1.0", "Tags": ["concept"]}, open(stem(ph) + ".cm-info.json", "w"))
    json.dump({"file_name": "placeholder", "model_name": "placeholder", "file_path": ph.replace("\\", "/"), "sha256": "e7" * 32, "base_model": "Unknown",
               "tags": [], "civitai": None}, open(stem(ph) + ".metadata.json", "w"))
    # 8) LoRA Manager's file can't be read (half-written here), SM has data and the file is hashed
    bl = mk("badLM.safetensors", b"\x08" * 40)
    smf.hashing.store(bl, "f8" * 32)
    json.dump({"ModelId": 8, "VersionId": 88, "ModelName": "Bad LM"}, open(stem(bl) + ".cm-info.json", "w"))
    half = b'{"file_name": "badLM", "model_name": "My name for it", "notes": "written by hand, the on'
    open(stem(bl) + ".metadata.json", "wb").write(half)
    # 9) SM's file can't be read (another program saved it as UTF-16), LoRA Manager has the CivitAI data
    bs = mk("badSM.safetensors", b"\x09" * 40)
    utf16 = json.dumps({"ModelId": 9, "ModelName": "Kept as it is", "UserTitle": "mine"}).encode("utf-16")
    open(stem(bs) + ".cm-info.json", "wb").write(utf16)
    json.dump({"file_name": "badSM", "model_name": "Bad SM", "file_path": bs.replace("\\", "/"), "sha256": "a9" * 32, "base_model": "Pony",
               "civitai": {"id": 99, "modelId": 9, "name": "v9", "model": {"name": "Bad SM", "type": "LORA"}}}, open(stem(bs) + ".metadata.json", "w"))

    p3 = smf.bridge.plan(["loras"])
    acts = {it["name"]: it["actions"] for it in p3["items"]}
    check(acts.get("keep.safetensors") == ["to_lm"] and acts.get("placeholder.safetensors") == ["sha_to_sm", "to_lm"], f"(set-up: two models to fill in LoRA Manager: {acts})")
    check("badLM.safetensors" not in acts, f"a LoRA Manager file that can't be read: nothing is planned for it ({acts.get('badLM.safetensors')})")
    check("to_sm" not in (acts.get("badSM.safetensors") or []), f"a Stability Matrix file that can't be read: no new one is planned ({acts.get('badSM.safetensors')})")
    r = smf.bridge.apply([it["id"] for it in p3["items"]])
    check(r["failed"] == 0, f"apply ok ({[x for x in r['results'] if not x['ok']]})")
    lm = json.load(open(stem(k) + ".metadata.json"))
    check(lm["model_name"] == "My own name" and lm["base_model"] == "Illustrious", f"the name and base model set in LoRA Manager stay ({lm['model_name']!r}, {lm['base_model']!r})")
    check(lm["tags"] == ["mine", "style", "anime"], f"tags: the missing one is added, none is removed ({lm['tags']})")
    civ = lm["civitai"]
    check(civ["id"] == 66 and civ["modelId"] == 6 and civ["baseModel"] == "Pony" and lm["from_civitai"] is True, "what was missing is filled in: the CivitAI ids and base model")
    check(civ["trainedWords"] == ["mine", "tw6"] and civ["model"]["name"] == "Named here" and civ["model"]["tags"] == ["a", "style", "anime"]
          and civ["images"] == [{"url": "https://img/own.jpg", "type": "image"}],
          f"...inside the CivitAI block too: its own name, trigger words and picture stay ({civ['trainedWords']}, {civ['model']}, {civ['images']})")
    check(lm["notes"] == "my notes" and lm["favorite"] is True and lm["sha256"] == "d6" * 32, "LoRA Manager's other fields are untouched")
    lm = json.load(open(stem(ph) + ".metadata.json"))
    check(lm["model_name"] == "Real Name" and lm["base_model"] == "SDXL 1.0" and lm["tags"] == ["concept"] and lm["civitai"]["id"] == 77,
          f"LoRA Manager's stand-ins (the file's name as the name, 'Unknown' as the base model) are filled ({lm['model_name']!r}, {lm['base_model']!r})")
    check(open(stem(bl) + ".metadata.json", "rb").read() == half, "the LoRA Manager file that can't be read is exactly as it was")
    check(open(stem(bs) + ".cm-info.json", "rb").read() == utf16, "the Stability Matrix file that can't be read is exactly as it was")
    for name, path in (("badLM.safetensors", bl), ("badSM.safetensors", bs)):  # a plan made before the file went bad
        e = next(x for x in smf.library.build("loras") if x["name"] == name)
        done = smf.bridge._apply_one(e, ["to_sm", "sha_to_sm", "to_lm", "new_lm", "description"])
        check(not done, f"...also when an older plan still lists work for it: nothing is done, and nothing is reported as done ({name}: {done})")
    check(open(stem(bl) + ".metadata.json", "rb").read() == half and open(stem(bs) + ".cm-info.json", "rb").read() == utf16, "...and both files are still as they were")
    check(not smf.bridge.plan(["loras"])["items"], "after it, a second run finds nothing to do")

    # ---- fetching a model's details again (Library > Fetch details again) keeps what the source doesn't state
    W = smf.smmeta.write_cm_info
    f = mk("refetch.safetensors", b"\x0a" * 40)
    json.dump({"ModelId": 10, "ModelName": "Old name", "ModelType": "LORA", "Nsfw": True, "Tags": ["t"], "ImportedAt": "2026-01-01T00:00:00+00:00",
               "UserTitle": "mine"}, open(stem(f) + ".cm-info.json", "w"))
    W(f, {"modelId": 10, "versionId": 100, "modelName": "New name", "tags": []}, overwrite=True)  # a sparse answer: no type, nothing about NSFW
    cm = json.load(open(stem(f) + ".cm-info.json"))
    check(cm["ModelType"] == "LORA" and cm["Nsfw"] is True, f"a source that doesn't state the model's type or whether it is NSFW leaves both as they are ({cm['ModelType']!r}, {cm['Nsfw']})")
    check(cm["ModelName"] == "New name" and cm["VersionId"] == 100 and cm["Tags"] == ["t"] and cm["UserTitle"] == "mine" and cm["ImportedAt"].startswith("2026-01-01"),
          "...while what it does state is taken over, and the rest of the file stays")
    W(f, {"modelId": 10, "versionId": 100, "type": "Checkpoint", "nsfw": True}, overwrite=True)
    cm = json.load(open(stem(f) + ".cm-info.json"))
    check(cm["ModelType"] == "Checkpoint" and cm["Nsfw"] is True, "a type the source states is written")
    json.dump({"ModelId": 10, "ModelType": "", "Nsfw": False}, open(stem(f) + ".cm-info.json", "w"))
    W(f, {"modelId": 10, "nsfw": True}, overwrite=True)
    cm = json.load(open(stem(f) + ".cm-info.json"))
    check(cm["ModelType"] == "Unknown" and cm["Nsfw"] is True, "an empty type gets 'Unknown' as before, and NSFW is switched on when the source says so")
    open(stem(f) + ".cm-info.json", "wb").write(utf16)
    check(W(f, {"modelId": 10, "modelName": "New name", "type": "LORA"}, overwrite=True) is None and open(stem(f) + ".cm-info.json", "rb").read() == utf16,
          "a file that can't be read is never replaced, also not by fetching the details again")
    os.remove(stem(f) + ".cm-info.json")
    check(W(f, {"modelId": 10, "modelName": "New name"}) and json.load(open(stem(f) + ".cm-info.json"))["ModelName"] == "New name", "with no file there, one is written as before")

    print("\nFAILED: %d" % check.failed if check.failed else "\nALL PASSED")
    shutil.rmtree(T.ROOT, ignore_errors=True)
    sys.exit(1 if check.failed else 0)


if __name__ == "__main__":
    main()
