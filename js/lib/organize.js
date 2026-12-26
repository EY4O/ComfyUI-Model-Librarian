// "Organize" + "Duplicates" tabs.
import { call, ctx, h, clear, fmtSize, toast, pill, spinner, familyBadge, confPill, apiUrl, lmRescan } from "./util.js";

const o = { root: null, sections: new Set(["loras"]), mode: "loose", plan: null, busy: false, history: [], showUnknown: false, left: null };
// keep: per group (its sha256), the copy chosen with "Keep this one instead"; off: the copies unticked.
// Both belong to one scan's groups (scan) and are dropped when another scan's groups arrive.
const d = { root: null, sections: new Set(["loras", "checkpoints", "diffusion_models"]), status: null, scan: null, keep: new Map(), off: new Set() };
let dupTimer = null;

// What a move left where it was, with the reason for each file: shown under the tab until the next action.
// files: [{ name, reason }]
function leftBehind(title, files, after = "") {
  o.left = files.length ? { title, files, after } : null;
}

function leftPanel() {
  const l = o.left;
  if (!l) return null;
  return h("div.smf-dupgroup",
    h("div.smf-warnline", l.title),
    l.files.slice(0, 50).map((f) => h("div.small", h("b", f.name || "(unknown file)"), h("span.smf-dim", " — " + f.reason))),
    l.files.length > 50 ? h("div.smf-dim.small", `…and ${l.files.length - 50} more`) : null,
    l.after ? h("div.smf-dim.small", l.after) : null);
}

// "a.safetensors (in use), b.safetensors (drive F: isn't connected) and 3 more"
export function sayFiles(files, max = 3) {
  const shown = files.slice(0, max).map((f) => `${f.name || "a file"} (${f.reason})`).join(", ");
  return shown + (files.length > max ? ` and ${files.length - max} more` : "");
}

function sectionPicker(set, onchange) {
  const sections = ctx.status?.sections || {};
  return h("div.smf-row.wrap", Object.entries(sections).map(([k, label]) =>
    h("label.smf-check", h("input", { type: "checkbox", checked: set.has(k),
      onchange: (ev) => { ev.target.checked ? set.add(k) : set.delete(k); onchange?.(); } }), " ", label)));
}

// ================================================================ saved workflows
const wfs = { result: null, busy: false };

async function checkWorkflows(apply, { quiet = false } = {}) {
  wfs.busy = true;
  renderOrganize();
  try {
    const r = await call("/workflows/scan", { method: "POST", body: { apply } });
    wfs.result = r;
    if (apply && r.fixed_files) {
      toast("success", "Saved workflows updated",
        `${r.fixes} model path(s) in ${r.fixed_files} workflow(s) now point at the moved files (backups kept). ` +
        "For workflows open in tabs, use Workflow → Fix moved paths before saving them.", 10000);
    } else if (!quiet && !r.fixable_files) toast("info", "Saved workflows", "No saved workflow needs fixing.", 4000);
  } catch (e) {
    toast("error", "Workflow check failed", e.message, 8000);
  }
  wfs.busy = false;
  renderOrganize();
}

function afterMoves() {
  if (ctx.status?.config?.fix_workflows_after_moves) return checkWorkflows(true, { quiet: true });
}

