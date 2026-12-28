// Applying a recipe to a ComfyUI graph: fill the open workflow (prompts,
// sampler settings, model, LoRAs), or build a plain txt2img graph from scratch.
// No ComfyUI imports, so the logic runs under Node for the tests: the graph and
// a createNode(type) function are passed in.
import { BYPASS, insertLoader, linkById, lmLoader, loraSyntax, nodesOf, outSlot, setValue, stem, widget } from "./graph.js";
import { isLora, modelChain, origin, reached, sameSetting, scopes, settingOf, textNode, title, turn, unwire, writeText } from "./source.js";
import { clipAt, loaderFor, places, settle } from "./uselora.js";

export { loraSyntax, stem };

const base = (p) => String(p || "").split(/[\\/]/).pop().toLowerCase();

// The models a recipe uses, with the names this ComfyUI knows them by. `items`
// is the plan from /recipe/plan (model first, then LoRAs in recipe order, then VAE).
export function resolved(recipe, items) {
  const name = (it) => it.comfy_name || (it.status === "present" ? it.local : null) || it.download?.rel || it.file || it.name;
  const ck = (items || []).find((it) => it.kind === "checkpoint");
  const loras = (items || []).filter((it) => it.kind === "lora" && it.status !== "unavailable").map((it) => ({
    name: name(it), stem: stem(name(it)), installed: it.status === "present", orig: it.file || it.name || null,
    weight: Number(it.weight ?? 1), clip: Number(it.clip_weight ?? it.weight ?? 1),
  }));
  const vae = (items || []).find((it) => it.kind === "vae");
  return {
    model: ck ? { name: name(ck), installed: ck.status === "present", type: recipe?.model?.type || null } : null,
    vae: vae ? { name: name(vae), installed: vae.status === "present" } : null,
    loras,
  };
}

// ---------------------------------------------------------------- graph helpers
// A combo widget only takes values from its own list (matched by file name).
function comboValue(w, v) {
  const opts = Array.isArray(w?.options?.values) ? w.options.values : null;
  if (!opts) return v;
  return opts.find((o) => o === v) ?? opts.find((o) => base(o) === base(v)) ?? opts.find((o) => stem(o).toLowerCase() === stem(v).toLowerCase()) ?? null;
}

// Wan 2.2 and its kind have a model for high and one for low noise, each with its own LoRA: which one is this file for?
const noiseOf = (s) => (/(high|low)[ _.-]?noise/i.exec(stem(s)) || /(?:^|[^a-z])(high|low)(?![a-z])/i.exec(stem(s)) || [])[1]?.toLowerCase() || null;

// Where the next LoRA loader goes, and which: behind the model that the sampler gets (else any), at the end of its chain of
// loaders with a CLIP when it has one. -> { at, end, slot, type, only } | { error }   only: this model's label, when there are more
function nextLoader(graphs, loaders, model) {
  const feedsLoader = ({ at, node }) => {
    const s = outSlot(node, "MODEL");
    return s >= 0 && [...(node.outputs[s].links || [])].some((id) => {
      const l = linkById(at.graph, id), to = l && at.graph.getNodeById(l.target_id);
      return !!to && loaders.some((x) => x.node === to);
    });
  };
  const all = places(graphs.map((g) => g.graph)).places.map((p) => ({ ...p, at: graphs.find((g) => g.graph === p.graph) }))
    .sort((a, b) => graphs.indexOf(a.at) - graphs.indexOf(b.at) || a.source.id - b.source.id);
  const boxes = []; // the model is loaded in a subgraph and used outside of it: its place is behind the box
  for (let at = model?.at; at?.up; at = at.up.at) boxes.push(at.up.box);
  const mine = model && (all.find((p) => p.source === model.node) || all.find((p) => boxes.includes(p.source)));
  const chain = loaders.filter((x) => outSlot(x.node, "MODEL") >= 0 && clipAt({ graph: x.at.graph, end: x.node }) && !feedsLoader(x));
  const last = mine ? chain.find((x) => mine.reached.has(x.node)) : chain[0];
  if (last) return { at: last.at, end: last.node, type: "LoraLoader", only: all.length > 1 ? all.find((p) => p.reached.has(last.node))?.label : null };
  const place = mine || all.find((p) => widget(p.source, "ckpt_name")) || all[0];
  if (!place) return { error: "No model loader to put it behind was found in this workflow." };
  const { at, graph, source, slot, end } = place;
  const only = all.length > 1 ? place.label : null;
  // a checkpoint whose loaders have no CLIP: right behind it, so the LoRA gets the CLIP too
  if (!clipAt(place) && clipAt({ graph, source, end: source })) return { at, end: source, slot, type: "LoraLoader", only };
  const { type, error } = loaderFor(place);
  return error ? { error } : { at, end, slot: end === source ? slot : undefined, type, only };
}

