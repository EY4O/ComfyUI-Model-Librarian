// Library filtering and sorting (js/lib/libview.js), without a browser.
import { pathToFileURL, fileURLToPath } from "node:url";
const PLUGIN = process.argv[2] || fileURLToPath(new URL("..", import.meta.url));
const V = await import(pathToFileURL(PLUGIN + "/js/lib/libview.js").href);
let fail = 0;
const eq = (a, b, m) => { const ok = JSON.stringify(a) === JSON.stringify(b); console.log((ok ? "PASS " : "FAIL ") + m + (ok ? "" : ` got ${JSON.stringify(a)}`)); if (!ok) fail++; };

const E = [
  { id: "a", name: "paper_cut.safetensors", title: "Paper Cut", rel: "Illustrious/paper_cut.safetensors", root_name: "Lora", family: "Illustrious", has_meta: true, model_id: 1,
    size: 200, mtime: 3, use_count: 42, last_used: 1000, notes: { rating: 5, note: "best at 0.7", tags: ["keeper"] }, trained_words: ["papercut"] },
  { id: "b", name: "clay.safetensors", title: null, rel: "Qwen/clay.safetensors", root_name: "Lora", family: "Qwen", has_meta: false, size: 900, mtime: 9,
    use_count: 3, last_used: 5000, hf: { repo: "lab/clay", tags: ["3d"] }, update: { id: 2 } },
  { id: "c", name: "mystery.safetensors", title: null, rel: "mystery.safetensors", root_name: "Lora", family: null, has_meta: false, size: 50, mtime: 1 },
  { id: "d", name: "aurora.safetensors", title: "Aurora", rel: "Illustrious/aurora.safetensors", root_name: "Lora", family: "Illustrious", has_meta: true, model_id: 2,
    size: 600, mtime: 5, use_count: 42, last_used: 900, notes: { rating: 3 } },
];
const ids = (l) => l.map((e) => e.id);
const f = (v, o) => ids(V.filterEntries(E, v, o));

eq(f({ folder: "Illustrious" }), ["a", "d"], "folder filter");
eq(f({ folder: "Lora/Qwen" }, { multiRoot: true }), ["b"], "folder filter with the root name when there are several roots");
eq(f({ family: "__unknown" }), ["c"], "unknown base model");
eq(f({ family: "Qwen" }), ["b"], "base model filter");
eq(f({ onlyMissing: true }), ["b", "c"], "missing info only");
eq(f({ onlyUpdates: true }), ["b"], "updates only");
eq(f({ onlyUnused: true }, { unused: new Set(["c"]) }), ["c"], "unused only");
eq(f({ source: "hf" }), ["b"], "source: HuggingFace");
eq(f({ source: "civitai" }), ["a", "d"], "source: CivitAI");
eq(f({ source: "none" }), ["c"], "source: unknown");
eq(f({ minRating: 4 }), ["a"], "minimum rating");
eq(f({ search: "keeper" }), ["a"], "search finds my tags");
eq(f({ search: "0.7" }), ["a"], "search finds my notes");
eq(f({ search: "3d" }), ["b"], "search finds HuggingFace tags");
eq(f({ search: "PAPERCUT" }), ["a"], "search finds trigger words, any case");

// ---- "Fits this workflow"
const F = await import(pathToFileURL(PLUGIN + "/js/lib/family.js").href);
const L = (id, family, section = "loras") => ({ id, name: `${id}.safetensors`, rel: `${id}.safetensors`, section, family });
const il = [{ name: "il.safetensors", family: "Illustrious" }], two = [{ name: "a", family: "Flux" }, { name: "b", family: "Wan" }];
const W = [L("a_pony", "Pony"), L("b_flux", "Flux"), L("c_none", null), L("d_il", "Illustrious"), L("e_xl", "SDXL"), L("f_wan", "Wan"), L("g_kontext", "Flux Kontext")];
const fit = (bases, list = W) => ids(V.sortEntries(V.filterEntries(list, {}, { bases }), "name", bases));
eq(fit(il), ["d_il", "a_pony", "e_xl"], "what is made for the workflow's own model first, then its relatives; an unknown one isn't shown");
eq(fit(two), ["b_flux", "f_wan", "g_kontext"], "a workflow with two models: what fits either");
eq(fit(null), ["a_pony", "b_flux", "c_none", "d_il", "e_xl", "f_wan", "g_kontext"], "without a workflow to go by, everything");
eq(fit([{ name: "c", family: "Chroma" }], [L("cn", "Flux", "controlnet"), L("lo", "Flux"), L("cn2", "Chroma", "controlnet")]), ["cn2", "lo"], "a Flux LoRA works on Chroma, a Flux ControlNet isn't known to");
eq([F.closeness(L("x", null), il), F.closeness(L("x", "Flux"), [{ name: "a", family: null }])], [null, null], "not known on one side: not known");
eq(F.misfit(L("x", "Flux"), il), "Made for Flux. This workflow's model is Illustrious, so it most likely does nothing.", "a LoRA for another model says so");
eq(F.misfit(L("x", "Pony"), two), "Made for Pony. This workflow's models are Flux and Wan, so it most likely does nothing.", "...with two models too");
const guess = (id, family) => ({ ...L(id, family), family_sure: false });
eq([F.closeness(guess("x", "Flux"), il), F.closeness(L("x", "Flux"), [{ ...il[0], family_sure: false }]), F.closeness(guess("x", "SDXL"), il), F.closeness(L("x", "Flux"), [...il, { name: "b", family: null }]), F.closeness(L("x", "SDXL"), [{ name: "k", family: "Kolors" }]),
  F.closeness(L("x", "Flux", "controlnet"), [{ name: "k", family: "Flux Kontext" }])], [null, null, 1, null, null, null], "a guess, on either side, never says that something doesn't fit");