function workflowsPanel() {
  const r = wfs.result;
  const fixable = r?.workflows.filter((w) => w.fixes.length && !w.written) || [];
  const fixed = r?.workflows.filter((w) => w.written) || [];
  const other = r?.workflows.filter((w) => !w.fixes.length) || [];
  return h("details.smf-details", { open: !!r },
    h("summary", "Saved workflows", r ? ` — ${[fixed.length ? `${fixed.length} fixed` : "", fixable.length || !fixed.length ? `${fixable.length} to fix` : ""].filter(Boolean).join(", ")}` : ""),
    h("div.smf-help", "Moving models breaks saved workflows that name them. This repoints each reference that no longer exists when exactly one file with that name exists now. ",
      ctx.status?.config?.fix_workflows_after_moves ? "It runs automatically after Organize and Undo." : "Turn on automatic fixing in Settings."),
    h("div.smf-toolbar",
      h("button.smf-btn", { disabled: wfs.busy, onclick: () => checkWorkflows(false) }, wfs.busy ? "Checking…" : "Check saved workflows"),
      fixable.length ? h("button.smf-btn.primary", { disabled: wfs.busy, onclick: () => checkWorkflows(true) },
        `Fix ${fixable.length} workflow(s)`) : null),
    [...fixed, ...fixable].map((w) => h("div.smf-dupgroup",
      h("b", w.file), w.written ? pill("fixed", "ok") : null,
      w.fixes.map((f) => h("div.smf-dim.small", f.old, " → ", h("span", { style: { color: "var(--smf-fg)" } }, f.new))),
      w.error ? h("div.smf-warnline.small", `Couldn't be changed: ${w.error}`) : null,
      w.ambiguous.length ? h("div.smf-warnline.small", `${w.ambiguous.length} name(s) match more than one file — left alone`) : null)),
    other.length ? h("div.smf-dim.small", `${other.length} other workflow(s) reference models that aren't installed (open them and use the Workflow tab to download).`) : null,
    r?.backup_dir ? h("div.smf-dim.small", "Backups: ", h("code", r.backup_dir)) : null);
}

// ================================================================ Organize
export function mountOrganize(root) {
  o.root = root;
  loadHistory().then(renderOrganize);
}

async function loadHistory() {
  try {
    o.history = (await call("/organize/history")).runs;
  } catch {
    o.history = [];
  }
}

async function buildPlan() {
  o.busy = true;
  o.plan = null;
  renderOrganize();
  try {
    o.plan = await call("/organize/plan", { method: "POST", body: { sections: [...o.sections], mode: o.mode } });
  } catch (e) {
    toast("error", "Plan failed", e.message);
  }
  o.busy = false;
  renderOrganize();
}

async function applyPlan() {
  const items = o.plan.moves.filter((m) => m.checked).map((m) => ({ id: m.id, to_rel: m.to_rel }));
  if (!items.length) return;
  if (!confirm(`Move ${items.length} model(s) (with their preview/metadata files)?\n\nYou can undo this afterwards.`)) return;
  o.busy = true;
  renderOrganize();
  try {
    const r = await call("/organize/apply", { method: "POST", body: { items } });
    const failed = r.results.filter((x) => !x.ok).map((x) => ({ name: x.name, reason: x.error }));
    toast(failed.length ? "warn" : "success", r.moved ? "Organized" : "Nothing was moved",
      `${r.moved} moved` + (failed.length ? `. ${failed.length} left where ${failed.length === 1 ? "it was" : "they were"}: ${sayFiles(failed)}` : ""), failed.length ? 10000 : 6000);
    leftBehind(`${failed.length} model(s) weren't moved`, failed);
    o.lastResult = r;
    if (r.moved) lmRescan([...new Set(r.results.filter((x) => x.ok).map((x) => x.section))]);
    try { await ctx.app.refreshComboInNodes?.(); } catch {}
    if (r.moved) afterMoves();
  } catch (e) {
    toast("error", "Move failed", e.message);
  }
  o.busy = false;
  await loadHistory();
  await buildPlan();
}

// The question Undo asks, for one row of the history.
export function undoQuestion(run) {
  const when = new Date(run.time * 1000).toLocaleString();
  const drives = run.kind === "archive" || run.kind === "restore";
  return `Put ${run.count ? `${run.count} model(s)` : "this run's files"} back where they were before this run (${run.kind}, ${when})?` +
    (run.unfinished ? "\n\nThis run was cut short. The files that had moved by then are put back." : "") +
    (drives ? "\n\nThey are copied between the SSD and the archive drive, and each copy is checked before the other one is removed. This can take several minutes." : "");
}

