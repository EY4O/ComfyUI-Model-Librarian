// Where a value in the open workflow is really set. A widget can hang on a wire: from a node that holds the value, from a
// switch, or from the box of the subgraph it is in (ComfyUI's own templates show their settings there). What is typed in
// the widget itself counts for nothing then. No ComfyUI imports: the graphs are passed in, so it's tested in node.
import { BYPASS, MUTED, fromOutside, linkById, lmLoader, nodesOf, off, setValue, widget } from "./graph.js";

export const PROMPT_NAMES = ["text", "prompt", "text_g", "text_l", "clip_l", "t5xxl"];
const TEXT_NAMES = [...PROMPT_NAMES, "positive", "wildcard_text", "string", "value", "text_positive"];
const isTextWidget = (w) => typeof w.value === "string" && (TEXT_NAMES.includes(w.name) || w.type === "customtext" || !!w.options?.multiline);
export const textWidgets = (n) => (n.widgets || []).filter(isTextWidget);
export const title = (n) => n.title || n.type || "a node";
const DEEP = 300;

/**
 * The graphs that run: the workflow, then the subgraph of each box that is on (once, where it's used first).
 * -> [{ graph, up: null | { at, box } }]   up: the box it is in, and the scope of that box
 */
export function scopes(root) {
  const out = [{ graph: root, up: null }], seen = new Set([root]);
  for (const at of out) { // (grows while it is walked)
    for (const n of nodesOf(at.graph)) {
      if (!n.subgraph || off(n) || seen.has(n.subgraph)) continue;
      seen.add(n.subgraph);
      out.push({ graph: n.subgraph, up: { at, box: n } });
    }
  }
  return out;
}

// ---------------------------------------------------------------- back along a wire
const isSwitch = (n) => ["on_true", "on_false"].every((k) => (n.inputs || []).some((i) => i.name === k)) && !!widget(n, "switch");
export const isLora = (n) => /lora/i.test(n.type || "");
const inSlot = (n, name) => (n.inputs || []).findIndex((i) => i.name === name);
const inputOf = (n, w) => (n.inputs || []).findIndex((i) => (i.widget?.name ?? i.name) === w);

/**
 * What the wire into input i of this node comes from, past Reroute, Set/Get and bypassed nodes, in and out of subgraphs.
 * -> { at, node, slot } | { at, node, input } (a subgraph's box, whose own input isn't wired: its widget there) | null
 * keep: stop at a bypassed LoRA loader too (to fill it again)
 */
export function origin(at, node, i, depth = 0, keep = false) {
  const id = node?.inputs?.[i]?.link;
  const l = id == null || depth > DEEP ? null : linkById(at.graph, id);
  if (!l) return null;
  if (fromOutside(l)) {
    if (!at.up) return null;
    const { box } = at.up, name = at.graph.inputs?.[l.origin_slot]?.name;
    const by = name == null ? -1 : inSlot(box, name), k = by >= 0 ? by : l.origin_slot;
    if (!box.inputs?.[k]) return null;
    return box.inputs[k].link != null ? origin(at.up.at, box, k, depth + 1, keep) : { at: at.up.at, node: box, input: k };
  }
  const from = at.graph.getNodeById(l.origin_id);
  return from ? through(at, from, l.origin_slot, depth + 1, keep) : null;
}