/**
 * The workflow's LoRA loaders with one LoRA each on the way of this sampler's model, as places to fill: those in use first,
 * then the ones behind a switch, as far as that doesn't cut off an earlier one or change what runs (fits). Loaders that take
 * their LoRA from one setting (a list on the subgraph's box) are one place. -> [{ lora: where its LoRA is set, all: [{ at, node, path }] }]
 */
function loraSlots(chain, chains, order, fits) {
  const out = [], needs = [];
  for (const r of chain.nodes.filter((x) => isLora(x.node)).sort((a, b) => a.cost - b.cost || order(a, b))) {
    const lora = settingOf(r.at, r.node, "lora_name");
    if (!lora?.widget || out.some((s) => sameSetting(s.lora, lora))) continue;
    const mine = r.path.map((sw) => ({ to: sw.to, set: settingOf(sw.at, sw.node, "switch") }));
    if (mine.some((n) => !n.set?.widget || needs.some((x) => sameSetting(x.set, n.set) && x.to !== n.to))) continue;
    if (r.cost >= 1) { // try it
      const done = r.path.filter((sw) => turn(sw)), good = fits(chain, [r.node]);
      for (const sw of done) turn({ ...sw, to: !sw.to });
      if (!good) continue;
    }
    needs.push(...mine);
    const twins = chains.flatMap((c) => c.nodes).filter((x) => isLora(x.node) && x.node !== r.node && settingOf(x.at, x.node, "lora_name")?.widget && sameSetting(settingOf(x.at, x.node, "lora_name"), lora));
    out.push({ lora, all: [r, ...new Map(twins.map((x) => [x.node, x])).values()] });
  }
  return out;
}

const loads = ({ at, node }) => !!(settingOf(at, node, "ckpt_name") || settingOf(at, node, "unet_name")); // a node that loads a model

/**
 * Puts the LoRAs in. chains: the samplers' models [{ start, nodes, model }], the one to fill first; those that belong to
 * another picture have other: true. -> the message's part about them, or null
 */
