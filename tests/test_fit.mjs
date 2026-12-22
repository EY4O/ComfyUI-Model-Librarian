// js/lib/fit.js: which file of a model suits this PC. The file is shared with the Chrome extension
// (its lib/fit.js). The cases below are the extension's own (tests/fit.test.mjs there), so both copies
// are held to the same answers; with the extension's repo beside this one, the two files are also
// compared byte for byte.
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL, fileURLToPath } from "node:url";
const PLUGIN = process.argv[2] || fileURLToPath(new URL("..", import.meta.url));
const { quantOf, assess, recommend, gpuName, textEncoderOf } = await import(pathToFileURL(PLUGIN + "/js/lib/fit.js").href);
let fail = 0;
const test = (name, fn) => {
  try { fn(); console.log("PASS " + name); } catch (e) { fail++; console.log("FAIL " + name + ": " + String(e && e.message).split("\n")[0]); }
};

const GB = 1024 ** 3;
const f = (id, name, gbSize, md = {}, extra = {}) => ({ id, name, size: Math.round(gbSize * GB), primary: true, type: "Diffusion Model", metadata: md, ...extra });

// what Model Librarian reports for an RTX 4070 (Ada) with 12 GB, and an RTX 5090 (Blackwell)
const RTX4070 = { gpu: "cuda:0 NVIDIA GeForce RTX 4070 : cudaMallocAsync", vram_total: 12 * GB, budget: 10.5 * GB,
  fast: { fp8: true, nvfp4: false, mxfp8: false, int8: true }, formats: ["float8_e4m3fn", "int8_tensorwise", "convrot_w4a4", "nvfp4"], loaders: { gguf: true, nunchaku: true } };
const RTX5090 = { ...RTX4070, gpu: "cuda:0 NVIDIA GeForce RTX 5090 : cudaMallocAsync", vram_total: 32 * GB, budget: 30.5 * GB, fast: { fp8: true, nvfp4: true, mxfp8: true, int8: true } };

// a slice of a real CivitAI model (Muse by Stable Yogi, Krea 2), format tags as CivitAI has them
const MUSE = {
  downloadable: true,
  versions: [
    { id: 40, name: "v4.0 INT4 Extended", files: [f(401, "museByStableYogi_v40INT4Extended.safetensors", 6.91, { format: "SafeTensor", fp: "int4" })] },
    { id: 41, name: "v4.0 NVFP4 Extended", files: [f(411, "museByStableYogi_v40NVFP4Extended.safetensors", 7.15, { format: "SafeTensor", fp: "nvfp4" })] },
    { id: 42, name: "v4.0 Q4 Extended", files: [f(421, "museByStableYogi_v40Q4Extended.gguf", 7.75, { format: "GGUF" })] },
    { id: 43, name: "v4.0 Q2 Extended", files: [f(431, "museByStableYogi_v40Q2Extended.gguf", 5.02, { format: "GGUF" })] },
    { id: 35, name: "v3.5 NVFP4 Extended", files: [f(351, "museByStableYogi_v35NVFP4Extended.safetensors", 7.15, { format: "SafeTensor", fp: "fp8" })] },
    { id: 36, name: "v3.5 Fp8 Extended", files: [f(361, "museByStableYogi_v35Fp8Extended.safetensors", 12.24, { format: "SafeTensor", fp: "fp8_scaled" })] },
    { id: 30, name: "v3.0 Turbo Int8", files: [
      f(301, "museByStableYogi_v30TurboInt8_fp8Scaled.safetensors", 12.84, { format: "SafeTensor", fp: "fp8_scaled" }),
      f(302, "museByStableYogi_v30TurboInt8_int8.safetensors", 12.57, { format: "SafeTensor", fp: "int8" }, { primary: false })] },
    { id: 10, name: "v1.0 Turbo Fp8", files: [
      f(101, "museByStableYogi_v10TurboFp8.safetensors", 11.94, { format: "SafeTensor", fp: "fp8" }),
      f(102, "museByStableYogi_v10TurboFp8_pruned_q80.gguf", 13.57, { format: "GGUF" }, { primary: false }),
      f(103, "museByStableYogi_v10TurboFp8_txt.safetensors", 8.27, { format: "SafeTensor", fp: "bf16" }, { primary: false, type: "Text Encoder" })] },
  ],
};

