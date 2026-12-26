// "Use in this workflow": puts one LoRA into the open workflow. It goes into the loader that already takes a list
// (LoRA Manager's, rgthree's Power Lora Loader), or into a new loader wired in behind the model and its other LoRAs.
// No ComfyUI imports, so it's tested in node: the graphs and createNode(type) are passed in.
import { insertLoader, linkById, lmLoader, loraSyntax, nodesOf, outSlot, setValue, stem, widget } from "./recipe_apply.js";

const MUTED = 2, BYPASSED = 4;
const off = (n) => n.mode === MUTED || n.mode === BYPASSED;
const slashed = (p) => String(p || "").replace(/\\/g, "/").toLowerCase();
const power = (n) => /^Power Lora Loader/.test(n.type || "") && typeof n.addNewLoraWidget === "function";
const single = (n) => !!widget(n, "lora_name") && outSlot(n, "MODEL") >= 0 && (n.inputs || []).some((i) => i.type === "MODEL");
const lmList = (n) => { const v = widget(n, "loras")?.value; return Array.isArray(v) ? v : Array.isArray(v?.__value__) ? v.__value__ : []; };

// Where a node's MODEL (or CLIP) goes. target: null for a wire that leaves the subgraph.
const wires = (graph, n, type) => (n.outputs || []).filter((o) => o.type === type).flatMap((o) => o.links || [])
  .map((id) => linkById(graph, id)).filter(Boolean).map((l) => ({ target: graph.getNodeById(l.target_id) || null }));

// The LoRA in this node, if it is there -> { on, enable() } | null
function entry(n, lora) {
  const awake = () => { if (n.mode === BYPASSED) n.mode = 0; };
  const w = widget(n, "lora_name");
  if (w && slashed(w.value) === slashed(lora.name)) return { on: !off(n), enable: awake };
  for (const x of n.widgets || []) {
    const v = x.value;
    if (v && typeof v === "object" && !Array.isArray(v) && slashed(v.lora) === slashed(lora.name)) {
      return { on: !!v.on && !off(n), enable: () => { awake(); setValue(x, { ...v, on: true }); } };
    }
  }
  if (/LoraManager/.test(n.type || "")) {
    const list = lmList(n), at = list.findIndex((l) => stem(l?.name).toLowerCase() === lora.stem.toLowerCase());
    if (at >= 0) {
      return { on: !!list[at].active && !off(n), enable: () => {
        awake();
        setValue(widget(n, "loras"), list.map((l, i) => (i === at ? { ...l, active: true } : l)));
      } };
    }
  }
  return null;
}

/**
 * The models in these graphs a LoRA can go behind, one per model loader.
 * -> { places: [{ graph, source, end, into, model, folder, reached }], leaves }   leaves: a model only goes out of a subgraph
 *    end: the last of its LoRA loaders before its wire splits; into: a loader there that takes a list
 */
export function places(graphs) {
  const out = [];
  let leaves = false;
  for (const graph of graphs) {
    for (const source of nodesOf(graph)) {
      if (off(source) || outSlot(source, "MODEL") < 0 || (source.inputs || []).some((i) => i.type === "MODEL")) continue;
      if (!wires(graph, source, "MODEL").length) continue;
      let end = source, into = null;
      const seen = new Set([source]);
      for (;;) {
        const to = wires(graph, end, "MODEL");
        const next = to.length === 1 ? to[0].target : null;
        if (!next || seen.has(next) || !(single(next) || lmLoader(next) || power(next))) break;
        seen.add(end = next);
        if (!off(next) && !single(next)) into = next;
      }
      if (!into && [...wires(graph, end, "MODEL"), ...wires(graph, end, "CLIP")].some((w) => !w.target)) { leaves = true; continue; }
      const reached = new Set();
      const walk = (n) => { if (n && !reached.has(n)) { reached.add(n); wires(graph, n, "MODEL").forEach((w) => walk(w.target)); } };
      walk(source);
      const file = (source.widgets || []).find((w) => typeof w.value === "string" && /\.(safetensors|sft|gguf|ckpt|pt|pth|bin)$/i.test(w.value));
      out.push({ graph, source, end, into, reached, model: file?.value || null, folder: file?.name === "ckpt_name" ? "checkpoints" : "diffusion_models",
        label: file ? stem(file.value) : source.title || source.type });
    }
  }
  return { places: out, leaves };
}