eq(ids(V.filterEntries([...W, guess("h_guess", "Flux")], {}, { bases: il, maybe: true })), ["c_none", "h_guess"], "what might fit: the ones that can't be told, not the ones that certainly don't");
eq([F.misfit(L("x", "Pony"), il), F.misfit(guess("x", "Flux"), il), F.misfit(L("x", "Flux"), [...il, { name: "b", family: null }]), F.misfit(L("x", "Flux"), []), F.misfit(L("x", "Anima"), [{ name: "c", family: "Cosmos" }])], ["", "", "", "", ""],
  "nothing is said about a relative, a guess from the file's name, or when one of the workflow's models isn't known");
eq([F.listed([]), F.listed(["A"]), F.listed(["A", "B", "C"])], ["", "A", "A, B and C"], "names in a row");
eq([V.fitsOn(), V.setFits(true)], [false, undefined], "without a browser's storage it is off, and nothing breaks");

const s = (sort) => ids(V.sortEntries(E, sort));
eq(s("folder"), ["d", "a", "c", "b"], "folder order (by path)");
eq(s("name"), ["d", "b", "c", "a"], "name (title, else file name)");
eq(s("used"), ["d", "a", "b", "c"], "most used; ties by name");
eq(s("recent"), ["b", "a", "d", "c"], "recently used; never-used last");
eq(s("rating"), ["a", "d", "b", "c"], "my rating");
eq(s("size"), ["b", "d", "a", "c"], "size");
eq(s("newest"), ["b", "d", "a", "c"], "newest file");
eq(ids(E), ["a", "b", "c", "d"], "sorting doesn't change the input");

eq(V.stars(3), "★★★☆☆", "stars");
eq([V.ago(null), V.ago(1000, 1000 + 3600), V.ago(1000, 1000 + 86400 * 1.5), V.ago(1000, 1000 + 86400 * 12)], ["never", "today", "yesterday", "12 days ago"], "ago");
eq(V.sourceOf({ model_id: 1, hf: {} }), "civitai", "CivitAI wins when both are known");
eq([V.autoCheckOn({ check_updates: true }), V.autoCheckOn({ check_updates: false }), V.autoCheckOn({}), V.autoCheckOn(undefined), V.autoCheckOn({ check_updates: "true" })],
  [true, false, false, false, false], "the once-a-day CivitAI check runs only when it's ticked: not when the setting is missing or the settings aren't loaded");

// ---- what Fetch metadata and Check for updates say when they end: a failed lookup isn't "not on CivitAI"
const ok = (cond, m, extra = "") => { console.log((cond ? "PASS " : "FAIL ") + m + (cond ? "" : ` ${extra}`)); if (!cond) fail++; };
let n = V.identifyNotice({ status: "done", found: 12, not_found: 3, errors: 0, done: 15 });
eq(n, { kind: "success", title: "Metadata fetched", text: "Found 12, not on CivitAI 3" }, "Fetch metadata, every lookup answered: as before");
n = V.identifyNotice({ status: "done", found: 12, not_found: 3, errors: 40, done: 55, why: "too many requests for now (429): try again in a while" });
ok(n.kind === "warn" && n.text.includes("40 couldn't be looked up (too many requests for now (429)") && n.text.includes("Found 12, not on CivitAI 3")
  && n.text.includes("aren't marked as not found"), "Fetch metadata with 40 failed lookups: a warning with the count and the reason, apart from \"not on CivitAI\"", JSON.stringify(n));
