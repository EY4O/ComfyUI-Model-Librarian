// Library filtering and sorting, without the DOM (tested under Node).

import { closeness } from "./family.js";

export const SORTS = {
  folder: "Folder",
  name: "Name",
  used: "Most used",
  recent: "Recently used",
  rating: "My rating",
  size: "Size",
  newest: "Newest file",
};

export const sourceOf = (e) => (e.model_id ? "civitai" : e.hf ? "hf" : "none");

// The once-a-day check for newer versions contacts CivitAI without being asked, so it runs only when it's
// ticked in Settings: not when the setting is missing, and not before the settings are known.
export const autoCheckOn = (config) => config?.check_updates === true;

// "Fits this workflow" stays as you left it in this browser. asked: the Workflow tab wants it for the next visit of the Library
const FITS = "smf.fits";
export const fitsOn = () => { try { return localStorage.getItem(FITS) === "1"; } catch { return false; } };
export const setFits = (on) => { try { localStorage.setItem(FITS, on ? "1" : ""); } catch {} };
export const asked = { fitting: false };
export const showFitting = () => { asked.fitting = true; };

// v.folder, v.family, v.onlyMissing, v.onlyUpdates, v.onlyUnused + unused (Set), v.source,
// v.minRating, v.search; multiRoot: whether folder paths start with the root name; bases: only what fits one of these
// models of the open workflow (family.js), null for everything; maybe: instead what might fit, for all we know
export function filterEntries(entries, v, { unused = null, multiRoot = false, bases = null, maybe = false } = {}) {
  const q = (v.search || "").toLowerCase();
  return entries.filter((e) => {
    if (v.folder) {
      const full = (multiRoot ? e.root_name + "/" : "") + e.rel;
      if (!full.startsWith(v.folder + "/")) return false;
    }
    if (v.family === "__unknown" && e.family) return false;
    if (v.family && v.family !== "__unknown" && e.family !== v.family) return false;
    if (bases && (maybe ? closeness(e, bases) !== null : !closeness(e, bases))) return false;
    if (v.onlyMissing && e.has_meta) return false;
    if (v.onlyUpdates && !e.update) return false;
    if (v.onlyUnused && unused && !unused.has(e.id)) return false;
    if (v.source === "removed") {
      if (!e.removed) return false;
    } else if (v.source && sourceOf(e) !== v.source) return false;
    if (v.minRating && (e.notes?.rating || 0) < v.minRating) return false;
    if (q) {
      const hay = [e.name, e.title, ...(e.trained_words || []), e.base_label, e.hf?.repo, ...(e.hf?.tags || []),
        e.notes?.note, ...(e.notes?.tags || [])].filter(Boolean).join(" ").toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

const byName = (a, b) => (a.title || a.name).localeCompare(b.title || b.name, undefined, { sensitivity: "base" });

// bases: what is made for the workflow's very model first, its relatives after
export function sortEntries(list, sort, bases = null) {
  if (bases) return [2, 1].flatMap((c) => sortEntries(list.filter((e) => closeness(e, bases) === c), sort));
  const out = [...list];
  const desc = (f) => (a, b) => (f(b) - f(a)) || byName(a, b);
  if (sort === "used") out.sort(desc((e) => e.use_count || 0));
  else if (sort === "recent") out.sort(desc((e) => e.last_used || 0));
  else if (sort === "rating") out.sort(desc((e) => e.notes?.rating || 0));
  else if (sort === "size") out.sort(desc((e) => e.size || 0));
  else if (sort === "newest") out.sort(desc((e) => e.mtime || 0));
  else if (sort === "name") out.sort(byName);
  else out.sort((a, b) => a.rel.localeCompare(b.rel, undefined, { sensitivity: "base" }));
  return out;
}

export const stars = (n) => "★".repeat(n || 0) + "☆".repeat(5 - (n || 0));

// What to say when Fetch metadata ends (the job from /identify) -> { kind, title, text }.
// A lookup that failed (offline, rate-limited, refused) is not "not on CivitAI", so it is counted
// and named apart, with the reason.
export function identifyNotice(job) {
  const j = job || {};
  const found = j.found || 0, missing = j.not_found || 0, errors = j.errors || 0;
  const why = j.why ? ` (${j.why})` : "";
  if (j.stopped_early) {
    return { kind: "warn", title: "Metadata not fetched",
      text: `The first ${j.done || errors} models couldn't be looked up${why}, so it stopped there. Nothing was marked as not on CivitAI. Try again later.` };
  }
  const text = `Found ${found}, not on CivitAI ${missing}` + (found && j.kept === false
    ? ". The titles and trigger words weren't kept: they go in a small file next to each model, and Settings → “Write Stability Matrix metadata” is off" : "");
  if (j.status === "cancelled") {
    return { kind: "info", title: "Stopped", text: `${j.done || 0} of ${j.total || 0} models looked up. ${text}. Fetch metadata goes on with the rest.` };
  }
  if (found && j.kept === false && !errors) return { kind: "warn", title: "Metadata found, but not kept", text: text + "." };
  if (!errors) return { kind: "success", title: "Metadata fetched", text };
  return { kind: "warn", title: found || missing ? "Metadata fetched, but not for every model" : "Metadata not fetched",
    text: `${text}. ${errors} couldn't be looked up${why}: they aren't marked as not found, so Fetch metadata tries them again.` };
}

// The same for Check for updates (the job from /updates) -> { kind, title, text }.
export function updatesNotice(job, labels = {}) {
  const j = job || {};
  const errors = j.errors || 0;
  if (j.status === "cancelled") {
    return { kind: "info", title: "Stopped", text: `${j.checked || 0} of ${j.total || 0} models checked. The Library shows the new versions found so far.` };
  }
  const where = Object.entries(j.updates_in || {}).map(([k, n]) => `${labels?.[k] || k} ${n}`).join(", ");
  const news = j.updates ? `${j.updates} of your models ha${j.updates === 1 ? "s" : "ve"} a newer version${where ? `: ${where}` : ""}.` : "";
  if (!errors) {
    if (news) return { kind: "success", title: "Updates checked", text: `${news} Updates only in the Library shows them.` };
    return j.models ? { kind: "success", title: "Updates checked", text: j.models === 1 ? "Your one model from CivitAI is up to date." : `All ${j.models} of your models from CivitAI are up to date.` }
      : { kind: "info", title: "Nothing to check", text: "None of your models are known to be on CivitAI. Fetch metadata looks that up." };
  }
  const why = j.error ? ` (${j.error})` : "";
  if (j.stopped_early || !j.checked) {
    return { kind: "warn", title: "Updates not checked",
      text: `CivitAI couldn't be asked about ${j.stopped_early ? `the first ${j.done || errors} models` : "any model"}${why}${j.stopped_early ? ", so it stopped there" : ""}. ` +
        "What the Library shows is from the last check that worked. Try again later." };
  }
  return { kind: "warn", title: "Updates checked, but not for every model",
    text: `${j.checked} checked. ${errors} couldn't be${why}: what the Library shows for those is from an earlier check.${news ? ` ${news}` : ""}` };
}

// "today", "yesterday", "12 days ago", "never"
// What the Gallery says about a model ({n, last, s, best}), for people. "" when it says nothing.
const strength = (v) => String(Math.round(v * 100) / 100);
export function inPictures(p, now = new Date()) {
  if (!p) return "";
  const day = (t) => { const d = new Date(t * 1000); return d.toLocaleDateString("en-GB", { day: "numeric", month: "long", ...(d.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }) }); };
  if (!p.n) return `In none of the pictures your Gallery counted${p.at ? ` on ${day(p.at)}` : ""}.`;
  const on = p.last ? `, last on ${day(p.last)}` : "";
  const at = [p.s != null ? `usually at ${strength(p.s)}` : "", p.best != null ? `your best rated at ${strength(p.best)}` : ""].filter(Boolean).join("; ");
  return `In ${p.n.toLocaleString("en")} of your pictures${on}.${at ? ` ${at[0].toUpperCase()}${at.slice(1)}.` : ""}`;
}

// How many of these models are in your pictures, as a sentence for before they are moved ("" when none is, or nothing is known)
export function someInPictures(entries) {
  const n = entries.filter((e) => e.pictures?.n).length;
  if (!n) return "";
  return entries.length === 1 ? inPictures(entries[0].pictures) : `${n} of them ${n === 1 ? "is" : "are"} in your Gallery's pictures.`;
}

export function ago(t, now = Date.now() / 1000) {
  if (!t) return "never";
  const d = Math.floor((now - t) / 86400);
  return d <= 0 ? "today" : d === 1 ? "yesterday" : `${d} days ago`;
}