function applyLoras(graphs, chains, loras, createNode, order, warnings) {
  const missing = loras.filter((l) => !l.installed);
  if (missing.length) warnings.push(`${missing.length} LoRA${missing.length > 1 ? "s aren't" : " isn't"} installed yet: ${missing.map((l) => l.stem).join(", ")}`);
  // what runs; with the end of the workflow off (a muted Save Image): what leads to these samplers
  const start = chains[0].start.node, whole = reached(graphs).has(start);
  const runs = () => (whole ? reached(graphs) : reached(graphs, chains.filter((c) => !c.other).map((c) => c.start)));
  const onModel = (chain) => {
    const way = modelChain(chain.start), on = new Set(way.filter((x) => x.cost < 1).map((x) => x.node));
    if (chain.hidden) { // what can be followed has to be on the model's way; of the rest it's enough that it runs
      const seen = new Set(way.map((x) => x.node));
      for (const n of runs().keys()) if (!seen.has(n)) on.add(n);
    }
    return on;
  };
  // does the sampler still run, with the same model and with these loaders on it?
  const fits = (chain, nodes) => {
    if (!runs().has(start)) return false;
    const on = onModel(chain);
    return nodes.every((n) => on.has(n)) && (!chain.model || on.has(chain.model.node));
  };
  const before = runs(), used = [], strengths = [], done = [];
  let set = 0, added = 0, noRoom = 0, why = "", only = null, list = null;
  const put = (x) => { // in use: not bypassed, and each switch on its side
    if (x.node.mode === BYPASS) x.node.mode = 0;
    for (const sw of x.path || []) turn(sw);
  };
  const fill = (s, l, chain) => {
    const v = comboValue(s.lora.widget, l.name);
    if (v == null) return false;
    setValue(s.lora.widget, v, s.lora.node);
    for (const x of s.all) {
      for (const k of ["strength_model", "strength", "lora_strength"]) {
        const at = settingOf(x.at, x.node, k);
        if (at?.from) warnings.push(`${l.stem}: ${title(at.from)} sets its strength, not the recipe`);
        if (!at?.widget) continue;
        const same = strengths.find((y) => sameSetting(y.at, at));
        if (same && same.weight !== l.weight) warnings.push(`${same.stem} and ${l.stem} get one strength from ${title(at.node)}: ${l.weight}`);
        strengths.push({ at, weight: l.weight, stem: l.stem });
        setValue(at.widget, l.weight, at.node);
      }
      setValue(settingOf(x.at, x.node, "strength_clip")?.widget, l.clip);
      put(x);
    }
    used.push({ ...s, name: l.stem, chain });
    return true;
  };
  const chainOf = (l) => { const n = noiseOf(l.name); return (n && chains.find((c) => !c.other && c.noise === n)) || chains[0]; };
  for (const chain of chains) {
    const mine = loras.filter((l) => chainOf(l) === chain), use = mine.filter((l) => l.installed);
    if (chain !== chains[0] && !mine.length) continue;
    // LoRA Manager's loader takes the whole list
    const lm = chain.nodes.find((x) => lmLoader(x.node) && x.node.mode !== BYPASS);
    if (lm) {
      setValue(widget(lm.node, "loras"), mine.map((l) => ({ name: l.stem, strength: l.weight, clipStrength: l.clip, active: l.installed, expanded: false })));
      const text = widget(lm.node, "text");
      if (text && typeof text.value === "string") setValue(text, loraSyntax(use));
      if (use.length) put(lm);
      if (mine.length) list = (list || 0) + use.length;
      done.push(chain);
      continue;
    }
    for (const x of chain.nodes) {
      const lora = before.has(x.node) && isLora(x.node) && settingOf(x.at, x.node, "lora_name");
      if (lora && !lora.widget) warnings.push(`${title(x.node)} gets its LoRA from ${lora.from ? title(lora.from) : "another node"}, which was left as it is`);
    }
    const slots = loraSlots(chain, chains, order, fits), taken = [];
    use.forEach((l, i) => {
      let s = slots[i];
      if (!s) {
        const to = nextLoader(graphs, taken.flatMap((t) => t.all), chain.model);
        const n = to.end && insertLoader(to.at.graph, to.end, () => createNode(to.type), to.slot);
        if (!n) return void (noRoom++, why = to.error || `ComfyUI has no ${to.type} node here.`);
        settle(to.at.graph, n, to.end);
        s = { lora: settingOf(to.at, n, "lora_name"), all: [{ at: to.at, node: n, path: [] }] };
        added++;
        only ||= to.only;
      }
      taken.push(s);
      if (fill(s, l, chain)) return void set++;
      for (const x of s.all) x.node.mode = BYPASS; // (else it runs with whatever LoRA is in it)
      warnings.push(`${l.stem} isn't in ComfyUI's LoRA list yet (refresh after the download finishes)`);
    });
  }

  // what else runs: the workflow's own LoRAs behind this model, and the ones that a switch has just put on
  const keep = new Set(used.flatMap((s) => s.all.map((x) => x.node))), spare = [];
  const single = (x) => isLora(x.node) && !keep.has(x.node) && !lmLoader(x.node) && settingOf(x.at, x.node, "lora_name")?.widget;
  let left = 0;
  for (const chain of chains) {
    if (done.includes(chain)) continue;
    for (const x of chain.nodes.filter(single)) {
      if (x.node.mode === BYPASS || !runs().has(x.node)) continue;
      if (chain.other && before.has(x.node)) { left++; continue; }
      // off with the switch that leads around it, when nothing else changes with that; else bypassed
      const sw = [...x.path].reverse().find((s) => settingOf(s.at, s.node, "switch")?.widget);
      if (sw && turn({ ...sw, to: !sw.to })) {
        const good = !runs().has(x.node) && chains.every((c) => c.other || fits(c, used.filter((s) => s.chain === c).map((s) => s.all[0].node)));
        if (!good) turn(sw), x.node.mode = BYPASS;
      } else x.node.mode = BYPASS;
      const lora = settingOf(x.at, x.node, "lora_name");
      if (!spare.some((s) => sameSetting(s, lora))) spare.push(lora);
    }
  }
  for (const s of used) if (!s.all.some((x) => onModel(s.chain).has(x.node))) warnings.push(`${s.name} is in the workflow, but nothing that runs uses its loader`);
  if (spare.length) warnings.push(`bypassed ${spare.length} unused LoRA loader${spare.length > 1 ? "s" : ""}`);
  if (noRoom) warnings.push(`${noRoom} LoRA${noRoom > 1 ? "s" : ""} left out: couldn't add a loader. ${why}`);
  if (only) warnings.push(`this workflow loads several models: LoRA loaders were added behind ${only} only`);
  else if (left) warnings.push("this workflow has more than one sampler with its own model: the LoRA loaders of the others were left as they are");
  if (list != null) return `${list} LoRA${list === 1 ? "" : "s"} (LoRA Manager loader)`;
  return set ? `${set} LoRA${set === 1 ? "" : "s"}${added ? ` (${added} loader${added > 1 ? "s" : ""} added)` : ""}` : null;
}

