// "Get what's missing" searches once and downloads nothing before you say so; it uses a file you have only when it is the
// very same one, not for its name alone.
// A download that failed goes on waiting for its Retry (js/lib/workflow.js): when the file arrives, only a loader that still
// names what it named then is changed, not one of another workflow with the same node number, nor one you changed since.
import { pathToFileURL, fileURLToPath } from "node:url";
const P = process.argv[2] || fileURLToPath(new URL("..", import.meta.url));
let fail = 0;
const ok = (cond, m) => { console.log((cond ? "PASS " : "FAIL ") + m); if (!cond) fail++; };
let jobs = [], n = 0;
class Node {} ; globalThis.Node = Node;
class El extends Node { constructor(t){super();this.tagName=t.toUpperCase();this.children=[];this.style={};this.attrs={};this.l={};this.classList={add(){},remove(){}};}
  append(...k){for(const x of k)this.children.push(x);} replaceChildren(...k){this.children=k;} setAttribute(k,v){this.attrs[k]=v;} addEventListener(e,f){this.l[e]=f;}
  get textContent(){return this.children.map(c=>c.textContent??String(c)).join("");} get isConnected(){return true;} closest(){return null;} remove(){ modal.children = modal.children.filter((x) => x !== this); } querySelector(){return null;} querySelectorAll(){return [];} }
globalThis.document = { createElement: t=>new El(t), createTextNode: t=>Object.assign(new Node(),{textContent:String(t)}), querySelector:()=>null, body:new El("body"), head:new El("head"), addEventListener(){}, createElementNS:(a,t)=>new El(t) };
globalThis.window = globalThis;
const U = await import(pathToFileURL(P + "/js/lib/util.js").href);
const D = await import(pathToFileURL(P + "/js/lib/downloads.js").href);
const W = await import(pathToFileURL(P + "/js/lib/workflow.js").href);
const wf = (v) => ({ _nodes: [{ id: 4, type: "CheckpointLoaderSimple", properties: {}, widgets: [{ name: "ckpt_name", value: v }] }] });
const A = wf("old-name.safetensors"), B = wf("my-other-model.safetensors");
let offer = {}, searches = 0;
const app = { graph: A, canvas: {} };
const api = { fetchApi: async (p, o={}) => { const u = p.replace("/sm-fetcher",""); const body = o.body && JSON.parse(o.body);
  let d = {};
  if (u === "/scan") d = { items: body.refs.map(r => ({ value: r.value, folder: "checkpoints", status: r.value.startsWith("old") ? "missing":"present", refs:[r.key], node_types:[r.node_type] })), budget: 1, sm_mode: "none" };
  if (u === "/resolve") searches++;
  if (u === "/download-plan") d = { files: body.files.map((f) => ({ dest: "E:/m/" + f.rel, drive: "1", exists: false })), drives: { 1: { name: "E:", free: 10 * 1024 ** 3, waiting: 0 } } };
  if (u === "/resolve") d = { candidates: [{ url:"https://x/y", filename:"new-name.safetensors", confidence:"high", source:"hf", ...offer }] };
  if (u === "/download") { const j = { id: "j"+(++n), rel: body.rel, folder: body.folder, status:"downloading", done:0,total:1 }; jobs=[j]; d={job:j}; }
  if (u === "/jobs") d = { jobs: jobs.map(j=>({...j})) };
  if (u.startsWith("/runs")) d = { images: [] };
  return { ok:true, status:200, json: async()=>d }; }, apiURL:x=>x };
