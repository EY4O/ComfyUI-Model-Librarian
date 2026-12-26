// "Get what's missing", the sheet itself: what you picked, typed and unticked stays yours, and only the workflow that asked is
// changed (js/lib/getmissing.js + workflow.js against a stand-in page and stand-in answers).
import { pathToFileURL, fileURLToPath } from "node:url";
const P = process.argv[2] || fileURLToPath(new URL("..", import.meta.url));
let fail = 0, active;
const ok = (c, m, got) => { console.log(`${c ? "PASS" : "FAIL"} ${m}${c || got === undefined ? "" : ` (${JSON.stringify(got)})`}`); if (!c) fail++; };
class Node {}
globalThis.Node = Node;
class El extends Node {
  constructor(t) { super(); Object.assign(this, { tagName: t.toUpperCase(), children: [], style: {}, attrs: {}, l: {}, parent: null, className: "", value: "", title: "", disabled: false, checked: false, classList: { add() {}, remove() {} } }); }
  append(...k) { for (const x of k) { x.parent = this; this.children.push(x); } }
  replaceChildren(...k) { this.children.forEach((c) => (c.parent = null)); this.children = []; this.append(...k); if (active && !active.isConnected) active = body; }
  setAttribute(k, v) { this.attrs[k] = v; }
  addEventListener(e, f) { this.l[e] = f; }
  get textContent() { return this.children.map((c) => c.textContent ?? String(c)).join(""); }
  get isConnected() { let e = this; while (e.parent) e = e.parent; return e === body; }
  closest() { return null; }
  remove() { if (this.parent) { this.parent.children = this.parent.children.filter((x) => x !== this); this.parent = null; } if (active && !active.isConnected) active = body; }
  focus() { if (this.isConnected && !this.disabled) active = this; }
  click() { return this.l.click?.({ target: this }); }
  querySelector(s) { return all(this).find((e) => (s.startsWith(".") ? e.className.split(" ").includes(s.slice(1)) : e.tagName === "INPUT" && !e.disabled)) ?? null; }
  querySelectorAll() { return []; }
}
const all = (e, out = []) => { if (e instanceof El) { out.push(e); e.children.forEach((c) => all(c, out)); } return out; };
const body = new El("body"), modal = new El("div");
active = body;
body.append(modal);
globalThis.document = { createElement: (t) => Object.assign(new El(t), t === "input" || t === "button" ? { placeholder: "", name: "", type: "" } : {}), createTextNode: (t) => Object.assign(new Node(), { textContent: String(t) }),
  querySelector: (s) => (s === ".smf-modal" ? modal : null), body, head: new El("head"), addEventListener() {}, createElementNS: (a, t) => new El(t), get activeElement() { return active; } };
globalThis.window = globalThis;
const at = (p) => import(pathToFileURL(P + "/js/lib/" + p).href);
const U = await at("util.js"), D = await at("downloads.js"), W = await at("workflow.js");

