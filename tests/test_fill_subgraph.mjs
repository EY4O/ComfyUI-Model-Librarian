// Filling a workflow whose settings come over wires, from switches and from a subgraph's box, as in ComfyUI's own templates.
// (Checked against ComfyUI's real page with its bundled templates when it was written: this is a small copy of how that
// behaves. Its ids are text there, and a box makes its widgets anew each time they are asked for.)
import { pathToFileURL, fileURLToPath } from "node:url";
const PLUGIN = process.argv[2] || fileURLToPath(new URL("..", import.meta.url));
const load = (f) => import(pathToFileURL(`${PLUGIN}/js/lib/${f}`).href);
const A = await load("recipe_apply.js"), S = await load("source.js"), U = await load("uselora.js"), { withYours } = await load("yours.js");
let fail = 0;
const ok = (c, m) => { console.log((c ? "PASS " : "FAIL ") + m); if (!c) fail++; };
const eq = (a, b, m) => { const c = JSON.stringify(a) === JSON.stringify(b); console.log((c ? "PASS " : "FAIL ") + m + (c ? "" : ` got ${JSON.stringify(a)}`)); if (!c) fail++; };

// ---- a small LiteGraph with subgraphs
const LORAS = ["dark.safetensors", "Krea\\ink.safetensors", "pastel.safetensors"], UNETS = ["krea2.safetensors", "Krea\\mine.safetensors"];
const T = {
  UNETLoader: [{ unet_name: UNETS }, [], ["MODEL"]], CLIPLoader: [{ clip_name: "qwen.safetensors" }, [], ["CLIP"]],
  LoraLoaderModelOnly: [{ lora_name: LORAS, strength_model: 1 }, [["model", "MODEL"]], ["MODEL"]],
  LoraLoader: [{ lora_name: LORAS, strength_model: 1, strength_clip: 1 }, [["model", "MODEL"], ["clip", "CLIP"]], ["MODEL", "CLIP"]],
  KSampler: [{ seed: 1, steps: 8, cfg: 1, sampler_name: ["euler", "dpmpp_2m"], scheduler: ["simple", "karras"] }, [["model", "MODEL"], ["positive", "CONDITIONING"], ["negative", "CONDITIONING"], ["latent_image", "LATENT"]], ["LATENT"]],
  CLIPTextEncode: [{ text: "" }, [["clip", "CLIP"]], ["CONDITIONING"]], ConditioningZeroOut: [{}, [["conditioning", "CONDITIONING"]], ["CONDITIONING"]],
  EmptyLatentImage: [{ width: 1024, height: 1024 }, [], ["LATENT"]], SaveImage: [{}, [["images", "*"]], []],
  PrimitiveStringMultiline: [{ value: "" }, [], ["STRING"]], PrimitiveBoolean: [{ value: false }, [], ["BOOLEAN"]], PrimitiveInt: [{ value: 5 }, [], ["INT"]],
  StringConcatenate: [{ string_a: "", string_b: "", delimiter: ", " }, [], ["STRING"]],
  TextGenerate: [{ prompt: "" }, [["clip", "CLIP"]], ["STRING"]],
  ComfySwitchNode: [{ switch: false }, [["on_false", "*"], ["on_true", "*"]], ["*"]],
  PrimitiveFloat: [{ value: 1.5 }, [], ["FLOAT"]], PreviewImage: [{}, [["images", "*"]], []],
  ControlNetApplyAdvanced: [{ strength: 1 }, [["positive", "CONDITIONING"], ["negative", "CONDITIONING"]], ["CONDITIONING", "CONDITIONING"]],
  WanTrackToVideo: [{ tracks: "[]" }, [["positive", "CONDITIONING"], ["negative", "CONDITIONING"]], ["CONDITIONING", "CONDITIONING", "LATENT"]],
  "KSampler (Efficient)": [{ seed: 0, steps: 20, cfg: 7 }, [["model", "MODEL"], ["positive", "CONDITIONING"], ["negative", "CONDITIONING"], ["latent_image", "LATENT"]], ["MODEL", "CONDITIONING", "CONDITIONING", "LATENT", "IMAGE"]],
  FaceDetailer: [{ seed: 0, steps: 20, cfg: 7 }, [["image", "IMAGE"], ["model", "MODEL"], ["positive", "CONDITIONING"], ["negative", "CONDITIONING"]], ["IMAGE"]],
  ToBasicPipe: [{}, [["model", "MODEL"], ["positive", "CONDITIONING"], ["negative", "CONDITIONING"]], ["BASIC_PIPE"]], FaceDetailerPipe: [{ seed: 0, steps: 20, cfg: 7 }, [["image", "IMAGE"], ["basic_pipe", "BASIC_PIPE"]], ["IMAGE"]],
  WanInfiniteTalkToVideo: [{ width: 640, height: 640 }, [["model", "MODEL"], ["positive", "CONDITIONING"], ["negative", "CONDITIONING"]], ["MODEL", "CONDITIONING", "CONDITIONING", "LATENT"]],
  DiffusionModelLoaderKJ: [{ model_name: ["old.safetensors"] }, [], ["MODEL"]],
  GetItemFromList: [{ index: 0 }, [["list", "*"]], ["*"]], Florence2Run: [{ text_input: "Describe this image" }, [["image", "IMAGE"]], ["STRING"]],
  "Lora Loader (LoraManager)": [{ text: "<lora:old:1>", loras: [] }, [["model", "MODEL"], ["clip", "CLIP"]], ["MODEL", "CLIP", "STRING"]],
  "TriggerWord Toggle (LoraManager)": [{ group_mode: true }, [["trigger_words", "STRING"]], ["STRING"]],
  DualModelGuider: [{ cfg: 1 }, [["model", "MODEL"], ["positive", "CONDITIONING"], ["model_negative", "MODEL"], ["negative", "CONDITIONING"]], ["GUIDER"]],
  RandomNoise: [{ noise_seed: 1 }, [], ["NOISE"]], SamplerCustomAdvanced: [{}, [["noise", "NOISE"], ["guider", "GUIDER"], ["latent_image", "LATENT"]], ["LATENT"]], ModelSampling: [{ shift: 3 }, [["model", "MODEL"]], ["MODEL"]],
  "Efficient Loader": [{ ckpt_name: ["a.safetensors", "b.safetensors"], lora_name: ["None"], positive: "old", negative: "old" }, [], ["MODEL", "CONDITIONING", "CONDITIONING", "LATENT"]],
  SDXLPromptStyler: [{ text_positive: "old", text_negative: "old" }, [], ["STRING", "STRING"]],
  SizeList: [{ width: 1024, height: 1024, aspect_ratio: ["1:1", "2:3"] }, [], ["INT", "INT"]],
  ResolutionSelector: [{ aspect_ratio: "1:1" }, [], ["INT", "INT"]], GetImageSize: [{}, [["image", "IMAGE"]], ["INT", "INT"]], LoadImage: [{ image: "a.png" }, [], ["IMAGE"]],
};
let nid = 0;
function graph() {
  const g = { _nodes: [], links: new Map(), lid: 0, inputs: [], outputs: [], add: (n) => { n.id ??= String(++nid); n.graph = g; g._nodes.push(n); }, getNodeById: (id) => g._nodes.find((n) => n.id === String(id)) };
  const drop = (id) => { const l = g.links.get(id), o = g.getNodeById(l?.origin_id); if (o) { const s = o.outputs[l.origin_slot]; s.links = s.links.filter((x) => x !== id); } g.links.delete(id); };
  g.node = (type, set = {}, title) => {
    const [w, ins, outs] = T[type];
    const n = { type, title: title || type, mode: 0, pos: [0, 0], size: [200, 100], outputs: outs.map((t, i) => ({ type: t, name: type === "ResolutionSelector" ? ["width", "height"][i] : t, links: [] })),
      inputs: [...ins.map(([name, t]) => ({ name, type: t, link: null })), ...Object.keys(w).map((k) => ({ name: k, type: { string: "STRING", number: "INT", boolean: "BOOLEAN" }[typeof w[k]] || "COMBO", widget: { name: k }, link: null }))],
      widgets: Object.entries(w).map(([name, v]) => ({ name, type: typeof v === "string" ? "customtext" : "x", options: Array.isArray(v) ? { values: v } : {}, value: set[name] ?? (Array.isArray(v) ? v[0] : v) })) };
    n.connect = (slot, target, i) => { if (target.inputs[i].link != null) drop(target.inputs[i].link); const id = ++g.lid; g.links.set(id, { id, origin_id: n.id, origin_slot: slot, target_id: target.id, target_slot: i }); n.outputs[slot].links.push(id); target.inputs[i].link = id; };
    n.disconnectInput = (i) => { drop(n.inputs[i].link); n.inputs[i].link = null; };
    return n;
  };
  g.make = (...a) => { const n = g.node(...a); g.add(n); return n; };
  g.wire = (from, to, name, slot = 0) => from.connect(slot, to, to.inputs.findIndex((i) => i.name === name));
  // a subgraph's input, wired to these widgets or ways in: [name, label, value, [[node, input], ...]]
  g.shows = (name, targets) => { const slot = g.inputs.length, linkIds = []; g.inputs.push({ name, linkIds }); for (const [n, input] of targets) { const id = ++g.lid, i = n.inputs.findIndex((x) => x.name === input); g.links.set(id, { id, origin_id: "-10", origin_slot: slot, target_id: n.id, target_slot: i }); n.inputs[i].link = id; linkIds.push(id); } };
  g.leaves = (n, slot) => { const id = ++g.lid; g.links.set(id, { id, origin_id: n.id, origin_slot: slot, target_id: "-20", target_slot: g.outputs.length }); n.outputs[slot].links.push(id); g.outputs.push({ linkIds: [id] }); };
  g.box = (sub, shown, outs) => {
    const n = g.make("SaveImage"), store = new Map(shown.map(([name, label, value, values]) => [name, { name, label, value, type: typeof value === "string" ? "customtext" : "x", options: values ? { values } : {} }]));
    const fresh = (s) => ({ get name() { return s.name; }, get label() { return s.label; }, get type() { return s.type; }, get options() { return s.options; }, get value() { return s.value; }, set value(v) { s.value = v; }, callback(v) { s.value = v; } });
    Object.assign(n, { type: "b0e5ca93-2731", title: "Text to Image", subgraph: sub, outputs: outs.map((t) => ({ type: t, links: [] })), store });
    n.inputs = sub.inputs.map((i) => ({ name: i.name, type: "x", widget: store.has(i.name) ? { name: i.name } : undefined, link: null }));
    Object.defineProperty(n, "widgets", { get: () => [...store.values()].map(fresh) });
    n.getWidgetFromSlot = (inp) => (store.has(inp.name) ? fresh(store.get(inp.name)) : undefined);
    return n;
  };
  return g;
}
const w = (n, name) => n.widgets.find((x) => x.name === name).value;
const from = (g, n, name) => { const l = g.links.get(n.inputs.find((i) => i.name === name).link); return l && g.getNodeById(l.origin_id); };