n = V.identifyNotice({ status: "done", found: 0, not_found: 0, errors: 5, done: 5, total: 900, stopped_early: true, why: "the site couldn't be reached: is this PC online?" });
ok(n.kind === "warn" && n.title === "Metadata not fetched" && n.text.includes("first 5 models") && n.text.includes("is this PC online?") && n.text.includes("Nothing was marked"),
  "Fetch metadata offline: stopped after five, says why, and that nothing was marked as not found", JSON.stringify(n));
ok(V.identifyNotice({ found: 0, not_found: 0, errors: 3, done: 3 }).title === "Metadata not fetched" && V.identifyNotice(undefined).kind === "success",
  "nothing found and three failures isn't \"fetched\"; a job without numbers doesn't throw");
n = V.identifyNotice({ status: "done", found: 4, not_found: 1, errors: 0, done: 5, total: 5, kept: false });
ok(n.kind === "warn" && n.text.includes("weren't kept") && n.text.includes("Write Stability Matrix metadata"), "found with nowhere to keep it: the notice names the setting", JSON.stringify(n));
n = V.identifyNotice({ status: "cancelled", found: 4, not_found: 1, errors: 0, done: 5, total: 90, kept: true });
ok(n.title === "Stopped" && n.text.startsWith("5 of 90 models looked up. Found 4"), "Fetch metadata stopped by hand: what it found so far", JSON.stringify(n));
n = V.updatesNotice({ status: "done", errors: 0, checked: 50, done: 50, models: 40, updates: 0 });
ok(n.kind === "success" && n.text === "All 40 of your models from CivitAI are up to date.", "Check for updates, nothing new: said", JSON.stringify(n));
n = V.updatesNotice({ status: "done", errors: 0, models: 40, updates: 3, updates_in: { loras: 2, vae: 1 } }, { loras: "LoRAs" });
ok(n.text.startsWith("3 of your models have a newer version: LoRAs 2, vae 1."), "new versions: how many, and in which model types", JSON.stringify(n));
ok(V.updatesNotice(undefined).title === "Nothing to check" && V.updatesNotice({ status: "cancelled", checked: 3, total: 9 }).text.startsWith("3 of 9 models checked."), "nothing to check, and stopped by hand");
n = V.updatesNotice({ status: "done", errors: 40, checked: 10, done: 50, error: "the site has a problem at its end (503)" });
ok(n.kind === "warn" && n.text.includes("10 checked") && n.text.includes("40 couldn't be (the site has a problem at its end (503))"),
  "Check for updates with 40 models unchecked: the count and the reason", JSON.stringify(n));
n = V.updatesNotice({ status: "done", errors: 5, checked: 0, done: 5, total: 300, stopped_early: true, error: "no answer in time" });
ok(n.kind === "warn" && n.title === "Updates not checked" && n.text.includes("first 5 models (no answer in time), so it stopped there") && n.text.includes("last check that worked"),
  "Check for updates offline: not checked, with the reason", JSON.stringify(n));
// ---- your pictures with a model (the Gallery's counts)
const y = new Date("2026-12-26T12:00:00"), t = (s) => new Date(s).getTime() / 1000;
ok(V.inPictures({ n: 340, last: t("2026-12-12T12:00:00"), s: 0.7, best: 0.7 }, y) === "In 340 of your pictures, last on 12 December. Usually at 0.7; your best rated at 0.7.", "in your pictures: how many, when, at what strength", V.inPictures({ n: 340, last: t("2026-12-12T12:00:00"), s: 0.7, best: 0.7 }, y));
ok(V.inPictures({ n: 1200, last: t("2025-03-01T12:00:00"), s: null, best: null }, y) === "In 1,200 of your pictures, last on 1 March 2025.", "a checkpoint has no strengths; another year is said", V.inPictures({ n: 1200, last: t("2025-03-01T12:00:00") }, y));
ok(V.inPictures({ n: 2, last: null, s: null, best: 0.85 }, y) === "In 2 of your pictures. Your best rated at 0.85.", "what isn't known is left out");
ok(V.inPictures({ n: 0, at: t("2026-12-12T12:00:00") }, y) === "In none of the pictures your Gallery counted on 12 December." && V.inPictures({ n: 0 }) === "In none of the pictures your Gallery counted." && V.inPictures(undefined) === "", "in none, with the day it counted; and nothing at all without the Gallery's counts");
ok(V.someInPictures([{ pictures: { n: 3 } }, { pictures: { n: 0 } }, {}]) === "1 of them is in your Gallery's pictures." && V.someInPictures([{ pictures: { n: 0 } }, {}]) === "", "several models: how many of them are");
process.exit(fail ? 1 : 0);