function through(at, node, slot, depth, keep) {
  if (node.subgraph && !off(node)) { // the node in there that it leaves from
    const out = node.subgraph.outputs?.[slot]?.linkIds?.[0];
    const l = out == null ? null : linkById(node.subgraph, out);
    if (l && fromOutside(l)) return origin(at, node, inSlot(node, node.subgraph.inputs?.[l.origin_slot]?.name), depth, keep); // (straight through it)
    const inner = l && node.subgraph.getNodeById(l.origin_id);
    return inner ? through({ graph: node.subgraph, up: { at, box: node } }, inner, l.origin_slot, depth + 1, keep) : null;
  }
  if (/^Reroute/.test(node.type || "")) return origin(at, node, 0, depth, keep);
  if (node.type === "GetNode") {
    const set = nodesOf(at.graph).find((n) => n.type === "SetNode" && n.widgets?.[0]?.value === node.widgets?.[0]?.value);
    return set ? origin(at, set, 0, depth, keep) : null;
  }
  if (node.mode === BYPASS && !(keep && isLora(node))) { // lets the input in the same place through, else the first of that type
    const type = node.outputs?.[slot]?.type, same = node.inputs?.[slot]?.type === type;
    return origin(at, node, same ? slot : (node.inputs || []).findIndex((x) => x.type === type), depth, keep);
  }
  return { at, node, slot };
}

// -> true | false | null (worked out while it runs: it can be either)
const side = (at, n) => { const w = settingOf(at, n, "switch")?.widget; return w ? w.value === true : null; };
const chosen = (at, n, on = side(at, n) === true) => origin(at, n, inSlot(n, on ? "on_true" : "on_false"));

/**
 * The nodes that a run reaches: back from the ones at the end (Save Image), past each switch on the side it is on.
 * starts: back from these [{ at, node }] instead. -> Map: node -> { at, node } (in the scope of the box it is used through).
 * What hangs on nothing, or only on a switch's other side, isn't in it.
 */
export function reached(graphs, starts) {
  const out = new Map(), todo = [...(starts || [])];
  if (!starts) {
    const ends = [], saves = (n) => n.constructor?.nodeData?.output_node === true; // (ComfyUI runs what leads to one of these)
    for (const at of graphs) for (const node of nodesOf(at.graph)) {
      if (off(node) || node.subgraph || !(node.inputs || []).some((i) => i.link != null)) continue;
      if (saves(node) || !(node.outputs || []).some((o) => (o.links || []).length)) ends.push({ at, node });
    }
    const real = ends.some((r) => saves(r.node));
    todo.push(...ends.filter((r) => !real || saves(r.node) || !r.node.outputs?.length));
  }
  for (let r = todo.pop(); r; r = todo.pop()) {
    if (out.has(r.node)) continue;
    out.set(r.node, { at: r.at, node: r.node });
    const on = isSwitch(r.node) ? side(r.at, r.node) : null, skip = on === null ? null : on ? "on_false" : "on_true";
    (r.node.inputs || []).forEach((x, i) => {
      if (x.link == null || x.name === skip) return;
      const o = origin(r.at, r.node, i);
      if (o && o.input == null && !off(o.node)) todo.push(o);
    });
  }
  return out;
}

/**
 * Everything on the way of a sampler's model, back to the loaders, on both sides of each switch.
 * -> [{ at, node, path, cost }], what is used now first. path: the switches on the way [{ at, node, to }] and the side they
 * have to be on; cost: how many of them are on the other side now
 */
export function modelChain(start) {
  const out = new Map(), todo = [{ at: start.at, node: start.node, path: [], cost: 0 }];
  while (todo.length) {
    const r = todo.sort((a, b) => a.cost - b.cost).shift();
    if (out.has(r.node)) continue;
    out.set(r.node, r);
    const sw = isSwitch(r.node), on = sw ? side(r.at, r.node) : null, next = [];
    (r.node.inputs || []).forEach((x, i) => {
      if (x.link == null || (sw ? !/^on_/.test(x.name) : !/^(MODEL|GUIDER|LORA_STACK)$/.test(x.type))) return;
      const o = origin(r.at, r.node, i, 0, true), to = x.name === "on_true";
      if (!o || o.input != null || o.node.mode === MUTED) return;
      // (a second model for the negative prompt comes after the main one)
      const cost = r.cost + (on !== null && on !== to ? 1 : 0) + (/neg|uncond/i.test(x.name) ? 0.01 : 0);
      next.push({ at: o.at, node: o.node, path: on !== null ? [...r.path, { at: r.at, node: r.node, to }] : r.path, cost });
    });
    todo.unshift(...next); // (of the same cost: the first input all the way first)
  }
  return [...out.values()];
}