// Fills the open workflow with the recipe, in its subgraphs too: the sampler that runs (the first, when there are more), and
// what it gets its model, texts and size from. -> { ok, applied: [...], warnings: [...] }
export function fillWorkflow(graph, recipe, items, { createNode } = {}) {
  const res = resolved(recipe, items), warnings = [];
  const graphs = scopes(graph), index = new Map(graphs.map((g, i) => [g.graph, i]));
  // the workflow's own nodes first (a subgraph's box only shows what is set in it)
  const order = (a, b) => index.get(a.at.graph) - index.get(b.at.graph) || a.node.id - b.node.id;
  const has = ({ node }, ...names) => (node.inputs || []).some((i) => names.includes(i.name) && i.link != null);
  const hasCond = (r) => has(r, "positive", "noise", "guider");
  const running = () => {
    const live = [...reached(graphs).values()].sort(order);
    return live.some(hasCond) ? live : graphs.flatMap((at) => nodesOf(at.graph).filter((n) => !n.subgraph && n.mode !== BYPASS).map((node) => ({ at, node }))).sort(order);
  };
  const textOf = (r, want) => textNode(r.at, r.node, want, want) || textNode(r.at, r.node, "guider", want);
  let live = running();
  // (a guider, a pipe, or a node that only prepares the texts or the model, is a part of what a sampler gets)
  const own = ["seed", "noise_seed", "steps", "guider", "sampler", "sigmas"];
  const samples = (r) => has(r, "model", "guider") && ["LATENT", "IMAGE"].some((t) => outSlot(r.node, t) >= 0) && (has(r, ...own) || own.some((k) => widget(r.node, k)));
  const samplers = live.filter(hasCond).sort((a, b) => samples(b) - samples(a) || has(b, "model", "guider") - has(a, "model", "guider"));
  // the first pass: of the samplers with a text, one that no other one comes before
  const upTo = (r) => reached(graphs, [r]);
  const first = (list) => list.find((r) => { const up = upTo(r); return !list.some((x) => x !== r && up.has(x.node)); }) || list[0];
  const texted = samplers.filter((r) => textOf(r, "positive"));
  const speaker = first(texted.filter(samples)) || texted[0]; // what the texts are found from: the sampler, or a node on its way
  const main = !speaker || samples(speaker) ? speaker : first(samplers.filter((r) => samples(r) && upTo(r).has(speaker.node))) || speaker;
  if (!main) return { ok: false, error: "Couldn't find the prompt box in this workflow — try “Open as new workflow”.", applied: [], warnings };

  // each sampler's model: this one's first, then those of the same picture (a second pass, high and low noise), then others
  const mine = upTo(main);
  const chains = [main, ...samplers.filter((r) => r !== main && has(r, "model", "guider"))].map((start) => {
    const nodes = modelChain(start), model = nodes.find(loads) || null, at = model && (settingOf(model.at, model.node, "ckpt_name") || settingOf(model.at, model.node, "unet_name"));
    return { start, nodes, model, noise: noiseOf(at?.widget?.value), other: start !== main && !mine.has(start.node) && !upTo(start).has(main.node) };
  });
  // what only another sampler uses, and what comes after this one (a detailer), isn't this one's
  const theirs = () => { const up = upTo(main); return new Set(samplers.filter((r) => r.node !== main.node).flatMap((r) => [...upTo(r).keys()]).filter((n) => !up.has(n))); };
  if (!chains[0].model) { // a node hides where its model comes from: all that isn't another one's
    const not = theirs(), known = new Set(chains[0].nodes.map((x) => x.node));
    Object.assign(chains[0], { hidden: true, nodes: [...chains[0].nodes, ...live.filter((r) => !not.has(r.node) && !known.has(r.node)).map((r) => ({ ...r, path: [], cost: 0 }))] });
    chains[0].model = chains[0].nodes.find(loads) || null;
  }

  // first match wins, this sampler first with the nodes that a custom one gets its settings from, so a hires-fix pass keeps
  // its own steps. What only another sampler uses isn't in it.
  let ordered = [];
  const look = () => {
    live = running();
    const up = upTo(main), not = theirs(), after = (r) => (r.node.widgets || []).some((x) => ["seed", "noise_seed", "steps", "cfg", "sampler_name", "scheduler", "width"].includes(x.name)) && upTo(r).has(main.node);
    const near = ["noise", "guider", "sampler", "sigmas"].map((k) => origin(main.at, main.node, (main.node.inputs || []).findIndex((i) => i.name === k))).filter((o) => o && o.input == null);
    ordered = [...new Map([main, ...near, ...[...up.values()].sort(order), ...live.filter((r) => !not.has(r.node) && (up.has(r.node) || !after(r)))].map((r) => [r.node, r])).values()];
  };
  look();
  const setFirst = (names, v, label, into, among = ordered) => {
    if (v == null || v === "") return null;
    for (const r of among) {
      const w = (r.node.widgets || []).find((x) => names.includes(x.name));
      if (!w) continue;
      const at = settingOf(r.at, r.node, w.name);
      if (!at.widget) {
        warnings.push(`${label}: left as it is, ${at.from ? title(at.from) : "another node"} sets it`);
        return r;
      }
      const val = comboValue(at.widget, v);
      if (val == null) continue;
      setValue(at.widget, val, at.node);
      into.push(label);
      return r;
    }
    return null;
  };

  // the model and the LoRAs first: a switch that leads to a LoRA can lead to other steps, sizes and texts too
  const models = [], settings = [], texts = [];
  if (res.model) {
    const n = noiseOf(res.model.name), chain = (n && chains.find((c) => !c.other && c.noise === n)) || chains[0];
    if (!res.model.installed) warnings.push(`model ${stem(res.model.name)} isn't installed yet`);
    else if (!setFirst(["ckpt_name", "unet_name"], res.model.name, "model", models, chain.model ? [chain.model] : ordered)) warnings.push(`couldn't set the model (${stem(res.model.name)})`);
  }
  const loras = applyLoras(graphs, chains, res.loras, createNode || (() => null), order, warnings); // no LoRAs: loaders get bypassed
  look();

  const s = recipe.settings || {};
  setFirst(["seed", "noise_seed"], s.seed, "seed", settings);
  setFirst(["steps"], s.steps, "steps", settings);
  setFirst(["cfg"], s.cfg, "CFG", settings);
  if (s.sampler && !setFirst(["sampler_name"], s.sampler, "sampler", settings)) warnings.push(`sampler ${s.sampler} isn't available here`);
  setFirst(["scheduler"], s.scheduler, "scheduler", settings);
  if (s.clip_skip) setFirst(["stop_at_clip_layer"], -Math.abs(Number(s.clip_skip)), "clip skip", settings);
  if (s.width && s.height) {
    const sized = ordered.filter(({ node }) => widget(node, "width") && widget(node, "height") && outSlot(node, "LATENT") >= 0);
    const latent = sized.find(({ node }) => /Latent/i.test(node.type || "")) || sized[0];
    if (latent) setSize(latent, { width: Number(s.width), height: Number(s.height) }, models, warnings);
  }

  const p = recipe.prompt || {}, pos = textOf(speaker, "positive"), neg = textOf(speaker, "negative");
  const write = (to, text, label) => {
    const r = writeText(to, text);
    if (r.ok) texts.unshift(label, ...r.notes);
    else warnings.push(`${label}: left as it is, ${r.by ? title(r.by) : "another node"} writes it`);
    warnings.push(...r.warnings);
  };
  if (neg && (neg.node !== pos?.node || neg.name !== pos.name)) write(neg, p.negative || "", "negative");
  if (pos) write(pos, p.positive || "", "prompt"); // (after the negative: when both come from one text, this is the one that counts)
  graph.setDirtyCanvas?.(true, true);
  return { ok: true, applied: [...new Set([...texts, ...settings, ...models, loras].filter(Boolean))], warnings: [...new Set(warnings)] };
}