// A template like ComfyUI's Krea 2 Turbo: everything in a subgraph, its settings on the box, a switch for the LoRA (and its
// trigger word) and one for a language model that rewrites the prompt
function template() {
  const g = graph(), s = graph();
  const un = s.make("UNETLoader"), cl = s.make("CLIPLoader"), lo = s.make("LoraLoaderModelOnly"), pick = s.make("ComfySwitchNode"), ks = s.make("KSampler"), enc = s.make("CLIPTextEncode"), zero = s.make("ConditioningZeroOut"), lat = s.make("EmptyLatentImage");
  const user = s.make("PrimitiveStringMultiline", {}, "User Prompt"), sys = s.make("PrimitiveStringMultiline", { value: "You are an expert" }, "System Prompt"), both = s.make("StringConcatenate"), llm = s.make("TextGenerate"), refine = s.make("ComfySwitchNode"), useLora = s.make("PrimitiveBoolean"), useLlm = s.make("PrimitiveBoolean");
  const word = s.make("StringConcatenate"), text = s.make("ComfySwitchNode");
  s.wire(un, lo, "model"); s.wire(un, pick, "on_false"); s.wire(lo, pick, "on_true"); s.wire(useLora, pick, "switch"); s.wire(pick, ks, "model");
  pick.outputs[0].type = "MODEL"; // (ComfyUI gives a switch the type of what goes in)
  s.wire(sys, both, "string_a"); s.wire(user, both, "string_b"); s.wire(both, llm, "prompt"); s.wire(cl, llm, "clip");
  s.wire(user, refine, "on_false"); s.wire(llm, refine, "on_true"); s.wire(useLlm, refine, "switch");
  s.wire(refine, word, "string_a"); s.wire(refine, text, "on_false"); s.wire(word, text, "on_true"); s.wire(useLora, text, "switch");
  s.wire(text, enc, "text"); s.wire(cl, enc, "clip"); s.wire(enc, ks, "positive"); s.wire(enc, zero, "conditioning"); s.wire(zero, ks, "negative"); s.wire(lat, ks, "latent_image");
  const shown = [["value", null, "a hand"], ["value_1", "prompt_enhance", true], ["width_1", "width", 1024], ["height_1", "height", 1024], ["seed_1", "seed", 7], ["value_3", "enable_lora", false], ["lora_name_1", "lora_name", "dark.safetensors", LORAS], ["strength_model_1", "strength_model", 0.8], ["string_b_1", "lora_trigger_word", "sketch style"], ["unet_name", null, "krea2.safetensors", UNETS]];
  const goes = { value: [user, "value"], value_1: [useLlm, "value"], width_1: [lat, "width"], height_1: [lat, "height"], seed_1: [ks, "seed"], value_3: [useLora, "value"], lora_name_1: [lo, "lora_name"], strength_model_1: [lo, "strength_model"], string_b_1: [word, "string_b"], unet_name: [un, "unet_name"] };
  for (const [name] of shown) s.shows(name, [goes[name]]);
  s.leaves(ks, 0);
  const box = g.box(s, shown, ["LATENT"]), size = g.make("ResolutionSelector", {}, "Resolution Selector"), save = g.make("SaveImage");
  g.wire(size, box, "width_1", 0); g.wire(size, box, "height_1", 1); g.wire(box, save, "images");
  const fill = (loras = [["Krea\\ink.safetensors", 0.7]], more = {}) => A.fillWorkflow(g, { prompt: { positive: "a lighthouse", negative: "blurry" }, settings: { seed: 42, steps: 12, sampler: "dpmpp_2m", width: 832, height: 1216, ...more }, loras: [] },
    [{ kind: "checkpoint", status: "present", comfy_name: "Krea\\mine.safetensors" }, ...loras.map(([n, x]) => ({ kind: "lora", status: "present", comfy_name: n, weight: x }))], { createNode: (t) => (T[t] ? s.node(t) : null) });
  return { g, s, box, size, un, lo, pick, ks, enc, lat, user, fill, v: (n) => box.store.get(n).value };
}

