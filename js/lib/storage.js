// "Storage" tab: SSD/HDD tiers. Models unused for N days are suggested for the
// archive drive (you approve); archived models stay usable under the same names
// and come back to the SSD after a workflow uses them.
import { call, ctx, h, clear, fmtSize, toast, pill, spinner, familyBadge, lmRescan } from "./util.js";
import { historySection } from "./storehist.js";
import { inPictures } from "./libview.js";
import * as fast from "./fast.js";
import * as freeup from "./freeup.js";

const s = { root: null, plan: null, job: null, selReady: new Set(), selArchived: new Set(), busy: false };
let jobTimer = null;

export function mount(root) {
  s.root = root;
  freeEl = null;
  fast.attach(render, fast.refresh);
  fast.refresh(); // the fast drive: its own section, with or without an archive folder
  load();
}

async function load() {
  s.busy = true;
  render();
  try {
    s.plan = await call("/tiering/plan");
    s.selReady = new Set(s.plan.ready.map((x) => x.id));
    s.selArchived = new Set();
    if (s.plan.caught_up) { // the archive drive was plugged in after ComfyUI started: its models are listed again
      lmRescan();
      try { await ctx.app.refreshComboInNodes?.(); } catch {}
    }
    s.job = await call("/tiering/job");
    if (s.job.status === "running") pollJob();
  } catch (e) {
    toast("error", "Storage", e.message);
  }
  s.busy = false;
  render();
}

async function start(kind, ids) {
  if (!ids.length) return;
  const items = (kind === "archive" ? s.plan.ready : s.plan.archived).filter((x) => ids.includes(x.id));
  const bytes = items.reduce((a, x) => a + x.size, 0);
  const msg = kind === "archive"
    ? `Move ${ids.length} model(s), ${fmtSize(bytes)}, to the archive drive?\n\nEach copy is verified before the SSD file is removed. They stay usable under the same names (loading is slower from the HDD) and come back to the SSD when a workflow uses them. Undo is in Organize → History.`
    : `Bring ${ids.length} model(s), ${fmtSize(bytes)}, back to the SSD?`;
  if (!confirm(msg)) return;
  try {
    s.job = await call(`/tiering/${kind}`, { method: "POST", body: { ids } });
    pollJob();
  } catch (e) {
    toast("warn", "Not started", e.message, 6000);
  }
  render();
}

async function pollJob() {
  clearTimeout(jobTimer);
  try {
    const prev = s.job?.status;
    s.job = await call("/tiering/job");
    if (s.job.status === "running") jobTimer = setTimeout(pollJob, 1000);
    else if (prev === "running") {
      const j = s.job;
      const fail = (j.results || []).filter((r) => !r.ok);
      toast(fail.length ? "warn" : "success", j.kind === "archive" ? "Archived" : "Restored",
        `${j.ok || 0} model(s)` + (fail.length ? ` · ${fail.length} skipped: ${fail[0].error}` : ""), 9000);
      lmRescan();
      try { await ctx.app.refreshComboInNodes?.(); } catch {}
      return load();
    }
  } catch {}
  render();
}

function days(t) {
  if (!t) return "never (since it was first seen)";
  const d = (Date.now() / 1000 - t) / 86400;
  return d < 1 ? "today" : `${Math.floor(d)} days ago`;
}

function table(items, sel, extra) {
  const all = items.length && items.every((x) => sel.has(x.id));
  return h("table.smf-table",
    h("tr",
      h("th", h("input", { type: "checkbox", checked: all, onchange: (e) => { items.forEach((x) => e.target.checked ? sel.add(x.id) : sel.delete(x.id)); render(); } })),
      h("th", "Model"), h("th", "Size"), h("th", "Last used"), h("th", "")),
    items.map((x) => h("tr",
      h("td", h("input", { type: "checkbox", checked: sel.has(x.id), onchange: (e) => { e.target.checked ? sel.add(x.id) : sel.delete(x.id); render(); } })),
      h("td", h("b", x.title || x.name), " ", x.family ? familyBadge(x.family) : null,
        x.reason === "goal" ? [" ", pill("for free-space goal", "warn", "Suggested because the SSD is below your free-space goal (least recently used first)")] : null,
        h("div.smf-dim.small", `${x.section} · ${x.rel}`),
        x.pictures ? h("div.smf-dim.small", inPictures(x.pictures)) : null),
      h("td.small", fmtSize(x.size)),
      h("td.small.smf-dim", days(x.last_used)),
      h("td", extra?.(x)))));
}