// A size can come from a node with a list of sizes, which can't hold the recipe's: its wires go, the numbers count.
function setSize({ at, node }, size, applied, warnings) {
  const keys = Object.keys(size), values = Object.values(size);
  const preset = (x) => x.widget && x.node !== node && !x.node.subgraph && (x.node.widgets || []).some((w) => Array.isArray(w.options?.values) && /ratio|preset|aspect|resolution|dimension|size/i.test(w.name));
  const was = keys.map((k) => settingOf(at, node, k)).map((x) => (preset(x) ? { from: x.node } : x));
  const names = [...new Set(was.filter((x) => !x.widget).map((x) => (x.from ? title(x.from) : "another node")))].join(" and ");
  if (was.every((x) => x.widget) && sameSetting(was[0], was[1]) && values[0] !== values[1]) return void warnings.push(`size: left as it is, ${title(was[0].node)} sets width and height to one number`);
  if (keys.some((k, i) => !was[i].widget && !unwire(at, node, k, was[i].from, true))) return void warnings.push(`size: left as it is, ${names} sets it`);
  const now = keys.map((k, i) => (was[i].widget ? was[i] : unwire(at, node, k, was[i].from)));
  if (now.some((x) => !x)) return void warnings.push(`size: ${names} no longer sets it, type it in`);
  values.forEach((v, i) => setValue(now[i].widget, v, now[i].node));
  applied.push(names ? `size (no longer from ${names})` : "size");
}