{
  const t = template(), r = t.fill();
  ok(r.ok && !r.warnings.length, `template: filled, nothing to warn about ${JSON.stringify(r.warnings)}`);
  eq(["value", "seed_1", "unet_name", "lora_name_1", "strength_model_1"].map(t.v), ["a lighthouse", 42, "Krea\\mine.safetensors", "Krea\\ink.safetensors", 0.7], "template: the settings on the subgraph's box are set");
  eq([w(t.ks, "steps"), w(t.ks, "sampler_name"), w(t.ks, "seed")], [12, "dpmpp_2m", 1], "template: what isn't on the box is set inside, and what is isn't");
  eq([t.v("value_3"), t.v("string_b_1")], [true, ""], "template: the LoRA's switch goes on; the template's trigger word goes, the recipe's prompt has its own");
  eq([t.v("value_1"), r.applied.includes("prompt_enhance off")], [false, true], "template: the language model that rewrites the prompt is switched off, and it says so");
  eq([t.v("width_1"), t.v("height_1"), t.box.inputs.filter((i) => i.link != null).length], [832, 1216, 0], "template: the recipe's size counts, not the list of sizes");
  ok(r.applied.includes("size (no longer from Resolution Selector)"), "template: ...and it says so");
  eq(t.user.widgets[0].value, "", "template: nothing is typed where a wire overrules it");
  const n = t.s._nodes.length;
  t.fill();
  eq(t.s._nodes.length, n, "template: filling again adds nothing");
}
{
  const t = template(), r = t.fill([["Krea\\ink.safetensors", 0.7], ["pastel.safetensors", 0.5]]);
  const added = t.s._nodes.filter((n) => n.type === "LoraLoaderModelOnly" && n !== t.lo);
  eq([added.length, w(added[0], "lora_name"), from(t.s, added[0], "model") === t.un, from(t.s, t.lo, "model") === added[0], t.v("value_3")], [1, "pastel.safetensors", true, true, true], "two LoRAs: the second gets a loader in the subgraph, and the switch stays on the first's side");
  eq(r.warnings, [], "two LoRAs: no warnings");
}
{
  const t = template();
  t.box.store.get("value_3").value = true;
  const r = t.fill([]);
  eq([t.v("value_3"), t.lo.mode, r.warnings], [false, 0, ["bypassed 1 unused LoRA loader"]], "no LoRA in the recipe: the switch goes off");
  const u = template();
  eq([u.fill([]).warnings, u.v("string_b_1")], [[], "sketch style"], "...and when it was off already, nothing is said and the trigger word stays");
}
{
  // the model comes into the subgraph over a wire
  const g = graph(), s = graph(), un = g.make("UNETLoader"), ks = s.make("KSampler"), lo = s.make("LoraLoaderModelOnly");
  s.wire(lo, ks, "model"); s.shows("model", [[lo, "model"]]); s.leaves(ks, 0);
  const box = g.box(s, [], ["LATENT"]);
  g.wire(un, box, "model");
  const p = U.places([g, s]).places;
  eq([p.length, p[0].reached.has(ks)], [1, true], "ids as text: a model is followed into a subgraph");
}
// ---- wires in a plain workflow
function plain() {
  const g = graph(), un = g.make("UNETLoader"), cl = g.make("CLIPLoader"), enc = g.make("CLIPTextEncode"), lat = g.make("EmptyLatentImage"), ks = g.make("KSampler"), save = g.make("SaveImage");
  g.wire(un, ks, "model"); g.wire(cl, enc, "clip"); g.wire(enc, ks, "positive"); g.wire(lat, ks, "latent_image"); g.wire(ks, save, "images");
  return { g, un, cl, enc, lat, ks, save, fill: (items = [], negative) => A.fillWorkflow(g, { prompt: { positive: "a fox", negative }, settings: { seed: 42, steps: 12, width: 832, height: 1216 }, loras: [] }, items, { createNode: (t) => g.node(t) }) };
}
{
  const { g, ks, enc, lat, fill } = plain(), seed = g.make("PrimitiveInt", {}, "Seed"), a = g.make("PrimitiveStringMultiline"), b = g.make("StringConcatenate", { string_b: "oil painting" }), img = g.make("LoadImage"), size = g.make("GetImageSize", {}, "Get Image Size");
  g.wire(seed, ks, "seed"); g.wire(a, b, "string_a"); g.wire(b, enc, "text"); g.wire(img, size, "image"); g.wire(size, lat, "width", 0); g.wire(size, lat, "height", 1);
  const r = fill();
  eq([w(seed, "value"), w(a, "value"), w(enc, "text")], [42, "a fox", ""], "wires: the seed and the prompt are set in the nodes they come from");
  eq(r.warnings, ["size: left as it is, Get Image Size sets it", "the workflow adds text of its own to the prompt: “oil painting”"], "wires: a size taken from a picture stays, and it says what else is in the prompt");
  ok(lat.inputs.find((i) => i.name === "width").link != null, "wires: ...with its wire");
}
{
  const { g, ks, enc, fill } = plain(), one = g.make("PrimitiveStringMultiline"), neg = g.make("CLIPTextEncode");
  g.wire(one, enc, "text"); g.wire(one, neg, "text"); g.wire(neg, ks, "negative");
  fill();
  eq(w(one, "value"), "a fox", "one text for both prompts: the prompt stays, not the empty negative");
}
{
  // a sampler and a loader that no run reaches
  const { g, un, ks, fill } = plain(), idle = g.make("KSampler"), sw = g.make("ComfySwitchNode"), loose = g.make("LoraLoaderModelOnly"), save = g._nodes.find((n) => n.type === "SaveImage");
  idle.id = "0"; g.wire(idle, sw, "on_true"); g.wire(ks, sw, "on_false"); g.wire(sw, save, "images");
  fill([{ kind: "lora", status: "present", comfy_name: "pastel.safetensors", weight: 0.5 }]);
  const lo = from(g, ks, "model");
  eq([w(idle, "seed"), w(ks, "seed")], [1, 42], "a switch's other side isn't filled");
  eq([lo.type, lo !== loose, from(g, lo, "model") === un], ["LoraLoaderModelOnly", true, true], "a LoRA loader that hangs loose isn't used");
}
{
  // a loader that is there for the text encoder alone
  const { g, un, ks, fill } = plain(), cl = g._nodes.find((n) => n.type === "CLIPLoader"), te = g.make("LoraLoader"), enc = g._nodes.find((n) => n.type === "CLIPTextEncode");
  g.wire(un, te, "model"); g.wire(cl, te, "clip"); te.connect(1, enc, 0);
  fill([{ kind: "lora", status: "present", comfy_name: "pastel.safetensors", weight: 0.5 }]);
  eq([w(te, "lora_name"), te.mode, w(from(g, ks, "model"), "lora_name")], ["dark.safetensors", 0, "pastel.safetensors"], "a loader for the text encoder alone keeps its LoRA");
}

