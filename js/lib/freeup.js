// "Free up space" in the Storage tab: leftovers, copies, old versions and unused models in one list with their sizes.
// What is ticked goes to the Recycle Bin or the archive drive, never for good (smf/freeup.py).
import { call, ctx, h, clear, fmtSize, toast, spinner, familyBadge, lmRescan } from "./util.js";
import { inPictures, ago } from "./libview.js";
import { keptCopies } from "./organize.js";

const f = { root: null, plan: null, on: new Set(), mine: new Map(), open: new Set(["leftovers", "copies", "old"]), busy: "", last: null };
// mine: what you ticked or unticked yourself (group and key -> on), which a new list keeps
const many = (n, one, more = one + "s") => `${n.toLocaleString("en")} ${n === 1 ? one : more}`;
const LEFT = { partial: "an unfinished download", leftover: "a copy that was cut short", truncated: "an incomplete model: it doesn't load" };

// The list as shown: [{key, title, help, rows: [{key, id or path, name, where, notes, size, model, tick}]}]. tick: ticked to begin
// with, which only holds for what nothing needs any more; models are always your call.
export function groupsOf(p, now = Date.now() / 1000) {
  const model = (x, why, tick) => ({ use: [x.in_workflows, x.used, x.last_used, x.needed_by].join(), key: x.id, id: x.id, name: x.title || x.name, family: x.family, where: `${x.section} · ${x.rel}`, size: x.linked ? 0 : x.size, model: true,
    named: x.in_workflows, tick: tick && !x.in_workflows && !x.used && !x.needed_by && !x.linked && !x.last_used && !x.rating && !x.note,
    notes: [why, x.rating ? `You gave it ${many(x.rating, "star")}` : "", x.note ? "Has a note of yours" : "", x.in_workflows ? "A saved workflow names it" : x.used ? "One of your recipes or characters uses it" : "",
      x.needed_by ? `${x.needed_by} needs it in the same folder` : "", x.linked ? "Hard-linked: its space is shared with another name, so this frees nothing" : "",
      x.last_used ? `Last used ${ago(x.last_used, now)}` : "", x.pictures ? inPictures(x.pictures) : ""].filter(Boolean) });
  return [
    { key: "leftovers", title: "Leftovers", help: "Unfinished downloads and copies. A download in the tray that can go on starts unticked.",
      rows: p.leftovers.map((x) => ({ key: x.path, path: x.path, name: x.path.split(/[\\/]/).pop(), where: x.path, size: x.size, model: false,
        tick: ((x.kind === "partial" && !x.retryable) || x.kind === "leftover") && x.age_days >= 1, // (another ComfyUI may still go on with one from today)
        notes: [`${LEFT[x.kind] || `an unfinished download, usually from ${x.app}`}`.replace(/^./, (c) => c.toUpperCase()) + (x.retryable ? "; the tray can go on with it" : ""), x.age_days < 1 ? "From today" : `${many(Math.round(x.age_days), "day")} old`] })) },
    { key: "copies", title: "Copies", help: "The same file more than once. One always stays: \"Keep this one instead\" in the Duplicates tab chooses which.",
      // (prompts name embeddings in ways that can't be told for sure, and a loader of one type doesn't list another type's files)
      rows: p.copies.map((x) => model(x, `The same file as ${x.of.rel}${x.of.section !== x.section ? ` in ${x.of.section}, which the loaders for ${x.section} don't list` : ""}`, x.section !== "embeddings" && x.of.section === x.section)) },
    { key: "old", title: "Old versions", help: "You also have a newer version of the same model. Your workflows can be given the new one first: open the new one's details in the Library.",
      rows: p.old.map((x) => model(x, `You have ${x.newer.version ? `${x.newer.version} (${x.newer.name})` : x.newer.name}${x.version ? `; this is ${x.version}` : ""}`, false)) },
    { key: "unused", title: "Not used", help: "In no saved workflow, recipe or run that this ComfyUI knows of, no character's LoRA, and here for more than two weeks. Runs count from when Model Librarian was installed. Another ComfyUI or program may still use them.",
      rows: p.unused.map((x) => model(x, "", false)) },
  ];
}

export const sizeOf = (rows) => rows.reduce((a, r) => a + r.size, 0);

export function askText(rows, bin) {
  const named = rows.filter((r) => r.named).length;
  return `Move ${many(rows.length, "file")}, ${fmtSize(sizeOf(rows))}, to the ${bin}?\n\n` +
    (named ? `Saved workflows name ${named === 1 ? "one of them" : `${named} of them`}, and won't find ${named === 1 ? "it" : "them"} any more.\n\n` : "") +
    `You can restore them from there. The space is free once you empty the ${bin}.`;
}

export function doneText(j, bin) {
  const lost = (j.results || []).filter((r) => r.lost), beside = (j.results || []).flatMap((r) => r.beside || []);
  const n = j.ok || 0;
  return (n ? `${many(n, "file")}, ${fmtSize(j.bytes || 0)}, ${n === 1 ? "is" : "are"} in the ${bin}. Empty it to free the space.` : `Nothing went to the ${bin}.`) +
    (lost.length ? ` ${lost[0].name} was deleted without being kept there, so nothing more was moved.` : "") +
    (beside.length ? ` Still in the model folder: ${beside.slice(0, 3).join(", ")}${beside.length > 3 ? ` and ${beside.length - 3} more` : ""}, which belonged to ${n === 1 ? "it" : "them"}.` : "") + (j.error ? ` Stopped: ${j.error}` : "");
}

export function section() {
  f.root = h("section.smf-freeup");
  draw();
  if (!f.busy) (f.plan && f.kept !== keptCopies().join() ? look(true) : rejoin());
  return f.root;
}

const alive = () => f.root?.isConnected;
const rows = () => groupsOf(f.plan).flatMap((g) => g.rows);

// What is going on, in the line that says it: the list stays as it is, and so does the keyboard's place in it
function says(text) {
  const drawn = f.busy && f.line?.isConnected;
  f.busy = text;
  if (drawn) f.line.textContent = text;
  else draw();
}

async function look(keep = false) {
  if (!keep) f.last = null;
  says("Looking through your model folders…");
  try {
    const kept = keptCopies();
    f.kept = kept.join();
    const before = new Map(f.plan ? rows().map((r) => [r.key, r.use]) : []);
    f.plan = await call(`/freeup${kept.length ? `?keep=${kept.map(encodeURIComponent).join(",")}` : ""}`);
    // what went is forgotten: a file you bring back from the bin is one you need, and isn't ticked again
    // ...nor is one that was used or named meanwhile
    const now = new Map(groupsOf(f.plan).flatMap((g) => g.rows.map((r) => [`${g.key} ${r.key}`, r])));
    for (const [k, on] of f.mine) if (on && (!now.has(k) || before.has(now.get(k).key) && before.get(now.get(k).key) !== now.get(k).use)) f.mine.delete(k);
    f.on = new Set(groupsOf(f.plan).flatMap((g) => g.rows.filter((r) => f.mine.get(`${g.key} ${r.key}`) ?? r.tick)).map((r) => r.key));
  } catch (e) {
    toast("error", "Free up space", e.message, 7000);
  }
  f.busy = "";
  draw();
}

const pause = (ms) => new Promise((r) => setTimeout(r, ms));

async function copies() {
  try {
    let s = await call("/duplicates/scan", { method: "POST", body: {} });
    while (s.status === "running") {
      says(`Comparing files of the same size… ${s.done || 0} of ${s.total || "?"}`);
      await pause(1000);
      if (!alive()) return (f.busy = ""); // (the scan goes on; the list has it next time)
      s = await call("/duplicates");
    }
    if (s.status === "error") throw new Error(s.error);
  } catch (e) {
    toast("warn", "Copies weren't looked for", e.message, 7000);
    f.busy = "";
    return draw();
  }
  return look(true);
}

// The job until it is done. A look that fails (the server was slow for a moment) isn't the end of it.
async function follow(j, bin) {
  for (let failed = 0; j.status === "running";) {
    says(`Moving to the ${bin}… ${j.done} of ${j.total}${j.current ? ` · ${j.current}` : ""}`);
    await pause(500);
    try {
      j = await call("/freeup/job");
      failed = 0;
    } catch (e) {
      if (++failed > 9) throw new Error(`ComfyUI doesn't answer (${e.message}). Files may still be moving: press Refresh in a while.`);
    }
  }
  // (a ComfyUI that was started again knows nothing of it)
  if (j.status === "idle") throw new Error("ComfyUI was started again meanwhile. Some of the files may have been moved already: press Refresh.");
  return j;
}

// Opened while files are moving (the page was loaded again)
async function rejoin() {
  const root = f.root;
  try {
    const j = await call("/freeup/job");
    if (j.status === "running" && !f.busy && f.root === root) await ended(await follow(j, j.bin), j.bin, true);
  } catch {
    f.busy = "";
    draw();
  }
}

async function ended(j, bin, models) {
  const stayed = (j.results || []).filter((r) => !r.ok && !r.lost);
  f.last = { text: doneText(j, bin), stayed };
  toast(stayed.length || j.error || j.results?.some((r) => r.lost) ? "warn" : "success", "Free up space", f.last.text, 9000);
  if (models && j.ok) {
    lmRescan();
    try { await ctx.app.refreshComboInNodes?.(); } catch {}
  }
  return look(true);
}

async function toBin() {
  if (f.kept !== keptCopies().join()) {
    toast("info", "Free up space", "You chose another copy to keep, so the list was made again. Look at it, then press the button once more.", 8000);
    return look(true);
  }
  const go = rows().filter((r) => f.on.has(r.key)), bin = f.plan.bin;
  if (!go.length || !confirm(askText(go, bin))) return;
  let j;
  try {
    j = await call("/freeup/bin", { method: "POST", body: { list: f.plan.id, ids: go.filter((r) => r.model).map((r) => r.id), leftovers: go.filter((r) => !r.model).map((r) => r.path) } });
    j = await follow(j, bin);
  } catch (e) {
    f.busy = "";
    draw();
    return toast("warn", "Not finished", e.message, 8000);
  }
  return ended(j, bin, go.some((r) => r.model));
}

async function toArchive() {
  const go = rows().filter((r) => f.on.has(r.key) && r.model);
  if (!go.length || !confirm(`Move ${many(go.length, "model")}, ${fmtSize(sizeOf(go))}, to the archive drive?\n\nEach copy is verified before the file here is removed. They stay usable under the same names. Undo is in Organize → History.`)) return;
  let j;
  try {
    j = await call("/tiering/archive", { method: "POST", body: { ids: go.map((r) => r.id) } });
    while (j.status === "running") {
      says(`Moving to the archive… ${j.done} of ${j.total}${j.current ? ` · ${j.current}` : ""}`);
      await pause(1000);
      j = await call("/tiering/job");
    }
  } catch (e) {
    f.busy = "";
    draw();
    return toast("warn", "Not finished", e.message, 8000);
  }
  const stayed = (j.results || []).filter((r) => !r.ok);
  f.last = { text: `${many(j.ok || 0, "model")} moved to the archive drive.${j.error ? ` Stopped: ${j.error}` : ""}`, stayed };
  toast(stayed.length || j.error ? "warn" : "success", "Free up space", f.last.text, 9000);
  lmRescan();
  try { await ctx.app.refreshComboInNodes?.(); } catch {}
  return look(true);
}

function draw() {
  if (!f.root) return;
  const p = f.plan;
  const head = h("h3", "Free up space");
  const intro = h("div.smf-dim.small", "Leftovers, copies, old versions and models you don't use, with their sizes. You choose what goes, and nothing is deleted for good.");
  f.line = f.busy ? h("span", f.busy) : null;
  const status = h("div", { role: "status", tabindex: "-1" }, f.busy ? [spinner(), " ", f.line] : f.last ? f.last.text : null);
  const inside = f.root.contains?.(document.activeElement);
  const stayed = !f.busy && f.last?.stayed.length ? h("div.smf-warnline", h("div", `${many(f.last.stayed.length, "file")} stayed:`),
    f.last.stayed.slice(0, 20).map((r) => h("div.small", h("b", r.name || "a file"), ` — ${r.error}`)), f.last.stayed.length > 20 ? h("div.small", `…and ${f.last.stayed.length - 20} more`) : null) : null;
  if (!p) {
    return clear(f.root, head, intro, status, h("div.smf-toolbar", h("button.smf-btn", { onclick: () => look(), disabled: !!f.busy }, "Look for space")));
  }
  const groups = groupsOf(p);
  const bin = h("button.smf-btn.primary", { onclick: toBin }), arch = p.archive ? h("button.smf-btn", { onclick: toArchive }) : null;
  const label = () => {
    const on = groups.flatMap((g) => g.rows).filter((r) => f.on.has(r.key)), models = on.filter((r) => r.model);
    bin.textContent = on.length ? `Move ${on.length} to the ${p.bin} (${fmtSize(sizeOf(on))})` : `Move to the ${p.bin}`;
    bin.disabled = !on.length || !!f.busy;
    if (arch) {
      arch.textContent = models.length ? `Move ${many(models.length, "model")} to the archive (${fmtSize(sizeOf(models))})` : "Move to the archive";
      arch.disabled = !models.length || !!f.busy;
    }
  };
  const set = (g, r, on) => { f.mine.set(`${g.key} ${r.key}`, on); on ? f.on.add(r.key) : f.on.delete(r.key); };
  const group = (g) => {
    const boxes = [];
    const every = h("input", { type: "checkbox", disabled: !!f.busy, "aria-label": `All in ${g.title}`, checked: g.rows.every((r) => f.on.has(r.key)), onchange: (e) => {
      g.rows.forEach((r, i) => { set(g, r, e.target.checked); boxes[i].checked = e.target.checked; });
      label();
    } });
    return h("details.smf-get", { open: f.open.has(g.key), ontoggle: (e) => (e.target.open ? f.open.add(g.key) : f.open.delete(g.key)) },
      h("summary", h("b", g.title), h("span.smf-dim", ` · ${g.rows.length} · ${fmtSize(sizeOf(g.rows))}`)),
      h("div.smf-dim.small", g.help),
      h("label.small", every, ` All ${g.rows.length}`),
      h("div.smf-get-rows", g.rows.map((r, i) => h("label.smf-get-row",
        (boxes[i] = h("input", { type: "checkbox", disabled: !!f.busy, checked: f.on.has(r.key), onchange: (e) => {
          set(g, r, e.target.checked);
          every.checked = g.rows.every((x) => f.on.has(x.key));
          label();
        } })),
        h("span.smf-get-main", h("span", h("b", r.name), " ", r.family ? familyBadge(r.family) : null), h("span.smf-dim.small", r.where), r.notes.map((n) => h("span.smf-dim.small", n))),
        h("span.small", fmtSize(r.size))))));
  };
  const some = groups.filter((g) => g.rows.length);
  label();
  // (the buttons come before the list, which can be long)
  clear(f.root, head, intro, status, stayed,
    h("div.smf-toolbar", some.length ? bin : null, some.length ? arch : null,
      h("button.smf-btn", { onclick: copies, disabled: !!f.busy, title: "Compares files of the same size by their contents, which can take a while on a slow drive" }, p.scanned ? "Look for copies again" : "Look for copies too"),
      h("button.smf-btn.ghost", { onclick: () => look(), disabled: !!f.busy }, "Refresh")),
    some.length ? some.map(group) : h("div.smf-dim", "Nothing found that you could do without."),
    p.unreadable ? h("div.smf-warnline", `${p.unreadable === 1 ? "1 saved workflow or recipe" : `${p.unreadable} saved workflows or recipes`} couldn't be read. Models that only ${p.unreadable === 1 ? "it uses" : "they use"} may be listed as not used.`) : null,
    p.workflows ? null : h("div.smf-warnline", "No saved workflows were found, so \"Not used\" only goes by recipes, characters and what was run."));
  if (inside) status.focus(); // (the button that was pressed is a new one now)
}