test("the format comes from the file name, not CivitAI's tag", () => {
  assert.deepEqual(quantOf(MUSE.versions[4].files[0]), { kind: "nvfp4", bits: 4, label: "NVFP4" }, "an NVFP4 file tagged fp8");
  assert.equal(quantOf(MUSE.versions[6].files[0]).kind, "fp8", "the last format word wins: ..._Int8_fp8Scaled is FP8");
  assert.equal(quantOf(MUSE.versions[6].files[1]).kind, "int8");
  assert.deepEqual(quantOf(MUSE.versions[2].files[0]), { kind: "gguf", bits: 4, label: "GGUF Q4" });
  assert.equal(quantOf(MUSE.versions[7].files[1]).label, "GGUF Q8", "q80 is Q8");
  assert.equal(quantOf({ name: "model-Q5_K_M.gguf" }).bits, 5);
  assert.equal(quantOf({ name: "plain.safetensors", metadata: { fp: "fp16" } }).kind, "fp16", "the tag when the name says nothing");
  assert.equal(quantOf({ name: "flux1-dev.safetensors" }, "v1 fp8").kind, "fp8", "or the version name");
  assert.equal(quantOf({ name: "x.safetensors" }).kind, null);
});

// Kijai's MiniMax-H3 diffusion models on HuggingFace (no format tags there: the name is all there is)
const H3 = {
  downloadable: true,
  versions: [{ id: 1, name: "main", files: [
    f(1, "minimax_h3_ref2va_bf16.safetensors", 66.3), f(2, "minimax_h3_ref2va_int8_convrot.safetensors", 34),
    f(3, "minimax_h3_ref2va_pruned_bf16.safetensors", 40.2), f(4, "minimax_h3_ref2va_pruned_fp8_scaled.safetensors", 21),
    f(5, "minimax_h3_ref2va_pruned_int8_convrot.safetensors", 21), f(6, "minimax_h3_ref2va_pruned_w6a8.safetensors", 16)] }],
};
const W6A8_COMFY = { ...RTX4070, formats: [...RTX4070.formats, "asym_w4a8_int8", "w6a8_int8"] };

test("W6A8: 6-bit weights on INT8 cores, only where this ComfyUI loads them", () => {
  assert.deepEqual(quantOf(H3.versions[0].files[5]), { kind: "w6a8", bits: 6, label: "W6A8" });
  assert.equal(quantOf({ name: "model_w6a8_int8.safetensors" }).kind, "w6a8", "w6a8_int8 is W6A8, not INT8");
  assert.equal(quantOf(H3.versions[0].files[4]).kind, "int8");
  const old = assess(H3.versions[0].files[5], "", RTX4070);
  assert.equal(old.verdict, "no", "a ComfyUI without w6a8_int8 can't load it");
  assert.match(old.notes.join(" "), /update ComfyUI/);
  const now = assess(H3.versions[0].files[5], "", W6A8_COMFY);
  assert.equal(now.verdict, "slow", "16 GB is far over 12 GB");
  assert.match(now.notes.join(" "), /W6A8 runs natively/);
  assert.equal(recommend(H3, W6A8_COMFY).fileId, 6, "far over budget, the smallest file wins: less of it streams from RAM");
  assert.equal(recommend(H3, RTX4070).fileId, 4, "without W6A8 support, FP8 (21 GB)");
});

test("RTX 4070 12 GB: what fits, what runs slow, and why", () => {
  const int4 = assess(MUSE.versions[0].files[0], "", RTX4070);
  assert.equal(int4.verdict, "good");
  assert.match(int4.notes.join(" "), /fits in your 8\.5 GB \(10\.5 GB VRAM budget less 2\.0 GB for the text encoder\)/);
  const nvfp4 = assess(MUSE.versions[1].files[0], "", RTX4070);
  assert.equal(nvfp4.verdict, "slow");
  assert.match(nvfp4.notes.join(" "), /RTX 50/);
  const fp8 = assess(MUSE.versions[5].files[0], "", RTX4070);
  assert.equal(fp8.verdict, "slow", "12.2 GB doesn't fit a 10.5 GB budget");
  assert.match(fp8.notes.join(" "), /part of it runs from RAM/);
  const q2 = assess(MUSE.versions[3].files[0], "", RTX4070);
  assert.equal(q2.verdict, "good");
  assert.match(q2.notes.join(" "), /quality/);
  assert.ok(int4.score > q2.score && int4.score > nvfp4.score && int4.score > fp8.score);
});