// ---- more than one way through a workflow
const L1 = [{ kind: "lora", status: "present", comfy_name: "Krea\\ink.safetensors", weight: 0.7 }], L2 = [...L1, { kind: "lora", status: "present", comfy_name: "pastel.safetensors", weight: 0.5 }];
{
  // one switch for the LoRA and for the steps that go with it
  const { g, un, ks, fill } = plain(), lo = g.make("LoraLoaderModelOnly"), sw = g.make("ComfySwitchNode"), steps = g.make("ComfySwitchNode"), few = g.make("PrimitiveInt", { value: 4 }), many = g.make("PrimitiveInt", { value: 20 }), on = g.make("PrimitiveBoolean");
  g.wire(un, lo, "model"); g.wire(lo, sw, "on_true"); g.wire(un, sw, "on_false"); sw.outputs[0].type = "MODEL"; g.wire(sw, ks, "model"); g.wire(few, steps, "on_true"); g.wire(many, steps, "on_false"); g.wire(steps, ks, "steps"); g.wire(on, sw, "switch"); g.wire(on, steps, "switch");
  fill(L1);
  eq([w(on, "value"), w(few, "value"), w(many, "value")], [true, 12, 20], "the LoRA's switch also picks the steps: they are set on the side that is used then");
  fill([]);
  eq([w(on, "value"), w(many, "value")], [false, 12], "...and the other way round without a LoRA");
}
{
  // two loaders in a row behind one switch
  const { g, un, ks, fill } = plain(), a = g.make("LoraLoaderModelOnly"), b = g.make("LoraLoaderModelOnly"), sw = g.make("ComfySwitchNode");
  g.wire(un, a, "model"); g.wire(a, b, "model"); g.wire(b, sw, "on_true"); g.wire(un, sw, "on_false"); sw.outputs[0].type = "MODEL"; g.wire(sw, ks, "model");
  const r = fill(L1);
  eq([w(sw, "switch"), w(a, "lora_name"), a.mode, b.mode, r.warnings], [true, "Krea\\ink.safetensors", 0, 4, ["bypassed 1 unused LoRA loader"]], "an unused loader behind the same switch is bypassed; the switch stays on");
  fill(L2);
  eq([w(sw, "switch"), a.mode, b.mode, w(b, "lora_name")], [true, 0, 0, "pastel.safetensors"], "...and used again for a second LoRA");
}
{
  const { g, cl, enc, ks, fill } = plain(), old = g.make("CLIPTextEncode", { text: "old" }), cn = g.make("ControlNetApplyAdvanced"), wan = g.make("WanTrackToVideo");
  g.wire(cl, old, "clip"); g.wire(enc, wan, "positive"); g.wire(old, wan, "negative"); g.wire(wan, cn, "positive", 0); g.wire(wan, cn, "negative", 1); g.wire(cn, ks, "positive", 0); g.wire(cn, ks, "negative", 1);
  fill([], "blurry");
  eq([w(enc, "text"), w(old, "text"), w(wan, "tracks")], ["a fox", "blurry", "[]"], "ControlNet, image to video: the prompt and the negative each go to their own text, and to no other");
}
{
  // LoRA Manager: its trigger words come before the user's text
  const { g, un, cl, enc, ks, fill } = plain(), lm = g.make("Lora Loader (LoraManager)"), tg = g.make("TriggerWord Toggle (LoraManager)"), cat = g.make("StringConcatenate"), me = g.make("PrimitiveStringMultiline", { value: "mine" });
  g.wire(un, lm, "model"); g.wire(cl, lm, "clip"); g.wire(lm, ks, "model"); lm.connect(1, enc, 0); lm.connect(2, tg, 0); g.wire(tg, cat, "string_a"); g.wire(me, cat, "string_b"); g.wire(cat, enc, "text");
  fill(L1);
  eq([w(lm, "text"), w(me, "value")], ["<lora:ink:0.7>", "a fox"], "LoRA Manager's text box keeps its LoRAs, the prompt goes into the user's text");
}
{
  const { g, enc, fill } = plain(), pic = g.make("LoadImage"), see = g.make("Florence2Run");
  g.wire(pic, see, "image"); g.wire(see, enc, "text");
  const r = fill();
  eq([w(see, "text_input"), r.warnings[0]], ["Describe this image", "prompt: left as it is, Florence2Run writes it"], "what a captioner is asked isn't a prompt");
}
{
  // two pictures in one workflow, each with its own model and loader
  const { g, un, ks, fill } = plain(), lo = g.make("LoraLoaderModelOnly"), un2 = g.make("UNETLoader"), lo2 = g.make("LoraLoaderModelOnly"), enc2 = g.make("CLIPTextEncode"), ks2 = g.make("KSampler"), save2 = g.make("SaveImage");
  g.wire(un, lo, "model"); g.wire(lo, ks, "model"); g.wire(un2, lo2, "model"); g.wire(lo2, ks2, "model"); g.wire(enc2, ks2, "positive"); g.wire(ks2, save2, "images");
  const r = fill(L2);
  const chain = [from(g, ks, "model"), from(g, from(g, ks, "model"), "model")].map((n) => w(n, "lora_name")).sort();
  eq([chain, w(lo2, "lora_name"), lo2.mode, w(ks2, "seed")], [["Krea\\ink.safetensors", "pastel.safetensors"], "dark.safetensors", 0, 1], "two pictures: the LoRAs go where the prompt goes, the other one stays as it is");
  ok(r.warnings.some((x) => /several models/.test(x)), "two pictures: ...and it says so");
}
{
  // high and low noise: each LoRA to its own model
  const { g, un, ks, save, fill } = plain(), lo = g.make("LoraLoaderModelOnly"), un2 = g.make("UNETLoader"), lo2 = g.make("LoraLoaderModelOnly"), ks2 = g.make("KSampler"), enc = g._nodes.find((n) => n.type === "CLIPTextEncode");
  un.widgets[0].value = "wan2.2_high_noise.safetensors"; un2.widgets[0].value = "wan2.2_low_noise.safetensors";
  g.wire(un, lo, "model"); g.wire(lo, ks, "model"); g.wire(un2, lo2, "model"); g.wire(lo2, ks2, "model"); g.wire(enc, ks2, "positive"); g.wire(ks, ks2, "latent_image"); g.wire(ks2, save, "images");
  for (const l of [lo, lo2]) l.widgets[0].options.values = ["dark.safetensors", "ink_LowNoise.safetensors", "ink_HighNoise.safetensors"];
  const items = ["ink_LowNoise", "ink_HighNoise"].map((n) => ({ kind: "lora", status: "present", comfy_name: `${n}.safetensors`, weight: 1 }));
  fill(items);
  eq([w(lo, "lora_name"), w(lo2, "lora_name"), lo.mode, lo2.mode], ["ink_HighNoise.safetensors", "ink_LowNoise.safetensors", 0, 0], "high and low noise LoRAs each go to their own model");
  fill(items.slice(1));
  eq([lo.mode, lo2.mode], [0, 4], "...and the loader of the second pass is bypassed when it isn't needed");
}
{
  // a second model for the negative prompt; a helper model that makes something for the picture
  const { g, un, enc, lat, ks, save, fill } = plain(), noise = g.make("RandomNoise"), un2 = g.make("UNETLoader"), ms = g.make("ModelSampling"), gd = g.make("DualModelGuider"), sm = g.make("SamplerCustomAdvanced");
  un2.id = "0"; g.wire(un, ms, "model"); g.wire(ms, gd, "model"); g.wire(un2, gd, "model_negative"); g.wire(enc, gd, "positive"); g.wire(gd, sm, "guider"); g.wire(noise, sm, "noise"); g.wire(lat, sm, "latent_image"); g.wire(sm, save, "images"); ks.mode = 2;
  fill([{ kind: "checkpoint", status: "present", comfy_name: "Krea\\mine.safetensors" }, ...L1]);
  eq([w(un, "unet_name"), w(un2, "unet_name"), from(g, ms, "model").type], ["Krea\\mine.safetensors", "krea2.safetensors", "LoraLoaderModelOnly"], "a guider with two models: the main one gets the recipe's model and LoRA");
  eq(w(noise, "noise_seed"), 42, "a sampler with a guider: the settings of the sampler are set, not only what the guider gets");
}
{
  // a switch that is decided while the workflow runs
  const { g, ks, save, fill } = plain(), sw = g.make("ComfySwitchNode"), pic = g.make("LoadImage"), size = g.make("GetImageSize");
  g.wire(pic, size, "image"); g.wire(size, sw, "switch"); g.wire(ks, sw, "on_true"); g.wire(pic, sw, "on_false"); g.wire(sw, save, "images");
  fill();
  eq(w(ks, "seed"), 42, "a switch that another node decides: either side can run, so it is filled");
}
{
  const { g, lat, fill } = plain(), one = g.make("PrimitiveInt", { value: 1024 }, "Side");
  g.wire(one, lat, "width"); g.wire(one, lat, "height");
  eq([fill().warnings, w(one, "value")], [["size: left as it is, Side sets width and height to one number"], 1024], "one number for width and height isn't set twice");
  const p = plain(), list = p.g.make("ResolutionSelector"), pic = p.g.make("LoadImage"), size = p.g.make("GetImageSize");
  p.g.wire(list, p.lat, "width"); p.g.wire(pic, size, "image"); p.g.wire(size, p.lat, "height", 1);
  p.fill();
  ok(p.lat.inputs.find((i) => i.name === "width").link != null, "a size that can't be set whole keeps both its wires");
  const q = plain(), pre = q.g.make("SizeList"); pre.outputs[0].name = "width"; pre.outputs[1].name = "height";
  q.g.wire(pre, q.lat, "width", 0); q.g.wire(pre, q.lat, "height", 1);
  eq([q.fill().applied.at(-1), w(q.lat, "width"), w(pre, "width")], ["size (no longer from SizeList)", 832, 1024], "a list of sizes that has numbers too: its list would win, so its wires go");
}
{
  // Efficient Loader: model and texts in one node, its texts have ways in of their own
  const g = graph(), ef = g.make("Efficient Loader"), ks = g.make("KSampler"), save = g.make("SaveImage");
  ["MODEL", "CONDITIONING+", "CONDITIONING-", "LATENT"].forEach((n, i) => { ef.outputs[i].name = n; ef.connect(i, ks, i); }); g.wire(ks, save, "images");
  const r = A.fillWorkflow(g, { prompt: { positive: "a fox", negative: "blurry" }, settings: { seed: 42 }, loras: [] }, [{ kind: "checkpoint", status: "present", comfy_name: "b.safetensors" }], { createNode: (t) => g.node(t) });
  eq([r.ok, w(ef, "positive"), w(ef, "negative"), w(ef, "ckpt_name"), w(ks, "seed")], [true, "a fox", "blurry", "b.safetensors", 42], "Efficient Loader: both prompts, the model and the seed");
}
{
  const { g, cl, enc, ks, fill } = plain(), old = g.make("CLIPTextEncode"), st = g.make("SDXLPromptStyler");
  g.wire(cl, old, "clip"); g.wire(old, ks, "negative"); g.wire(st, enc, "text", 0); g.wire(st, old, "text", 1);
  const r = fill([], "blurry");
  eq([w(st, "text_positive"), w(st, "text_negative"), r.warnings], ["a fox", "blurry", []], "a styler with both texts: each in its own");
}
{
  const { g, cl, enc, ks, fill } = plain(), old = g.make("CLIPTextEncode", { text: "old" }), cn = g.make("ControlNetApplyAdvanced");
  g.wire(cl, old, "clip"); g.wire(enc, cn, "positive"); g.wire(old, cn, "negative"); g.wire(cn, ks, "positive", 0); g.wire(cn, ks, "negative", 1); cn.mode = 4;
  fill([], "blurry");
  eq([w(enc, "text"), w(old, "text")], ["a fox", "blurry"], "a bypassed ControlNet: the negative is found behind it");
}
{
  // a switch between two models, one with a LoRA loader
  const two = (on) => { const p = plain(), { g, un, ks } = p, un2 = g.make("UNETLoader"), lo = g.make("LoraLoaderModelOnly"), sw = g.make("ComfySwitchNode", { switch: on }); g.wire(un2, lo, "model"); g.wire(lo, sw, "on_true"); g.wire(un, sw, "on_false"); sw.outputs[0].type = "MODEL"; g.wire(sw, ks, "model"); return { ...p, un2, lo, sw }; };
  const model = { kind: "checkpoint", status: "present", comfy_name: "Krea\\mine.safetensors" };
  const a = two(true); a.fill([model]);
  eq([w(a.sw, "switch"), w(a.un2, "unet_name"), a.lo.mode], [true, model.comfy_name, 4], "the switch between two models stays on the one that was set; the loader is bypassed");
  const b = two(false); b.fill([model, ...L1]);
  eq([w(b.sw, "switch"), w(b.un, "unet_name"), w(b.lo, "lora_name"), w(from(b.g, b.sw, "on_false"), "lora_name")], [false, model.comfy_name, "dark.safetensors", "Krea\\ink.safetensors"], "...and a loader on the other model isn't used");
}
{
  // the first loader's CLIP feeds the prompt, the switch leads around both loaders
  const { g, un, cl, enc, ks, fill } = plain(), a = g.make("LoraLoader"), b = g.make("LoraLoaderModelOnly"), sw = g.make("ComfySwitchNode", { switch: true });
  g.wire(un, a, "model"); g.wire(cl, a, "clip"); a.connect(1, enc, 0); g.wire(a, b, "model"); g.wire(b, sw, "on_true"); g.wire(un, sw, "on_false"); sw.outputs[0].type = "MODEL"; g.wire(sw, ks, "model");
  fill(L1);
  eq([w(sw, "switch"), w(a, "lora_name"), a.mode, b.mode], [true, "Krea\\ink.safetensors", 0, 4], "a LoRA that still gets the CLIP isn't taken off the model");
}
{
  // a loose copy of the sampler with a lower id; the other picture's settings
  const { g, un, enc, ks, save, fill } = plain(), idle = g.make("KSampler"), enc2 = g.make("CLIPTextEncode", { text: "other" });
  idle.id = "0"; g.wire(un, idle, "model"); g.wire(enc2, idle, "positive"); save.constructor = { nodeData: { output_node: true } };
  fill();
  eq([w(idle, "seed"), w(ks, "seed"), w(enc2, "text"), w(enc, "text")], [1, 42, "other", "a fox"], "a sampler that leads to no saved picture isn't filled");
}
{
  // the first picture has no size of its own: the second one's stays
  const { g, lat, ks, fill } = plain(), pic = g.make("LoadImage"), lat2 = g.make("EmptyLatentImage"), ks2 = g.make("KSampler"), enc2 = g.make("CLIPTextEncode"), save2 = g.make("SaveImage");
  g.wire(pic, ks, "latent_image"); lat.mode = 2; g.wire(lat2, ks2, "latent_image"); g.wire(enc2, ks2, "positive"); g.wire(ks2, save2, "images");
  const r = fill();
  eq([w(lat2, "width"), r.applied.includes("size")], [1024, false], "a size isn't set in another picture");
}
{
  // everything twice, 40 nodes deep: no waiting
  const { g, enc, fill } = plain(); let last = g.make("PrimitiveStringMultiline");
  const one = last;
  for (let i = 0; i < 40; i++) { const c = g.make("StringConcatenate"); g.wire(last, c, "string_a"); g.wire(last, c, "string_b"); last = c; }
  g.wire(last, enc, "text");
  const t = Date.now(); fill();
  ok(w(one, "value") === "a fox" && Date.now() - t < 2000, "a text that is joined to itself many times is found at once");
}
{
  // a second pass whose sampler comes first in the list
  const { g, un, enc, ks, save, fill } = plain(), hi = g.make("KSampler");
  hi.id = "0"; g.wire(un, hi, "model"); g.wire(enc, hi, "positive"); g.wire(ks, hi, "latent_image"); g.wire(hi, save, "images");
  fill();
  eq([w(ks, "seed"), w(ks, "steps"), w(hi, "seed"), w(hi, "steps")], [42, 12, 1, 8], "two passes: the settings go into the first one, whatever its number");
}
{
  // samplers that pass their model and texts on, and a detailer behind them
  const g = graph(), fd = g.make("FaceDetailer"), un = g.make("UNETLoader"), enc = g.make("CLIPTextEncode"), ks = g.make("KSampler (Efficient)"), save = g.make("SaveImage");
  g.wire(un, ks, "model"); g.wire(enc, ks, "positive"); g.wire(ks, fd, "model", 0); g.wire(ks, fd, "positive", 1); g.wire(ks, fd, "negative", 2); g.wire(ks, fd, "image", 4); g.wire(fd, save, "images");
  A.fillWorkflow(g, { prompt: { positive: "a fox" }, settings: { seed: 42, steps: 12, cfg: 5 }, loras: [] }, [], { createNode: () => null });
  eq([ks, fd].map((n) => [w(n, "seed"), w(n, "steps"), w(n, "cfg")]), [[42, 12, 5], [0, 20, 7]], "KSampler (Efficient): the settings go into it, not into the detailer behind it");
}
{
  const { g, un, enc, ks, save, fill } = plain(), pipe = g.make("ToBasicPipe"), fd = g.make("FaceDetailerPipe");
  pipe.id = "0"; g.wire(un, pipe, "model"); g.wire(enc, pipe, "positive"); g.wire(pipe, fd, "basic_pipe"); g.wire(ks, fd, "image"); g.wire(fd, save, "images");
  fill();
  eq([w(ks, "seed"), w(ks, "steps"), w(fd, "seed"), w(fd, "steps")], [42, 12, 0, 20], "a pipe for a detailer isn't taken for the sampler");
  // a sampler without a CFG: the detailer's stays
  ks.widgets = ks.widgets.filter((x) => x.name !== "cfg");
  const r = A.fillWorkflow(g, { prompt: { positive: "a fox" }, settings: { cfg: 3 }, loras: [] }, [], { createNode: () => null });
  eq([w(fd, "cfg"), r.applied.includes("CFG")], [7, false], "a setting that the sampler doesn't have isn't set in the detailer");
}
{
  // a node that prepares model, texts and latent for the sampler
  const { g, un, enc, ks, fill } = plain(), wan = g.make("WanInfiniteTalkToVideo");
  wan.id = "0"; g.wire(un, wan, "model"); g.wire(enc, wan, "positive"); ["model", "positive", "negative", "latent_image"].forEach((k, i) => g.wire(wan, ks, k, i));
  fill();
  eq([w(ks, "seed"), w(ks, "steps"), w(enc, "text"), w(wan, "width")], [42, 12, "a fox", 832], "a node that prepares everything for the sampler isn't taken for it");
}
{
  // a node on the way of the texts that can't be seen through
  const { g, enc, ks, fill } = plain(), cn = g.make("ControlNetApplyAdvanced"), pick = g.make("GetItemFromList");
  g.wire(enc, cn, "positive"); cn.connect(0, pick, 0); g.wire(pick, ks, "positive");
  fill();
  eq([w(enc, "text"), w(ks, "seed"), w(ks, "steps")], ["a fox", 42, 12], "texts behind an unknown node: found, and the settings still go into the sampler");
}
{
  // two boxes with one definition, the first one hangs loose
  const g = graph(), s = graph(), un = s.make("UNETLoader"), ks = s.make("KSampler"), enc = s.make("CLIPTextEncode");
  s.wire(un, ks, "model"); s.wire(enc, ks, "positive"); s.shows("text", [[enc, "text"]]); s.shows("seed", [[ks, "seed"]]); s.leaves(ks, 0);
  const a = g.box(s, [["text", null, "old"], ["seed", null, 1]], ["LATENT"]), b = g.box(s, [["text", null, "old"], ["seed", null, 1]], ["LATENT"]), save = g.make("SaveImage");
  g.wire(b, save, "images");
  A.fillWorkflow(g, { prompt: { positive: "a fox" }, settings: { seed: 42 }, loras: [] }, [], { createNode: () => null });
  eq([a, b].map((x) => [x.store.get("text").value, x.store.get("seed").value]), [["old", 1], ["a fox", 42]], "two boxes with one subgraph: the one that runs is filled");
}

