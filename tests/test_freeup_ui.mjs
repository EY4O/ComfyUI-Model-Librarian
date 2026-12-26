// "Free up space" in the Storage tab: what is ticked to begin with and what it says (js/lib/freeup.js)
// a small stand-in page
class Node { constructor() { this.kids = []; this.on = {}; this.style = {}; } append(...k) { this.kids.push(...k); } addEventListener(n, f) { this.on[n] = f; } setAttribute() {} replaceChildren(...k) { this.kids = k; } focus() {}
  contains() { return false; } get textContent() { return this.kids.map((k) => k.textContent).join(""); } set textContent(v) { this.kids = [new Txt(v)]; } get isConnected() { return true; } }
class Txt extends Node { constructor(t) { super(); this.t = t; } get textContent() { return String(this.t); } set textContent(v) { this.t = v; } }
class El extends Node { constructor(t) { super(); this.tagName = t.toUpperCase(); this.disabled = this.checked = this.open = false; this.title = ""; } }
globalThis.Node = Node;
globalThis.document = { createElement: (t) => new El(t), createTextNode: (t) => new Txt(t), querySelector: () => null, body: new El("body") };
globalThis.confirm = () => true;
const F = await import("../js/lib/freeup.js");
let fail = 0;
const ok = (c, m, got) => { console.log(`${c ? "PASS" : "FAIL"} ${m}${c || got === undefined ? "" : ` (${JSON.stringify(got)})`}`); if (!c) fail++; };
const m = (id, more = {}) => ({ id, name: `${id}.safetensors`, rel: `a/${id}.safetensors`, section: "loras", size: 2 ** 30, in_workflows: false, linked: false, ...more });
const p = { bin: "Recycle Bin", leftovers: [{ path: "E:\\m\\x.smf-part", size: 100, age_days: 3.4, kind: "partial" }, { path: "E:\\m\\y.smf-part", size: 100, age_days: 3, kind: "partial", retryable: true },
  { path: "E:\\m\\z.crdownload", size: 100, age_days: 3, kind: "other", app: "Chrome / Edge" }, { path: "E:\\m\\t.safetensors", size: 5, age_days: 1, kind: "truncated" }],
copies: [m("c", { of: { rel: "k.safetensors", section: "loras" } }), m("cw", { in_workflows: true, of: { rel: "k.safetensors", section: "loras" } }), m("cl", { linked: true, of: { rel: "k.safetensors", section: "loras" } })],
old: [m("o", { version: "v1", newer: { version: "v2", name: "n" } })], unused: [m("u", { pictures: { n: 3 } })] };
const g = F.groupsOf(p), all = g.flatMap((x) => x.rows);
ok(all.filter((r) => r.tick).map((r) => r.name).join() === "x.smf-part,c.safetensors", "ticked to begin with: our own leftovers and copies that no workflow names; never a model you'd miss", all.filter((r) => r.tick).map((r) => r.name));
ok(/tray can go on/.test(all[1].notes[0]) && /Chrome/.test(all[2].notes[0]) && /doesn't load/.test(all[3].notes[0]), "leftovers say what they are", all.slice(0, 4).map((r) => r.notes[0]));
ok(all.find((r) => r.id === "cl").size === 0 && F.sizeOf(g[1].rows) === 2 * 2 ** 30, "a hard link frees nothing and isn't counted");
ok(all.find((r) => r.id === "o").notes[0] === "You have v2 (n); this is v1" && /3 of your pictures/.test(all.find((r) => r.id === "u").notes.join()), "an old version names the newer one; pictures are told");
const ask = F.askText(g[1].rows, "Recycle Bin");
ok(/^Move 3 files, 2.00 GB, to the Recycle Bin\?/.test(ask) && /Saved workflows name one of them, and/.test(ask) && /once you empty the Recycle Bin/.test(ask), "it asks with the number, the size, what breaks and when the space is free", ask);
ok(F.doneText({ ok: 2, bytes: 2 ** 30, results: [{ ok: true }] }, "trash") === "2 files, 1.00 GB, are in the trash. Empty it to free the space.", "done", F.doneText({ ok: 2, bytes: 2 ** 30 }, "trash"));
ok(/x was deleted without being kept/.test(F.doneText({ ok: 0, results: [{ name: "x", lost: true }] }, "Recycle Bin")) && /Nothing went/.test(F.doneText({ results: [] }, "trash")), "a file that wasn't kept is said, and nothing moved is nothing");
ok(!F.groupsOf({ ...p, leftovers: [{ ...p.leftovers[0], age_days: 0.4 }] })[0].rows[0].tick, "a download from today starts unticked: another ComfyUI may go on with it");
const ticked = (x) => F.groupsOf({ ...p, leftovers: [], copies: [m("c", { of: { rel: "k", section: "loras" }, ...x })] })[1].rows[0];
ok([{ last_used: 5 }, { used: true }, { needed_by: "enc.gguf" }, { rating: 5 }, { note: true }, { section: "embeddings", of: { rel: "k", section: "embeddings" } }, { of: { rel: "k", section: "checkpoints" } }].every((x) => !ticked(x).tick) && ticked({}).tick, "a copy that was used, starred or noted, an embedding, and a copy whose twin is another type start unticked");
ok(/in checkpoints, which the loaders for loras don't list/.test(ticked({ of: { rel: "k", section: "checkpoints" } }).notes[0]), "...and the other type is named");
ok(/Still in the model folder: x.png, which belonged to it/.test(F.doneText({ ok: 1, bytes: 1, results: [{ ok: true, beside: ["x.png"] }] }, "trash")), "a preview that stayed is said");

// ---- the section itself
const U = await import("../js/lib/util.js");
let plan = { ...p, id: "one", leftovers: [], copies: [m("a", { of: { rel: "k", section: "loras" } }), m("b", { of: { rel: "k", section: "loras" } })], old: [], unused: [m("u")], workflows: 1 };
let answer, looks = [], idle = { status: "idle" };
const posts = [];
U.setContext({}, { fetchApi: async (path, o) => {
  if (o?.method === "POST") posts.push(JSON.parse(o.body));
  const at = path.replace(/^.*\/freeup/, "/freeup");
  let d = at.startsWith("/freeup/job") ? (looks.length ? looks.shift() : idle) : at.startsWith("/freeup/bin") ? answer : plan;
  if (d === "fail") return { ok: false, status: 502, json: async () => ({ error: "HTTP 502" }) };
  return { ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(d)) };
} });
const every = (n, o = []) => { o.push(n); n.kids.forEach((k) => every(k, o)); return o; };
const root = F.section(), btn = (t) => every(root).find((n) => n.tagName === "BUTTON" && n.textContent.startsWith(t));
const box = (n) => every(every(root).find((x) => x.tagName === "LABEL" && x.textContent.startsWith(n))).find((x) => x.tagName === "INPUT");
const tick = (n, on) => { const x = box(n); x.checked = on; x.on.change({ target: x }); };
await btn("Look for space").on.click();
tick("b.saf", false); tick("u.saf", true);
answer = { status: "running", total: 2, done: 0, results: [] };
looks = ["fail", { status: "running", total: 2, done: 1, results: [] }, { status: "done", ok: 1, bytes: 5, results: [{ name: "a.safetensors", ok: true }, { name: "u.safetensors", ok: false, error: "in use" }] }];
plan = { ...plan, id: "two", copies: [plan.copies[1]] };
await btn("Move").on.click();
ok(posts[0].list === "one" && posts[0].ids.join() === "a,u", "what is ticked is sent with the list it was ticked in", posts[0]);
ok(/1 file, .*is in the Recycle Bin/.test(root.textContent) && /1 file stayed:u.safetensors — in use/.test(root.textContent), "one look at the job that fails isn't the end", root.textContent.slice(0, 400));
ok(!box("b.saf").checked && box("u.saf").checked, "what you ticked and unticked is kept in the next list");
answer = { status: "done", ok: 0, bytes: 0, results: [{ name: "u.safetensors", ok: false, lost: true, error: "Windows deleted it" }] };
await btn("Move").on.click();
ok(/u.safetensors was deleted without/.test(root.textContent) && !/stayed/.test(root.textContent), "a file that was lost isn't said to have stayed", root.textContent.slice(0, 400));
// ---- brought back from the bin
plan = { ...plan, id: "three", copies: [], unused: [] };
await btn("Refresh").on.click();
plan = { ...plan, id: "four", copies: [m("b", { of: { rel: "k", section: "loras" } })], unused: [m("u")] };
await btn("Refresh").on.click();
ok(!box("u.saf").checked && !box("b.saf").checked, "a file that went and came back isn't ticked again; one you unticked stays unticked");

// ---- used meanwhile
tick("b.saf", true); tick("u.saf", true);
plan = { ...plan, id: "five", unreadable: 2, copies: [m("b", { last_used: 5, of: { rel: "k", section: "loras" } })] };
await btn("Refresh").on.click();
ok(!box("b.saf").checked && box("u.saf").checked, "what was used since you ticked it isn't ticked any more; the rest is");
ok(/2 saved workflows or recipes couldn't be read/.test(root.textContent), "workflows that can't be read are told");

// ---- started again while files move
tick("u.saf", true);
answer = { status: "running", total: 1, done: 0, results: [] };
await btn("Move").on.click();
ok(!/Nothing went/.test(root.textContent) && !btn("Move").disabled, "a ComfyUI that was started again isn't taken for a finished run", root.textContent.slice(0, 300));

// ---- the page is loaded again while files move: the section isn't on the page yet when the job answers
let shown = false;
Object.defineProperty(Node.prototype, "isConnected", { get: () => shown, configurable: true });
looks = [{ status: "running", total: 1, done: 0, bin: "Recycle Bin", results: [] }, { status: "done", ok: 1, bytes: 5, results: [{ name: "z", ok: true }] }];
const again = F.section();
setTimeout(() => (shown = true), 100);
for (let i = 0; i < 40 && !/is in the Recycle Bin/.test(again.textContent); i++) await new Promise((r) => setTimeout(r, 100));
ok(/1 file, .*is in the Recycle Bin/.test(again.textContent), "a run that was going when the page was loaded is picked up", again.textContent.slice(0, 300));
process.exit(fail ? 1 : 0);
