// "Use in this workflow" on a LoRA in the Library: the window that asks (only when there is something to choose), and
// the change itself, one step for Ctrl+Z. The wiring is in uselora.js.
import { call, ctx, h, clear, toast, asOneStep } from "./util.js";
import { places, already, addLora, wordChoice, mismatch } from "./uselora.js";
import { positivePrompts, addToPrompts, splitWords } from "./triggers.js";
import { stem } from "./recipe_apply.js";
import { allGraphs, setText } from "./workflow.js";

// The model's family, as the Library knows it (null when it doesn't, or when it takes long to say)
async function familyOf(place) {
  if (!place.model) return null;
  const same = (p) => String(p).replace(/\\/g, "/").toLowerCase();
  const asked = call(`/library?section=${place.folder}`).then((r) => r.entries.find((e) => same(e.rel) === same(place.model))?.family || null).catch(() => null);
  return Promise.race([asked, new Promise((r) => setTimeout(r, 4000, null))]);
}

export async function useInWorkflow(e) {
  const root = ctx.app.rootGraph ?? ctx.app.graph;
  const all = root ? allGraphs(root) : [];
  const lora = { name: e.rel, stem: stem(e.rel), strength: 1 };
  const { places: at, leaves } = places(all);
  if (!at.length) {
    return toast("warn", "No place for it in this workflow", leaves
      ? "Its model goes out of a subgraph. Add a LoRA loader next to that subgraph, then try again."
      : "Open a workflow with a model that goes to a sampler, then try again.", 7000);
  }
  const words = wordChoice(e.trained_words);
  const families = await Promise.all(at.map(familyOf));
  const wrong = at.map((_, i) => mismatch(e.family, families[i]));
  if (at.length === 1 && !words.ask && !wrong[0]) return put(e, lora, root, at[0], true, words.list);
  ask(e, lora, root, at, families, wrong, words);
}

function ask(e, lora, root, at, families, wrong, words) {
  const host = document.querySelector(".smf-modal") || document.body;
  const back = document.activeElement;
  const name = e.title || stem(e.name);
  let pick = Math.max(0, wrong.indexOf(false));
  const on = new Set(words.ask ? words.list.slice(0, 1) : words.list);
  const close = () => { box.remove(); back?.isConnected && back.focus?.(); };
  const says = (i) => [families[i], wrong[i] ? `this LoRA is made for ${e.family}, so it most likely does nothing here` : null,
    already(at[i], at.length === 1, lora)?.on ? "already has it" : null].filter(Boolean).join(" · ");
  const add = h("button.smf-btn.primary", { onclick: () => { close(); put(e, lora, root, at[pick], at.length === 1, words.list.filter((w) => on.has(w))); } });
  const label = () => clear(add, wrong[pick] ? "Add it anyway" : "Add to workflow");
  label();
  const row = (type, checked, change, title, note, bad) => h("label.smf-get-row",
    h("input", { type, name: type === "radio" ? "smf-use-place" : null, checked, onchange: change }),
    h("span.smf-get-main", h("b", title), note ? h("span" + (bad ? ".smf-warnline" : ".smf-dim.small"), note) : null));
  const box = h("div.smf-hf-pop", { onclick: (ev) => ev.target === box && close() },
    h("div.smf-hf-card", { role: "dialog", "aria-modal": "true", "aria-label": `Use ${name} in this workflow` },
      h("div.smf-row", h("b", `Use ${name} in this workflow`), h("span.smf-spacer"), h("button.smf-btn.small.ghost", { onclick: close, title: "Close" }, "×")),
      at.length > 1 ? h("div.smf-get", { role: "radiogroup", "aria-label": "Which model" }, h("div.smf-dim.small", "This workflow loads more than one model. Which one gets it?"),
        h("div.smf-get-rows", at.map((p, i) => row("radio", i === pick, () => { pick = i; label(); }, p.label, says(i), wrong[i])))) :
        wrong[0] ? h("div.smf-warnline", `The workflow's model, ${at[0].label}, is ${families[0]}. This LoRA is made for ${e.family}, so it most likely does nothing there.`) : null,
      words.ask ? h("div.smf-get", { role: "group", "aria-label": "Trigger words" }, h("div.smf-dim.small", "Its trigger words come in several sets. Ticked ones go in front of the prompt."),
        h("div.smf-get-rows", words.list.map((w) => row("checkbox", on.has(w), (ev) => (ev.target.checked ? on.add(w) : on.delete(w)), w)))) : null,
      h("div.smf-row", add, h("button.smf-btn", { onclick: close }, "Cancel"))));
  host.append(box);
  add.focus();
}

function put(e, lora, root, was, only, entries) {
  const words = splitWords(entries);
  // the workflow can be another one by now, or have been changed or reloaded since it was looked at
  const now = ctx.app.rootGraph ?? ctx.app.graph;
  const all = now === root ? allGraphs(root) : [];
  const place = places(all).places.find((p) => p.graph === was.graph && p.source === was.source && p.slot === was.slot);
  if (!place) return toast("warn", "Not added", "The open workflow changed in the meantime. Try again.", 7000);
  let r, had, others = { off: 0, back: 0 }, added = 0;
  try {
    asOneStep(() => {
      had = already(place, only, lora);
      r = had ? { node: null } : addLora(place, lora, (type) => globalThis.LiteGraph?.createNode?.(type) || null);
      if (r.error) return;
      if (had && !had.on) others = had.enable();
      // with several models, only the prompts of the samplers this one reaches
      const prompts = only ? all.flatMap((g) => positivePrompts(g)) : positivePrompts(place.graph, (n) => place.reached.has(n));
      added = words.length ? addToPrompts(words, prompts, setText) : 0;
      r.prompts = prompts.length;
    });
  } catch (err) {
    console.error("[Model Librarian] use in workflow", err);
    return toast("error", "Not added", `${err.message}. If the workflow looks changed, Ctrl+Z takes it back.`, 9000);
  }
  if (r.error) return toast("warn", "Not added", r.error, 8000);
  const did = [had ? (had.on ? "It was in the workflow already" : `It was in the workflow, turned off: now it's on${others.off ? `. The other LoRA${others.off > 1 ? "s" : ""} in that list stay${others.off > 1 ? "" : "s"} off` : ""}${others.back ? `. That loader's other LoRA${others.back > 1 ? "s are" : " is"} on again too` : ""}`)
    : r.how === "list" ? "Added to the workflow's LoRA list" : `New loader behind ${place.label}`];
  if (added) did.push(`trigger words added: ${words.join(", ")}`);
  else if (words.length && r.prompts) did.push("its trigger words are in the prompt");
  else if (words.length) did.push(`no prompt box found for its trigger words: ${words.join(", ")}`);
  const changed = !had || !had.on || added;
  toast(changed ? "success" : "info", e.title || lora.stem, did.join(" · ") + (changed ? " · Ctrl+Z takes it back" : ""), 6000);
}