// ---------------------------------------------------------------- one setting
/**
 * Where this widget's value is set. -> { at, node, widget } | { from } (a node that works the value out, or null when that
 * can't be told) | null (the node has no such widget)
 */
export function settingOf(at, node, name, depth = 0) {
  const w = widget(node, name), i = inputOf(node, name);
  if (i < 0 || node.inputs[i].link == null) return w ? { at, node, widget: w } : null;
  let o = origin(at, node, i);
  for (let k = 0; o && o.input == null && isSwitch(o.node) && k < DEEP; k++) o = chosen(o.at, o.node);
  if (!o || depth > DEEP) return { from: o?.node || null };
  if (o.input != null) {
    const inp = o.node.inputs[o.input], shown = o.node.getWidgetFromSlot?.(inp) || widget(o.node, inp.widget?.name ?? inp.name);
    return shown ? { at: o.at, node: o.node, widget: shown } : { from: o.node };
  }
  const n = o.node;
  if (n.type === "PrimitiveNode" && n.widgets?.[0]) return { at: o.at, node: n, widget: n.widgets[0] };
  if ((n.inputs || []).some((x) => x.link != null && !x.widget)) return { from: n }; // works it out from something else
  const own = [n.outputs?.[o.slot]?.name, name, "value", "seed", "noise_seed", "int", "number", "float", "string", "text"].find((k) => k && widget(n, k));
  return own ? settingOf(o.at, n, own, depth + 1) : { from: n };
}

export const sameSetting = (a, b) => a.node === b.node && a.widget.name === b.widget.name; // (a box makes its widgets anew each time)

/**
 * Takes the wire off this widget, so that its own value counts (or the one on the subgraph's box), when the wire comes from
 * a node that depends on nothing else, such as a list of sizes. from: that node; dry: only say whether it can be done.
 * -> as settingOf (dry: true), or null when the wire stays
 */
export function unwire(at, node, name, from, dry = false) {
  const i = inputOf(node, name), l = linkById(at.graph, node.inputs?.[i]?.link);
  if (!l || !from || (from.inputs || []).some((x) => x.link != null)) return null;
  if (fromOutside(l) && at.up) {
    const { box, at: up } = at.up, k = inSlot(box, at.graph.inputs?.[l.origin_slot]?.name);
    if (k < 0 || !box.disconnectInput || box.inputs[k].link == null || fromOutside(linkById(up.graph, box.inputs[k].link))) return null; // (or a subgraph in a subgraph)
    if (dry) return true;
    box.disconnectInput(k);
  } else if (!node.disconnectInput) return null;
  else if (dry) return true;
  else node.disconnectInput(i);
  const now = settingOf(at, node, name);
  return now?.widget ? now : null;
}

// Puts a switch on this side. -> did it change?
export function turn({ at, node, to }) {
  const w = settingOf(at, node, "switch")?.widget;
  if (!w || w.value === to) return false;
  setValue(w, to);
  return true;
}

// ---------------------------------------------------------------- the prompt
const isNegative = (n, out, type) => { // does this output bring the negative one?
  const outs = (n.outputs || []).filter((x) => x.type === type);
  return /neg|-$/i.test(out?.name || "") || (outs.length > 1 && outs.indexOf(out) === 1 && !/pos|\+$/i.test(out?.name || ""));
};

/**
 * Follows conditioning back from a sampler's input to the node that holds the text -> { at, node, name } | null
 * want: which one, where a node passes both on ("positive", "negative"); name: the widget, when the node has one for each
 */