// The SSD's free space against the goal (Settings → Storage tiers).
function goalLine(p) {
  const g = p.goal;
  if (!g) return null;
  if (!g.goal) return h("div.smf-dim.small", `SSD (${g.drive}): ${fmtSize(g.free)} free · set a free-space goal in Settings → Storage tiers to get suggestions when it runs low.`);
  const below = g.free < g.goal;
  return h("div.smf-toolbar",
    pill(`SSD ${fmtSize(g.free)} free`, below ? "bad" : "ok", g.drive), " ",
    h("span", `goal ${fmtSize(g.goal)}`),
    below
      ? h("span.smf-dim.small", g.reachable
        ? ` · archiving the suggestions below leaves ${fmtSize(g.after)} free${g.picked ? ` (${g.picked} added for the goal, least recently used first)` : ""}`
        : ` · even archiving every model not used in the last ${g.protect_days} days leaves ${fmtSize(g.after)} free — lower the goal or the protection period in Settings`)
      : h("span.smf-dim.small", " · met"));
}

// Once per session: say so when the SSD is below the free-space goal.
export async function checkGoal() {
  try {
    if (!ctx.status?.config?.archive_dir || !ctx.status?.config?.free_goal_gb) return;
    if (sessionStorage.getItem("smf-goal-told")) return;
    const p = await call("/tiering/plan");
    const g = p.goal;
    if (!g?.goal || g.free >= g.goal || !p.ready.length) return;
    sessionStorage.setItem("smf-goal-told", "1");
    toast("warn", "SSD below your free-space goal", `${fmtSize(g.free)} free (goal ${fmtSize(g.goal)}). Library → Storage suggests ${p.ready.length} model(s), ${fmtSize(p.ready_bytes)}.`, 12000);
  } catch {}
}

// Its own part of the tab: drawn once for each visit, so what you ticked there stays when the rest is drawn again
let freeEl = null;
const freeSpace = () => (freeEl ??= freeup.section());

function render() {
  const root = s.root;
  if (!root || !root.isConnected) return;
  const p = s.plan;
  const intro = h("div.smf-help",
    "Keeps the SSD for models you use. Models unused for a while are suggested for an archive folder (e.g. an external HDD); ",
    "they stay usable under the same names (the first load is slower) and move back to the SSD after a workflow uses them.");
  const free = freeSpace();
  if (s.busy && !p) return clear(root, intro, h("div.smf-empty", spinner(), " Checking…"));
  if (!p?.archive_dir) {
    return clear(root, intro, h("div.smf-empty", "Choose an archive folder in ", h("b", "Settings → Storage tiers"), " to start (for example ", h("code", "F:\\SMF-Archive"), ")."),
      free, fast.storageSection(), historySection());
  }
  const j = s.job;
  const running = j?.status === "running";
  const sel = (items, set) => items.filter((x) => set.has(x.id));
  const readySel = sel(p.ready, s.selReady), archSel = sel(p.archived, s.selArchived);
  const bytes = (xs) => fmtSize(xs.reduce((a, x) => a + x.size, 0));
  clear(root,
    intro,
    h("div.smf-toolbar",
      h("span", "Archive: ", h("code", p.archive_dir), " "),
      p.connected ? pill(`connected · ${p.free != null ? fmtSize(p.free) + " free" : "?"}`, "ok") : pill("drive not connected", "bad"),
      h("span.smf-dim.small", ` · suggests models unused for ${p.after_days} days · `,
        p.restore_on_use ? "brings models back after use" : "automatic bring-back is off"),
      p.queued_restores ? pill(`${p.queued_restores} waiting to come back`, "warn", "Moves back to the SSD once the queue is idle") : null,
      p.no_room?.length ? pill(`${p.no_room.length} waiting for room on the SSD`, "warn",
        `Used while archived, but the SSD hasn't the space to take ${p.no_room.length === 1 ? "it" : "them"} back: ${p.no_room.join(", ")}. ` +
        "They stay on the archive drive, where they still load, and come back after a run once there is room.") : null,
      h("span.smf-spacer"),
      h("button.smf-btn.small", { onclick: load, disabled: running }, "Refresh")),
    running ? h("div.smf-toolbar",
      h("div.smf-bar.inline", h("div", { style: { width: (j.total_bytes ? (100 * j.done_bytes) / j.total_bytes : 0) + "%" } })),
      h("span.smf-dim.small", `${j.kind === "archive" ? "Archiving" : "Restoring"} ${j.done}/${j.total} · ${fmtSize(j.done_bytes || 0)} of ${fmtSize(j.total_bytes || 0)} · ${j.current || ""}`)) : null,
    goalLine(p),
    h("h3", `Ready to archive — ${p.ready.length} model(s), ${fmtSize(p.ready_bytes)}`),
    p.ready.length
      ? [h("div.smf-toolbar", h("button.smf-btn.primary", { disabled: running || !p.connected || !readySel.length, onclick: () => start("archive", readySel.map((x) => x.id)) },
          `Move ${readySel.length} to the archive (${bytes(readySel)})`)),
        table(p.ready, s.selReady)]
      : h("div.smf-dim", `Nothing unused for ${p.after_days} days. Models never seen in a run count from when the extension first saw them.`),
    h("h3", { style: { marginTop: "16px" } }, `On the archive drive — ${p.archived.length} model(s), ${fmtSize(p.archived_bytes)}`),
    p.archived.length
      ? [h("div.smf-toolbar", h("button.smf-btn", { disabled: running || !p.connected || !archSel.length, onclick: () => start("restore", archSel.map((x) => x.id)) },
          `Bring ${archSel.length} back to the SSD (${bytes(archSel)})`)),
        table(p.archived, s.selArchived)]
      : h("div.smf-dim", "Nothing archived yet."),
    free,
    fast.storageSection(),
    historySection());
}

