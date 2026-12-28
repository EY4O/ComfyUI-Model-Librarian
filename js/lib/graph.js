// Small helpers for the graph of an open workflow. No ComfyUI imports, so what uses them runs under Node for the tests.

export const stem = (p) => String(p || "").split(/[\\/]/).pop().replace(/\.(safetensors|ckpt|pt|pth|bin|gguf|sft)$/i, "");
export const widget = (n, name) => (n.widgets || []).find((w) => w.name === name);
export const nodesOf = (graph) => graph._nodes || graph.nodes || [];
export const outSlot = (n, type) => (n.outputs || []).findIndex((o) => o.type === type);
export const lmLoader = (n) => /LoraManager/.test(n.type || "") && !/Randomizer/.test(n.type || "") && widget(n, "loras");

export const MUTED = 2, BYPASS = 4;
export const off = (n) => n.mode === MUTED || n.mode === BYPASS;

// The id that ComfyUI gives a subgraph's inputs, as the start of a wire in there (a number, or text in newer versions)
export const fromOutside = (link) => Number(link?.origin_id) === -10;

export function setValue(w, v, node = w?.node) {
  if (!w) return;
  const was = w.value;
  w.value = v;
  w.callback?.(v);
  changed(node, w, v, was);
}

// Tells ComfyUI that a setting was changed, as it does itself after a change by hand. It takes its red outline and its
// "missing" notice for the old file away then.
export function changed(node, w, v, was) {
  if (v === was) return;
  try { node?.onWidgetChanged?.(w.name ?? "", v, was, w); } catch (e) { console.warn("Model Librarian:", e); } // (another node pack's: the value is set)
}

export function linkById(graph, id) {
  const L = graph.links;
  return L instanceof Map ? L.get(id) : L?.[id];
}

// <lora:name:w> text, for LoRA Manager's loader box or A1111-style prompts
export function loraSyntax(loras) {
  const n = (x) => Number(x.toFixed(3));
  return loras.map((l) => `<lora:${l.stem}:${n(l.weight)}${Math.abs(l.clip - l.weight) > 1e-6 ? ":" + n(l.clip) : ""}>`).join(" ");
}

// Inserts a LoRA loader right after `after` (a model or LoRA loader): its
// MODEL and CLIP consumers are moved onto the new node. slot: which of its outputs, when it has several models.
export function insertLoader(graph, after, createNode, slot = outSlot(after, "MODEL")) {
  const n = createNode("LoraLoader");
  if (!n) return null;
  graph.add(n);
  const [x, y] = after.pos || [0, 0];
  n.pos = [x + 40, y + (after.size?.[1] || 120) + 40];
  for (const type of ["MODEL", "CLIP"]) {
    const from = type === "MODEL" ? slot : outSlot(after, type), to = outSlot(n, type);
    const inp = (n.inputs || []).findIndex((i) => i.type === type);
    if (from < 0 || to < 0 || inp < 0) continue;
    for (const id of [...(after.outputs[from].links || [])]) {
      const l = linkById(graph, id);
      const target = l && graph.getNodeById(l.target_id);
      if (target && target !== n) n.connect(to, target, l.target_slot);
    }
    after.connect(from, n, inp);
  }
  return n;
}