export function textNode(at, node, inputName, want = "positive", tried = new Map()) {
  if (!node || tried.get(node)?.has(inputName + want)) return null;
  tried.set(node, (tried.get(node) || new Set()).add(inputName + want));
  let o = origin(at, node, inSlot(node, inputName));
  for (let k = 0; o && o.input == null && isSwitch(o.node) && k < DEEP; k++) o = chosen(o.at, o.node);
  if (!o || o.input != null) return null;
  const n = o.node, ins = n.inputs || [], has = (k) => ins.some((i) => i.name === k && !i.widget), out = n.outputs?.[o.slot];
  const back = (k, w = want) => textNode(o.at, n, k, w, tried);
  if (out?.type === "GUIDER") return back(want) || (want === "positive" ? back("conditioning") || back("cond1") : null);
  if (has("positive") && has("negative")) { // ControlNet, image to video: each goes out where its name says
    const which = isNegative(n, out, "CONDITIONING") ? "negative" : "positive";
    return back(which, which);
  }
  for (const i of ins) {
    if (i.type !== "CONDITIONING" || i.link == null) continue;
    const found = back(i.name);
    if (found) return found;
  }
  if (widget(n, "positive") && widget(n, "negative")) return { at: o.at, node: n, name: isNegative(n, out, "CONDITIONING") ? "negative" : "positive" }; // (Efficient Loader)
  if (textWidgets(n).length) return { at: o.at, node: n };
  return back("text");
}

const label = (t) => `${t.widget.label || ""} ${t.widget.name} ${t.node.subgraph ? "" : t.node.title || ""}`;
const shownOnly = (n, w) => /^preview|^populated|regex|pattern|expression|delimiter/i.test(w.name) || !!(w.options?.read_only || w.element?.readOnly || w.inputEl?.readOnly);

// The texts that make up what this wire brings -> [{ at, node, widget, writer, flips }]   writer: a node that writes its own
// text from it (an LLM); flips: switches that lead around that one
function texts(o, seen, memo = new Map()) {
  if (!o || seen.has(o.node)) return [];
  const at = `${o.slot}/${o.input}`, had = memo.get(o.node) || new Map();
  memo.set(o.node, had);
  if (!had.has(at)) {
    const all = [];
    for (const t of textsOf(o, seen, memo)) { // each text once, however many wires it takes
      const k = all.findIndex((x) => sameSetting(x, t));
      if (k < 0) all.push(t);
      else if (t.writer && !all[k].writer) all[k] = t;
    }
    had.set(at, all);
  }
  return had.get(at);
}
function textsOf(o, seen, memo) {
  if (o.input != null) {
    const inp = o.node.inputs[o.input], w = o.node.getWidgetFromSlot?.(inp) || widget(o.node, inp.widget?.name ?? inp.name);
    return w && typeof w.value === "string" ? [{ at: o.at, node: o.node, widget: w, flips: [] }] : [];
  }
  const n = o.node, inside = new Set(seen).add(n);
  // a LoRA loader's list, and the trigger words that come from it: not a prompt
  if (/trigger/i.test(n.type || "") || lmLoader(n) || widget(n, "lora_name") || (n.inputs || []).some((x) => x.type === "MODEL")) return [];
  if (isSwitch(n)) {
    const on = side(o.at, n) === true, from = (to) => { // (a text can be typed on the switch itself)
      const name = to ? "on_true" : "on_false", s = settingOf(o.at, n, name);
      return s?.widget && s.node === n && typeof s.widget.value === "string" ? [{ ...s, flips: [] }] : texts(chosen(o.at, n, to), inside, memo);
    };
    const here = from(on);
    if (!here.some((t) => t.writer)) return here;
    const there = from(!on);
    const around = there.length && there.every((t) => !t.writer && here.some((x) => sameSetting(x, t))) && settingOf(o.at, n, "switch")?.widget;
    return around ? there.map((t) => ({ ...t, flips: [...t.flips, { at: o.at, node: n, to: !on }] })) : here;
  }
  const linked = (n.inputs || []).map((x, i) => ({ x, i })).filter(({ x }) => x.link != null);
  const writer = linked.find(({ x }) => !/^(STRING|\*|INT|FLOAT|BOOLEAN|COMBO)$/i.test(String(x.type))) ? n : null;
  // its own texts are rules, or what to look for in a picture: not a prompt
  const rules = /regex|format|replace/i.test(`${n.type} ${n.title || ""}`) || linked.some(({ x }) => /^(IMAGE|VIDEO|AUDIO)$/.test(x.type));
  const wired = new Set(linked.map(({ x }) => x.widget?.name).filter(Boolean));
  // a node with a text for each prompt (a styler): the one that goes out here
  const own = textWidgets(n), both = own.some((w) => /neg/i.test(w.name)) && own.some((w) => !/neg/i.test(w.name)), neg = both && isNegative(n, n.outputs?.[o.slot], "STRING");
  const found = [
    ...linked.filter(({ x }) => /^(STRING|\*)$/i.test(String(x.type))).flatMap(({ i }) => texts(origin(o.at, n, i), inside, memo)),
    ...(rules ? [] : own).filter((w) => (!both || /neg/i.test(w.name) === neg) && !wired.has(w.name) && !shownOnly(n, w)).map((w) => ({ at: o.at, node: n, widget: w, flips: [] })),
  ];
  return writer ? found.map((t) => ({ ...t, writer: t.writer || writer })) : found;
}