// A plain txt2img graph (API format) for recipes without a ComfyUI workflow.
// -> prompt object, or null when the model isn't a regular checkpoint.
export function buildApiGraph(recipe, items) {
  const res = resolved(recipe, items);
  if (!res.model || (res.model.type && res.model.type !== "checkpoint")) return null;
  const s = recipe.settings || {}, p = recipe.prompt || {};
  const g = { 1: { class_type: "CheckpointLoaderSimple", inputs: { ckpt_name: res.model.name }, _meta: { title: "Load Checkpoint" } } };
  let model = ["1", 0], clip = ["1", 1], id = 10;
  for (const l of res.loras) {
    const k = String(id++);
    g[k] = { class_type: "LoraLoader", inputs: { model, clip, lora_name: l.name, strength_model: l.weight, strength_clip: l.clip } };
    model = [k, 0];
    clip = [k, 1];
  }
  if (s.clip_skip && Math.abs(Number(s.clip_skip)) > 1) {
    g[9] = { class_type: "CLIPSetLastLayer", inputs: { clip, stop_at_clip_layer: -Math.abs(Number(s.clip_skip)) } };
    clip = ["9", 0];
  }
  let vae = ["1", 2];
  if (res.vae) {
    g[8] = { class_type: "VAELoader", inputs: { vae_name: res.vae.name } };
    vae = ["8", 0];
  }
  g[2] = { class_type: "CLIPTextEncode", inputs: { clip, text: p.positive || "" }, _meta: { title: "Positive" } };
  g[3] = { class_type: "CLIPTextEncode", inputs: { clip, text: p.negative || "" }, _meta: { title: "Negative" } };
  g[4] = { class_type: "EmptyLatentImage", inputs: { width: Number(s.width) || 1024, height: Number(s.height) || 1024, batch_size: 1 } };
  g[5] = { class_type: "KSampler", inputs: {
    model, positive: ["2", 0], negative: ["3", 0], latent_image: ["4", 0],
    seed: s.seed ?? Math.floor(Math.random() * 2 ** 32), steps: s.steps || 20, cfg: s.cfg ?? 7,
    sampler_name: s.sampler || "euler", scheduler: s.scheduler || "normal", denoise: 1,
  } };
  g[6] = { class_type: "VAEDecode", inputs: { samples: ["5", 0], vae } };
  g[7] = { class_type: "SaveImage", inputs: { images: ["6", 0], filename_prefix: "ModelLibrarian" } };
  return g;
}