test("missing loaders and unknown systems", () => {
  const noGguf = { ...RTX4070, loaders: { gguf: false, nunchaku: false } };
  assert.equal(assess(MUSE.versions[2].files[0], "", noGguf).verdict, "no");
  assert.match(assess(MUSE.versions[2].files[0], "", noGguf).notes[0], /ComfyUI-GGUF/);
  const oldComfy = { ...RTX4070, formats: ["float8_e4m3fn"], loaders: { gguf: true, nunchaku: false } };
  assert.equal(assess(MUSE.versions[0].files[0], "", oldComfy).verdict, "no");
  assert.equal(assess(MUSE.versions[0].files[0], "", null).verdict, "unknown");
});

test("the recommendation: best fit across versions, newest on ties, never a text encoder", () => {
  assert.deepEqual(recommend(MUSE, RTX4070), { versionId: 40, fileId: 401, score: assess(MUSE.versions[0].files[0], "", RTX4070).score, verdict: "good" });
  const r = recommend(MUSE, RTX5090);
  assert.equal(r.fileId, 361, "with 32 GB an 8-bit FP8 file wins over 4-bit ones (v3.5, the newest FP8)");
  assert.equal(recommend(MUSE, null), null);
  assert.equal(recommend({ ...MUSE, downloadable: false }, RTX4070), null);
  const onlyTe = { downloadable: true, versions: [{ id: 1, name: "v1", files: [MUSE.versions[7].files[2]] }] };
  assert.equal(recommend(onlyTe, RTX4070), null);
});

test("GPU names", () => {
  assert.equal(gpuName(RTX4070), "RTX 4070");
  assert.equal(gpuName({ gpu: "mps" }), "mps");
  assert.equal(gpuName(null), "your GPU");
});

test("room is kept for the text encoder a diffusion model loads", () => {
  const QWEN = textEncoderOf([{ folder: "text_encoders", name: "qwen3vl_4b_fp8_scaled.safetensors", size: 4.88 * GB }, { folder: "vae", name: "qwen_image_vae.safetensors", size: 0.24 * GB }]);
  assert.deepEqual(QWEN, { names: ["qwen3vl_4b_fp8_scaled.safetensors"], size: 4.88 * GB }, "the text encoder only, not the VAE");
  const big = f(9, "muse_q5.gguf", 9.5, { format: "GGUF" });
  assert.equal(assess({ ...big, type: "Model", name: "allinone_fp8.safetensors" }, "", RTX4070).verdict, "good", "an all-in-one checkpoint keeps nothing back: 9.5 GB fits 10.5");
  const a = assess(big, "", RTX4070, { te: QWEN });
  assert.equal(a.verdict, "slow", "the same 9.5 GB as a diffusion model is over 8.5 GB once its encoder has room");
  assert.match(a.notes.join(" "), /Also loads qwen3vl_4b_fp8_scaled\.safetensors \(4\.9 GB\); ComfyUI can move it out of VRAM while sampling, so 2\.0 GB is kept for it/);
  const small = assess(big, "", RTX4070, { te: { names: ["clip_l.safetensors"], size: 0.25 * GB } });
  assert.match(small.notes.join(" "), /less 0\.3 GB for the text encoder/, "a small encoder keeps only its own size back");
  assert.match(assess(big, "", RTX4070).notes.join(" "), /its size isn't known yet/, "without Model Librarian's list: the usual 2 GB, said so");
  assert.equal(textEncoderOf([{ folder: "vae", name: "ae.safetensors" }]), null);
  assert.equal(textEncoderOf([{ folder: "text_encoders", name: "t5.safetensors" }]).size, null, "an encoder you don't have yet: size unknown");
});

// ---------------------------------------------------------------- the two copies
const mine = path.join(PLUGIN, "js", "lib", "fit.js");
const theirs = [process.env.SMF_EXTENSION_REPO, path.join(PLUGIN, "..", "Chrome-Model-Librarian")].filter(Boolean)
  .map((d) => path.join(d, "lib", "fit.js")).find((p) => fs.existsSync(p));
if (theirs) {
  test("js/lib/fit.js is the same file as the extension's lib/fit.js", () =>
    assert.ok(fs.readFileSync(mine).equals(fs.readFileSync(theirs)), "the two copies differ: a change to one goes into both"));
} else {
  console.log("SKIP the comparison with the extension's lib/fit.js: its repo isn't beside this one (or set SMF_EXTENSION_REPO)");
}

console.log(fail ? `\n${fail} FAILED` : "\nALL PASSED");
process.exit(fail ? 1 : 0);
