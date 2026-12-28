// "Use in this workflow" (js/lib/uselora.js): where a LoRA goes in the open workflow, and what is refused before anything changes.
import { pathToFileURL, fileURLToPath } from "node:url";
const PLUGIN = process.argv[2] || fileURLToPath(new URL("..", import.meta.url));
const at = (p) => import(pathToFileURL(PLUGIN + "/js/lib/" + p).href);
const U = await at("uselora.js"), F = await at("family.js"), T = await at("triggers.js"), { ctx, asOneStep } = await at("util.js");
let fail = 0;
const eq = (a, b, m) => { const c = JSON.stringify(a) === JSON.stringify(b); console.log((c ? "PASS " : "FAIL ") + m + (c ? "" : ` got ${JSON.stringify(a)}`)); if (!c) fail++; };

// ---- a tiny LiteGraph
const LORAS = ["soft_pastel.safetensors", "Illustrious\\ink.safetensors", "Flux\\ink.safetensors"];
const MC = [["model", "MODEL"], ["clip", "CLIP"]], M = [["model", "MODEL"]];
const SPECS = {
  CheckpointLoaderSimple: { w: { ckpt_name: "Illustrious\\il_v2.safetensors" }, out: ["MODEL", "CLIP", "VAE"] },
  UNETLoader: { w: { unet_name: "flux.safetensors" }, out: ["MODEL"] },
  NunchakuFluxDiTLoader: { w: { model_path: "svdq.safetensors" }, out: ["MODEL"] },
  NunchakuFluxLoraLoader: { w: { lora_name: LORAS, lora_strength: 1 }, in: M, out: ["MODEL"] },
  "LoraLoader|pysssss": { w: { lora_name: LORAS, strength_model: 1, strength_clip: 1 }, in: MC, out: ["MODEL", "CLIP"] },
  LoraLoader: { w: { lora_name: LORAS, strength_model: 0.4, strength_clip: 0.4 }, in: MC, out: ["MODEL", "CLIP"] },
  LoraLoaderModelOnly: { w: { lora_name: LORAS, strength_model: 0.4 }, in: M, out: ["MODEL"] },
  ModelSamplingFlux: { w: { max_shift: 1 }, in: M, out: ["MODEL"] },
  CLIPTextEncode: { w: { text: "a cat" }, in: [["clip", "CLIP"]], out: ["CONDITIONING"] },
  KSampler: { w: { seed: 0 }, in: [["model", "MODEL"], ["positive", "CONDITIONING"], ["negative", "CONDITIONING"]], out: ["LATENT"] },
  "Lora Loader (LoraManager)": { w: { text: "<lora:old:0.5>", loras: null }, in: MC, out: ["MODEL", "CLIP"] },
  Reroute: { w: {}, in: [["", "*"]], out: ["MODEL"] },
  Dual: { w: {}, out: ["MODEL", "MODEL"] },
  Stack: { w: { lora_01: ["Illustrious/ink.safetensors"], strength_01: 1 }, in: M, out: ["MODEL"] },
  ControlNet: { w: { strength: 1 }, in: [["positive", "CONDITIONING"], ["negative", "CONDITIONING"]], out: ["CONDITIONING", "CONDITIONING"] },
  "Power Lora Loader (rgthree)": { w: {}, in: MC, out: ["MODEL", "CLIP"] },
};
function graph() {
  const g = { _nodes: [], links: new Map(), next: 1, getNodeById: (id) => g._nodes.find((n) => n.id === id), add: (n) => { n.id ??= 100 + g._nodes.length; g._nodes.push(n); } };
  g.make = (type, id, pos = [0, 0]) => {
    const s = SPECS[type];
    if (!s) return null;
    const n = { id, type, mode: 0, pos, size: [200, 100],
      widgets: Object.entries(s.w).map(([name, v]) => (Array.isArray(v) ? { name, value: v[0], options: { values: v } } : { name, value: v, options: {} })),
      inputs: (s.in || []).map(([name, type]) => ({ name, type, link: null })), outputs: s.out.map((type) => ({ type, links: [] })) };
    if (type === "Dual") n.outputs.forEach((o, i) => (o.name = ["high", "low"][i]));
    if (type === "ControlNet") n.outputs.forEach((o, i) => (o.name = ["positive", "negative"][i]));
    if (type.startsWith("Lora Loader")) n.widgets[1].value = [{ name: "old", strength: 0.5, clipStrength: 0.5, active: true }];
    if (type.startsWith("Power")) n.addNewLoraWidget = (lora) => { const w = { name: "lora_" + (n.widgets.length + 1), value: { on: true, lora, strength: 1, strengthTwo: null } }; n.widgets.push(w); return w; };
    n.connect = (slot, target, tslot) => {
      const old = target.inputs[tslot].link;
      if (old != null) {
        const l = g.links.get(old), o = g.getNodeById(l.origin_id);
        o.outputs[l.origin_slot].links = o.outputs[l.origin_slot].links.filter((x) => x !== old);
        g.links.delete(old);
      }
      const lid = g.next++;
      g.links.set(lid, { id: lid, origin_id: n.id, origin_slot: slot, target_id: target.id, target_slot: tslot });
      n.outputs[slot].links.push(lid);
      target.inputs[tslot].link = lid;
    };
    if (id != null) g._nodes.push(n);
    return n;
  };
  // a chain on MODEL, by node
  g.chain = (...ns) => { ns.slice(1).forEach((n, i) => ns[i].connect(ns[i].outputs.findIndex((o) => o.type === "MODEL"), n, n.inputs.findIndex((x) => x.type === "MODEL"))); return g; };
  return g;
}
const from = (g, n, name) => { const l = g.links.get(n.inputs.find((i) => i.name === name).link); return l && g.getNodeById(l.origin_id); };
const w = (n, name) => n.widgets.find((x) => x.name === name).value;
const ink = { name: "Illustrious\\ink.safetensors", stem: "ink", strength: 1 };
const use = (g, lora = ink) => { const p = U.places([g]).places; return { p, r: U.addLora(p[0], lora, (t) => g.make(t)) }; };
const state = (g) => JSON.stringify([g._nodes.map((n) => [n.id, n.mode, n.widgets, n.inputs]), [...g.links]]);

