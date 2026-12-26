// "Get what's missing": which match is the very file, what each line would do, and the sums (js/lib/getmissing.js).
import { pathToFileURL, fileURLToPath } from "node:url";
const P = process.argv[2] || fileURLToPath(new URL("..", import.meta.url));
const { judge, line, sum, isCivitai } = await import(pathToFileURL(P + "/js/lib/getmissing.js").href);
let fail = 0;
const ok = (cond, m) => { console.log((cond ? "PASS " : "FAIL ") + m); if (!cond) fail++; };
const A = "a".repeat(64), B = "b".repeat(64);
const it = (value, embedded) => ({ value, folder: "loras", embedded });
const c = (o) => ({ source: "huggingface", confidence: "high", filename: "x.safetensors", url: "https://huggingface.co/a/b/resolve/main/x.safetensors", ...o });
const exact = (i, x, more = [], picked) => judge(i, [x, ...more], x, picked);

ok(exact(it("x.safetensors"), c({ sha256: A })).exact, "the same file name, one file: exact");
ok(!exact(it("x.safetensors"), c({ sha256: A }), [c({ sha256: B })]).exact, "two different files with that name: not exact");
ok(exact(it("x.safetensors"), c({ sha256: A }), [c({ sha256: A.toUpperCase() })]).exact, "the same file in two places: exact");
ok(!exact(it("x.safetensors", { hash: A }), c({ sha256: B })).exact, "another SHA256 than the workflow names: not exact");
ok(!exact(it("x.safetensors", { hash: A }), c({ sha256: B }), [], true).exact, "...not when you picked it either: it says so");
ok(exact(it("other.safetensors", { hash: A }), c({ sha256: A, confidence: "medium" })).exact, "the SHA256 the workflow names: exact whatever its name");
for (const n of ["pytorch_lora_weights.safetensors", "sub/model.safetensors", "diffusion_pytorch_model.fp16.safetensors", "diffusion_pytorch_model-00001-of-00003.safetensors"]) {
  ok(!exact(it(n), c({ sha256: A })).exact, `a name many models have isn't enough (${n})`);
}
ok(exact(it("model.safetensors"), c({ source: "workflow" })).exact, "...but the workflow's own link is");
ok(exact(it("my_model.safetensors"), c({})).exact, "a name that only contains such a word is one of its own");
ok(!exact(it("x.safetensors"), c({ confidence: "medium" })).exact && exact(it("x.safetensors"), c({ confidence: "medium" }), [], true).exact, "a similar name: only when you picked it");
ok(!exact(it("x.safetensors"), c({ link_only: true }), [], true).exact, "a page to open isn't a download");

const L = (x, o, i = it("x.safetensors")) => line(i, [x], 0, o);
const civ = c({ url: "https://civitai.com/api/download/models/1" });
ok(L(civ).on && L(civ).needs === "civitai_token" && !L(civ, { has: { civitai_token: true } }).needs, "CivitAI without a key: ticked, and says it may need one");
ok(isCivitai("https://civitai.red/x") && !isCivitai("https://notcivitai.com/x") && !isCivitai("https://x.y/civitai.com") && !isCivitai(null), "which links are CivitAI's");
ok(!L(c({ gated: true })).on && L(c({ gated: true })).needs === "hf_token" && L(c({ gated: true }), { has: { hf_token: true } }).on, "a gated file: ticked once there is a token");
ok(!L(c({ meta: { access: "Paid early access until 25 Oct" } })).on, "early access: not ticked");
ok(L(c({ local: "y.safetensors", local_sure: true })).act === "use" && L(c({ local: "y.safetensors", local_sure: true }), { open: false }).act === "here", "a file you have: used in the open workflow, only named for a saved one");
ok(L(c({ local: "x.safetensors", local_sure: false })).act === "ask" && !L(c({ local: "x.safetensors", local_sure: false })).on, "only the same name: you choose");
ok(L(c({ local: "y.safetensors", local_sure: true }), {}, { ...it("x"), lm: true }).act === "download", "a LoRA Manager node finds LoRAs by name: it needs a copy under that name");
ok(line(it("x"), [], 0).act === "none" && line(it("x"), { error: "no" }, 0).note === "no", "nothing found, and a search that failed");

const low = L(c({ local: "style_v1.safetensors", local_sure: true, confidence: "low" }));
ok(low.act === "ask" && !low.on && /You have style_v1/.test(low.why), "a file you have, but only a guess at what is asked for: you choose");
const other = L(c({ sha256: B, local: "x.safetensors", local_sure: true }), {}, it("x.safetensors", { hash: A }));
ok(other.act === "ask" && !other.on && /SHA256 is another/.test(other.why), "...or known to be another file than the workflow names");
ok(L(c({ local: "y.safetensors", local_sure: true, confidence: "low" }), { open: false }).act === "here", "...in a saved workflow it is only named");

const linkOnly = c({ sha256: A, local: "z.safetensors", local_sure: true, link_only: true, confidence: "medium" });
ok(L(linkOnly, {}, it("x.safetensors", { hash: A })).act === "use", "the very file is here: it is used, wherever the match was found");
ok(/Not the file the workflow names/.test(L(c({ sha256: A, link_only: true }), {}, it("x.safetensors", { hash: B })).why), "a page whose file is known to be another one says that");
ok(/^You have z.safetensors. Check that/.test(L(linkOnly).why) && L(c({ link_only: true })).act === "page", "a match on another site that you have: check it; one you don't have: its page");

const d = { name: "E:", free: 100, waiting: 20 }, e = { name: "F:", free: 10, waiting: 0 };
const s = sum([{ on: true, act: "download", c: { size: 50 }, drive: d }, { on: true, act: "download", c: { size: 20 }, drive: d }, { on: true, act: "download", c: {}, drive: e },
  { on: true, act: "use", c: { size: 999 } }, { on: false, act: "download", c: { size: 999 }, drive: d }]);
ok(s.n === 3 && s.use === 1 && s.bytes === 70 && s.unknown === 1 && !s.short && s.drives[0].after === 10 && s.drives[1].after === 10, "what is ticked, added up per drive, with what running downloads still take");
ok(sum([{ on: true, act: "download", c: { size: 81 }, drive: d }]).short, "one byte too many: no room");
console.log(fail ? `\nFAILED: ${fail}` : "\nALL PASSED");
process.exit(fail ? 1 : 0);