// Background: automatic restores happen server-side; tell LoRA Manager and the user.
let since = Date.now() / 1000;
export function startEventPolling() {
  setInterval(async () => {
    if (!ctx.status?.config?.archive_dir) return;
    try {
      const r = await call(`/tiering/events?since=${since}`);
      since = r.now;
      const restored = r.events.filter((e) => e.kind === "restored" && e.auto);
      if (restored.length) {
        lmRescan([...new Set(restored.map((e) => e.section).filter(Boolean))]);
        toast("info", "Back on the SSD", restored.map((e) => e.name).join(", "), 6000);
      }
      const n = eventNotices(r.events);
      n.forEach((x) => toast(x.severity, x.title, x.text, x.life));
      if (r.events.some((e) => e.kind === "connected")) { // archive drive plugged in: its models are listed again
        lmRescan();
        try { await ctx.app.refreshComboInNodes?.(); } catch {}
      }
    } catch {}
  }, 20000);
}

// The notices for what the storage tiers did in the background, apart from "Back on the SSD".
export function eventNotices(events) {
  const out = [];
  const full = events.filter((e) => e.kind === "error" && e.no_room);
  if (full.length) {
    out.push({ severity: "warn", title: "No room on the SSD to bring a model back", life: 14000,
      text: `${full.map((e) => e.name).join(", ")}: ${full[0].error}. Nothing was copied. ` +
        "It comes back after a run once there is room: free some space, or archive other models in Library → Storage." });
  }
  const errs = events.filter((e) => e.kind === "error" && !e.no_room && (e.after_use || /after use/.test(e.error || "")));
  if (errs.length) out.push({ severity: "warn", title: "Couldn't bring back", text: `${errs[0].name}: ${errs[0].error}`, life: 8000 });
  const stayed = events.filter((e) => e.kind === "stayed");
  if (stayed.length) {
    out.push({ severity: "warn", title: "Notes or a preview stayed behind", life: 14000,
      text: `${stayed.map((e) => e.name).join(", ")} moved, but not everything that goes with it. Still where it was: ${stayed.flatMap((e) => e.files || []).join(", ")}.` });
  }
  if (events.some((e) => e.kind === "connected")) {
    out.push({ severity: "info", title: "Archive drive connected", life: 7000,
      text: "The models on it are listed again and workflows find them. No restart is needed." });
  }
  return out;
}
