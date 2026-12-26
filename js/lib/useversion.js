// "Use the new version in my workflows": the window that says which saved workflows load the old file, changes the ones
// that are ticked (each is backed up first), and takes it back. The changing is in smf/versionswap.py.
import { call, ctx, h, clear, spinner, toast } from "./util.js";

const file = (rel) => String(rel || "").split(/[\\/]/).pop();
const many = (n, one, more = one + "s") => `${n.toLocaleString("en")} ${n === 1 ? one : more}`;

// The saved workflows that are open in a tab: the tab would write the old version back when it's saved.
export function openPaths(ws) {
  const list = [...(ws?.openWorkflows || []), ws?.activeWorkflow];
  return new Set(list.map((w) => String(w?.path || "").replace(/\\/g, "/").toLowerCase()).filter(Boolean));
}

// The rows of the window: which can be ticked, and why not
export function rowsOf(plan, open) {
  return (plan?.files || []).map((f) => ({ ...f, name: f.path.replace(/^workflows\//, "").replace(/\.json$/i, "") + (f.user === "default" ? "" : ` (${f.user})`),
    open: open.has(String(f.path).toLowerCase()) }));
}

// Other versions of this model that you have, for "use this one instead": same model on CivitAI, same base model
export function siblings(e, entries) {
  if (!e?.model_id || !e.version_id || e.section === "embeddings") return []; // (embeddings are named in prompts, which stay as they are)
  return entries.filter((x) => x.id !== e.id && x.section === e.section && String(x.model_id) === String(e.model_id)
    && x.version_id && String(x.version_id) !== String(e.version_id) && (x.base_label || "") === (e.base_label || "")
    && /\.gguf$/i.test(x.name) === /\.gguf$/i.test(e.name));
}

export function doneText(r, inOpen, neu) {
  const n = r.changed.length;
  const what = [n ? many(n, "saved workflow") : "", inOpen ? "the open workflow" : ""].filter(Boolean).join(" and ");
  return what ? `${what[0].toUpperCase()}${what.slice(1)} now load${n + (inOpen ? 1 : 0) === 1 ? "s" : ""} ${file(neu)}.` : "Nothing was changed.";
}

export function undoText(r) {
  const n = r.restored.length, k = r.kept.length;
  return `${n ? `${many(n, "workflow")} ${n === 1 ? "is" : "are"} as before.` : "No workflow was put back."}` +
    (k ? ` ${many(k, "workflow")} left as ${k === 1 ? "it is" : "they are"}: ${[...new Set(r.kept.map((x) => x.why))].join("; ")}.` : "");
}

// The saved workflows as ComfyUI has them in memory are read again.
const reread = () => Promise.resolve(ctx.app?.extensionManager?.workflow?.syncWorkflows?.()).catch(() => {});

// files: the ones it is about, as the server names them. One that is open in a tab would write the new version back.
export async function undoVersion(id, files = []) {
  const open = openPaths(ctx.app?.extensionManager?.workflow);
  const inTab = files.filter((f) => f.startsWith("default/") && open.has(f.slice(8).toLowerCase()));
  if (inTab.length) throw new Error(`Close ${inTab.slice(0, 3).map((f) => file(f).replace(/\.json$/i, "")).join(", ")}${inTab.length > 3 ? ` and ${inTab.length - 3} more` : ""} first: a workflow that is open in a tab would write the new version back when it's saved.`);
  const r = await call("/workflows/version/undo", { method: "POST", body: { id } });
  reread();
  toast(r.kept.length ? "warn" : "success", "Taken back", undoText(r) + (r.backup ? ` The copies from before are in ${r.backup}` : ""), r.kept.length ? 14000 : 5000);
  return r;
}

// old, neu: library entries, or {section, rel, title?, version?, trained_words?}. `open`: {uses, put}, for the workflow
// that is open now (openUses and putInOpen in workflow.js). onDone runs once something was changed.
export async function useVersion(old, neu, open, onDone) {
  const host = document.querySelector(".smf-modal") || document.body;
  const back = document.activeElement;
  const close = () => { box.remove(); back?.isConnected && back.focus?.(); };
  const body = h("div", h("div.smf-empty", spinner(), " Looking through your workflows…"));
  const x = h("button.smf-btn.small.ghost", { onclick: close, title: "Close" }, "×");
  const box = h("div.smf-hf-pop", { onclick: (ev) => ev.target === box && close() },
    h("div.smf-hf-card", { role: "dialog", "aria-modal": "true", "aria-label": "Use another version in my workflows" },
      h("div.smf-row", h("b", `Use ${file(neu.rel)} in my workflows`), h("span.smf-spacer"), x),
      h("div.smf-dim.small", `In place of ${file(old.rel)}. Prompts, strengths and everything else stay as they are.`), body));
  host.append(box);
  x.focus();
  const names = { section: old.section, old: old.rel, new: neu.rel };
  let plan, here;
  try {
    [plan, here] = await Promise.all([call("/workflows/version/plan", { method: "POST", body: names }), open.uses(old.section, old.rel).catch(() => ({ uses: [], byHand: 0 }))]);
  } catch (err) {
    return clear(body, h("div.err", err.message));
  }
  if (!box.isConnected) return;
  const surely = (u) => u.uses.filter((x) => x.exact || plan.only); // (another file of that name: only the one named with its folder)
  here.uses = surely(here);
  const rows = rowsOf(plan, openPaths(ctx.app?.extensionManager?.workflow));
  const on = new Set(rows.filter((r) => !r.open).map((r) => r.file));
  let useHere = here.uses.length > 0;
  const go = h("button.smf-btn.primary", { onclick: () => run() });
  const label = () => {
    const n = on.size;
    clear(go, n && useHere ? `Change ${many(n, "workflow")} and the open one` : n ? `Change ${many(n, "workflow")}` : "Change the open workflow");
    go.disabled = !n && !useHere;
  };
  label();
  const row = (checked, disabled, change, title, note) => h("label.smf-get-row",
    h("input", { type: "checkbox", checked, disabled, onchange: (ev) => { change(ev.target.checked); label(); } }),
    h("span.smf-get-main", h("b", title), note ? h("span.smf-dim.small", note) : null));
  const words = (e) => (e.trained_words || []).map((w) => w.toLowerCase().trim()).sort().join("|");
  const notes = [
    here.byHand ? "The open workflow has it in a LoRA Manager list: change that one there." : "",
    plan.unsure ? `${many(plan.unsure, "workflow")} ${plan.unsure === 1 ? "names" : "name"} it in a way that could mean another file, and ${plan.unsure === 1 ? "is" : "are"} left alone there.` : "",
    plan.unreadable ? `${many(plan.unreadable, "file")} couldn't be read.` : "",
  ].filter(Boolean);
  if (!rows.length && !here.uses.length) {
    return clear(body, h("div.smf-empty", plan.unsure ? "No saved workflow surely loads the old version." : "None of your saved workflows load the old version."), notes.map((t) => h("div.smf-dim.small", t)));
  }
  clear(body,
    neu.trained_words?.length && words(neu) !== words(old) ? h("div.smf-warnline", `Its trigger words are different: ${neu.trained_words.join(", ")}. The prompts aren't changed.`) : null,
    h("div.smf-get", { role: "group", "aria-label": "Workflows" }, h("div.smf-get-rows",
      here.uses.length ? row(useHere, false, (v) => (useHere = v), "The open workflow", "changed in ComfyUI, not saved; Ctrl+Z takes it back") : null,
      rows.map((r) => row(on.has(r.file), r.open, (v) => (v ? on.add(r.file) : on.delete(r.file)), r.name,
        r.open ? "open in a tab: close it first, or it would write the old version back" : r.places > 1 ? `in ${r.places} places` : null)))),
    notes.map((t) => h("div.smf-dim.small", t)),
    h("div.smf-dim.small", "Every file is backed up first, and you can take it all back."),
    h("div.smf-row", go, h("button.smf-btn", { onclick: close }, "Cancel")));
  go.focus();

  async function run() {
    const files = [...on];
    let r = { id: null, changed: [], skipped: [] };
    go.disabled = true;
    try {
      if (files.length) r = await call("/workflows/version/use", { method: "POST", body: { ...names, files } });
    } catch (err) {
      label();
      return toast("error", "Not changed", err.message, 9000);
    }
    let inOpen = 0, not = 0;
    try {
      if (useHere) {
        try { await ctx.app?.refreshComboInNodes?.(); } catch {} // (a loader's list can be older than the new file)
        const uses = surely(await open.uses(old.section, old.rel));
        inOpen = open.put(uses, plan.new);
        not = uses.length - inOpen;
      }
    } catch (err) { toast("error", "The open workflow wasn't changed", err.message, 8000); }
    const undo = r.id ? h("button.smf-btn", { onclick: async () => {
      undo.disabled = true;
      try { await undoVersion(r.id, r.changed); close(); onDone?.(); } catch (err) { toast("error", "Not taken back", err.message, 9000); undo.disabled = false; }
    } }, `Undo in ${many(r.changed.length, "saved workflow")}`) : null;
    const ok = h("button.smf-btn.primary", { onclick: close }, "Done");
    clear(body, h("div", { role: "status" }, doneText(r, inOpen, plan.new)),
      not ? h("div.smf-warnline", `${many(not, "loader")} in the open workflow ${not === 1 ? "doesn't" : "don't"} offer the new file and ${not === 1 ? "was" : "were"} left.`) : null,
      r.skipped.map((s) => h("div.smf-warnline", `${s.file.replace(/^[^/]+\/(workflows\/)?/, "")}: ${s.why}.`)),
      r.id ? h("div.smf-dim.small", "You can also undo it later: Workflow → All saved workflows.") : null,
      h("div.smf-row", ok, undo));
    ok.focus();
    if (r.changed.length) reread();
    if (r.changed.length || inOpen) onDone?.();
  }
}