// ---- a recipe's own workflow, with the names of your files
const items = [
  { kind: "checkpoint", status: "present", file: "krea2Turbo_v10.safetensors", name: "Krea 2 Turbo", comfy_name: "Krea\\mine.safetensors" },
  { kind: "lora", status: "present", file: "Minimal_epoch_9.safetensors", name: "Minimal", comfy_name: "Krea\\ink.safetensors" },
  { kind: "lora", status: "missing", file: "gone.safetensors", comfy_name: null, download: { rel: "gone.safetensors" } },
];
{
  const wf = { nodes: [
    { id: 1, type: "UNETLoader", widgets_values: ["krea2Turbo_v10.safetensors", "default"], widgets_values_named: { unet_name: "krea2Turbo_v10.safetensors" }, properties: { models: [{ name: "krea2Turbo_v10.safetensors", url: "https://x" }, { name: "other.safetensors" }] } },
    { id: 2, type: "b0e5ca93", widgets_values: ["a hand", 7, "minimal/Minimal_epoch_9.safetensors", "krea2Turbo_v10.safetensors"] },
    { id: 3, type: "Lora Loader (LoraManager)", widgets_values: ["<lora:Minimal_epoch_9:0.8> <lora:gone:1>", [{ name: "Minimal_epoch_9", strength: 0.8, active: true }]] },
    { id: 4, type: "Power Lora Loader (rgthree)", widgets_values: [{}, { on: true, lora: "Minimal_epoch_9.safetensors", strength: 1 }] },
    { id: 5, type: "MarkdownNote", widgets_values: ["krea2Turbo_v10.safetensors"] },
    { id: 6, type: "LoraLoader", widgets_values: ["gone.safetensors", 1, 1] },
  ], definitions: { subgraphs: [{ id: "b0e5ca93", nodes: [{ id: 9, type: "LoraLoaderModelOnly", widgets_values: ["Minimal_epoch_9.safetensors", 0.8] }] }] } };
  const was = JSON.stringify(wf), { data, changed } = withYours(wf, items), v = (i) => data.nodes[i].widgets_values;
  eq([v(0), data.nodes[0].widgets_values_named], [["Krea\\mine.safetensors", "default"], { unet_name: "Krea\\mine.safetensors" }], "your files: a loader's name, in both places it is saved");
  eq([v(1).slice(2), data.definitions.subgraphs[0].nodes[0].widgets_values], [["Krea\\ink.safetensors", "Krea\\mine.safetensors"], ["Krea\\ink.safetensors", 0.8]], "your files: on a subgraph's box, and inside it");
  eq(v(2), ["<lora:ink:0.8> <lora:gone:1>", [{ name: "ink", strength: 0.8, active: true }]], "your files: LoRA Manager's list and text");
  eq([v(3)[1].lora, v(4), v(5)[0]], ["Krea\\ink.safetensors", ["krea2Turbo_v10.safetensors"], "gone.safetensors"], "your files: rgthree's list; notes and models you don't have stay");
  eq(data.nodes[0].properties.models, [{ name: "other.safetensors" }], "your files: the old file's download link goes");
  eq(changed, [["krea2Turbo_v10", "mine"], ["Minimal_epoch_9", "ink"]], "your files: it says once what was put in place of what");
  ok(JSON.stringify(wf) === was, "the recipe keeps the names it was saved with");
}
{
  const { data } = withYours({ 1: { class_type: "UNETLoader", inputs: { unet_name: "krea2Turbo_v10.safetensors" } }, "2:3": { class_type: "LoraLoaderModelOnly", inputs: { lora_name: "Minimal_epoch_9.safetensors", model: ["1", 0] } } }, items);
  eq([data[1].inputs.unet_name, data["2:3"].inputs], ["Krea\\mine.safetensors", { lora_name: "Krea\\ink.safetensors", model: ["1", 0] }], "your files: in an API workflow");
  const kept = { nodes: [["PrimitiveStringMultiline", "a cat\nmodels/loras/Minimal_epoch_9.safetensors"], ["Label (rgthree)", "Minimal_epoch_9.safetensors"], ["Note Plus (mtb)", "Minimal_epoch_9.safetensors"], ["HFDownload", "https://x.org/Minimal_epoch_9.safetensors"], ["CLIPLoader", "krea2Turbo_v10.safetensors"]].map(([type, v]) => ({ type, widgets_values: [v] })), definitions: { subgraphs: {} } };
  eq(withYours(kept, items).data, kept, "your files: texts, links and notes that end in a file's name stay, and so does another kind of model");
  const same = [{ kind: "checkpoint", status: "present", file: "x.safetensors", comfy_name: "a.safetensors" }, { kind: "lora", status: "present", file: "x.safetensors", comfy_name: "b.safetensors" }];
  const d = withYours({ nodes: [{ type: "LoraLoader", widgets_values: ["x.safetensors"] }, { type: "UNETLoader", widgets_values: ["x.safetensors"] }, { type: "box", widgets_values: ["x.safetensors"] }] }, same).data;
  eq(d.nodes.map((n) => n.widgets_values[0]), ["b.safetensors", "a.safetensors", "x.safetensors"], "two models by one name: told apart by the loader, else left");
}
{
  // a model loader it doesn't know, two LoRA loaders (the text encoder runs through the first) and a switch around both
  const { g, un, cl, enc, ks, fill } = plain(), kj = g.make("DiffusionModelLoaderKJ"), a = g.make("LoraLoader"), b = g.make("LoraLoaderModelOnly"), sw = g.make("ComfySwitchNode", { switch: true });
  g._nodes.splice(g._nodes.indexOf(un), 1);
  g.wire(kj, a, "model"); g.wire(cl, a, "clip"); g.wire(a, b, "model"); g.wire(a, enc, "clip", 1); g.wire(kj, sw, "on_false"); g.wire(b, sw, "on_true"); g.wire(sw, ks, "model");
  const r = fill([{ kind: "lora", status: "present", comfy_name: "Krea\\ink.safetensors", weight: 0.7 }]);
  eq([w(a, "lora_name"), a.mode, b.mode, w(sw, "switch"), r.applied.includes("1 LoRA")], ["Krea\\ink.safetensors", 0, 4, true, true], "an unknown model loader: a LoRA counts as set only on the model's way, and the switch stays on it");
}
{
  // ComfyUI takes its "missing" notice away when a node says that a setting changed
  const { box, fill } = template(), told = [];
  box.onWidgetChanged = (name, v, was) => { told.push([name, v, was]); if (name === "seed_1") throw new Error("another node pack's"); };
  fill();
  eq(told.filter(([n]) => /name/.test(n)), [["unet_name", "Krea\\mine.safetensors", "krea2.safetensors"], ["lora_name_1", "Krea\\ink.safetensors", "dark.safetensors"]], "a filled box says which files changed, with the old and the new name");
  ok(told.some(([n]) => n === "seed_1") && box.store.get("value").value === "a lighthouse", "...and one that fails at that doesn't stop the fill");
  told.length = 0; fill();
  eq(told.filter(([n]) => /name/.test(n)), [], "filled again with the same files: nothing to say");
}

console.log(fail ? `\nFAILED: ${fail}` : "\nALL PASSED");
process.exit(fail ? 1 : 0);