// ---- a checkpoint that already has one LoRA
{
  const g = graph(), ck = g.make("CheckpointLoaderSimple", 1), lo = g.make("LoraLoader", 2), a = g.make("CLIPTextEncode", 3), b = g.make("CLIPTextEncode", 4), ks = g.make("KSampler", 5);
  g.chain(ck, lo, ks); ck.connect(1, lo, 1); lo.connect(1, a, 0); lo.connect(1, b, 0); a.connect(0, ks, 1); b.connect(0, ks, 2);
  const { p, r } = use(g), n = r.node;
  eq([p.length, p[0].label, p[0].folder], [1, "il_v2", "checkpoints"], "one place: behind the checkpoint");
  eq([n.type, from(g, ks, "model") === n, from(g, a, "clip") === n, from(g, b, "clip") === n, from(g, n, "model") === lo, from(g, n, "clip") === lo], ["LoraLoader", true, true, true, true, true], "wired in behind the workflow's LoRA, model and CLIP");
  eq([w(n, "lora_name"), w(n, "strength_model"), w(n, "strength_clip")], [ink.name, 1, 1], "the file ComfyUI lists, at 1");
  eq([w(lo, "lora_name"), w(lo, "strength_model")], ["soft_pastel.safetensors", 0.4], "the LoRA that was there is as it was");
  eq(U.already(U.places([g]).places[0], true, ink).on, true, "then it is in the workflow");
  eq(U.already(p[0], true, { name: "Flux/ink.safetensors", stem: "ink" }), null, "a LoRA of the same name in another folder isn't");
}
// ---- diffusion model, no CLIP of its own, a model patch before the sampler
{
  const g = graph(), un = g.make("UNETLoader", 1), ms = g.make("ModelSamplingFlux", 2, [40, 180]), ks = g.make("KSampler", 3);
  g.chain(un, ms, ks);
  const { r } = use(g, { ...ink, name: "Flux/ink.safetensors" });
  eq([r.node.type, from(g, ms, "model") === r.node, from(g, r.node, "model") === un, w(r.node, "lora_name")], ["LoraLoaderModelOnly", true, true, "Flux\\ink.safetensors"], "model only: before the model patch, a / or \\ in the name is the same");
  eq(r.node.pos[1] >= 280, true, "it doesn't cover the node that was there");
}
// ---- a checkpoint used only for its model
{
  const g = graph(), ck = g.make("CheckpointLoaderSimple", 1), ks = g.make("KSampler", 3);
  eq(use(g.chain(ck, ks)).r.node.type, "LoraLoaderModelOnly", "a checkpoint whose CLIP isn't used gets a model-only loader");
}
// ---- one model, two samplers, one of them with its own LoRA: behind the model, so both get it
{
  const g = graph(), un = g.make("UNETLoader", 1), lo = g.make("LoraLoaderModelOnly", 2), k1 = g.make("KSampler", 3), k2 = g.make("KSampler", 4);
  g.chain(un, lo, k1).chain(un, k2);
  const { p, r } = use(g);
  eq([p.length, from(g, k2, "model") === r.node, from(g, lo, "model") === r.node, from(g, k1, "model") === lo], [1, true, true, true], "where the wire splits, both sides get it");
}
// ---- two models (Wan's high and low noise)
{
  const g = graph(), hi = g.make("UNETLoader", 1), lo = g.make("UNETLoader", 2), k1 = g.make("KSampler", 3), k2 = g.make("KSampler", 4), a = g.make("CLIPTextEncode", 5), b = g.make("CLIPTextEncode", 6);
  g.chain(hi, k1).chain(lo, k2); a.connect(0, k1, 1); b.connect(0, k2, 1);
  const p = U.places([g]).places;
  eq(p.map((x) => x.source.id), [1, 2], "two models: a place for each");
  U.addLora(p[1], ink, (t) => g.make(t));
  eq([from(g, k1, "model") === hi, from(g, k2, "model").type], [true, "LoraLoaderModelOnly"], "only the one you picked gets it");
  const now = U.places([g]).places;
  eq(now.map((x) => !!U.already(x, false, ink)), [false, true], "each knows whether it has it");
  T.addToPrompts(["inky"], T.positivePrompts(g, (n) => now[1].reached.has(n)), (s, v) => (s.widget.value = v));
  eq([w(a, "text"), w(b, "text")], ["a cat", "inky, a cat"], "trigger words go to that model's prompt");
}
// ---- LoRA Manager's and rgthree's lists
{
  const g = graph(), ck = g.make("CheckpointLoaderSimple", 1), lm = g.make("Lora Loader (LoraManager)", 2), ks = g.make("KSampler", 3);
  const { r } = use(g.chain(ck, lm, ks));
  eq([r.how, g._nodes.length, w(lm, "loras").map((l) => [l.name, l.strength, l.active]), w(lm, "text")], ["list", 3, [["old", 0.5, true], ["ink", 1, true]], "<lora:old:0.5> <lora:ink:1>"], "LoRA Manager's loader: added to its list, the others kept");
  lm.widgets[1].value = [{ name: "ink", active: false }];
  const had = U.already(U.places([g]).places[0], true, ink);
  had.enable();
  eq([had.on, w(lm, "loras")[0].active], [false, true], "one that is in the list, turned off, is turned on");
  lm.mode = 4;
  eq(use(g).r.node.type, "LoraLoaderModelOnly", "a bypassed list isn't used: a loader behind it is, without CLIP when none goes through the list");
}
{
  const g = graph(), ck = g.make("CheckpointLoaderSimple", 1), lm = g.make("Lora Loader (LoraManager)", 2), ks = g.make("KSampler", 3), tx = g.make("CLIPTextEncode", 4);
  g.chain(ck, lm, ks); ck.connect(1, lm, 1); lm.connect(1, tx, 0); lm.mode = 4;
  const { r } = use(g);
  eq([r.node.type, from(g, tx, "clip") === r.node], ["LoraLoader", true], "...and with CLIP when it does");
}
{
  const g = graph(), ck = g.make("CheckpointLoaderSimple", 1), pw = g.make("Power Lora Loader (rgthree)", 2), ks = g.make("KSampler", 3);
  use(g.chain(ck, pw, ks), { ...ink, strength: 0.7 });
  eq(pw.widgets.map((x) => x.value), [{ on: true, lora: ink.name, strength: 0.7, strengthTwo: null }], "rgthree's Power Lora Loader: a row of its own");
  pw.widgets[0].value.on = false;
  const had = U.already(U.places([g]).places[0], true, ink);
  had.enable();
  eq([had.on, pw.widgets[0].value.on], [false, true], "a row that is off is turned on");
  pw.addNewLoraWidget("other.safetensors");
  for (const mode of [4, 2]) {
    pw.mode = mode;
    pw.widgets[1].value = { ...pw.widgets[1].value, on: true };
    const off = U.already(U.places([g]).places[0], true, ink);
    eq([off.on, off.enable().off, pw.mode, pw.widgets.map((x) => x.value.on)], [false, 1, 0, [true, false]], `a ${mode === 4 ? "bypassed" : "muted"} list is turned on for this LoRA alone, and says how many others stay off`);
  }
}
{
  const g = graph(), un = g.make("UNETLoader", 1), own = g.make("LoraLoader|pysssss", 2), mo = g.make("LoraLoaderModelOnly", 3), ks = g.make("KSampler", 4);
  eq(use(g.chain(un, own, mo, ks)).r.node.type, "LoraLoaderModelOnly", "the workflow's own kind of loader isn't used where it has no CLIP to connect");
}
// ---- wires that only pass through, two models from one node, loaders with fixed places, what goes nowhere
{
  const g = graph(), un = g.make("UNETLoader", 1), rr = g.make("Reroute", 2), ks = g.make("KSampler", 3), get = g.make("Dual", 4);
  un.connect(0, rr, 0); rr.connect(0, ks, 0);
  get.type = "GetNode"; get.connect(0, g.make("KSampler", 5), 0);
  const { p, r } = use(g);
  eq([p.map((x) => x.label), from(g, rr, "") === r.node], [["flux"], true], "a Reroute and a Get node aren't models of their own; the LoRA goes before them");
}
{
  const g = graph(), two = g.make("Dual", 1), k1 = g.make("KSampler", 2), k2 = g.make("KSampler", 3);
  two.title = "High and low"; two.connect(1, k2, 0);
  eq(use(g).r.node === from(g, k2, "model"), true, "a node with two models, one in use: the LoRA goes behind that one");
  const h = graph(), both = h.make("Dual", 1), a = h.make("KSampler", 2), b = h.make("KSampler", 3);
  both.title = "High and low"; both.connect(0, a, 0); both.connect(1, b, 0);
  const p = U.places([h]).places, r = U.addLora(p[1], ink, (t) => h.make(t));
  eq([p.map((x) => x.label), from(h, a, "model") === both, from(h, b, "model") === r.node], [["High and low: high", "High and low: low"], true, true], "both in use: two places, and only the one you chose changes");
}
{
  const g = graph(), un = g.make("UNETLoader", 1), st = g.make("Stack", 2), ks = g.make("KSampler", 3);
  g.chain(un, st, ks);
  const had = U.already(U.places([g]).places[0], true, ink);
  eq(had?.on, true, "a stack with fixed places (lora_01) that has it");
  const add = (name, value) => st.widgets.push({ name, value });
  add("lora_02", "None"); add("lora_03", "other.safetensors");
  st.mode = 4;
  let one = U.already(U.places([g]).places[0], true, ink);
  eq([one.on, one.enable(), st.mode], [false, { off: 0, back: 1 }, 0], "...bypassed: turned on, and it is said that its other LoRA is back too");
  add("switch_01", "On"); add("switch_03", "On"); st.mode = 4;
  one = U.already(U.places([g]).places[0], true, ink);
  eq([one.enable(), st.widgets.at(-1).value], [{ off: 1, back: 0 }, "Off"], "...with switches, the other one is switched off");
  st.widgets.find((x) => x.name === "lora_01").value = "None"; add("lora_04", ink.name); add("lora_count", 3);
  eq(U.already(U.places([g]).places[0], true, ink), null, "...left in a place that isn't used: not in the workflow");
  g.make("LoraLoader", 4).widgets[0].value = "Flux\\ink.safetensors";
  eq(U.already(U.places([g]).places[0], true, { name: "Flux\\ink.safetensors", stem: "ink" }), null, "a loader that is wired to nothing isn't \"in the workflow\"");
}
{
  const top = graph(), sub = graph(), box = top.make("Dual", 1); sub.id = "abc"; box.type = "abc";
  sub.chain(sub.make("UNETLoader", 1), sub.make("KSampler", 2));
  const n = () => U.places([top, sub]).places.length;
  const on = n(); box.mode = 4;
  eq([on, n()], [1, 0], "a model inside a subgraph that is bypassed isn't offered");
}
// ---- the negative prompt
{
  const g = graph(), a = g.make("CLIPTextEncode", 1), b = g.make("CLIPTextEncode", 2), cn = g.make("ControlNet", 3), ks = g.make("KSampler", 4);
  b.widgets[0].value = "bad hands"; a.connect(0, cn, 0); b.connect(0, cn, 1); cn.connect(0, ks, 1); cn.connect(1, ks, 2);
  const texts = () => T.positivePrompts(g).flatMap((x) => x.sources.map((s) => s.widget.value));
  const on = texts(); cn.mode = 4;
  eq([on, texts()], [["a cat"], ["a cat"]], "behind a ControlNet, on or bypassed, only the positive text is the prompt");
  cn.inputs[0].link = null;
  eq(texts(), [], "...and never the negative when the positive can't be found");
}
// ---- subgraphs
{
  const g = graph(), un = g.make("UNETLoader", 1);
  g.links.set(9, { id: 9, origin_id: 1, origin_slot: 0, target_id: -20, target_slot: 0 }); un.outputs[0].links.push(9);
  eq([U.places([g]).places.length, U.places([g]).leaves], [0, true], "a model that only leaves a subgraph: no place in there");
  const top = graph(), sub = top.make("UNETLoader", 1), ks = top.make("KSampler", 2);
  Object.assign(sub, { type: "a-subgraph", title: "Load my model", widgets: [], subgraph: g, isVirtualNode: true }); // (as ComfyUI's own SubgraphNode)
  top.chain(sub, ks);
  eq(U.places([top, g]).places.map((p) => p.label), ["Load my model"], "...but behind the subgraph");
  const low = top.make("UNETLoader", 3), ks2 = top.make("KSampler", 4);
  low.widgets[0].value = "low.safetensors"; low.connect(0, ks2, 0);
  eq(U.places([top, g]).places.map((p) => p.label), ["Load my model", "low"], "one model in a subgraph, one in the open: both are offered");
}
// a model loaded in a subgraph and used outside it, its LoRAs in there
{
  const boxed = (sub, ins = [], outs = ["MODEL"], widgets = []) => (top) => { const b = top.make("UNETLoader", 10); Object.assign(b, { type: sub.id, title: "Box", widgets, subgraph: sub, isVirtualNode: true, inputs: ins.map((type) => ({ name: "model", type, link: null })), outputs: outs.map((type) => ({ type, links: [] })) }); return b; };
  const leave = (g, n) => { const id = g.next++; g.links.set(id, { id, origin_id: n.id, origin_slot: 0, target_id: -20, target_slot: 0 }); n.outputs[0].links.push(id); };
  const inside = (type) => { const g = graph(); g.id = "in"; const a = g.make("CheckpointLoaderSimple", 1), b = g.make(type, 2); g.chain(a, b); leave(g, b); return [g, b]; };
  const outside = (box) => { const top = graph(), b = box(top), ks = top.make("KSampler", 11); top.chain(b, ks); return [top, b, ks]; };
  const [g, lo] = inside("LoraLoader"); lo.widgets[0].value = ink.name;
  const [top] = outside(boxed(g));
  const p = U.places([top, g]).places;
  eq([p.map((x) => x.label), U.already(p[0], true, ink)?.on], [["Box"], true], "a LoRA inside the subgraph is in the workflow already");
  const [g2, pw] = inside("Power Lora Loader (rgthree)"); pw.addNewLoraWidget("old.safetensors");
  const [top2] = outside(boxed(g2));
  const q = U.places([top2, g2]).places;
  eq([q.length, U.addLora(q[0], ink, () => null).node === pw], [1, true], "a list inside it: one place, that list");
  // two boxes deep
  const mid = graph(); mid.id = "mid"; const mb = boxed(g)(mid); leave(mid, mb);
  const [top3] = outside(boxed(mid));
  const r = U.places([top3, mid, g]).places;
  eq([r.length, r[0]?.graph === top3, U.already(r[0], true, ink)?.on], [1, true, true], "a subgraph in a subgraph: still one, and its LoRA is seen");
  // a list outside, behind the box
  const [top4, b4, ks4] = outside(boxed(g2)), pw4 = top4.make("Power Lora Loader (rgthree)", 12);
  b4.connect(0, pw4, 0); pw4.connect(0, ks4, 0);
  const s = U.places([top4, g2]).places;
  eq([s.length, s[0]?.into === pw4], [1, true], "a list behind the box comes before the one inside");
  // a box in the model's way, showing the LoRA loader inside it
  const g5 = graph(); g5.id = "way"; const l5 = g5.make("LoraLoaderModelOnly", 2); l5.widgets[0].value = ink.name;
  g5.links.set(1, { id: 1, origin_id: -10, origin_slot: 0, target_id: 2, target_slot: 0 }); l5.inputs[0].link = 1; g5.next = 2; leave(g5, l5);
  const top5 = graph(), un = top5.make("UNETLoader", 1), b5 = boxed(g5, ["MODEL"], ["MODEL"], [{ name: "lora_name", value: "x", options: { values: LORAS } }])(top5), ks5 = top5.make("KSampler", 3);
  top5.chain(un, b5, ks5);
  const t = U.places([top5, g5]).places, asked = [];
  eq([t.length, U.already(t[0], false, ink)?.on], [1, true], "a LoRA in a box on the model's way is seen");
  U.addLora(t[0], { name: LORAS[0], stem: "soft_pastel" }, (type) => (asked.push(type), top5.make(type)));
  eq(asked, ["LoraLoaderModelOnly"], "...and the new loader is a loader, not a copy of the box");
}
// ---- refused, with the workflow untouched
for (const [what, type, lora, re] of [["not in ComfyUI's list yet", "UNETLoader", { name: "new.safetensors", stem: "new" }, /Press R/], ["a Nunchaku model", "NunchakuFluxDiTLoader", ink, /Nunchaku/]]) {
  const g = graph(); g.chain(g.make(type, 1), g.make("KSampler", 2));
  const was = state(g), { r } = use(g, lora);
  eq([re.test(r.error || ""), state(g) === was], [true, true], `${what}: said, and nothing is changed`);
}
{
  const g = graph(), nu = g.make("NunchakuFluxDiTLoader", 1), nl = g.make("NunchakuFluxLoraLoader", 2), ks = g.make("KSampler", 3);
  const { r } = use(g.chain(nu, nl, ks));
  eq([r.node.type, w(r.node, "lora_strength"), from(g, ks, "model") === r.node], ["NunchakuFluxLoraLoader", 1, true], "with its own loader in the workflow, another one of those");
  const m = graph(); const ck = m.make("CheckpointLoaderSimple", 1); m.make("KSampler", 2); ck.mode = 0;
  eq(U.places([m, graph()]).places, [], "a model that goes nowhere, and an empty workflow, are no place");
}
// ---- words, families, undo
eq(U.wordChoice(["ink wash", "sumi"]), { list: ["ink wash", "sumi"], ask: false }, "a few words belong together");
eq(U.wordChoice(["anna, red hair", "bella, blue hair", "anna, red hair"]), { list: ["anna, red hair", "bella, blue hair"], ask: true }, "sets of words: you pick");
eq([F.mismatch("SDXL", "Pony"), F.mismatch("SD1.5", "SDXL"), F.mismatch(null, "Flux"), F.mismatch("Flux", "Flux Kontext")], [false, true, false, false], "another family is said; a related or unknown one isn't");
{
  const did = [];
  ctx.app = { extensionManager: { workflow: { activeWorkflow: { changeTracker: { beforeChange: () => did.push("before"), afterChange: () => did.push("after") } } } } };
  try { asOneStep(() => { did.push("change"); throw new Error("x"); }); } catch { did.push("told"); }
  eq(did, ["before", "change", "after", "told"], "one step for Ctrl+Z, closed also when something fails");
}
console.log(fail ? `${fail} FAILED` : "ALL PASSED");
process.exit(fail ? 1 : 0);
