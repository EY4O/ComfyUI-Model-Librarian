// The fast drive (smf/fastcache.py): copies of the models a workflow uses, on your fastest drive. ComfyUI
// loads them from there; the originals never move, so taking a model off again is deleting its copy.
// The Workflow tab's button and the Storage tab's section.
import { call, h, fmtSize, toast, pill, spinner } from "./util.js";

// What the open workflow's scan says: how many of its models can be copied there (and what to send), and
// how many are on it already.
export function fastPlan(items) {
  const can = (items || []).filter((i) => i.fast === "can");
  return {
    can: can.length, on: (items || []).filter((i) => i.fast === "on").length,
    bytes: can.reduce((a, i) => a + (i.size || 0), 0),
    models: can.map((i) => ({ folder: i.found_folder || i.folder, name: i.found_as || i.value })),
  };
}

// What a finished job did, for its notice.
export function jobSummary(j) {
  const res = j.results || [];
  const ok = res.filter((r) => r.ok), failed = res.filter((r) => !r.ok);
  const n = (k, what) => `${k} model${k === 1 ? "" : "s"} ${what}`;
  const parts = [];
  if (j.kind === "add") {
    const there = ok.filter((r) => r.skipped).length;
    parts.push(n(ok.length - there, "copied and verified"));
    if (there) parts.push(`${there} already there`);
    if (failed.length) parts.push(`${failed.length} not copied (${failed[0].name}: ${failed[0].error})`);
  } else {
    const waiting = ok.filter((r) => r.pending).length, back = ok.filter((r) => r.put_back).length;
    parts.push(n(ok.length - waiting, "taken off"));
    if (back) parts.push(`${back} put back first`);
    if (waiting) parts.push(`${waiting} still open in ComfyUI: deleted once it lets go`);
    if (failed.length) parts.push(`${failed.length} kept (${failed[0].name}: ${failed[0].error})`);
  }
  if (j.status === "cancelled") parts.push("stopped");
  if (j.status === "error") parts.push(j.error || "failed");
  return {
    severity: failed.length || j.status !== "done" ? "warn" : "success",
    title: j.kind === "add" ? "Fast drive" : "Off the fast drive",
    detail: parts.join(" · "),
  };
}

const s = { status: null, job: null, sel: new Set(), render: null, after: null, timer: null, mark: null };
const shown = () => !!s.mark?.isConnected;
const redraw = () => { if (shown()) s.render(); };
const running = () => s.job?.status === "running";

// The tab on screen: how to draw it again, and what to reload when a job ends. Every tab draws into the
// same element, so the tab puts mark() in what it draws: once that's off the page another tab is showing,
// and a copy still running must not draw over it.
export function attach(render, after) {
  s.render = render;
  s.after = after;
  s.mark = h("span", { hidden: true });
}

export const mark = () => s.mark;

// A job the server says is under way (the scan and the status both carry it).
export function setJob(job) {
  if (!job) return;
  const was = running();
  s.job = job;
  if (running() && !was) poll();
}

export async function refresh() {
  try {
    s.status = await call("/fast/status");
    const keys = new Set(s.status.entries.map((e) => e.key));
    s.sel = new Set([...s.sel].filter((k) => keys.has(k)));
    setJob(s.status.job);
  } catch (e) {
    toast("error", "Fast drive", e.message);
  }
  redraw();
}

async function poll() {
  clearTimeout(s.timer);
  try {
    s.job = await call("/fast/job");
    if (running()) s.timer = setTimeout(poll, 1000);
    else {
      const m = jobSummary(s.job);
      toast(m.severity, m.title, m.detail, 9000);
      try { if (shown()) await s.after?.(); } catch {}
    }
  } catch {
    s.timer = setTimeout(poll, 3000); // ComfyUI is busy: ask again
  }
  redraw();
}

async function start(path, body) {
  try {
    s.job = await call(path, { method: "POST", body });
    if (running()) poll();
  } catch (e) {
    toast("warn", "Not started", e.message, 7000);
  }
  redraw();
}

async function stop() {
  try { await call("/fast/cancel", { method: "POST" }); } catch {}
}