// LoRA Manager's /api/lm/recipes/save metadata (its analysis shape), for the
// optional mirror into its recipe list.
export function lmMetadata(recipe) {
  const s = recipe.settings || {}, p = recipe.prompt || {}, m = recipe.model;
  const meta = {
    base_model: recipe.base_model || "",
    loras: (recipe.loras || []).map((l) => ({
      file_name: stem(l.file || l.name), hash: (l.hash || "").toLowerCase(), weight: Number(l.weight ?? 1),
      id: l.civitai_version_id || 0, name: l.display_name || l.name || stem(l.file), version: l.version || "",
      isDeleted: false, exclude: false,
    })),
    gen_params: Object.fromEntries(Object.entries({
      prompt: p.positive, negative_prompt: p.negative, steps: s.steps, sampler: s.sampler_raw || s.sampler, cfg_scale: s.cfg,
      seed: s.seed, size: s.width && s.height ? `${s.width}x${s.height}` : null, clip_skip: s.clip_skip,
      denoising_strength: s.denoise != null && s.denoise !== 1 ? s.denoise : null,
    }).filter(([, v]) => v != null && v !== "")),
  };
  if (m) meta.checkpoint = { name: m.name || stem(m.file), file_name: stem(m.file || m.name), hash: (m.hash || "").toLowerCase(), modelVersionId: m.civitai_version_id || 0 };
  if (recipe.source?.url) meta.source_path = recipe.source.url;
  return meta;
}