// What to tell the user about an Undo's answer: { severity, title, text }.
export function undoNotice(r) {
  if (!r.failed) return { severity: "error", title: "Undo failed", text: r.error || "" };
  const n = r.failed.length;
  if (!n) return { severity: "success", title: "Undone", text: r.restored ? `${r.restored} file(s) put back.` : "Everything was already back." };
  return {
    severity: "warn", title: r.restored ? "Not everything was put back" : "Nothing was put back",
    text: `${r.restored} file(s) put back. ${n} left where ${n === 1 ? "it is" : "they are"}: ${sayFiles(r.failed)}. ` +
      "The run stays in the history, so you can try again.",
  };
}

async function undo(runId) {
  if (o.busy) return;
  const run = o.history.find((x) => x.id === runId);
  if (!confirm(run ? undoQuestion(run) : "Undo this run and move the files back?")) return;
  let r;
  o.busy = true; // (an Undo between drives copies every file back: minutes, so the buttons wait)
  renderOrganize();
  try {
    r = await call("/organize/undo", { method: "POST", body: { run_id: runId } });
  } catch (e) {
    o.busy = false;
    renderOrganize();
    return toast("warn", "Undo not run", e.message, 6000);
  }
  o.busy = false;
  const n = undoNotice(r);
  toast(n.severity, n.title, n.text, r.failed?.length ? 12000 : 6000);
  leftBehind(`Undo left ${r.failed?.length || 0} file(s) where they are`, r.failed || [],
    "Nothing was lost. The run is still in History / undo below: use Undo again once the cause is gone (connect the drive, close what is using the file, free some space).");
  if (r.restored) lmRescan(); // the log doesn't record sections; rescan all LM types
  try { await ctx.app.refreshComboInNodes?.(); } catch {}
  if (r.restored) afterMoves();
  await loadHistory();
  o.plan = null;
  renderOrganize();
}

function setAll(pred) {
  o.plan.moves.forEach((m) => (m.checked = !m.conflict && pred(m)));
  renderOrganize();
}