function progress() {
  const j = s.job;
  if (!running()) return null;
  const pct = j.total_bytes ? Math.min(100, (100 * (j.done_bytes || 0)) / j.total_bytes) : 0;
  return h("div.smf-toolbar",
    j.kind === "add" ? h("div.smf-bar.inline", h("div", { style: { width: pct + "%" } })) : spinner(),
    h("span.smf-dim.small", j.kind === "add"
      ? `Copying to the fast drive ${Math.min((j.done || 0) + 1, j.total)}/${j.total} · ${fmtSize(j.done_bytes || 0)} of ${fmtSize(j.total_bytes || 0)} · ${j.current || ""}`
      : ` Taking ${j.total} off the fast drive · ${j.current || ""}`),
    h("button.smf-btn.small.ghost", { onclick: stop, title: "Stops after the file being copied is dropped; what's copied already stays" }, "Stop"));
}

// ---------------------------------------------------------------- Workflow tab
// fast: the scan's `fast` ({dir, connected}; nothing when no fast drive is set).
export function workflowButton(items, fast) {
  if (!fast || running()) return null;
  const p = fastPlan(items);
  if (p.can) {
    return h("button.smf-btn", {
      disabled: !fast.connected,
      title: fast.connected
        ? `Copy the models this workflow uses to ${fast.dir} (each copy is verified). ComfyUI loads them from there; the originals stay where they are.`
        : `${fast.dir} isn't available (see Storage)`,
      onclick: () => {
        if (!confirm(`Copy ${p.can} model(s), ${fmtSize(p.bytes)}, to the fast drive?\n\n${fast.dir}\n\nEach copy is verified, and ComfyUI loads it from there from then on. The originals stay where they are. Take them off again in Storage.`)) return;
        start("/fast/add", { models: p.models });
      },
    }, `⚡ Copy ${p.can} to the fast drive (${fmtSize(p.bytes)})`);
  }
  return p.on ? pill(`⚡ ${p.on} on the fast drive`, "ok", `Loading from ${fast.dir}. Take them off again in Storage.`) : null;
}

export const workflowProgress = progress;

// On a model's row: where it loads from.
export function rowPill(it) {
  if (it.fast === "on") return pill("⚡ fast drive", "ok", "ComfyUI loads this from its copy on the fast drive");
  if (it.fast === "kept") return pill("⚡ copy kept", "warn", "The fast drive has a copy of another file that had this name. It isn't loaded, and isn't replaced: see Storage → On the fast drive");
  return null;
}

// ---------------------------------------------------------------- Storage tab
const STATES = {
  ok: () => pill("loads from here", "ok", "ComfyUI loads this model from its copy on the fast drive"),
  removing: () => pill("going", "warn", "ComfyUI still has this copy open. It isn't loaded from the fast drive any more, and is deleted once ComfyUI lets go of it (after a restart at the latest)"),
  orphan: () => pill("original gone", "bad", "The file this was copied from isn't there any more, so this may be the only copy. Put it back, or delete it"),
  stale: () => pill("original changed", "bad", "The file this was copied from is another file now (replaced, updated, or damaged). ComfyUI loads the original; this copy may be the only one of what was there before. It's kept until you delete it"),
  offline: () => pill("original's drive not connected", "warn", "The folder it was copied from isn't there, so its copy is kept: connect that drive, or delete the copy if you don't need it"),
  moved: () => pill("moved", "warn", "The same file is somewhere else in your library now; this copy isn't used and goes by itself"),
  gone: () => pill("missing", "warn", "The copy isn't on the fast drive any more"),
};
// a copy that may be the only one of its file is never part of "Take N off": it has its own buttons
const lone = (e) => e.state === "orphan" || e.state === "stale";
const removable = (e) => !lone(e) && e.state !== "offline";

function when(t) {
  if (!t) return "";
  const d = (Date.now() / 1000 - t) / 86400;
  return d < 1 ? "today" : d < 2 ? "yesterday" : `${Math.floor(d)} days ago`;
}

function takeOff(entries) {
  const bytes = entries.reduce((a, e) => a + e.size, 0);
  if (!confirm(`Take ${entries.length} model(s) off the fast drive?\n\nOnly the copies are deleted (${fmtSize(bytes)} freed). The originals are where they always were, and ComfyUI loads from them again.`)) return;
  start("/fast/remove", { keys: entries.map((e) => e.key) });
}

