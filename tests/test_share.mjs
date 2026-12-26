// Share: model links written into a saved copy of a workflow (js/lib/workflow.js embedInJson).
import { pathToFileURL, fileURLToPath } from "node:url";
const PLUGIN = process.argv[2] || fileURLToPath(new URL("..", import.meta.url));
const { embedInJson, noKey } = await import(pathToFileURL(PLUGIN + "/js/lib/workflow.js").href);
let fail = 0;
const eq = (a, b, m) => { const ok = JSON.stringify(a) === JSON.stringify(b); console.log((ok ? "PASS " : "FAIL ") + m + (ok ? "" : ` got ${JSON.stringify(a)}`)); if (!ok) fail++; };

const rows = [
  { value: "sdxl/base.safetensors", folder: "checkpoints", url: "https://civitai.com/api/download/models/1", sha256: "a".repeat(64) },
  { value: "clay", folder: "loras", lm: true, file: "clay.safetensors", url: "https://huggingface.co/x/y/resolve/main/clay.safetensors", sha256: null },
  { value: "nolink.safetensors", folder: "vae", url: null },
];
const wf = {
  nodes: [
    { id: 1, type: "CheckpointLoaderSimple", widgets_values: ["sdxl/base.safetensors"], properties: { models: [{ name: "sdxl/base.safetensors", url: "https://old" }, { name: "keep.safetensors", url: "https://k" }] } },
    { id: 2, type: "Lora Loader (LoraManager)", widgets_values: ["<lora:clay:1>", [{ name: "clay", strength: 1, active: true }]] },
    { id: 3, type: "VAELoader", widgets_values: ["nolink.safetensors"] },
    { id: 4, type: "Note", widgets_values: ["sdxl/base.safetensors"] },
  ],
  definitions: { subgraphs: [{ id: "sg", nodes: [{ id: 9, type: "CheckpointLoaderSimple", widgets_values: { ckpt_name: "SDXL/BASE.safetensors" } }] }] },
};
const n = embedInJson(wf, rows);
eq(n, 3, "three nodes get links (checkpoint, LoRA Manager, the subgraph's loader)");
eq(wf.nodes[0].properties.models, [
  { name: "keep.safetensors", url: "https://k" },
  { name: "sdxl/base.safetensors", url: "https://civitai.com/api/download/models/1", directory: "checkpoints", hash: "a".repeat(64), hash_type: "sha256" },
], "the old link for the same file is replaced; other entries kept");
eq(wf.nodes[1].properties.models, [{ name: "clay.safetensors", url: "https://huggingface.co/x/y/resolve/main/clay.safetensors", directory: "loras" }],
  "LoRA Manager LoRA stored on its node under the file name, once");
eq(wf.nodes[2].properties, undefined, "no link known: node left alone");
eq(wf.nodes[3].properties, undefined, "notes are skipped");
eq(wf.definitions.subgraphs[0].nodes[0].properties.models[0].name, "SDXL/BASE.safetensors", "subgraph loader: named as its widget names it");

const twice = { nodes: [{ id: 1, type: "CheckpointLoaderSimple", widgets_values: ["old.safetensors"], widgets_values_named: { ckpt_name: "sdxl/base.safetensors" } }] };
eq([embedInJson(twice, rows), twice.nodes[0].properties.models.map((m) => m.name)], [1, ["sdxl/base.safetensors"]], "the values by name, which ComfyUI opens, count too");

// ---- an API key inside a CivitAI link (?token=...) never leaves with a shared workflow (every key here is made up)
const KEY = "FAKEkey0123456789abcdef";
const civ = (id, q) => `https://civitai.com/api/download/models/${id}${q}`;
eq(noKey(civ(5, `?type=Model&token=${KEY}&format=SafeTensor`)), civ(5, "?type=Model&format=SafeTensor"), "the key is taken out of a link, its other parameters stay");
eq(noKey(civ(5, `?token=${KEY}`)), civ(5, ""), "a link with nothing but the key: no parameters left");
eq(noKey(`https://civitai.red/api/download/models/5?Token=${KEY}`), "https://civitai.red/api/download/models/5", "civitai.red, and the name in any case");
eq(noKey(civ(5, "?type=Model")), civ(5, "?type=Model"), "a link without a key is left exactly as it is");
eq(noKey(`https://example.com/f.safetensors?token=${KEY}`), `https://example.com/f.safetensors?token=${KEY}`, "another host's link is not touched");
eq([noKey(null), noKey(7), noKey("not a link token")], [null, 7, "not a link token"], "anything that isn't a link comes back as it is");

const keyed = {
  models: [{ name: "top.safetensors", url: civ(8, `?token=${KEY}`), directory: "vae" }],
  nodes: [
    { id: 1, type: "CheckpointLoaderSimple", widgets_values: ["sdxl/base.safetensors"],
      properties: { models: [{ name: "other.safetensors", url: civ(6, `?type=Model&token=${KEY}`) }] } },
    { id: 2, type: "VAELoader", widgets_values: ["nolink.safetensors"], properties: { models: [{ name: "nolink.safetensors", url: civ(7, `?token=${KEY}`), directory: "vae" }] } },
    { id: 3, type: "Note", widgets_values: ["x"], properties: { models: [{ name: "n.safetensors", url: civ(9, `?token=${KEY}`) }] } },
  ],
  definitions: { subgraphs: [{ id: "sg", nodes: [{ id: 9, type: "LoraLoader", widgets_values: ["z.safetensors"], properties: { models: [{ name: "z.safetensors", url: civ(10, `?token=${KEY}`) }] } }] }] },
};
embedInJson(keyed, [{ value: "sdxl/base.safetensors", folder: "checkpoints", url: civ(1, `?token=${KEY}`), sha256: null }]);
eq(JSON.stringify(keyed).includes(KEY), false, "a saved copy holds no key: not in the new links, not in links an older version embedded (any node, a note, a subgraph, the workflow's own list)");
eq(keyed.nodes[0].properties.models.map((m) => m.url), [civ(6, "?type=Model"), civ(1, "")], "...and the links still point at the same files");
eq(keyed.nodes[1].properties.models[0], { name: "nolink.safetensors", url: civ(7, ""), directory: "vae" }, "...with the rest of each entry unchanged");

// ---- Find source: the sources that couldn't be asked, in one sentence (a site that didn't answer isn't "no source found")
const { unaskedText } = await import(pathToFileURL(PLUGIN + "/js/lib/workflow.js").href);
eq([unaskedText({}), unaskedText(undefined), unaskedText(null), unaskedText("x")], ["", "", "", ""], "every source answered: nothing to add");
eq(unaskedText({ CivitAI: "the site has a problem at its end (503)" }), "CivitAI couldn't be asked (the site has a problem at its end (503)).", "one site, with what it answered");
eq(unaskedText({ "ComfyUI-Manager's list": "offline?", HuggingFace: "offline?", CivitAI: "offline?" }),
  "ComfyUI-Manager's list, HuggingFace and CivitAI couldn't be asked (offline?).", "offline: every source named, the shared reason once");
eq(unaskedText({ HuggingFace: "no answer in time", CivitAI: "too many requests" }),
  "HuggingFace and CivitAI couldn't be asked (HuggingFace: no answer in time; CivitAI: too many requests).", "two reasons: each with its site");

console.log(fail ? `\nFAILED: ${fail}` : "\nALL PASSED");
process.exit(fail ? 1 : 0);
