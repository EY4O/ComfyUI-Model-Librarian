"""CivitAI descriptions follow the model: saved in its .cm-info.json, read from any tool's sidecar,
synced with LoRA Manager, and shown as plain text (never the page's HTML)."""
import asyncio
import json
import os
import struct
import sys

import test_shared as T

check = T.check


def main():
    base, user = T.fake_install("DESC")
    os.makedirs(T.LORA, exist_ok=True)
    smf = T.load_smf(base, user)
    from smf import htmltext, smmeta, bridge

    # ---- HTML -> text
    t = htmltext.to_text('<p>Photoreal <b>characters</b>.</p><h3>Settings</h3><ul><li>8 steps</li><li>CFG 1</li></ul>'
                         '<p>See <a href="https://example.com/guide">my guide</a>, <a href="javascript:alert(1)">bad</a>'
                         ' and <a href="https://x.io">https://x.io</a>.</p><script>alert("x")</script><img src=x onerror=alert(1)>')
    check(t == "Photoreal characters.\n\nSettings\n• 8 steps\n• CFG 1\n\nSee my guide (https://example.com/guide), bad and https://x.io.",
          f"HTML becomes plain text: paragraphs, bullets, links as text; scripts and javascript: links dropped ({t!r})")
    check(htmltext.to_text(None) == "" and len(htmltext.to_text("<p>" + "a" * 30000 + "</p>")) == htmltext.MAX_CHARS + 1, "empty and very long descriptions")

    # ---- saved with the metadata
    model = os.path.join(T.LORA, "paper.safetensors")
    open(model, "wb").write(b"x" * 10)
    meta = {"modelId": 1, "modelName": "Paper Cut", "versionId": 11, "versionName": "v1", "modelDescription": "<p>Layered paper.</p>",
            "versionDescription": "<p>First release.</p>", "hashes": {"SHA256": "AB" * 32}}
    smmeta.write_cm_info(model, meta)
    cm = smmeta.read_cm_info(model)
    check(cm["ModelDescription"] == "<p>Layered paper.</p>" and cm["VersionDescription"] == "<p>First release.</p>", "written into .cm-info.json")
    check(smmeta.descriptions(model) == {"model": "<p>Layered paper.</p>", "version": "<p>First release.</p>"}, "read back")
    smmeta.write_cm_info(model, {**meta, "modelDescription": None, "versionDescription": None}, overwrite=True)
    check(smmeta.read_cm_info(model)["ModelDescription"] == "<p>Layered paper.</p>", "a refresh without one keeps the saved description")
    check(not smmeta.save_descriptions(model, "<p>other</p>", None), "save_descriptions doesn't replace a saved one")

    # ---- from LoRA Manager's sidecar, and synced both ways
    m2 = os.path.join(T.LORA, "lmonly.safetensors")
    open(m2, "wb").write(b"y")
    lm = {"model_name": "LM Model", "modelDescription": "<p>From LM.</p>", "sha256": "cd" * 32,
          "civitai": {"id": 22, "modelId": 2, "name": "v2", "description": "<p>LM version notes.</p>", "model": {"name": "LM Model"}}}
    json.dump(lm, open(smmeta.model_stem(m2) + ".metadata.json", "w"))
    check(smmeta.descriptions(m2) == {"model": "<p>From LM.</p>", "version": "<p>LM version notes.</p>"}, "LoRA Manager's descriptions are read too")
    check(bridge.cm_meta_from_lm(lm)["modelDescription"] == "<p>From LM.</p>", "LM -> SM metadata carries the description")
    smmeta.write_cm_info(m2, {"modelId": 2, "modelName": "LM Model", "versionId": 22})
    e = {"path": m2, "section": "loras"}
    acts, _ = bridge._actions(e)
    check("description" in acts, f"a description only one side has is offered for syncing ({acts})")
    bridge._apply_one(e, acts)
    check(smmeta.read_cm_info(m2).get("ModelDescription") == "<p>From LM.</p>", "synced LM -> SM")
    json.dump({**lm, "modelDescription": ""}, open(smmeta.model_stem(m2) + ".metadata.json", "w"))
    bridge._apply_one(e, bridge._actions(e)[0])
    check(smmeta.read_lm_metadata(m2)["modelDescription"] == "<p>From LM.</p>", "synced SM -> LM")
    check(bridge.lm_civitai_from_cm(smmeta.read_cm_info(m2)).get("description") == "<p>LM version notes.</p>", "version notes go to LM's civitai block")

    # ---- fetched once per model per session
    calls = []

    async def fake_get_json(url, params=None, timeout=30):
        calls.append(url)
        return {"description": "<p>From CivitAI.</p>"}
    smf.net.get_json = fake_get_json

    async def run():
        a = await smf.sources.with_description({"modelId": 7, "modelName": "X"})
        b = await smf.sources.with_description({"modelId": 7, "modelName": "X"})
        c = await smf.sources.with_description({"modelId": 8, "modelDescription": "<p>already</p>"})
        return a, b, c
    a, b, c = asyncio.run(run())
    check(a["modelDescription"] == "<p>From CivitAI.</p>" and b["modelDescription"] == a["modelDescription"] and len(calls) == 1,
          "the model page's description is fetched once per model")
    check(c["modelDescription"] == "<p>already</p>" and len(calls) == 1, "not fetched when the metadata has it")

    # ---- trigger words come with the open workflow's scan, for the LoRAs you have
    trig = os.path.join(T.LORA, "trig.safetensors")
    open(trig, "wb").write(b"t" * 10)
    smmeta.write_cm_info(trig, {"modelId": 3, "modelName": "Trig", "versionId": 33, "trainedWords": ["ohwx woman", "paper cut"]})
    inv = smf.paths.Inventory()
    items = smf.scanrefs.group([{"key": "a", "node_type": "LoraLoader", "widget": "lora_name", "value": "trig.safetensors"},
                                {"key": "b", "node_type": "Lora Loader (LoraManager)", "widget": "loras", "value": "trig", "lm": True},
                                {"key": "c", "node_type": "LoraLoader", "widget": "lora_name", "value": "gone.safetensors"}], inv)
    smf.scanrefs.add_details(items, inv)
    by = {(i["value"], bool(i.get("lm"))): i for i in items}
    check(by[("trig.safetensors", False)].get("trained_words") == ["ohwx woman", "paper cut"], "scan: a LoRA's trigger words come with it")
    check(by[("trig", True)].get("trained_words") == ["ohwx woman", "paper cut"], "scan: for a LoRA Manager loader's LoRA too")
    check("trained_words" not in by[("gone.safetensors", False)], "scan: none for a LoRA you don't have")

    # ---- ...and what the models are made for
    def model(rel, keys, folder=T.LORA, meta=None):
        head = json.dumps({**({"__metadata__": meta} if meta else {}), **{k: {"dtype": "F32", "shape": v, "data_offsets": [0, 4]} for k, v in keys.items()}}).encode()
        p = os.path.join(folder, rel)
        os.makedirs(folder, exist_ok=True)
        open(p, "wb").write(struct.pack("<Q", len(head)) + head + bytes(4))
        return p
    model("plain.safetensors", {"lora_unet_input_blocks_4_1_transformer_blocks_0_attn2_to_k.lora_down.weight": [4, 2048]})
    model("trained.safetensors", {"x.lora_down.weight": [4, 4]}, meta={"ss_sd_model_name": "ponyDiffusionV6XL.safetensors"})
    model("flux_guess.safetensors", {"x.lora_down.weight": [4, 4]})
    odd = model("odd.safetensors", {"x.lora_down.weight": [4, 4]})
    json.dump({"base_model": 5, "trained_words": 7}, open(os.path.splitext(odd)[0] + ".metadata.json", "w"))
    ck = model("il.safetensors", {"model.diffusion_model.input_blocks.0.0.weight": [320, 4]}, os.path.join(T.MODELS, "Ckpt"))
    smmeta.write_cm_info(ck, {"modelId": 4, "modelName": "IL", "versionId": 44, "baseModel": "Illustrious"})
    for n, junk in (("list_info", None), ("list_header", b"[1, 2]"), ("list_meta", b'{"__metadata__": [1], "x": {"shape": [1]}}')):  # odd files: the scan goes on
        p = model(n + ".safetensors", {"x.lora_down.weight": [4, 4]})
        if junk:
            open(p, "wb").write(struct.pack("<Q", len(junk)) + junk)
        else:
            open(os.path.splitext(p)[0] + ".cm-info.json", "w").write("[1]")
    fp = sys.modules["folder_paths"]
    was = fp.get_full_path, fp.get_filename_list, fp.get_folder_paths, fp.folder_names_and_paths
    dirs = {"loras": T.LORA, "checkpoints": os.path.join(T.MODELS, "Ckpt")}
    fp.folder_names_and_paths = {k: ([d], set()) for k, d in dirs.items()}
    fp.get_folder_paths = lambda k: [dirs[k]] if k in dirs else []
    fp.get_filename_list = lambda k: [n for n in os.listdir(dirs[k]) if n.endswith(".safetensors")] if k in dirs else []
    fp.get_full_path = lambda k, n: os.path.join(dirs[k], n) if k in dirs and os.path.isfile(os.path.join(dirs[k], n)) else None
    smf.paths.invalidate()
    inv = smf.paths.Inventory()
    items = smf.scanrefs.group([{"key": n, "node_type": "LoraLoader", "widget": "lora_name", "value": n + ".safetensors"} for n in ("plain", "trained", "flux_guess", "odd", "gone", "list_info", "list_header", "list_meta")]
                               + [{"key": "ck", "node_type": "CheckpointLoaderSimple", "widget": "ckpt_name", "value": "il.safetensors"},
                                  {"key": "lm", "node_type": "Lora Loader (LoraManager)", "widget": "loras", "value": "plain", "lm": True}], inv)
    smf.scanrefs.add_details(items, inv)
    got = {i["value"]: (i.get("family"), i.get("family_sure")) for i in items}
    check(got == {"plain.safetensors": ("SDXL", True), "trained.safetensors": ("Pony", True), "flux_guess.safetensors": ("Flux", False), "odd.safetensors": (None, None), "gone.safetensors": (None, None),
                  **{n + ".safetensors": (None, None) for n in ("list_info", "list_header", "list_meta")},
                  "il.safetensors": ("Illustrious", True), "plain": ("SDXL", True)}, f"scan: what each model is made for, and whether more than its name says so ({got})")
    fp.get_full_path, fp.get_filename_list, fp.get_folder_paths, fp.folder_names_and_paths = was

    # ---- how a base model is told, and when it is only a guess
    def told(name, keys, meta=None, kind="loras", **k):
        d = smf.basemodel.detect(model(name + ".safetensors", keys, os.path.join(T.MODELS, "Told"), meta), kind=kind, **k)
        return d["family"], d["sure"]
    blocks = {"diffusion_model.double_blocks.0.img_attn.proj.lora_A.weight": [16, 3072], "diffusion_model.single_blocks.0.linear1.lora_A.weight": [16, 3072]}
    wan = {"diffusion_model.blocks.0.cross_attn.k.lora_A.weight": [16, 5120], "diffusion_model.blocks.0.ffn.0.lora_A.weight": [16, 5120]}
    unet = {"lora_unet_input_blocks_4_1_transformer_blocks_0_attn2_to_k.lora_down.weight": [16, 2048]}
    for want, what, got in [
        (("Flux", False), "Flux's blocks in a LoRA: Flux.2 and HunyuanVideo have them too", told("a", blocks)),
        (("Flux", False), "...a number in its name says nothing: Organize would move it", told("mystyle_flux_2000", blocks)),
        (("Flux.2", True), "the trainer's word before the name of the model it had", told("a2", blocks, {"modelspec.architecture": "flux-2-klein/lora", "ss_sd_model_name": "flux-klein-9b.safetensors"})),
        (("Flux.2", True), "the trainer's own word", told("b", blocks, {"ss_base_model_version": "flux2"})),
        (("Flux", True), "...Flux", told("b1", blocks, {"modelspec.architecture": "flux-1-dev/lora"})),
        (("Flux", True), "a whole model with those blocks", told("c", {"double_blocks.0.img_attn.proj.weight": [4, 4]}, kind="diffusion_models")),
        (("LTXV", False), "an LTX-Video LoRA isn't an SDXL one", told("d", {"transformer.transformer_blocks.0.attn2.to_k.lora_A.weight": [16, 2048]})),
        (("SDXL", True), "an SDXL one is", told("e", unet)),
        (("SDXL", True), "...in the other naming", told("e2", {"unet.down_blocks.1.attentions.0.transformer_blocks.0.attn2.to_k.lora_A.weight": [16, 2048]})),
        (("SD1.5", False), "a LoRA without those parts can be for SD1.5 or SDXL", told("f", {"lora_unet_down_blocks_0_x.lora_down.weight": [4, 4]})),
        (("Pony", False), "its own name in its metadata is a guess", told("g", blocks, {"name": "ponytail_v1"})),
        (("Wan", True), "a Wan LoRA", told("h", wan)),
        (("SDXL", True), "trained on an SDXL model with another family's name", told("i", unet, {"ss_sd_model_name": "anima_pencil-XL-v5.safetensors", "ss_base_model_version": "sdxl_base_v1-0"})),
        (("Illustrious", True), "...but Illustrious stays", told("j", unet, {"ss_sd_model_name": "illustriousXL_v01.safetensors", "ss_base_model_version": "sdxl_base_v1-0"})),
        (("Mine", False), "a family of your own from a rule in Settings", told("k", unet, civitai_base="Pony", extra_rules=[("pony", "Mine")])),
    ]:
        check(got == want, f"{what} ({got})")
    print("\nFAILED: %d" % check.failed if check.failed else "\nALL PASSED")
    return 1 if check.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