const wf = (...v) => ({ _nodes: v.map((x, i) => { const [value, emb] = [].concat(x); return { id: i + 1, type: "Loader", properties: emb ? { models: [emb] } : {}, widgets: [{ name: "n", value }] }; }) });
const app = { graph: null, canvas: {}, extensionManager: { toast: { add() {} } } };
let answer, folder = "loras", posts = [], jobs = [], unasked = {}, searches = 0, hold = null, plan = null, running = false;
// one file written in two ways is one item, as the server has it
const grouped = (items) => { const by = new Map(); for (const i of items) { const k = i.value.replace(/\\/g, "/").toLowerCase(); by.has(k) ? by.get(k).refs.push(...i.refs) : by.set(k, i); } return [...by.values()]; };
const answers = {
  "/scan": (b) => ({ items: grouped(b.refs.map((r) => ({ value: r.value, folder, embedded: r.embedded, status: r.value.startsWith("have") ? "present" : "missing", refs: [r.key], node_types: [r.node_type] }))), budget: 1, sm_mode: "none" }),
  "/resolve": async (b) => { searches++; if (hold) await hold; return { candidates: structuredClone(answer(b)), unasked }; },
  "/resolve-url": () => ({ candidate: { source: "civitai", confidence: "high", url: "https://civitai.com/api/download/models/9", filename: "pasted.safetensors", size: 5 } }),
  "/download-plan": async (b) => { if (plan) await plan; return { files: b.files.map((f) => ({ dest: f.rel, drive: "1", exists: false, running })), drives: { 1: { name: "E:", free: 1e10, waiting: 0 } } }; },
  "/download": (b) => { posts.push(b.url); const j = { id: "j" + (jobs.length + 1), rel: b.rel, folder: b.folder, status: "downloading", done: 0, total: 1 }; jobs.push(j); return { job: j }; },
  "/jobs": () => ({ jobs: jobs.map((j) => ({ ...j })) }),
};
U.setContext(app, { apiURL: (x) => x, fetchApi: async (p, o = {}) => { const d = await (answers[p.replace("/sm-fetcher", "")] || (() => ({ images: [] })))(o.body && JSON.parse(o.body)); return { ok: true, status: 200, json: async () => d }; } });
U.ctx.status = { sep: "/", config: { has_civitai_token: true }, sections: {} };
const wait = (ms = 20) => new Promise((r) => setTimeout(r, ms));
const sheet = () => modal.children.find((c) => c.className.includes("smf-hf-pop"));
const btn = (e, t) => all(e).find((x) => x.tagName === "BUTTON" && x.textContent.includes(t));
const inputs = (type) => all(sheet()).filter((x) => x.tagName === "INPUT" && (type === "link" ? x.placeholder.startsWith("https") : x.attrs.type === "checkbox" || x.type === "checkbox"));
const go = () => all(sheet()).find((x) => x.tagName === "BUTTON" && x.className.includes("primary"));
const names = (g) => g._nodes[0].widgets[0].value;
const press = async () => { await go().click(); await wait(); };
const open = async (graph) => { app.graph = graph; const r = new El("div"); modal.replaceChildren(r); W.mount(r); await wait(); const b = btn(r, "Get what's missing"); b.focus(); b.click(); await wait(); return r; };
const c = (o) => ({ source: "huggingface", confidence: "high", filename: "x.safetensors", url: "https://huggingface.co/a/1", size: 1000, ...o });
const A = "a".repeat(64), B = "b".repeat(64);

answer = () => [c({ confidence: "low", filename: "style_v1.safetensors", sha256: B, local: "style_v1.safetensors", local_sure: true })];
let g = wf("style_v2.safetensors");
await open(g);
ok(go().disabled && sheet().textContent.includes("You have style_v1.safetensors"), "another version that you have isn't used unasked", go().textContent);
const pick = all(sheet()).find((x) => x.tagName === "SELECT");
ok(!pick.textContent.includes("Download"), "...it can be used, not downloaded a second time");
pick.l.change({ target: { value: "use" } });
await press();
ok(names(g) === "style_v1.safetensors", "...and is, when you say so", names(g));

answer = () => [c({ filename: "mine.safetensors", sha256: A, local: "SDXL/mine.safetensors", local_sure: true })];
g = wf("SDXL/two.safetensors", "sdxl\\two.safetensors");
await open(g); await press();
ok(g._nodes.every((n) => n.widgets[0].value === "SDXL/mine.safetensors"), "one file written in two ways: both loaders change", g._nodes.map((n) => n.widgets[0].value));

folder = null; answer = () => [c({ filename: "cust.safetensors" })];
await open(wf("cust.safetensors"));
all(sheet()).find((x) => x.tagName === "SELECT").l.change({ target: { value: "loras" } }); await wait();
ok(go().textContent.startsWith("Download 1"), "choosing the folder keeps what was found", go().textContent);
sheet().click(); folder = "loras";