function loneActions(e) {
  const why = e.state === "orphan" ? "The file it was copied from is gone" : e.state === "offline"
    ? "The folder it was copied from isn't there (is its drive connected?)" : "The file it was copied from is another file now";
  return [
    e.state === "orphan" ? [h("button.smf-btn.small", {
      disabled: running(), title: `Copy it back to ${e.source} (verified), then delete the copy`,
      onclick: () => confirm(`Put ${e.name} back?\n\nIt's copied to ${e.source} and verified; then the copy on the fast drive is deleted.`) && start("/fast/remove", { keys: [e.key], lone: "put_back" }),
    }, "Put back"), " "] : null,
    h("button.smf-btn.small.ghost", {
      disabled: running(), title: `The copy is at ${e.path}`,
      onclick: () => confirm(`Delete ${e.name} from the fast drive?\n\n${why}, so this may be the only copy. It can't be undone.\n\n${e.path}`) && start("/fast/remove", { keys: [e.key], lone: "delete" }),
    }, "Delete"),
  ];
}

function table(entries) {
  const can = entries.filter(removable);
  const all = can.length && can.every((e) => s.sel.has(e.key));
  return h("table.smf-table",
    h("tr",
      h("th", h("input", { type: "checkbox", checked: all, disabled: !can.length, onchange: (ev) => { can.forEach((e) => ev.target.checked ? s.sel.add(e.key) : s.sel.delete(e.key)); redraw(); } })),
      h("th", "Model"), h("th", "Size"), h("th", "Copied"), h("th", "")),
    entries.map((e) => h("tr",
      h("td", h("input", { type: "checkbox", checked: s.sel.has(e.key), disabled: !removable(e), onchange: (ev) => { ev.target.checked ? s.sel.add(e.key) : s.sel.delete(e.key); redraw(); } })),
      h("td", h("b", e.name.split("/").pop()), " ", (STATES[e.state] || STATES.gone)(),
        e.extras.length ? [" ", pill(`+ ${e.extras.length}`, "dim", `Copied with it, for its loader: ${e.extras.join(", ")}`)] : null,
        h("div.smf-dim.small", { title: `Copy: ${e.path}` }, `${e.section} · from ${e.source}`)),
      h("td.small", fmtSize(e.size)),
      h("td.small.smf-dim", when(e.copied)),
      h("td", lone(e) || e.state === "offline" ? loneActions(e) : null))));
}

export function storageSection() {
  const st = s.status;
  const head = (text) => h("h3", { style: { marginTop: "16px" } }, text);
  const help = h("div.smf-help",
    "For a library on a slow drive (a portable drive, an HDD): copies of the models a workflow uses, on your fastest drive. ",
    "ComfyUI loads them from there. The originals never move, so taking a model off again loses nothing.");
  if (!st) return [s.mark, head("Fast drive"), help, h("div.smf-dim", spinner(), " Checking…")];
  const problem = st.problem ? h("div.smf-warnline", st.problem) : null;
  if (!st.dir) {
    return [s.mark, head("Fast drive"), help, problem,
      h("div.smf-dim", "Choose a folder on your fastest drive in ", h("b", "Settings → Fast drive"), ", then use ",
        h("b", "⚡ Copy to the fast drive"), " on the Workflow tab.")];
  }
  const picked = st.entries.filter((e) => s.sel.has(e.key) && removable(e));
  const bytes = (xs) => fmtSize(xs.reduce((a, e) => a + e.size, 0));
  return [
    s.mark, head(`On the fast drive — ${st.entries.length} model(s), ${fmtSize(st.bytes)}`), help, problem,
    h("div.smf-toolbar",
      h("span", "Fast drive: ", h("code", st.dir), " "),
      st.connected ? pill(`connected · ${st.free != null ? fmtSize(st.free) + " free" : "?"}`, "ok") : pill("drive not connected", "bad"),
      st.keep_free ? h("span.smf-dim.small", ` · always leaves ${fmtSize(st.keep_free)} free`) : null,
      h("span.smf-spacer"),
      h("button.smf-btn.small", { onclick: refresh, disabled: running() }, "Refresh")),
    progress(),
    st.entries.length
      ? [h("div.smf-toolbar", h("button.smf-btn", { disabled: running() || !picked.length, onclick: () => takeOff(picked) },
          `Take ${picked.length} off the fast drive (${bytes(picked)})`)),
        table(st.entries)]
      : h("div.smf-dim", "Nothing on it yet. Open a workflow and use ", h("b", "⚡ Copy to the fast drive"), " on the Workflow tab."),
  ];
}