// Is it in the workflow already? With one model anywhere counts (a LoRA stack isn't on the model's wire).
export function already(place, only, lora) {
  const found = [...(only ? nodesOf(place.graph) : place.reached)].map((n) => entry(n, lora)).filter(Boolean);
  return found.find((e) => e.on) || found[0] || null;
}

// A new node below `after`, moved down until it covers nothing.
function settle(graph, n, after) {
  const box = (m) => [m.pos?.[0] || 0, (m.pos?.[1] || 0) - 30, m.size?.[0] || 200, (m.size?.[1] || 100) + 30];
  for (let i = 0; i < 200; i++) {
    const [x, y, w, h] = box(n);
    const hit = nodesOf(graph).find((m) => m !== n && m !== after && (([a, b, c, d]) => x < a + c && a < x + w && y < b + d && b < y + h)(box(m)));
    if (!hit) return;
    n.pos = [n.pos[0], (hit.pos?.[1] || 0) + (hit.size?.[1] || 100) + 40];
  }
}

/**
 * Puts the LoRA behind this place's model. Everything that can go wrong is looked at before the workflow is changed.
 * lora: { name (as ComfyUI lists it), stem, strength }  -> { node, how: "list" | "new" } | { error }
 */
export function addLora(place, lora, createNode) {
  const { graph, source, end, into } = place;
  const s = lora.strength ?? 1;
  if (into && lmLoader(into)) {
    const text = widget(into, "text");
    setValue(widget(into, "loras"), [...lmList(into), { name: lora.stem, strength: s, clipStrength: s, active: true, expanded: false }]);
    if (typeof text?.value === "string") setValue(text, [text.value.trimEnd(), loraSyntax([{ stem: lora.stem, weight: s, clip: s }])].filter(Boolean).join(" "));
    return { node: into, how: "list" };
  }
  if (into) {
    const w = into.addNewLoraWidget(lora.name) || null;
    if (!w) return { error: "The Power Lora Loader in this workflow didn't take it. Add it there by hand." };
    if (slashed(w.value?.lora) !== slashed(lora.name) || w.value?.strength !== s) w.value = { ...(w.value || {}), on: true, lora: lora.name, strength: s };
    const size = into.computeSize?.();
    if (size && into.size) into.size[1] = Math.max(into.size[1], size[1]);
    return { node: into, how: "list" };
  }
  // the same kind of loader as the workflow's own; else with CLIP where the model's file brings the CLIP the workflow uses
  const own = [...place.reached].find((n) => single(n) && !/^LoraLoader(ModelOnly)?$/.test(n.type || ""));
  if (!own && /nunchaku/i.test(source.type || "")) return { error: "A Nunchaku model needs Nunchaku's own LoRA loader. Add one to the workflow, then try again." };
  const clip = outSlot(end, "CLIP") >= 0 && (end !== source || wires(graph, end, "CLIP").length > 0);
  const type = own ? own.type : clip ? "LoraLoader" : "LoraLoaderModelOnly";
  const n = createNode(type);
  if (!n) return { error: `ComfyUI has no ${type} node here.` };
  const w = widget(n, "lora_name");
  const listed = typeof w?.options?.values === "function" ? w.options.values(w, n) : w?.options?.values;
  const value = Array.isArray(listed) ? listed.find((v) => slashed(v) === slashed(lora.name)) : lora.name;
  if (!w || value == null) return { error: "ComfyUI hasn't listed this LoRA yet. Press R in ComfyUI to refresh its lists, then try again." };
  insertLoader(graph, end, () => n);
  settle(graph, n, end);
  setValue(w, value);
  for (const k of ["strength_model", "strength_clip", "strength", "lora_strength"]) setValue(widget(n, k), s);
  return { node: n, how: "new" };
}

// The trigger words to put in: all of them when they belong together. CivitAI lists one entry per character or outfit
// for a LoRA with several, each with its own commas: then you pick.
export function wordChoice(entries) {
  const list = [...new Set((entries || []).map((e) => String(e || "").trim().replace(/^,+|,+$/g, "").trim()).filter(Boolean))];
  const several = list.length > 1 && (list.length > 5 || list.some((e) => e.includes(",")));
  return { list, ask: several };
}

// Bases that share a LoRA format: a LoRA for one does something on the other.
const KIN = { Illustrious: "SDXL", Pony: "SDXL", NoobAI: "SDXL", "Flux Kontext": "Flux", Chroma: "Flux" };
export const mismatch = (lora, model) => !!lora && !!model && (KIN[lora] || lora) !== (KIN[model] || model);