answer = () => [];
await open(wf("p1.safetensors", "p2.safetensors"));
for (const [i, x] of inputs("link").entries()) { x.value = `https://civitai.com/models/${i + 1}`; x.l.input?.({ target: x }); }
btn(sheet(), "Use link").click(); await wait();
ok(inputs("link").length === 1 && inputs("link")[0].value === "https://civitai.com/models/2", "a link used for one model leaves the other's box as it was", inputs("link").map((x) => x.value));
sheet().click();

unasked = { CivArchive: "no answer" };
answer = () => [c({ sha256: A, filename: "q.safetensors" }), c({ sha256: B, url: "https://huggingface.co/a/2", filename: "q.safetensors" })];
let r = await open(wf("q.safetensors")); sheet().click(); await wait();
all(r).filter((x) => String(x.attrs.name || x.name || "").startsWith("c-"))[1].l.change({}); await wait();
btn(r, "Get what's missing").click(); await wait(); posts = []; await press();
ok(posts[0] === "https://huggingface.co/a/2", "the match you picked is the one downloaded, also when a site couldn't be asked", posts);
unasked = {};

answer = (b) => (b.embedded?.url ? [c({ source: "workflow", url: b.embedded.url, filename: b.value, size: null })] : []);
const link = (x) => ["model.safetensors", { name: "model.safetensors", url: `https://huggingface.co/${x}/model.safetensors` }];
await open(wf(link("A"))); sheet().click(); await open(wf(link("B"))); posts = []; await press();
ok(posts[0] === "https://huggingface.co/B/model.safetensors", "another workflow with a link of its own for the same name gets its own file", posts);

answer = () => [c({ filename: "mine.safetensors", sha256: A, local: "mine.safetensors", local_sure: true })];
g = wf("need.safetensors"); let g2 = wf("have-other.safetensors");
await open(g); app.graph = g2; await W.scanOpen(); await press();
ok(names(g2) === "have-other.safetensors", "a workflow opened while the sheet is up isn't changed", names(g2));
answer = () => [c({ filename: "new.safetensors", sha256: A })]; g = wf("need2.safetensors");
await open(g); app.graph = g2; await W.scanOpen(); await press();
jobs.at(-1).status = "done"; await D.poll(); await wait();
ok(names(g2) === "have-other.safetensors", "...nor when the download arrives", names(g2));

answer = () => [c({ filename: "f.safetensors", sha256: A })];
r = await open(wf("f.safetensors")); sheet().click();
ok(active.textContent === "Get what's missing", "closing the sheet goes back to its button, though the search drew the tab again", active.tagName);
running = true; btn(r, "Get what's missing").click(); await wait();
ok(go().disabled && sheet().textContent.includes("Downloading now"), "a model that is downloading isn't counted again", go().textContent);
running = false; sheet().click();

answer = (b) => (b.value.startsWith("s1") ? [c({ filename: "s1.safetensors", sha256: A })] : []);
await open(wf("s1.safetensors", "s2.safetensors"));
let release; plan = new Promise((x) => (release = x));
Object.assign(inputs("link")[0], { value: "https://civitai.com/models/1" }); btn(sheet(), "Use link").click(); await wait();
const tick = inputs("tick")[0]; tick.checked = false; tick.l.change({}); release(); plan = null; await wait();
ok(go().textContent === "Download 1 (5 B)", "an untick while the drives are looked at stays", go().textContent);
sheet().click();

hold = new Promise((x) => (release = x)); searches = 0; answer = () => [];
await open(wf(...[1, 2, 3, 4, 5, 6].map((i) => `z${i}.safetensors`))); modal.replaceChildren(); release(); hold = null; await wait(40);
ok(searches === 3, "closing the window stops the search", searches);
console.log(fail ? `\nFAILED: ${fail}` : "\nALL PASSED");
process.exit(fail ? 1 : 0);
