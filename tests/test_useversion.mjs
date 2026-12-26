// "Use the new version in my workflows": what the window says and which workflows it leaves alone (js/lib/useversion.js)
globalThis.document ??= { createElement: () => ({}), querySelector: () => null, addEventListener() {}, head: { append() {} } };
globalThis.window ??= globalThis;
globalThis.Node ??= class {};
const V = await import("../js/lib/useversion.js");
let fail = 0;
const ok = (c, m, got) => { console.log(`${c ? "PASS" : "FAIL"} ${m}${c || got === undefined ? "" : ` (${got})`}`); if (!c) fail++; };

const open = V.openPaths({ openWorkflows: [{ path: "workflows\\Sub\\A.json" }, null], activeWorkflow: { path: "workflows/b.json" } });
const rows = V.rowsOf({ files: [{ file: "default/workflows/sub/a.json", user: "default", path: "workflows/sub/a.json", places: 1 }, { file: "bob/workflows/c.json", user: "bob", path: "workflows/c.json", places: 2 }] }, open);
ok(rows[0].open && !rows[1].open && rows[0].name === "sub/a" && rows[1].name === "c (bob)", "one open in a tab is marked; other users' are named", JSON.stringify(rows));
ok(V.openPaths(undefined).size === 0 && V.rowsOf(undefined, new Set()).length === 0, "without ComfyUI's list of tabs nothing breaks");

const e = (id, v, more = {}) => ({ id, section: "loras", model_id: 5, version_id: v, base_label: "SDXL", name: `${id}.safetensors`, ...more });
const all = [e("a", 1), e("b", 2), e("copy", 2), e("flux", 3, { base_label: "Flux" }), e("x", 9, { model_id: 6 }), e("q", 4, { name: "q.gguf" }), e("ck", 7, { section: "checkpoints" })];
ok(V.siblings(all[1], all).map((x) => x.id).join() === "a", "other versions: the same model, base model and kind of file, not a copy", V.siblings(all[1], all).map((x) => x.id).join());
ok(V.siblings({ id: "z", section: "loras" }, all).length === 0, "a model without a CivitAI page has none");

ok(V.doneText({ changed: ["a"] }, 0, "Pony/ink_v2.safetensors") === "1 saved workflow now loads ink_v2.safetensors.", "one", V.doneText({ changed: ["a"] }, 0, "ink_v2.safetensors"));
ok(V.doneText({ changed: ["a", "b"] }, 1, "n.st") === "2 saved workflows and the open workflow now load n.st." && V.doneText({ changed: [] }, 2, "n.st") === "The open workflow now loads n.st.", "several, and the open one");
ok(V.doneText({ changed: [] }, 0, "n.st") === "Nothing was changed.", "nothing");
ok(V.undoText({ restored: ["a", "b"], kept: [{ why: "it was saved again since" }] }) === "2 workflows are as before. 1 workflow left as it is: it was saved again since.", "taken back, with one kept", V.undoText({ restored: ["a", "b"], kept: [{ why: "it was saved again since" }] }));
const { ctx } = await import("../js/lib/util.js");
ctx.app = { extensionManager: { workflow: { openWorkflows: [{ path: "workflows/sub/A.json" }] } } };
let told = "";
try { await V.undoVersion("x", ["default/workflows/sub/a.json", "bob/workflows/b.json"]); } catch (e) { told = e.message; }
ok(/^Close a first/.test(told), "one open in a tab is closed before the change is taken back", told);
ok(V.siblings(e("a", 1, { section: "embeddings" }), all.map((x) => ({ ...x, section: "embeddings" }))).length === 0, "embeddings aren't offered: prompts name them");

// ---- the workflow that is open (openUses and putInOpen in workflow.js)
const W = await import("../js/lib/workflow.js"), U = await import("../js/lib/util.js");
const node = (id, type, value) => ({ id, type, properties: {}, widgets: [{ name: "w", value }] });
const P = "Pony/ink_v1.safetensors";
const g1 = { id: "root", _nodes: [node(1, "LoraLoader", "Pony\\ink_v1.safetensors"), node(2, "MarkdownNote", P), node(3, "ShowText", "my log, loras/ink_v1.safetensors"), node(4, "LoraLoader", "ink_v1.safetensors"), node(5, "LoraLoader", "Gone/ink_v1.safetensors")] };
const g2 = { id: "root", _nodes: [node(1, "LoraLoader", "something_else.safetensors")] };
let folder = "loras";
const api = { apiURL: (x) => x, fetchApi: async (p, o) => { const refs = JSON.parse(o.body).refs; return { ok: true, status: 200, json: async () => ({ items: refs.map((r) => ({ value: r.value, found_as: P, found_folder: folder, status: r.value.startsWith("Pony") ? "present" : "elsewhere", refs: [r.key] })) }) }; } };
U.setContext({ graph: g1, rootGraph: g1, canvas: {} }, api);
const got = await W.openUses("loras", P);
ok(JSON.stringify(got.uses.map((u) => [u.was, u.exact])) === JSON.stringify([["Pony\\ink_v1.safetensors", true], ["ink_v1.safetensors", false]]), "the open workflow: its loaders, not notes, texts or another folder's file", JSON.stringify(got.uses));
folder = "unet_gguf";
ok((await W.openUses("diffusion_models", P)).uses.length === 2, "a GGUF diffusion model is found too");
ctx.app.graph = ctx.app.rootGraph = g2;
W.collectRefs();
ok(W.putInOpen(got.uses, "new.safetensors") === 0 && g2._nodes[0].widgets[0].value === "something_else.safetensors", "another workflow opened meanwhile isn't changed");
ctx.app.graph = ctx.app.rootGraph = g1;
W.collectRefs();
ok(W.putInOpen(got.uses.slice(0, 1), "new.safetensors") === 1 && g1._nodes[0].widgets[0].value === "new.safetensors" && g1._nodes[3].widgets[0].value === "ink_v1.safetensors", "the one it was asked for is");
ok(W.putInOpen([{ key: got.uses[1].key, was: "INK_v1.safetensors" }], "new.safetensors") === 1, "...also when it writes the name in other capitals than the first loader");
Object.assign(g1._nodes[0].widgets[0], { value: P, options: { values: ["Pony/ink_v1.safetensors"] } });
Object.assign(g1._nodes[3].widgets[0], { value: P, options: { values: () => ["Pony/ink_v1.safetensors", "Pony/ink_v2.safetensors"] } });
W.collectRefs();
const uses = [got.uses[0].key, got.uses[1].key].map((key) => ({ key, was: P }));
ok(W.putInOpen(uses, "Pony\\ink_v2.safetensors") === 1 && g1._nodes[0].widgets[0].value === P && g1._nodes[3].widgets[0].value === "Pony/ink_v2.safetensors", "a loader that doesn't offer the new file is left, the other one gets it as it lists it");
process.exit(fail ? 1 : 0);
