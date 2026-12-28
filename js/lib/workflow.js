// "Workflow" tab: scan the open graph, resolve + download missing models,
// repoint moved files and swap oversized UNets for GGUF quants.
import { call, ctx, h, clear, fmtSize, toast, pill, spinner, copy, asOneStep } from "./util.js";
import { startDownload, onJobsChange, waitingFor } from "./downloads.js";
import { openSheet, judge } from "./getmissing.js";
import { runTidy, ARRANGE } from "./tidyComfy.js";
import { splitWords, positivePrompts, wordStatus, addToPrompts } from "./triggers.js";
import { parseStrengths } from "./compare.js";
import { openComparison, loadInNewTab } from "./compareComfy.js";
import * as fast from "./fast.js";
import { undoVersion } from "./useversion.js";
import { showFitting } from "./libview.js";
import { inUse, off } from "./uselora.js";
import { changed } from "./graph.js";
import { misfit } from "./family.js";

const MODEL_RE = /\.(safetensors|ckpt|pt|pt2|pth|bin|gguf|sft|onnx)$/i;
// LoRA Manager nodes name LoRAs without an extension: a `loras` list widget
// ({name, strength, active}) or <lora:name:strength> text.
const LM_NODE_RE = /\(LoraManager\)$/;
// pool/randomizer/cycler pick LoRAs at run time, so their lists aren't fixed references
const LM_SKIP = new Set(["Lora Pool (LoraManager)", "Lora Randomizer (LoraManager)", "Lora Cycler (LoraManager)"]);
const LM_SYNTAX_RE = /<lora:([^:>]+):[^:>]+(?::[^:>]+)?>/gi;
const LM_EXT_RE = /\.(safetensors|ckpt|pt|bin)$/i;
const refMap = new Map(); // key -> {node, widget, path, graph}
export const topLevelModels = new Map(); // basename(lower) -> declared model entry
const pending = new Map(); // jobId -> {kind: "repoint"|"swap", keys, value}

const FOLDERS = [
  "checkpoints", "loras", "diffusion_models", "text_encoders", "vae", "clip_vision", "controlnet",
  "upscale_models", "embeddings", "style_models", "ipadapter", "model_patches", "audio_encoders",
  "latent_upscale_models", "hypernetworks", "gligen", "sams", "ultralytics", "vae_approx",
];

// scope "open": the workflow on the canvas; "saved": every saved workflow on disk
const state = { items: [], cands: {}, unasked: {}, open: {}, busy: false, root: null, swaps: {}, versionRuns: [], choice: {}, picked: {}, scope: "open", workflows: [], wfFilter: null, showWfs: true,
  compareKey: null, strengthText: "0, 0.4, 0.7, 1", runs: [] };
const saved = () => state.scope === "saved";
// What was found for a model is kept under its name, folder and the file or link its workflow names: two workflows can mean
// two files by one name. Worked out once: a folder you choose for it doesn't lose what was found.
const itemKey = (it) => (it.key ??= `${it.folder}|${it.value.toLowerCase()}|${String(it.embedded?.hash || it.embedded?.url || "").toLowerCase()}`);

// ---------------------------------------------------------------- graph walk
export const allGraphs = (root) => graphs(root);
function graphs(root) {
  const out = [root];
  const subs = root?.subgraphs ?? root?._subgraphs;
  if (subs?.values) for (const g of subs.values()) out.push(g);
  return out;
}

function visit(v, path, fn, depth = 0) {
  if (typeof v === "string") return fn(v, path);
  if (v && typeof v === "object" && depth < 3) {
    for (const [k, x] of Object.entries(v)) visit(x, [...path, k], fn, depth + 1);
  }
}

// -> LoRA names referenced by a LoRA Manager widget, or null if it isn't one
export function lmLoraNames(nodeType, widget, hasLorasWidget) {
  if (!LM_NODE_RE.test(nodeType || "") || LM_SKIP.has(nodeType)) return null;
  if (widget.name === "loras") {
    const v = Array.isArray(widget.value) ? widget.value : widget.value?.__value__;
    // LoRA Manager only loads (and validates) active entries
    return Array.isArray(v) ? v.filter((l) => l?.active && l.name).map((l) => String(l.name)) : [];
  }
  // nodes with a `loras` list keep a synced copy in their text widget; read the list only
  if (hasLorasWidget || typeof widget.value !== "string") return null;
  const names = [...widget.value.matchAll(LM_SYNTAX_RE)].map((m) => m[1].trim()).filter(Boolean);
  return names.length ? names : null; // otherwise scan it normally (e.g. ckpt_name)
}

export function collectRefs() {
  refMap.clear();
  const refs = [];
  const root = ctx.app.rootGraph ?? ctx.app.graph;
  if (!root) return refs;
  for (const g of graphs(root)) {
    const gid = g.id ?? "root";
    for (const node of g._nodes ?? g.nodes ?? []) {
      const emb = new Map();
      for (const m of node.properties?.models ?? []) {
        if (m?.name) emb.set(m.name.toLowerCase(), m);
      }
      const nodeType = node.type ?? node.comfyClass;
      const hasLoras = (node.widgets ?? []).some((w) => w.name === "loras");
      const lmEmb = new Map([...emb.values()].map((m) => [lmBase(m.name), m]));
      for (const w of node.widgets ?? []) {
        const lm = lmLoraNames(nodeType, w, hasLoras);
        if (lm) {
          lm.forEach((name, i) => {
            const key = `${gid}:${node.id}:${w.name}:lm${i}`;
            refMap.set(key, { node, widget: w, path: [], graph: g, lm: true });
            const base = lmBase(name);
            const e = lmEmb.get(base) ?? topLevelModels.get(base + ".safetensors") ?? null;
            refs.push({
              key, node_type: nodeType, widget: w.name, value: name, lm: true,
              embedded: e ? { url: e.url, directory: e.directory, hash: e.hash, hash_type: e.hash_type } : null,
            });
          });
          continue;
        }
        visit(w.value, [], (val, path) => {
          if (!MODEL_RE.test(val)) return;
          const key = `${gid}:${node.id}:${w.name}:${path.join(".")}`;
          refMap.set(key, { node, widget: w, path, graph: g });
          const base = val.split(/[\\/]/).pop().toLowerCase();
          const e = emb.get(val.toLowerCase()) ?? emb.get(base) ?? topLevelModels.get(base) ?? null;
          refs.push({
            key,
            node_type: node.type ?? node.comfyClass,
            widget: path.length ? `${w.name}.${path[path.length - 1]}` : w.name,
            value: val,
            embedded: e ? { url: e.url, directory: e.directory, hash: e.hash, hash_type: e.hash_type } : null,
          });
        });
      }
    }
  }
  return refs;
}

function refValue(key) {
  const r = refMap.get(key);
  return r ? r.path.reduce((o, p) => o?.[p], r.widget.value) : undefined;
}

// One file, however a loader writes it: SDXL/foo and SDXL\foo stand on one line of the list
const sameName = (a, b) => String(a || "").replace(/\\/g, "/").toLowerCase() === String(b || "").replace(/\\/g, "/").toLowerCase();

// A download that will change the workflow when it arrives. By then another workflow can be open, whose nodes have the
// same numbers, or another model can have been picked: only a loader that still names this model is changed.
const later = (job, kind, it, keys, value) => pending.set(job.id, { kind, keys, value, was: new Map(keys.map((k) => [k, it.value])) });