U.setContext(app, api); U.ctx.status = { sep:"/", config:{}, sections:{} };
const modal = new El("div"); document.querySelector = (s) => (s === ".smf-modal" ? modal : null);
const root = new El("div"); 
const all = (e, out=[]) => { if (e instanceof El) { out.push(e); (e.children||[]).forEach(c=>all(c,out)); } return out; };
const btn = (t) => all(root).find(e => e.tagName==="BUTTON" && e.textContent.includes(t));
const press = async (t) => { const b = btn(t); if(!b) throw new Error("no button "+t); await (b.onclick||b.l.click)({}); await new Promise(r=>setTimeout(r,30)); };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const valueOf = (g) => g._nodes[0].widgets[0].value;
for (const [then, want, m] of [
  [() => {}, "new-name.safetensors", "after a failed download and a Retry that works, the workflow is pointed at the file"],
  [() => { A._nodes[0].widgets[0].value = "picked-by-hand.safetensors"; }, "picked-by-hand.safetensors", "a model picked by hand in the meantime stays"],
  [async () => { app.graph = B; await W.scanOpen(); }, "old-name.safetensors", "with another workflow open by then"],
]) {
  A._nodes[0].widgets[0].value = "old-name.safetensors"; app.graph = A; jobs = [];
  W.mount(new El("div")); root.children = []; W.mount(root); await wait(60);
  await press(btn("Find source") ? "Find source" : "Search again"); await press("Download");
  await D.poll();
  const id = jobs[0].id;
  jobs = [{ ...jobs[0], status: "error", error: "no net" }]; await D.poll();
  await then();
  jobs = [{ id: id + "r", was: [id], rel: "new-name.safetensors", folder: "checkpoints", status: "done" }]; await D.poll();
  await wait(30);
  ok(valueOf(A) === want, `${m} (${valueOf(A)})`);
}
ok(valueOf(B) === "my-other-model.safetensors", `the other workflow's loader with the same number is left alone (${valueOf(B)})`);
// ---- Get what's missing: one search, one sheet, and nothing before you say so
const text = (e) => e.textContent.replace(/\s+/g, " ");
const sheet = () => modal.children.find((c) => c instanceof El && String(c.className).includes("smf-hf-pop"));
const inSheet = (f) => all(sheet()).filter(f);
let nr = 0;
for (const [has, ticked, label, want, asked, m] of [
  [{ local: "mine.safetensors", local_sure: true }, true, "Use 1 you have", "mine.safetensors", 0, "the very file under another name: ticked, and used"],
  [{ local: "new-name.safetensors", local_sure: false }, false, "Nothing ticked", null, 0, "a file with only the same name: left to you"],
  [{ size: 3 * 1024 ** 3 }, true, "Download 1 (3.00 GB)", null, 1, "a file you don't have: ticked, with its size"],
  [{ size: 20 * 1024 ** 3 }, true, "Download 1 (20.00 GB)", "no room", 0, "too big for the drive: said, and the button is off"],
  [{ confidence: "medium" }, false, "Nothing ticked", null, 0, "only a similar name: not ticked"],
]) {
  offer = has; app.graph = A; const was = `old-${++nr}.safetensors`; A._nodes[0].widgets[0].value = was; jobs = []; modal.children = [root]; searches = 0;
  root.children = []; W.mount(root); await wait(60);
  const before = n;
  await press("Get what's missing"); await wait(30);
  const box = inSheet((e) => e.tagName === "INPUT")[0], go = inSheet((e) => e.tagName === "BUTTON" && String(e.className).includes("primary"))[0];
  ok(searches === 1 && n === before && ("checked" in box.attrs) === ticked && text(go) === label, `${m} (${text(go)})`);
  if (want === "no room") { ok(go.disabled && text(sheet()).includes("Not enough room on E:"), `...${text(sheet()).match(/Not enough[^.]*/)?.[0]}`); continue; }
  if (ticked) await go.l.click({});
  await wait(30);
  ok(valueOf(A) === (want || was) && n - before === asked && (!ticked || !sheet()), `...and the workflow names ${valueOf(A)} (${n - before} downloads)`);
}
offer = { local: "new-name.safetensors", local_sure: false };
A._nodes[0].widgets[0].value = "old-last.safetensors"; modal.children = [root]; root.children = []; W.mount(root); await wait(60);
await press("Get what's missing"); await wait(30);
const pick = inSheet((e) => e.tagName === "SELECT")[0];
pick.l.change({ target: { value: "use" } });
const go = inSheet((e) => e.tagName === "BUTTON" && String(e.className).includes("primary"))[0];
ok(text(go) === "Use 1 you have", `"Use the one you have" ticks it (${text(go)})`);
await go.l.click({}); await wait(30);
ok(valueOf(A) === "new-name.safetensors", "...and it is used");
console.log(fail ? `\nFAILED: ${fail}` : "\nALL PASSED");
process.exit(fail ? 1 : 0);
