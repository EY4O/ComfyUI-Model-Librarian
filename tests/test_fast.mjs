// The fast drive's pure parts (js/lib/fast.js): what a workflow's scan offers, and what a finished job says.
import { pathToFileURL, fileURLToPath } from "node:url";
const PLUGIN = process.argv[2] || fileURLToPath(new URL("..", import.meta.url));
const { fastPlan, jobSummary } = await import(pathToFileURL(PLUGIN + "/js/lib/fast.js").href);
let fail = 0;
const eq = (a, b, m) => { const ok = JSON.stringify(a) === JSON.stringify(b); console.log((ok ? "PASS " : "FAIL ") + m + (ok ? "" : ` got ${JSON.stringify(a)}`)); if (!ok) fail++; };
const GB = 1024 ** 3;

const items = [
  { value: "flux1-dev.safetensors", folder: "diffusion_models", found_folder: "diffusion_models", found_as: "Flux\\flux1-dev.safetensors", size: 22 * GB, status: "present", fast: "can" },
  { value: "t5xxl.safetensors", folder: "text_encoders", found_folder: "text_encoders", found_as: "t5xxl.safetensors", size: 9 * GB, status: "present", fast: "on" },
  { value: "ae.safetensors", folder: "vae", found_folder: "vae", found_as: "ae.safetensors", status: "present", fast: "can" },
  { value: "style", folder: "loras", lm: true, status: "present", size: 1 * GB },
  { value: "gone.safetensors", folder: "loras", status: "missing" },
];
const p = fastPlan(items);
eq([p.can, p.on, p.bytes], [2, 1, 22 * GB], "counts what can go there and what's there; sizes add up (an unknown size is 0)");
eq(p.models, [{ folder: "diffusion_models", name: "Flux\\flux1-dev.safetensors" }, { folder: "vae", name: "ae.safetensors" }],
  "sends each model as ComfyUI names it (the folder and name it was found under)");
eq(fastPlan([]), { can: 0, on: 0, bytes: 0, models: [] }, "nothing to offer for a workflow without models");
eq(fastPlan(undefined).can, 0, "no scan yet");

let m = jobSummary({ kind: "add", status: "done", results: [{ name: "a", ok: true }, { name: "b", ok: true, skipped: true }] });
eq([m.severity, m.detail], ["success", "1 model copied and verified · 1 already there"], "copied: how many, and how many were there already");
m = jobSummary({ kind: "add", status: "done", results: [{ name: "a", ok: true }, { name: "c", ok: true }, { name: "b", ok: false, error: "Not enough room" }] });
eq([m.severity, m.detail], ["warn", "2 models copied and verified · 1 not copied (b: Not enough room)"], "a failure is named with its reason");
m = jobSummary({ kind: "add", status: "cancelled", results: [{ name: "a", ok: true }] });
eq([m.severity, m.detail], ["warn", "1 model copied and verified · stopped"], "stopped part-way");
m = jobSummary({ kind: "remove", status: "done", results: [{ name: "a", ok: true, removed: true }, { name: "b", ok: true, removed: true, put_back: true }, { name: "c", ok: true, removed: false, pending: true }] });
eq([m.title, m.severity, m.detail], ["Off the fast drive", "success", "2 models taken off · 1 put back first · 1 still open in ComfyUI: deleted once it lets go"],
  "taken off: put back first, and the ones ComfyUI still has open");
m = jobSummary({ kind: "remove", status: "done", results: [{ name: "x", ok: false, error: "its original is gone" }] });
eq([m.severity, m.detail], ["warn", "0 models taken off · 1 kept (x: its original is gone)"], "a copy that's kept says why");

console.log(fail ? `\nFAILED: ${fail}` : "\nALL PASSED");
process.exit(fail ? 1 : 0);