function setRefValue(key, value) {
  const r = refMap.get(key);
  if (!r || r.lm) return false; // never overwrite a LoRA Manager `loras` list
  const { node, widget, path } = r;
  if (!path.length) {
    const was = widget.value;
    widget.value = value;
    try { widget.callback?.(value, ctx.app.canvas, node); } catch {}
    changed(node, widget, value, was);
  } else {
    let o = widget.value;
    for (const p of path.slice(0, -1)) o = o[p];
    o[path[path.length - 1]] = value;
  }
  node.setDirtyCanvas?.(true, true);
  return true;
}

function swapToGGUF(key, ggufName) {
  const r = refMap.get(key);
  if (!r) return false;
  const old = r.node;
  const g = old.graph ?? r.graph;
  const LG = window.LiteGraph ?? globalThis.LiteGraph;
  if (!LG?.createNode) throw new Error("LiteGraph not available");
  const nn = LG.createNode("UnetLoaderGGUF");
  if (!nn) throw new Error("UnetLoaderGGUF node not found — install ComfyUI-GGUF");
  g.beforeChange?.();
  nn.pos = [old.pos[0], old.pos[1]];
  g.add(nn);
  const w = nn.widgets?.find((x) => x.name === "unet_name");
  if (w) w.value = ggufName;
  const linkIds = [...(old.outputs?.[0]?.links ?? [])];
  for (const id of linkIds) {
    const l = g.links?.get ? g.links.get(id) : g.links?.[id];
    if (!l) continue;
    if (l.target_id === -20 && g.outputNode) {
      // link to a subgraph output slot
      g.outputNode.slots?.[l.target_slot]?.connect?.(nn.outputs[0], nn);
      continue;
    }
    const tgt = g.getNodeById(l.target_id);
    if (tgt) nn.connect(0, tgt, l.target_slot);
  }
  g.remove(old);
  g.afterChange?.();
  ctx.app.canvas?.setDirty?.(true, true);
  return true;
}

// ---------------------------------------------------------------- jobs hook
onJobsChange((jobs, finished) => {
  let changed = false;
  for (const j of finished) {
    const p = waitingFor(pending, j);
    if (!p) continue;
    if (j.status !== "done") continue;
    p.keys = p.keys.filter((k) => p.was.get(k) !== undefined && sameName(refValue(k), p.was.get(k)));
    if (p.kind === "repoint") p.keys.forEach((k) => setRefValue(k, p.value));
    if (p.kind === "swap") {
      let n = 0;
      for (const k of p.keys) {
        try {
          if (refMap.get(k)?.node?.type === "UNETLoader" && swapToGGUF(k, p.value)) n++;
        } catch (e) {
          toast("warn", "Swap not applied", String(e.message || e), 8000);
        }
      }
      if (n) toast("success", "Swapped to GGUF", `${n} loader node(s) now use ${p.value}`, 5000);
    }
    changed = true;
  }
  if (finished.some((j) => j.status === "done") || changed) {
    setTimeout(() => state.root?.isConnected && scan(), 800); // (only while the Workflow tab is the one showing)
  }
});

// ---------------------------------------------------------------- actions
// A scan that comes back after you switched between "This workflow" and "All saved workflows" is dropped.
let scanSeq = 0;
export async function scan() {
  const seq = ++scanSeq, scope = state.scope;
  const stale = () => seq !== scanSeq || state.scope !== scope;
  if (saved()) {
    const [res, swaps] = await Promise.all([call("/workflows/health"), call("/workflows/version/runs").catch(() => ({ runs: [] }))]);
    if (stale()) return res.items;
    state.versionRuns = swaps.runs;
    state.items = res.items;
    state.workflows = res.workflows;
    state.smMode = res.sm_mode;
    if (state.wfFilter && !res.workflows.some((w) => w.file === state.wfFilter)) state.wfFilter = null;
    render();
    return res.items;
  }
  const res = await call("/scan", { method: "POST", body: { refs: collectRefs() } });
  if (stale()) return res.items;
  const open = (ctx.app.rootGraph ?? ctx.app.graph)?.id;
  if (open !== state.pickedIn) { // what you picked was for the workflow that was open then
    for (const k of Object.keys(state.picked)) if (state.picked[k]) for (const m of ["cands", "choice", "picked", "unasked"]) delete state[m][k];
    state.pickedIn = open;
  }
  state.items = res.items;
  state.budget = res.budget;
  state.smMode = res.sm_mode;
  state.fast = res.fast || null; // the fast drive, when one is set (an item's `fast` says where it stands: fast.js)
  fast.setJob(res.fast?.job);
  render();
  loadRuns();
  return res.items;
}

// The open workflow's models, whichever view the tab is showing (the check when a workflow loads).
export async function scanOpen() {
  if (!saved()) return scan();
  return (await call("/scan", { method: "POST", body: { refs: collectRefs() } })).items;
}

// The open workflow's loaders of one file, for another version of it (useversion.js): {uses: [{key, was, exact}], byHand: how
// many a LoRA Manager list names, which only its own window changes}. exact: named with its folder, so it is surely this file.
const FOLDER = { unet: "diffusion_models", clip: "text_encoders", unet_gguf: "diffusion_models", clip_gguf: "text_encoders" };
export async function openUses(section, rel) {
  const res = await call("/scan", { method: "POST", body: { refs: collectRefs().filter((r) => !/Note/.test(r.node_type || "")) } });
  const out = { uses: [], byHand: 0 }, base = rel.split(/[\\/]/).pop();
  for (const it of res.items) {
    const folder = it.found_folder || it.folder;
    if ((FOLDER[folder] || folder) !== section || !["present", "elsewhere"].includes(it.status)) continue;
    const found = it.found_as || it.value;
    if (it.lm ? !sameName(String(found).replace(LM_EXT_RE, ""), rel.replace(LM_EXT_RE, "")) : !sameName(found, rel)) continue;
    if (it.lm) out.byHand += it.refs.length;
    else if (sameName(it.value, rel) || sameName(it.value, base)) out.uses.push(...it.refs.map((key) => ({ key, was: it.value, exact: sameName(it.value, rel) })));
  }
  return out;
}

// The models (not the LoRAs) of the open workflow that are on, with what they are made for: [{ name, family: null when not
// known, family_sure }]. One without a known folder counts as not known when
// its node gives a model (MODEL, WANVIDEOMODEL), not when it is a pose detector or an upscaler.
function basesOf(items) {
  const root = ctx.app.rootGraph ?? ctx.app.graph, on = new Set(root ? inUse(graphs(root)) : []);
  const used = (key) => { const r = refMap.get(key); return !!r && !off(r.node) && !/Note/.test(r.node.type || "") && on.has(r.graph); };
  const gives = (key) => refMap.get(key).node.outputs?.some((o) => /(^|[^_])MODEL$/.test(String(o.type)));
  const model = (folder, refs) => (folder ? ["checkpoints", "diffusion_models"].includes(FOLDER[folder] || folder) : refs.some(gives));
  return items.filter((it) => { const refs = it.refs.filter(used); return refs.length && model(it.found_folder || it.folder, refs); })
    .map((it) => ({ name: it.value, family: (it.status !== "missing" && it.family) || null, family_sure: it.family_sure === true }));
}
export async function openBases() {
  const refs = collectRefs().filter((r) => !r.lm && !/Note/.test(r.node_type || ""));
  return refs.length ? basesOf((await call("/scan", { method: "POST", body: { refs } })).items) : [];
}

