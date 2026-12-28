// A recipe's own workflow with the names of your files in it: a picture names its models as its maker had them.
// No ComfyUI imports, so it's tested in node.
import { stem } from "./graph.js";

const FILE = /\.(safetensors|ckpt|pt|pt2|pth|bin|gguf|sft|onnx)$/i;
const key = (s) => stem(s).toLowerCase();
const kindOf = (s) => (/lora/i.test(s) ? "lora" : /vae/i.test(s) ? "vae" : /ckpt|checkpoint|unet|diffusion/i.test(s) ? "checkpoint" : /control|clip|text_?encoder|upscale|embedding/i.test(s) ? "other" : null);
// what people typed, which can end in a file's name: a text, a link
const TYPED = /\n|:\/\//;

/**
 * data: a saved workflow (nodes, subgraphs) or an API prompt; items: the plan of the recipe's models.
 * -> { data: a copy with your names, changed: [[theirs, yours], ...] } (changed: names without folder and ending, each
 * once, and only where they differ)
 */
export function withYours(data, items) {
  const names = new Map(); // theirs -> [{ kind, name }]
  for (const it of items || []) {
    const name = it.status === "present" && it.comfy_name;
    if (!name) continue;
    for (const k of new Set([it.file, it.name].filter(Boolean).map(key))) names.set(k, [...(names.get(k) || []), { kind: it.kind, name }]);
  }
  const changed = new Map();
  // hint: what says which kind of model it is (the node's type, the widget's name)
  const yours = (value, hint) => {
    const all = names.get(key(value)) || [], kind = kindOf(hint);
    const fit = kind ? all.filter((x) => x.kind === kind) : all;
    return new Set(fit.map((x) => x.name)).size === 1 ? fit[0].name : null; // (two files by one name: no guess)
  };
  const note = (was, now) => { if (key(was) !== key(now)) changed.set(key(was), [stem(was), stem(now)]); return now; };
  const swap = (v, hint, lm, name) => {
    if (typeof v === "string") {
      if (FILE.test(v) && !TYPED.test(v)) { const y = yours(v, `${name} ${hint}`); return y ? note(v, y) : v; }
      return lm ? v.replace(/<lora:([^:>]+)(?=[:>])/gi, (all, n) => { const y = yours(n, "lora"); return y ? `<lora:${note(n, stem(y))}` : all; }) : v;
    }
    if (Array.isArray(v)) return v.map((x) => swap(x, hint, lm, name));
    if (!v || typeof v !== "object") return v;
    return Object.fromEntries(Object.entries(v).map(([k, x]) => {
      if (lm && k === "name" && typeof x === "string") { const y = yours(x, "lora"); return [k, y ? note(x, stem(y)) : x]; }
      return [k, swap(x, hint, lm, k)];
    }));
  };
  const out = JSON.parse(JSON.stringify(data));
  const node = (n, type, ...fields) => {
    if (/note|label|markdown|comment/i.test(type || "") || /^PrimitiveString|^(Text|String)|CLIPTextEncode/i.test(type || "")) return;
    for (const f of fields) if (n[f] != null) n[f] = swap(n[f], type || "", /LoraManager/.test(type || ""), "");
  };
  // the download links a workflow carries for the models it names: not those for a file that isn't in it any more
  const links = (o) => { if (Array.isArray(o?.models)) o.models = o.models.filter((m) => !m?.name || !changed.has(key(m.name))); };
  if (Array.isArray(out.nodes)) {
    const graphs = [out, ...Object.values(out.definitions?.subgraphs || {})].filter((g) => Array.isArray(g?.nodes));
    for (const g of graphs) for (const n of g.nodes) if (n) node(n, n.type, "widgets_values", "widgets_values_named");
    for (const g of graphs) { links(g); for (const n of g.nodes) links(n?.properties); }
  } else for (const n of Object.values(out)) if (n?.inputs) node(n, n.class_type, "inputs");
  return { data: out, changed: [...changed.values()] };
}