function moveRow(m) {
  const target = h("select.smf-select", {
    onchange: (ev) => {
      const v = ev.target.value;
      if (v === "__custom") {
        const name = prompt("Folder name:", m.target_folder);
        if (!name) return renderOrganize();
        m.target_folder = name.replace(/[\\/:*?"<>|]/g, "").trim();
      } else m.target_folder = v;
      const parts = m.to_rel.split("/");
      parts[0] = m.target_folder;
      m.to_rel = parts.join("/");
      renderOrganize();
    },
  }, [...new Set([m.target_folder, ...o.plan.folders])].map((f) => h("option", { value: f, selected: f === m.target_folder }, f)),
  h("option", { value: "__custom" }, "Custom…"));
  return h("tr" + (m.checked ? "" : ".off"),
    h("td", h("input", { type: "checkbox", checked: m.checked, disabled: !!m.conflict, onchange: (ev) => { m.checked = ev.target.checked; renderSummary(); } })),
    h("td.thumb", m.has_preview ? h("img", { src: apiUrl(`/preview/${m.id}?w=160`), loading: "lazy" }) : null),
    h("td",
      h("div", h("b", m.title || m.name)),
      h("div.smf-dim.small", m.root_name + "/" + m.from_rel)),
    h("td", familyBadge(m.family, m.badge), " ", confPill(m.confidence), h("div.smf-dim.small", m.evidence)),
    h("td", "→ ", target, h("div.smf-dim.small", m.to_rel), m.conflict ? h("div.err.small", m.conflict) : null),
    h("td.small.smf-dim", m.reason));
}

let summaryEl;
function renderSummary() {
  if (!summaryEl || !o.plan) return;
  const n = o.plan.moves.filter((m) => m.checked).length;
  clear(summaryEl,
    pill(`${o.plan.moves.length} to sort`, "warn"), " ",
    pill(`${o.plan.already_sorted} already sorted`, "ok"), " ",
    o.plan.unknown.length ? pill(`${o.plan.unknown.length} unknown`, "dim") : null,
    h("span.smf-spacer"),
    h("button.smf-btn.small", { onclick: () => setAll(() => true) }, "All"),
    h("button.smf-btn.small", { onclick: () => setAll((m) => m.confidence === "high") }, "High only"),
    h("button.smf-btn.small", { onclick: () => setAll((m) => m.confidence !== "low") }, "High + medium"),
    h("button.smf-btn.small", { onclick: () => setAll(() => false) }, "None"),
    h("button.smf-btn.primary", { disabled: !n || o.busy, onclick: applyPlan }, `Move ${n} file${n === 1 ? "" : "s"}`));
}

function renderOrganize() {
  const root = o.root;
  if (!root) return;
  const modeSel = h("div.smf-row",
    h("label.smf-check", h("input", { type: "radio", name: "smf-mode", checked: o.mode === "loose", onchange: () => { o.mode = "loose"; } }),
      " Loose files only ", h("span.smf-dim.small", "(files sitting in the folder root)")),
    h("label.smf-check", h("input", { type: "radio", name: "smf-mode", checked: o.mode === "full", onchange: () => { o.mode = "full"; } }),
      " Full review ", h("span.smf-dim.small", "(re-check every subfolder, fix misplaced models)")));
  const intro = h("div.smf-help",
    "Sorts models into base-model folders (",
    h("code", "Lora/Illustrious"), ", ", h("code", "Lora/Pony"), ", ", h("code", "DiffusionModels/Qwen"),
    "…). Evidence used: CivitAI base model (from Stability Matrix / LoRA Manager metadata), LoRA training metadata, tensor layout, then file name. ",
    "Low-confidence guesses start unchecked. Custom sub-folders are kept underneath the family folder. Tip: run ",
    h("b", "Library → Fetch metadata"), " first for the most accurate results.");
  summaryEl = h("div.smf-toolbar");
  let body;
  if (o.busy) body = h("div.smf-empty", spinner(), " Working…");
  else if (!o.plan) body = h("div.smf-empty", "Choose folders and build a plan. Nothing moves until you confirm.");
  else if (!o.plan.moves.length) body = h("div.smf-empty", "Everything is already sorted 🎉");
  else body = h("table.smf-table.plan",
    h("tr", h("th", ""), h("th", ""), h("th", "Model"), h("th", "Detected"), h("th", "Target"), h("th", "Why")),
    o.plan.moves.map(moveRow));
  const unknown = o.plan?.unknown?.length
    ? h("details.smf-details", h("summary", `${o.plan.unknown.length} model(s) with unknown base model (left in place)`),
      h("div.smf-dim.small", o.plan.unknown.map((u) => h("div", u.rel))))
    : null;
  const hist = o.history.length
    ? h("details.smf-details", { open: !!o.left }, h("summary", "History / undo"),
      o.history.map((r) => h("div.smf-row",
        h("span", new Date(r.time * 1000).toLocaleString()), pill(r.kind, "dim"), h("span", `${r.count} model(s)`),
        r.unfinished ? pill("cut short", "warn", "This run didn't finish (ComfyUI was closed, or it is still going). Undo puts back the files that had moved.") : null,
        h("button.smf-btn.small", { disabled: o.busy, onclick: () => undo(r.id) }, "Undo"))))
    : null;
  clear(root,
    intro,
    h("div.smf-toolbar", sectionPicker(o.sections)),
    h("div.smf-toolbar", modeSel, h("span.smf-spacer"),
      h("button.smf-btn.primary", { onclick: () => { o.left = null; buildPlan(); }, disabled: o.busy }, "Build plan")),
    o.history.length ? h("div.smf-toolbar", h("span.smf-dim.small", "Last run: " + new Date(o.history[0].time * 1000).toLocaleString()),
      h("button.smf-btn.small", { disabled: o.busy, onclick: () => undo(o.history[0].id) }, "Undo last run")) : null,
    o.plan ? summaryEl : null,
    h("div.smf-list", leftPanel(), body, unknown, hist, workflowsPanel()));
  renderSummary();
}

// ================================================================ Duplicates
export function mountDuplicates(root) {
  d.root = root;
  pollDup();
}

async function scanDup() {
  try {
    d.status = await call("/duplicates/scan", { method: "POST", body: { sections: [...d.sections] } });
  } catch (e) {
    return toast("warn", "Can't scan now", e.message, 6000);
  }
  renderDup();
  pollDup();
}

async function pollDup() {
  clearTimeout(dupTimer);
  try {
    d.status = await call("/duplicates");
    if ((d.status.scan || null) !== d.scan) { // another scan's groups: the choices made for the last one don't apply
      d.scan = d.status.scan || null;
      d.keep = new Map();
      d.off = new Set();
    }
    renderDup();
    // (only while the Duplicates tab is the one showing: coming back to it asks again)
    if (d.status.status === "running" && d.root?.isConnected) dupTimer = setTimeout(pollDup, 1000);
  } catch {}
}

// The groups as the user arranged them, and what both buttons send. One list for the rows, the buttons'
// numbers and the request, so a copy that isn't shown as ticked is never sent.
//   keep: Map(group sha256 -> id of the copy chosen with "Keep this one instead"), off: Set(ids unticked)
//   -> { groups (the chosen copy as keep), selected (the ticked duplicates), ids (theirs), keep (every group's kept id) }
export function dupChoice(groups, keep = new Map(), off = new Set()) {
  const shown = (groups || []).map((g) => {
    const all = [g.keep, ...g.duplicates];
    const k = all.find((x) => x.id === keep.get(g.sha256)) || g.keep;
    return { ...g, keep: k, duplicates: all.filter((x) => x.id !== k.id) };
  });
  const selected = shown.flatMap((g) => g.duplicates).filter((x) => !off.has(x.id));
  return { groups: shown, selected, ids: selected.map((x) => x.id), keep: shown.map((g) => g.keep.id) };
}

// The copies chosen with "Keep this one instead", for Free up space
export const keptCopies = () => [...d.keep.values()];

function swapKeep(g, dup) {
  d.keep.set(g.sha256, dup.id);
  d.off.delete(dup.id);
  renderDup();
}

async function quarantine() {
  const { ids, keep } = dupChoice(d.status?.groups, d.keep, d.off);
  if (!ids.length) return;
  if (!confirm(`Move ${ids.length} duplicate file(s) to the _duplicates folder?\n\nNothing is deleted, so this frees no space yet: check the folder and delete it yourself when you're happy. Undo is available in Organize → History.`)) return;
  let r;
  try {
    r = await call("/duplicates/quarantine", { method: "POST", body: { ids, keep } });
  } catch (e) {
    return toast("warn", "Nothing moved", e.message, 6000);
  }
  const failed = r.results.filter((x) => !x.ok).map((x) => ({ name: x.name, reason: x.error }));
  toast(failed.length ? "warn" : "success", r.moved ? "Duplicates moved" : "Nothing was moved",
    (r.moved ? `${r.moved} file(s) → ${r.quarantine || "_duplicates"}` : "") +
    (failed.length ? `${r.moved ? ". " : ""}${failed.length} left where ${failed.length === 1 ? "it is" : "they are"}: ${sayFiles(failed, 2)}` : ""),
    failed.length ? 12000 : 8000);
  if (r.moved) lmRescan([...d.sections]);
  try { await ctx.app.refreshComboInNodes?.(); } catch {}
  scanDup();
}

async function hardlink() {
  const { ids, keep } = dupChoice(d.status?.groups, d.keep, d.off);
  if (!ids.length) return;
  if (!confirm(`Replace ${ids.length} duplicate file(s) with hard links to the kept copy?\n\nEvery path keeps working and the space is freed. Files on a different drive are skipped. Linked copies show once in the Library.`)) return;
  let r;
  try {
    r = await call("/duplicates/hardlink", { method: "POST", body: { ids, keep } });
  } catch (e) {
    return toast("warn", "Nothing linked", e.message, 6000);
  }
  const errs = r.results.filter((x) => !x.ok);
  toast(errs.length ? "warn" : "success", "Hard links",
    `${r.linked} linked · ${fmtSize(r.freed)} freed` + (errs.length ? ` · ${errs.length} skipped: ${errs[0].error}` : ""), 9000);
  scanDup();
}

function renderDup() {
  const root = d.root;
  if (!root) return;
  const s = d.status || { status: "idle" };
  let body;
  if (s.status === "running") {
    body = h("div.smf-empty",
      h("div", spinner(), ` ${s.phase === "hashing" ? "Hashing same-size files" : "Listing files"}… ${s.done}/${s.total}`),
      h("div.smf-bar", h("div", { style: { width: (s.total ? (100 * s.done) / s.total : 0) + "%" } })),
      h("div.smf-dim.small", s.current || ""));
  } else if (s.status === "done") {
    if (!s.groups.length) body = h("div.smf-empty", "No duplicates found 🎉");
    else {
      const choice = dupChoice(s.groups, d.keep, d.off);
      const sel = choice.selected;
      const freed = sel.reduce((a, x) => a + x.size, 0);
      body = h("div",
        h("div.smf-toolbar",
          pill(`${s.groups.length} group(s)`, "warn"), " ", pill(`${fmtSize(s.wasted)} wasted`, "bad"),
          h("span.smf-spacer"),
          h("button.smf-btn", { disabled: !sel.length, onclick: hardlink,
            title: "Each duplicate path becomes a hard link to the kept file: every path keeps working (workflows, LoRA Manager, Stability Matrix) and the bytes are stored once. Same drive only." },
          `Replace ${sel.length} with hard links`),
          h("button.smf-btn.primary", { disabled: !sel.length, onclick: quarantine,
            title: `They stay on the same drive: deleting that folder afterwards is what frees the ${fmtSize(freed)}.` }, `Move ${sel.length} to _duplicates`)),
        choice.groups.map((g) => h("div.smf-dupgroup",
          h("div.smf-dim.small", `${fmtSize(g.size)} · sha256 ${g.sha256.slice(0, 12)}…`),
          h("div.smf-duprow.keep", pill("KEEP", "ok"), h("span", g.keep.root_name + "/" + g.keep.rel),
            g.keep.title ? h("span.smf-dim.small", " — " + g.keep.title) : null),
          g.duplicates.map((x) => h("div.smf-duprow",
            h("input", { type: "checkbox", checked: !d.off.has(x.id), onchange: (ev) => { ev.target.checked ? d.off.delete(x.id) : d.off.add(x.id); renderDup(); } }),
            h("span", x.root_name + "/" + x.rel),
            h("button.smf-btn.small.ghost", { onclick: () => swapKeep(g, x) }, "Keep this one instead"))))));
    }
  } else if (s.status === "error") body = h("div.smf-empty.err", s.error);
  else body = h("div.smf-empty", "Finds byte-identical copies (same SHA256), even under different names or in different folders. Only same-size files are hashed, so it's quick.");
  clear(root,
    h("div.smf-help", "Duplicates are moved to a ", h("code", "_duplicates"), " folder next to your shared Models folder — never deleted. ComfyUI and Stability Matrix ignore that folder."),
    h("div.smf-toolbar", sectionPicker(d.sections), h("span.smf-spacer"),
      h("button.smf-btn.primary", { onclick: scanDup, disabled: s.status === "running" }, "Scan for duplicates")),
    h("div.smf-list", body));
}