// The file as this loader lists it, or null when it doesn't offer it. A widget without a list takes any name.
function offered(key, value) {
  const { node, widget, path } = refMap.get(key) || {};
  let list = path?.length ? null : widget?.options?.values;
  try { if (typeof list === "function") list = list(widget, node); } catch { list = null; }
  return Array.isArray(list) ? list.find((x) => sameName(x, value)) ?? null : value;
}

// -> how many loaders now name `value`; one step for Ctrl+Z. The old file's download link leaves the node with it.
export function putInOpen(uses, value) {
  let n = 0;
  asOneStep(() => {
    for (const { key: k, was } of uses) {
      if (!sameName(refValue(k), was)) continue; // (another workflow, or another model picked meanwhile)
      const own = offered(k, value);
      if (own == null || !setRefValue(k, own)) continue;
      n++;
      const props = refMap.get(k).node.properties;
      const base = (s) => String(s).split(/[\\/]/).pop().toLowerCase();
      if (Array.isArray(props?.models)) props.models = props.models.filter((m) => !m?.name || base(m.name) !== base(was));
    }
  });
  ctx.app.canvas?.setDirty?.(true, true);
  return n;
}

// ---------------------------------------------------------------- last run
// The images this workflow's recent runs made (from ComfyUI's run history, matched by the workflow's id),
// each with Save as recipe.
let runsSeq = 0;
async function loadRuns() {
  const id = (ctx.app.rootGraph ?? ctx.app.graph)?.id;
  const seq = ++runsSeq;
  let runs = [];
  if (id && !saved()) {
    try {
      runs = (await call(`/runs/images?${new URLSearchParams({ workflow_id: String(id), limit: "8" })}`)).images;
    } catch {}
  }
  if (seq !== runsSeq) return; // a newer look-up is on its way
  const key = (list) => (list || []).map((im) => `${im.type}/${im.subfolder}/${im.filename}`).join("|");
  const changed = state.runsFor !== id || key(runs) !== key(state.runs);
  state.runs = runs;
  state.runsFor = id;
  if (changed) render(); // not on every run: re-rendering loses what you're typing in the tab
}

let runsHooked = false;
function hookRuns() { // a run that finishes while the tab is open shows up
  if (runsHooked || !ctx.api?.addEventListener) return;
  runsHooked = true;
  ctx.api.addEventListener("execution_success", () => { if (state.root?.isConnected && !saved()) setTimeout(loadRuns, 300); });
}

function runsStrip() {
  if (!state.runs?.length || state.runsFor !== (ctx.app.rootGraph ?? ctx.app.graph)?.id) return null; // another workflow's
  const view = (im) => ctx.api.apiURL(`/view?${new URLSearchParams({ filename: im.filename, subfolder: im.subfolder || "", type: im.type || "output", preview: "webp;60" })}`);
  return h("div.smf-trig",
    h("div.smf-trig-head", h("b", "Last run"), " ", h("span.smf-dim.small", "Save what made an image as a recipe: its prompt, settings, models and workflow")),
    h("div.smf-runs", state.runs.map((im) => h("div.smf-run", { title: im.filename },
      h("img", { src: view(im), loading: "lazy", alt: "" }),
      h("button.smf-btn.small", { onclick: () => window.ModelLibrarian.openOutput(im) }, "Save as recipe")))));
}

function setScope(scope) {
  if (state.scope === scope) return;
  Object.assign(state, { scope, items: [], cands: {}, unasked: {}, open: {}, swaps: {}, choice: {}, picked: {}, wfFilter: null });
  clear(state.root, h("div.smf-empty", spinner(), scope === "saved" ? " Checking every saved workflow…" : " Scanning workflow…"));
  scan().catch((e) => clear(state.root, h("div.smf-empty.err", "Scan failed: " + e.message)));
}

// Opens a saved workflow in ComfyUI (as itself, so saving writes back to the same file).
async function openSaved(w) {
  try {
    const res = await ctx.api.fetchApi(`/userdata/${encodeURIComponent(w.path)}`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const wfObj = ctx.app.extensionManager?.workflow?.getWorkflowByPath?.(w.path);
    const file = w.path.split("/").pop();
    await loadInNewTab(ctx.app, () => ctx.app.loadGraphData(data, true, true, wfObj || file), file.replace(/\.json$/i, ""));
    document.querySelector(".smf-close")?.click();
  } catch (e) {
    toast("error", "Couldn't open the workflow", e.message);
  }
}

// Saved workflows are fixed on disk: a moved model is repointed when exactly one
// file with its name exists (each changed file is backed up first).
async function fixSaved() {
  try {
    const r = await call("/workflows/scan", { method: "POST", body: { apply: true } });
    toast(r.fixes ? "success" : "info", "Saved workflows", r.fixes
      ? `${r.fixes} reference(s) repointed in ${r.fixed_files} workflow(s). Backups: ${r.backup_dir}`
      : "Nothing could be repointed automatically (names that match several files are left alone).", 8000);
  } catch (e) {
    toast("error", "Fix failed", e.message);
  }
  scan();
}

// The sources a search couldn't ask ({site: why} from /resolve) in one sentence, "" when all answered.
// A site that didn't answer is not "no source found": the panel has to say which of the two it was.
export function unaskedText(unasked) {
  const sites = Object.entries(unasked && typeof unasked === "object" ? unasked : {});
  if (!sites.length) return "";
  const names = sites.map(([s]) => s);
  const list = names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}` : names[0];
  const whys = [...new Set(sites.map(([, w]) => String(w || "")).filter(Boolean))];
  return `${list} couldn't be asked` + (whys.length === 1 ? ` (${whys[0]})` : whys.length ? ` (${sites.map(([s, w]) => `${s}: ${w}`).join("; ")})` : "") + ".";
}

async function resolve(it, unfold = true) {
  const k = itemKey(it);
  state.unasked[k] = "";
  state.picked[k] = false;
  state.cands[k] = "loading";
  if (unfold) state.open[k] = true;
  render();
  try {
    const { candidates, unasked } = await call("/resolve", {
      method: "POST",
      body: { value: it.search_name || it.value, folder: it.folder, embedded: it.embedded },
    });
    state.cands[k] = candidates;
    state.unasked[k] = unaskedText(unasked);
    state.choice[k] = candidates.length ? 0 : -1;
    // (the sheet's search opens only what has to be looked at)
    if (!candidates.length || !judge(it, candidates, candidates[0]).exact) state.open[k] = true;
  } catch (e) {
    state.cands[k] = { error: e.message };
  }
  render();
}

// Path in ComfyUI's own format (Windows lists use backslashes) so repointed widgets validate
function relFor(it, cand) {
  if (saved() && !it.lm) return it.value; // saved workflows name this file; keep its name so they work unchanged
  if (it.lm) {
    // LoRA Manager resolves by name, so save under exactly the name the node asks for
    const ext = (cand.filename || "").match(LM_EXT_RE)?.[0] || ".safetensors";
    return it.value.replace(/\\/g, "/") + ext;
  }
  const sep = ctx.status?.sep || "/";
  const parts = it.value.split(/[\\/]/);
  const want = parts.pop();
  const name = cand.filename && cand.filename.toLowerCase() !== want.toLowerCase() ? cand.filename : want;
  return [...parts, name].join(sep);
}