// Which of the texts is the one that people type: rather one called prompt, one on a box or in the workflow itself, and one that
// no language model rewrites
const rank = (t) => (/prompt/i.test(label(t)) ? 4 : 0) + (t.node.subgraph || !t.at.up ? 2 : 0) + (t.writer ? 0 : 1) - (/^\W*(you are|act as|role\b|your task|describe)\b/i.test(t.widget.value) ? 6 : 0);

const switchName = ({ at, node }) => { const s = settingOf(at, node, "switch"), l = s.widget.label; return (l && !/^(value|switch)$/.test(l) && l) || (s.node.subgraph ? s.widget.name : title(s.node)); };

/**
 * Writes the text where this node's text is really typed. -> { ok, warnings, notes, by } (by: the node that writes it instead)
 * Texts that the workflow adds to it: trigger words are cleared (the text has its own), the rest is named in a warning.
 */
export function writeText({ at, node, name }, text) {
  const warnings = [], notes = [], others = [];
  const boxes = textWidgets(node).filter((w) => (name ? w.name === name : PROMPT_NAMES.includes(w.name)));
  let ok = false, by = null;
  for (const w of boxes.length ? boxes : textWidgets(node).slice(0, 1)) {
    const i = inputOf(node, w.name);
    if (i < 0 || node.inputs[i].link == null) {
      setValue(w, text);
      ok = true;
      continue;
    }
    const from = origin(at, node, i), all = texts(from, new Set()), typed = all.length === 1 ? all : all.filter((t) => !/system|trigger/i.test(label(t)));
    const main = typed.length ? typed.reduce((a, b) => (rank(b) > rank(a) ? b : a)) : null;
    if (!main) { by ||= from?.node; continue; }
    for (const f of main.flips) if (turn(f)) notes.push(`${switchName(f)} ${f.to ? "on" : "off"}`);
    setValue(main.widget, text);
    ok = true;
    if (main.writer) warnings.push(`${title(main.writer)} rewrites the prompt before it is used`);
    for (const t of all) {
      if (sameSetting(t, main) || !t.widget.value?.trim() || /system/i.test(label(t))) continue;
      if (/trigger/i.test(label(t))) setValue(t.widget, "");
      else others.push(t.widget.value.trim());
    }
  }
  if (others.length) warnings.push(`the workflow adds text of its own to the prompt: “${others[0].slice(0, 60)}${others[0].length > 60 ? "…" : ""}”${others.length > 1 ? ` and ${others.length - 1} more` : ""}`);
  return { ok, warnings: [...new Set(warnings)], notes: [...new Set(notes)], by };
}