async function download(it, cand, quiet = false) {
  const folder = it.folder || cand.folder;
  if (!folder) {
    toast("warn", "Pick a folder", "Choose which model folder this file belongs in first.");
    return;
  }
  const rel = relFor(it, cand);
  try {
    const job = await startDownload({
      url: cand.url, folder, rel, sha256: cand.sha256, size: cand.size, source: cand.source,
      page_url: cand.page_url, title: cand.title, meta: cand.meta,
    });
    if (!saved() && !it.lm && rel !== it.value) later(job, "repoint", it, it.refs, rel);
    if (!quiet) toast("info", "Download queued", rel, 2500); // (the sheet says it once for all of them)
    return true;
  } catch (e) {
    toast("error", "Download failed", e.message, 8000);
  }
  return false;
}

// The file behind a pasted link, or null (and why is said)
async function fromLink(it, url) {
  url = (url || "").trim();
  if (!/^https:\/\//.test(url)) return void toast("warn", "Invalid URL", "Paste an https:// download link.");
  let cand;
  try {
    // CivitAI model pages / HuggingFace file pages -> the real file, with SHA256 + metadata
    ({ candidate: cand } = await call("/resolve-url", { method: "POST", body: { url } }));
  } catch (e) {
    return void toast("error", "Can't use that link", e.message, 8000);
  }
  if (cand.source === "manual") cand.filename = (it.search_name || it.value).split(/[\\/]/).pop();
  return cand;
}

async function manualUrl(it, url) {
  const cand = await fromLink(it, url);
  if (cand) await download(it, cand);
}

// One search for all of them, then one sheet to download from (getmissing.js)
function getMissing() {
  return openSheet({
    items: () => visibleItems().filter((i) => i.status === "missing"),
    cands: (it) => state.cands[itemKey(it)],
    choice: (it) => state.choice[itemKey(it)],
    picked: (it) => !!state.picked[itemKey(it)],
    unasked: (it) => state.unasked[itemKey(it)] || "",
    resolve: (it) => resolve(it, false),
    link: async (it, url) => {
      const cand = await fromLink(it, url);
      if (!cand) return false;
      const k = itemKey(it);
      Object.assign(state.cands, { [k]: [cand] });
      state.choice[k] = 0;
      state.picked[k] = true;
      state.unasked[k] = "";
      render();
      return true;
    },
    rel: relFor,
    download: (it, c) => download(it, c, true),
    use: (it, name) => it.refs.filter((r) => sameName(refValue(r), it.value) && setRefValue(r, name)).length, // (another workflow can be open by now)
    back: () => state.root?.querySelector?.(".smf-getmissing"),
    done: () => scan().catch(() => {}),
    folders: FOLDERS,
    open: !saved(),
  });
}

function fixMoved() {
  let n = 0;
  for (const it of state.items.filter((i) => i.status === "elsewhere")) {
    it.refs.forEach((k) => setRefValue(k, it.found_as) && n++);
  }
  toast("success", "Paths fixed", `${n} widget(s) repointed`, 3000);
  scan();
}

// ---------------------------------------------------------------- share
// Each model's download link + SHA256 goes into its loader node as ComfyUI's own
// properties.models (what its missing-models dialog reads), so whoever opens the
// workflow can fetch the exact files, with or without this extension. LoRA
// Manager LoRAs are stored the same way on their LoRA Manager node.
const lmBase = (name) => String(name).split(/[\\/]/).pop().replace(LM_EXT_RE, "").toLowerCase();
const modelEntry = (name, r) => ({ name, url: noKey(r.url), directory: r.folder, ...(r.sha256 ? { hash: r.sha256, hash_type: "sha256" } : {}) });

// A CivitAI download link can carry the account's API key (?token=…). These links are given to
// other people, so the key never goes into one, and one that an older version (before 1.30.5)
// embedded is taken out whenever Share writes the links again.
export function noKey(url) {
  if (typeof url !== "string" || !/token/i.test(url)) return url;
  try {
    const u = new URL(url);
    if (!/^(www\.)?civitai\.(com|green|red)$/i.test(u.hostname) || !u.search) return url;
    const parts = u.search.slice(1).split("&").filter(Boolean);
    const kept = parts.filter((p) => decodeURIComponent(p.split("=")[0]).trim().toLowerCase() !== "token");
    if (kept.length === parts.length) return url;
    u.search = kept.length ? `?${kept.join("&")}` : "";
    return u.href;
  } catch {
    return url;
  }
}

// -> how many of the links stored under `holder.models` had a key removed
function dropKeys(holder) {
  if (!Array.isArray(holder?.models)) return 0;
  let n = 0;
  holder.models = holder.models.map((m) => {
    if (!m || noKey(m.url) === m.url) return m;
    n++;
    return { ...m, url: noKey(m.url) };
  });
  return n;
}

function addModels(props, entries) {
  const fresh = new Map(entries.map((e) => [e.name, e])); // one entry per file
  props.models = [...(props.models || []).filter((m) => !fresh.has(m?.name)), ...fresh.values()];
}

function workflowTitle() {
  const w = ctx.app.extensionManager?.workflow?.activeWorkflow;
  return (w?.filename || w?.path || "workflow").split(/[\\/]/).pop().replace(/\.json$/i, "");
}

function shareItems() {
  return state.items.filter((i) => ["present", "elsewhere"].includes(i.status) && i.how !== "node-provided");
}

function embedLive(rows) {
  const byKey = new Map(rows.filter((r) => r.url).map((r) => [`${r.folder}|${r.value.toLowerCase()}`, r]));
  const perNode = new Map();
  for (const it of shareItems()) {
    const r = byKey.get(`${it.lm ? "loras" : it.folder}|${it.value.toLowerCase()}`);
    if (!r) continue;
    for (const key of it.refs) {
      const node = refMap.get(key)?.node;
      if (!node) continue;
      if (!perNode.has(node)) perNode.set(node, []);
      perNode.get(node).push(modelEntry(it.lm ? r.file || it.value : it.value, r));
    }
  }
  for (const [node, entries] of perNode) {
    node.properties ??= {};
    addModels(node.properties, entries);
  }
  let cleaned = 0; // links an older version embedded with an API key in them, on any node
  const root = ctx.app.rootGraph ?? ctx.app.graph;
  for (const g of root ? graphs(root) : []) {
    for (const node of g._nodes ?? g.nodes ?? []) cleaned += dropKeys(node?.properties);
  }
  if (perNode.size || cleaned) {
    ctx.app.graph?.change?.();
    ctx.app.extensionManager?.workflow?.activeWorkflow?.changeTracker?.checkState?.();
    ctx.app.canvas?.setDirty?.(true, true);
  }
  return perNode.size;
}

// The same links written into a saved copy (subgraphs included), leaving the open workflow as it is.
export function embedInJson(wf, rows) {
  const byValue = new Map(rows.filter((r) => r.url && !r.lm).map((r) => [r.value.toLowerCase(), r]));
  const byLora = new Map(rows.filter((r) => r.url && r.lm).map((r) => [lmBase(r.value), r]));
  let nodes = 0;
  const strings = (v, out, depth = 0) => {
    if (typeof v === "string") out.push(v);
    else if (v && typeof v === "object" && depth < 3) Object.values(v).forEach((x) => strings(x, out, depth + 1));
    return out;
  };
  const graphsOf = [wf, ...(wf.definitions?.subgraphs || [])];
  for (const g of graphsOf) {
    dropKeys(g); // the workflow's own list of models, and each node's, never leave with an API key in a link
    for (const n of g.nodes || []) {
      dropKeys(n?.properties);
      if (!n || String(n.type || "").includes("Note")) continue;
      // (ComfyUI writes a node's values twice: in order, and by name)
      const vals = [n.widgets_values, n.widgets_values_named].flatMap((v) => (Array.isArray(v) ? v : Object.values(v || {})));
      const entries = [];
      if (LM_NODE_RE.test(n.type || "") && !LM_SKIP.has(n.type)) {
        const names = [];
        for (const v of vals) {
          const list = Array.isArray(v) ? v : v?.__value__;
          if (Array.isArray(list)) list.forEach((l) => l?.name && l.active !== false && names.push(l.name));
          else if (typeof v === "string") for (const m of v.matchAll(LM_SYNTAX_RE)) names.push(m[1].trim());
        }
        for (const name of names) {
          const r = byLora.get(lmBase(name));
          if (r) entries.push(modelEntry(r.file || name, r));
        }
      }
      for (const sv of strings(vals, [])) {
        const r = MODEL_RE.test(sv) && byValue.get(sv.toLowerCase());
        if (r) entries.push(modelEntry(sv, r));
      }
      if (!entries.length) continue;
      n.properties ??= {};
      addModels(n.properties, entries);
      nodes++;
    }
  }
  return nodes;
}

function saveFile(name, text, type = "application/json") {
  const a = h("a", { href: URL.createObjectURL(new Blob([text], { type })), download: name });
  document.body.append(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

function shareRow(r) {
  const removed = r.removed ? pill(`removed from ${r.removed.where}`, "bad", r.removed.what === "version" ? "This version isn't listed any more" : "The model isn't listed any more") : null;
  const src = r.url
    ? h("a.smf-link", { href: r.page_url || r.url, target: "_blank", rel: "noopener", title: r.url }, (r.source === "civarchive" ? "copy via CivArchive" : r.source || "link") + " ↗")
    : h("span.smf-dim.small", r.note || "no known source");
  return h("tr",
    h("td.small", h("b", r.file || r.value), r.title ? h("div.smf-dim", r.title + (r.base ? ` · ${r.base}` : "")) : null),
    h("td.small.smf-dim", r.folder || ""),
    h("td.small", r.size ? fmtSize(r.size) : ""),
    h("td.small", src, " ", removed, r.archive_url && !r.url ? h("a.smf-link", { href: r.archive_url, target: "_blank", rel: "noopener" }, " CivArchive ↗") : null));
}

async function shareDialog() {
  const items = shareItems();
  if (!items.length) return toast("info", "Nothing to share", "No installed models in this workflow.");
  const close = () => box.remove();
  const body = h("div", h("div.smf-empty", spinner(), " Looking up download links…"));
  const box = h("div.smf-hf-pop", { onclick: (ev) => ev.target === box && close() },
    h("div.smf-hf-card.smf-share-card",
      h("div.smf-row", h("b", "Share this workflow with its models"), h("span.smf-spacer"),
        h("button.smf-btn.small.ghost", { onclick: close, title: "Close" }, "×")),
      body));
  (state.root.closest(".smf-modal") || state.root).append(box); // survives the tab re-rendering
  const title = workflowTitle();
  let res;
  try {
    res = await call("/workflows/sources", { method: "POST", body: { title, items: items.map((i) => ({ value: i.value, folder: i.folder, lm: !!i.lm })) } });
  } catch (e) {
    return clear(body, h("div.err", e.message));
  }
  const rows = res.sources;
  const linked = rows.filter((r) => r.url).length;
  clear(body,
    h("div.smf-dim.small", `${linked} of ${rows.length} models have a download link. Links go into each loader node, where ComfyUI's own missing-models dialog and Model Librarian both offer them.`,
      linked < rows.length ? " Library → Fetch metadata finds links for models from CivitAI." : ""),
    h("table.smf-table", h("tr", h("th", "Model"), h("th", "Folder"), h("th", "Size"), h("th", "Source")), rows.map(shareRow)),
    h("div.smf-toolbar",
      h("button.smf-btn", { disabled: !linked, title: "Store the links in the open workflow (save it afterwards)",
        onclick: () => {
          const n = embedLive(rows);
          toast(n ? "success" : "info", "Model links embedded", n ? `${linked} model(s) in ${n} node(s) · save the workflow to keep them` : "No nodes to update", 7000);
        } }, "Embed in this workflow"),
      h("button.smf-btn", { disabled: !linked, title: "Download a copy of this workflow with the links; the open one isn't changed",
        onclick: () => {
          const wf = JSON.parse(JSON.stringify((ctx.app.rootGraph ?? ctx.app.graph).serialize()));
          const n = embedInJson(wf, rows);
          saveFile(`${title} (with model links).json`, JSON.stringify(wf, null, 2));
          toast("success", "Saved a copy", `${n} node(s) carry model links`, 5000);
        } }, "Save a copy with links"),
      h("button.smf-btn.primary", { onclick: () => copy(res.markdown, "Model list copied") }, "Copy model list")));
}

async function findSwap(it) {
  const k = itemKey(it);
  state.swaps[k] = "loading";
  render();
  try {
    state.swaps[k] = await call("/vram", {
      method: "POST",
      body: { value: it.found_as || it.value, size: it.size, node_type: it.node_types[0], node_types: it.node_types },
    });
  } catch (e) {
    state.swaps[k] = { error: e.message };
  }
  render();
}

async function downloadSwap(it, opt) {
  // fp8 loads in the same node: download next to the original and repoint.
  // GGUF UNets swap to Unet Loader (GGUF); GGUF text encoders are download-only.
  const folder = opt.kind === "fp8" ? (it.found_folder || it.folder || "diffusion_models")
    : it.big_kind === "text_encoder" ? "text_encoders" : "diffusion_models";
  try {
    const job = await startDownload({
      url: opt.url, folder, rel: opt.filename, sha256: opt.sha256, size: opt.size,
      source: "huggingface", page_url: opt.page_url, title: `${opt.repo}/${opt.path}`,
    });
    if (opt.action === "repoint") {
      const sep = ctx.status?.sep || "/";
      later(job, "repoint", it, it.refs.filter((k) => !refMap.get(k)?.lm), opt.filename.split("/").join(sep));
    } else if (opt.action === "swap") {
      const swappable = it.refs.filter((k) => refMap.get(k)?.node?.type === "UNETLoader");
      if (swappable.length) later(job, "swap", it, swappable, opt.filename);
    }
    toast("info", `${opt.quant} download queued`, `${opt.filename} (${fmtSize(opt.size)})` +
      (opt.action === "download" ? " — load it with CLIPLoader (GGUF)" : ""), 4000);
  } catch (e) {
    toast("error", "Download failed", e.message, 8000);
  }
}

// ---------------------------------------------------------------- render
export function mount(root) {
  state.root = root;
  fast.attach(render, () => (saved() ? null : scan()));
  hookRuns();
  clear(root, h("div.smf-empty", spinner(), saved() ? " Checking every saved workflow…" : " Scanning workflow…"));
  scan().catch((e) => clear(root, h("div.smf-empty.err", "Scan failed: " + e.message)));
}

function statusPill(it) {
  if (it.status === "missing") return pill("Missing", "bad");
  if (it.status === "elsewhere") return pill("Moved", "warn", `Found as ${it.found_as}`);
  if (it.status === "invalid") return pill("Invalid", "bad", it.error);
  return pill("OK", "ok");
}

function candRow(it, c, i) {
  const k = itemKey(it);
  const selected = (state.choice[k] ?? 0) === i;
  return h("label.smf-cand" + (selected ? ".sel" : ""),
    h("input", { type: "radio", name: "c-" + k, checked: selected, onchange: () => { state.choice[k] = i; state.picked[k] = true; render(); } }),
    h("div.smf-cand-main",
      h("div",
        pill(c.source === "civarchive" ? `CivArchive · ${c.via}` : c.source === "template" ? "ComfyUI template" : c.source, "src",
          c.source === "civarchive" ? "A copy CivArchive knows about (CivitAI doesn't have this file)" : c.source === "template" ? `Official link, listed in ${(c.title || "").match(/\((ComfyUI's .* template)\)/)?.[1] || "a ComfyUI workflow template"}` : ""), " ",
        pill(c.confidence, c.confidence === "high" ? "ok" : c.confidence === "medium" ? "warn" : "bad"), " ",
        h("b", c.filename || "?"), " ",
        c.size ? h("span.smf-dim", fmtSize(c.size)) : null,
        c.local ? c.local_sure ? pill("already downloaded", "ok", "You have this file as " + c.local)
          : pill("same name here", "warn", `You have a file with this name (${c.local}). It isn't known to be the same one`) : null,
        c.gated ? pill("gated", "warn", "Needs a HuggingFace token + accepted license") : null,
        c.link_only ? pill("opens in browser", "warn", "Not a host Model Librarian downloads from: open it, then paste the direct link below") : c.sha256 ? pill("sha256", "dim", "Download will be verified") : null),
      c.title ? h("div.smf-dim.small", c.title) : null),
    c.page_url ? h("a.smf-link", { href: c.page_url, target: "_blank", rel: "noopener" }, "page ↗") : null
  );
}

function itemRow(it) {
  const k = itemKey(it);
  const cands = state.cands[k];
  const open = state.open[k];
  const dest = it.dest ? h("span.smf-dim.small", { title: it.dest },
    it.shared ? pill("shared folder", "ok", "Your shared models folder (Stability Matrix or Comfy Desktop)") : pill("this install only", "warn", "This ComfyUI's own models folder, not the shared one"),
    " ", it.dest) : null;

  const folderSel = h("select.smf-select", {
    onchange: (e) => { it.folder = e.target.value || null; state.cands[k] = undefined; render(); },
    title: `Detected by: ${it.how}`,
  }, h("option", { value: "" }, "— choose folder —"),
  FOLDERS.concat(it.folder && !FOLDERS.includes(it.folder) ? [it.folder] : []).map((f) => h("option", { value: f, selected: f === it.folder }, f)));

  const actions = [];
  if (it.status === "missing") {
    actions.push(h("button.smf-btn", { onclick: () => resolve(it), disabled: cands === "loading" }, Array.isArray(cands) ? "Search again" : "Find source"));
    if (Array.isArray(cands) && cands.length) {
      const c = cands[state.choice[k] ?? 0];
      // LoRA Manager refs live inside its `loras` list widget, so they can't be repointed
      if (c?.local && !it.lm && saved()) {
        actions.push(h("span.smf-dim.small", { title: c.local }, c.local_sure ? "You have it as " : "You have a file with that name: ", h("b", c.local.split(/[\\/]/).pop()), " — open the workflow to use it"));
      } else if (c?.local && !it.lm) {
        actions.push(h("button.smf-btn.primary", {
          title: (c.local_sure ? "Point this workflow at the copy you already have: " : "Point this workflow at the file with that name (it isn't known to be the same one): ") + c.local,
          onclick: () => { it.refs.forEach((r) => setRefValue(r, c.local)); toast("success", "Using local file", c.local, 3000); scan(); },
        }, "Use local file"));
      }
      if (c?.local && !it.lm && c.local_sure) {
        // nothing to download
      } else if (c?.link_only) {
        actions.push(h("a.smf-btn", { href: c.url, target: "_blank", rel: "noopener" }, `Open on ${c.via} ↗`));
      } else if (c) actions.push(h("button.smf-btn" + (c.local && !it.lm && !saved() ? "" : ".primary"), { onclick: () => download(it, c) }, "Download"));
    }
  }
  if (it.status === "elsewhere") {
    actions.push(saved()
      ? h("button.smf-btn", { onclick: fixSaved, title: "Repoint every saved workflow that uses it (backed up first)" }, "Repoint")
      : h("button.smf-btn", { onclick: () => { it.refs.forEach((r) => setRefValue(r, it.found_as)); scan(); } }, "Repoint"));
  }
  if (it.too_big && !saved()) {
    actions.push(h("button.smf-btn.warn", { onclick: () => findSwap(it) }, "Find smaller version"));
  }

  let body = null;
  if (open && it.status === "missing") {
    let list;
    if (cands === "loading") list = h("div.smf-dim", spinner(), ` Searching registry, ComfyUI-Manager list, HuggingFace and CivitAI${ctx.status?.config?.use_civarchive === false ? "" : " (then CivArchive)"}…`);
    else if (cands?.error) list = h("div.err", cands.error);
    else if (Array.isArray(cands) && !cands.length) {
      list = state.unasked[k]
        ? h("div.smf-warnline", `The search isn't complete: ${state.unasked[k]} Nothing was found elsewhere. Search again later, or paste a direct link below (CivitAI / HuggingFace).`)
        : h("div.smf-dim", "No source found automatically. Paste a direct link below (CivitAI / HuggingFace).");
    } else if (Array.isArray(cands)) {
      list = [cands.map((c, i) => candRow(it, c, i)),
        state.unasked[k] ? h("div.smf-dim.small", `${state.unasked[k]} There may be more sources: search again later.`) : null];
    }
    const urlIn = h("input.smf-input", { placeholder: "…or paste a download URL (https://)", style: { flex: 1 } });
    body = h("div.smf-item-body", list,
      h("div.smf-row", urlIn, h("button.smf-btn", { onclick: () => manualUrl(it, urlIn.value) }, "Download URL")));
  }
  const sw = state.swaps[k];
  let swapBody = null;
  if (it.too_big && !saved()) {
    const gb = (b) => (b / 1024 ** 3).toFixed(1) + " GB";
    const head = h("div.smf-warnline", it.big_kind === "text_encoder"
      ? `⚠ ${gb(it.size)} text encoder — over half your ${gb(state.budget)} VRAM budget; an fp8 or GGUF version frees a lot of VRAM/RAM.`
      : `⚠ ${gb(it.size)} model > ${gb(state.budget)} VRAM budget — it will spill into system RAM (slow).`);
    let inner = null;
    if (sw === "loading") inner = h("div.smf-dim", spinner(), " Looking for fp8 and GGUF versions…");
    else if (sw?.error) inner = h("div.err", sw.error);
    else if (sw?.options) {
      if (!sw.options.length) inner = h("div.smf-dim", "No fp8 or GGUF version found on HuggingFace for this model.");
      else {
        const label = (o) => o.action === "repoint" ? "Download & use"
          : o.action === "swap" && it.node_types.includes("UNETLoader") && ctx.status?.gguf_installed ? "Download & swap" : "Download";
        inner = h("div",
          sw.note ? h("div.smf-dim.small", sw.note) : null,
          !ctx.status?.gguf_installed && sw.options.some((o) => o.kind === "gguf")
            ? h("div.smf-warnline", "ComfyUI-GGUF isn't installed — install it via ComfyUI-Manager to load .gguf files (fp8 works without it).") : null,
          h("table.smf-table",
            h("tr", h("th", "Quant"), h("th", "File"), h("th", "Size"), h("th", "")),
            sw.options.slice(0, 12).map((o) => h("tr" + (o.recommended ? ".rec" : ""),
              h("td", pill(o.quant, o.fits ? "ok" : "bad"), o.recommended ? pill("best fit", "ok") : null),
              h("td.small", o.filename, h("div.smf-dim", o.repo)),
              h("td", fmtSize(o.size)),
              h("td", h("button.smf-btn.small" + (o.recommended ? ".primary" : ""), { onclick: () => downloadSwap(it, o) },
                label(o)))))));
      }
    }
    swapBody = h("div.smf-item-body", head, inner);
  }

  return h("div.smf-item." + it.status,
    h("div.smf-item-head",
      statusPill(it),
      h("div.smf-item-title",
        h("b", { title: it.value, onclick: () => copy(it.value, "Filename copied"), style: { cursor: "copy" } }, it.value),
        it.lm ? h("span", " ", pill("LoRA Manager", "src", "Referenced by name from a LoRA Manager node")) : null,
        it.fast && !saved() ? h("span", " ", fast.rowPill(it)) : null,
        h("div.smf-dim.small",
          `${it.refs.length} ref${it.refs.length > 1 ? "s" : ""} · ${it.node_types.join(", ")}`,
          it.size ? ` · ${fmtSize(it.size)}` : "",
          it.status === "elsewhere" ? ` · found as ${it.found_as}` : ""),
        saved() && it.workflows ? usedIn(it) : null,
        it.hint ? h("div.smf-warnline.small", it.hint) : null),
      it.status === "missing" && !it.lm ? folderSel : h("span.smf-dim.small", it.found_folder || it.folder || ""),
      h("div.smf-actions", actions)),
    it.status === "missing" ? h("div.smf-item-sub", dest) : null,
    body, swapBody);
}

const wfName = (file) => file.split("/").pop().replace(/\.json$/i, "");
const wfByFile = (file) => state.workflows.find((w) => w.file === file);

function usedIn(it) {
  const list = it.workflows;
  const shown = list.slice(0, 4);
  return h("div.smf-dim.small", "Used in ",
    shown.map((f, i) => [i ? ", " : "", h("a.smf-link", { href: "#", title: f, onclick: (e) => { e.preventDefault(); state.wfFilter = f; render(); } }, wfName(f))]),
    list.length > shown.length ? ` and ${list.length - shown.length} more` : "");
}

function visibleItems() {
  return saved() && state.wfFilter ? state.items.filter((i) => i.workflows?.includes(state.wfFilter)) : state.items;
}

// Workflows that were given another version of a model (useversion.js): the last few, each can be taken back
function versionChanges() {
  if (!state.versionRuns.length) return null;
  const file = (p) => String(p || "").split(/[\\/]/).pop();
  return h("details.smf-swaps", h("summary", `Changed to another version (${state.versionRuns.length})`), state.versionRuns.map((r) => h("div.smf-row",
    h("span", `${r.files.length} workflow${r.files.length === 1 ? "" : "s"}: ${file(r.old)} → ${file(r.new)}`),
    h("span.smf-dim.small", r.at ? new Date(r.at * 1000).toLocaleString() : ""), h("span.smf-spacer"),
    h("button.smf-btn.small", { title: "Puts the workflows back as they were. One you saved since then keeps your changes", onclick: async (ev) => {
      ev.target.disabled = true;
      try { await undoVersion(r.id, r.files); } catch (err) { toast("error", "Not taken back", err.message, 9000); }
      scan();
    } }, "Undo"))));
}

function workflowList() {
  const bad = state.workflows.filter((w) => w.missing || w.moved || w.error);
  const head = h("div.smf-row",
    h("b", `${state.workflows.length} saved workflow${state.workflows.length === 1 ? "" : "s"}`), " ",
    bad.length ? pill(`${bad.length} need attention`, "warn") : pill("all have their models", "ok"),
    h("span.smf-spacer"),
    state.workflows.length ? h("button.smf-btn.small.ghost", { onclick: () => { state.showWfs = !state.showWfs; render(); } }, state.showWfs ? "Hide list" : "Show list") : null);
  if (!state.showWfs) return h("div.smf-wflist", head);
  const row = (w) => h("div.smf-wfrow" + (state.wfFilter === w.file ? ".sel" : ""),
    h("a.smf-link", { href: "#", title: w.file, onclick: (e) => { e.preventDefault(); state.wfFilter = state.wfFilter === w.file ? null : w.file; render(); } }, wfName(w.file)),
    h("span.smf-dim.small", w.path.replace(/^workflows\//, "").replace(/[^/]+$/, "")),
    h("span.smf-spacer"),
    w.error ? pill("unreadable", "bad", w.error)
      : [w.missing ? pill(`${w.missing} missing`, "bad") : null, " ", w.moved ? pill(`${w.moved} moved`, "warn") : null,
        !w.missing && !w.moved ? pill(w.models ? `${w.models} models OK` : "no models", "ok") : null],
    w.user === "default" && !w.error ? h("button.smf-btn.small.ghost", { onclick: () => openSaved(w), title: "Open it in ComfyUI" }, "Open") : null);
  return h("div.smf-wflist", head, h("div.smf-wfrows", (bad.length ? bad : state.workflows).slice(0, 200).map(row)),
    bad.length && bad.length < state.workflows.length ? h("div.smf-dim.small", `${state.workflows.length - bad.length} more workflow(s) have everything they need.`) : null);
}

// ---------------------------------------------------------------- trigger words
// The LoRAs in the open workflow with their trigger words: the ones missing from the positive prompt are
// highlighted and can be added (in front of the prompt, one Ctrl+Z step).
function openPrompts() {
  const root = ctx.app.rootGraph ?? ctx.app.graph;
  return root ? graphs(root).flatMap((g) => positivePrompts(g)) : [];
}

export function setText(source, value) {
  source.widget.value = value;
  try { source.widget.callback?.(value, ctx.app.canvas, source.node); } catch {}
  source.node.setDirtyCanvas?.(true, true);
}

function addTriggers(words) {
  const prompts = openPrompts();
  const n = asOneStep(() => addToPrompts(words, prompts, setText));
  if (!n) return toast("info", "Trigger words", "They're already in the prompt.", 2500);
  toast("success", "Trigger words added", `${words.join(", ")} · in ${n} prompt${n === 1 ? "" : "s"} · Ctrl+Z takes them out`, 4000);
  render();
}

// The LoRAs you have in the open workflow: trigger words (missing ones highlighted, click to add) and
// Compare strengths (a new workflow with everything after the LoRA copied once per strength).
const loraName = (it) => String(it.found_as || it.value).split(/[\\/]/).pop().replace(/\.(safetensors|ckpt|pt|bin)$/i, "");

async function compareStrengths(it) {
  const strengths = parseStrengths(state.strengthText);
  if (!strengths.length) return toast("warn", "Compare strengths", "Type the strengths to compare, like 0, 0.4, 0.7, 1.", 4000);
  try {
    const { output } = await ctx.app.graphToPrompt();
    state.compareKey = null;
    await openComparison(ctx.app, toast, output, it.found_as || it.value, strengths, `${loraName(it)} strengths`);
  } catch (e) {
    toast("error", "Compare strengths", String(e.message || e), 6000);
  }
}

function loraPanel() {
  const loras = state.items.filter((it) => it.folder === "loras" && (it.status === "present" || it.status === "elsewhere"));
  if (!loras.length) return null;
  const prompts = openPrompts(), bases = basesOf(state.items);
  const rows = loras.map((it) => {
    const wrong = misfit({ ...it, section: "loras" }, bases);
    const key = itemKey(it);
    const status = wordStatus(splitWords(it.trained_words), prompts);
    const missing = status.filter((s) => !s.present).map((s) => s.word);
    const editing = state.compareKey === key;
    return h("div.smf-trig-item",
      h("div.smf-trig-row",
        h("span.smf-trig-name", { title: it.found_as || it.value }, loraName(it)),
        h("span.smf-trig-words", status.length ? status.map((s) => h("span.smf-chip" + (s.present ? ".dim" : ".upd"),
          { title: s.present ? "In the prompt" : prompts.length ? "Not in the prompt: click to add it" : "",
            onclick: !s.present && prompts.length ? () => addTriggers([s.word]) : null }, (s.present ? "✓ " : "") + s.word))
          : h("span.smf-dim.small", "no trigger words")),
        missing.length > 1 && prompts.length ? h("button.smf-btn.small", { onclick: () => addTriggers(missing) }, "Add all") : null,
        status.length ? h("button.smf-btn.small.ghost", { title: "Copy the trigger words", onclick: () => copy(status.map((s) => s.word).join(", "), "Trigger words copied") }, "Copy") : null,
        h("button.smf-btn.small" + (editing ? ".primary" : ""), {
          title: "Opens a new workflow with everything after this LoRA copied once per strength: same prompt and seed, side by side (yours isn't changed)",
          onclick: () => { state.compareKey = editing ? null : key; render(); },
        }, "Compare strengths…")),
      wrong ? h("div.smf-warnline.small", wrong) : null,
      editing ? h("div.smf-trig-row.smf-compare",
        h("span.smf-dim.small", "Strengths"),
        h("input.smf-input", { value: state.strengthText, style: { width: "160px" }, oninput: (e) => (state.strengthText = e.target.value),
          onkeydown: (e) => { if (e.key === "Enter") compareStrengths(it); } }),
        h("button.smf-btn.small.primary", { onclick: () => compareStrengths(it) }, "Build comparison"),
        h("span.smf-dim.small", "0 is without the LoRA. Each strength renders the whole rest of the workflow.")) : null);
  });
  const where = prompts.length
    ? "Positive prompt: " + [...new Set(prompts.map((p) => p.sources[0].node.title || p.sources[0].node.type))].join(", ")
    : "No positive prompt found (a sampler's positive input traced back to a text box): copy trigger words instead.";
  return h("div.smf-trig", h("div.smf-trig-head", h("b", "LoRAs"), " ", h("span.smf-dim.small", where), " ",
    bases.some((b) => b.family) ? h("button.smf-btn.small.ghost", { title: "Opens the Library with the LoRAs made for this workflow's model", onclick: () => { showFitting(); ctx.open?.("library"); } }, "LoRAs that fit…") : null), rows);
}

// The Arrange options for the open workflow (the same as the canvas's right-click menu)
function arrangeMenu() {
  const opts = ARRANGE.filter(Boolean);
  return h("select.smf-select", {
    title: "Arrange the open workflow's nodes (also in the canvas's right-click menu, for a selection too)",
    onchange: (e) => {
      const a = opts[Number(e.target.value)];
      e.target.selectedIndex = 0;
      if (!a) return;
      document.querySelector(".smf-close")?.click(); // the canvas (and Rebuild's preview) must be in view
      runTidy(ctx.app, toast, a.opts);
    },
  }, h("option", { value: "", disabled: true, selected: true }, "Arrange…"), opts.map((a, i) => h("option", { value: String(i), title: a.hint }, a.label)));
}

export function render() {
  const root = state.root;
  if (!root?.isConnected) return; // the tab isn't the one showing (or the window is closed): nothing to draw
  const items = visibleItems();
  const missing = items.filter((i) => i.status === "missing");
  const moved = items.filter((i) => i.status === "elsewhere");
  const big = saved() ? [] : items.filter((i) => i.too_big);
  const scopeBar = h("div.smf-row.smf-scope",
    h("button.smf-tab" + (saved() ? "" : ".sel"), { onclick: () => setScope("open") }, "This workflow"),
    h("button.smf-tab" + (saved() ? ".sel" : ""), { onclick: () => setScope("saved"), title: "Check every saved workflow and subgraph blueprint for missing models" }, "All saved workflows"));
  const filterNote = saved() && state.wfFilter
    ? h("div.smf-row", "Showing models used by ", h("b", wfName(state.wfFilter)), " ",
      h("button.smf-btn.small.ghost", { onclick: () => { state.wfFilter = null; render(); } }, "Show all"),
      wfByFile(state.wfFilter)?.user === "default" ? h("button.smf-btn.small", { onclick: () => openSaved(wfByFile(state.wfFilter)) }, "Open it") : null)
    : null;
  const toolbar = h("div.smf-toolbar",
    h("div.smf-summary",
      pill(`${items.length} models`, "dim"), " ",
      missing.length ? pill(`${missing.length} missing`, "bad") : pill("nothing missing", "ok"), " ",
      moved.length ? pill(`${moved.length} moved`, "warn") : null, " ",
      big.length ? pill(`${big.length} too big for VRAM`, "warn") : null),
    h("div.smf-actions",
      h("button.smf-btn", { onclick: () => scan() }, saved() ? "Check again" : "Rescan"),
      !saved() ? arrangeMenu() : null,
      missing.length ? h("button.smf-btn.primary.smf-getmissing", { onclick: getMissing, title: "Searches for all of them, then shows what it found with sizes and free space. Nothing is downloaded before you say so" }, "Get what's missing") : null,
      moved.length ? h("button.smf-btn", { onclick: saved() ? fixSaved : fixMoved, title: saved() ? "Repoint saved workflows on disk (backed up first)" : "" }, "Fix moved paths") : null,
      !saved() ? fast.workflowButton(items, state.fast) : null,
      !saved() && shareItems().length
        ? h("button.smf-btn", { onclick: shareDialog, title: "Download links for every model: embed them in the workflow, save a copy with them, or copy the list to post" }, "Share…")
        : null));
  const smNote = state.smMode === "none"
    ? h("div.smf-warnline", "No shared models folder found (Stability Matrix or Comfy Desktop) — downloads go to ComfyUI's own models folder. You can set one in Settings.")
    : null;
  // the saved view lists only what needs attention; installed models would be thousands of rows
  const shownItems = saved() ? items.filter((i) => i.status !== "present") : items;
  const list = shownItems.length
    ? shownItems.map(itemRow)
    : h("div.smf-empty", saved()
      ? (state.workflows.length ? "Every saved workflow has the models it needs." : "No saved workflows found in ComfyUI's user folder.")
      : "This workflow doesn't reference any model files.");
  clear(root, scopeBar, saved() ? [workflowList(), versionChanges()] : null, filterNote, toolbar, saved() || !state.fast ? null : [fast.mark(), fast.workflowProgress()], smNote, saved() ? null : runsStrip(), saved() ? null : loraPanel(), h("div.smf-list", list));
}
