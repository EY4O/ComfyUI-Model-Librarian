// The Settings tab (js/lib/settings.js), drawn without a browser against a stand-in for the page and for the
// server: the VRAM field, Remove beside an API key, what a Save says, the reason the data stays with one install,
// a key set outside ComfyUI, and the notice about a data file that was put aside. Made-up keys and folders only.
import { pathToFileURL, fileURLToPath } from "node:url";
const PLUGIN = process.argv[2] || fileURLToPath(new URL("..", import.meta.url));
let fail = 0;
const ok = (cond, m, extra = "") => { console.log((cond ? "PASS " : "FAIL ") + m + (cond ? "" : ` ${extra}`)); if (!cond) fail++; };

// ---------------------------------------------------------------- just enough of a page for h() and clear() in util.js
class Node { parentNode = null; }
class Text extends Node {
  constructor(t) { super(); this.data = String(t); }
  get textContent() { return this.data; }
}
class Element extends Node {
  constructor(tag) {
    super();
    Object.assign(this, { tagName: tag.toUpperCase(), children: [], attributes: {}, listeners: {}, style: {}, className: "", checked: false, placeholder: "",
      title: "", disabled: false, selected: false, href: "", target: "", rel: "", min: "", max: "", step: "", rows: 0, autocomplete: "", role: "" });
    this._value = "";
  }
  get value() {
    if (this.tagName !== "SELECT") return this._value;
    const o = this.children.find((c) => c.selected);
    return o ? o.value : "";
  }
  set value(v) { this._value = String(v); }
  append(...kids) {
    for (const k of kids) {
      const n = k instanceof Node ? k : new Text(k);
      if (n.parentNode) n.parentNode.children = n.parentNode.children.filter((c) => c !== n);
      n.parentNode = this;
      this.children.push(n);
    }
  }
  replaceChildren(...kids) {
    for (const c of this.children) c.parentNode = null;
    this.children = [];
    this.append(...kids);
  }
  remove() {
    if (this.parentNode) this.parentNode.children = this.parentNode.children.filter((c) => c !== this);
    this.parentNode = null;
  }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  addEventListener(ev, fn) { (this.listeners[ev] ||= []).push(fn); }
  get textContent() { return this.children.map((c) => c.textContent).join(""); }
  set textContent(v) { this.replaceChildren(new Text(v)); }
}
const store = () => { const m = new Map(); return { getItem: (k) => (m.has(k) ? m.get(k) : null), setItem: (k, v) => m.set(k, String(v)), clear: () => m.clear() }; };
let answer = true;      // what the user clicks in a confirm box
const asked = [];       // every confirm box shown
Object.assign(globalThis, {
  Node, document: { createElement: (t) => new Element(t), createTextNode: (t) => new Text(t) },
  sessionStorage: store(), localStorage: store(), confirm: (msg) => (asked.push(msg), answer),
});

const walk = (el, out = []) => { out.push(el); for (const c of el.children || []) walk(c, out); return out; };
const all = (root, pred) => walk(root).filter((n) => n instanceof Element && pred(n));
const attached = (root, el) => walk(root).includes(el);
const fieldOf = (root, label) => all(root, (n) => n.className.split(" ").includes("smf-field") && n.children[0]?.textContent === label)[0];
const inputOf = (root, label) => all(fieldOf(root, label), (n) => n.tagName === "INPUT")[0];
const buttons = (el, text) => all(el, (n) => n.tagName === "BUTTON" && n.textContent === text);
const click = async (el) => { for (const fn of el?.listeners.click || []) await fn({ target: el }); };  // (a button that isn't there: nothing happens, and the check after it fails)

// ---------------------------------------------------------------- a stand-in for the server
const { setContext } = await import(pathToFileURL(PLUGIN + "/js/lib/util.js").href);
const S = await import(pathToFileURL(PLUGIN + "/js/lib/settings.js").href);
const toasts = [];
const posts = [];
let status, saveAnswer;
const RTX = { gb: 24, source: "gpu", detected_gb: 24, gpu: "cuda:0 NVIDIA GeForce RTX 4090 : cudaMallocAsync" };
function fresh(config = {}, extra = {}) {
  status = {
    config: { vram_gb: 12, vram_set: false, headroom_gb: 1.5, max_concurrent: 2, folder_names: {}, extra_rules: [], archive_sections: [], archive_dir: "", fast_dir: "",
      auto_check_action: "notify", share_data: true, data_shared: true, data_dir: "E:\\SM\\Models\\.sm_model_fetcher", data_local_why: "", data_local_folder: "",
      models_root: "", models_root_missing: false, has_civitai_token: true, has_hf_token: true, civitai_token_env: "", hf_token_env: "", ...config },
    sm: { mode: "config", models_root: "E:\\SM\\Models" }, destinations: { loras: { path: "E:\\SM\\Models\\Lora", shared: true } },
    families: ["SDXL", "Flux"], sections: { loras: "LoRAs" }, gguf_installed: false, lm_installed: false, vram: RTX, notices: [], ...extra,
  };
  saveAnswer = () => ({ config: status.config, warnings: [], moved: null });
  toasts.length = posts.length = asked.length = 0;
}
setContext({ extensionManager: { toast: { add: (t) => toasts.push(t) } } }, {
  fetchApi: async (path, opts = {}) => {
    let data = null;
    if (path === "/sm-fetcher/status") data = status;
    else if (path === "/sm-fetcher/config" && opts.method === "POST") {
      const body = JSON.parse(opts.body);
      posts.push(body);
      for (const k of ["civitai_token", "hf_token"]) if (k in body) status.config["has_" + k] = !!body[k];
      data = saveAnswer(body);
    }
    return { ok: data !== null, status: data === null ? 404 : 200, json: async () => data };
  },
});
const mount = async () => { const root = new Element("div"); await S.mountSettings(root); return root; };
const settle = () => new Promise((r) => setTimeout(r, 0));

// ================================================================ VRAM: blank unless typed, and the GPU's own figure said
fresh();
let root = await mount();
let vram = inputOf(root, "VRAM (GB)");
ok(vram.value === "" && vram.placeholder === "24 GB found", "VRAM is blank when nothing was typed, and shows what the GPU reports", `value ${JSON.stringify(vram.value)} placeholder ${JSON.stringify(vram.placeholder)}`);
ok(fieldOf(root, "VRAM (GB)").textContent.includes("Leave blank to use what your GPU reports: 24 GB (NVIDIA GeForce RTX 4090)"), "  the field says so, with the GPU's name",
  fieldOf(root, "VRAM (GB)").textContent);
ok(root.textContent.includes("Models larger than 22.5 GB get a “Find smaller version” button on the Workflow tab."), "  the size limit shown is worked out from the GPU's figure, and names the button as the Workflow tab has it",
  (root.textContent.match(/Models larger than[^.]*\.\d[^.]*\./) || [""])[0]);
await click(buttons(root, "Save settings")[0]);
await settle();
ok(posts.length === 1 && posts[0].vram_gb === "" && !("civitai_token" in posts[0]) && !("hf_token" in posts[0]),
  "Save with the field blank sends it blank (so the GPU's figure stays in use), and no key that wasn't typed", JSON.stringify(posts[0]?.vram_gb));
ok(toasts.some((t) => t.severity === "success" && t.summary === "Settings saved"), "  and says “Settings saved”");

fresh({ vram_gb: 16, vram_set: true }, { vram: { ...RTX, gb: 16, source: "settings" } });
root = await mount();
ok(inputOf(root, "VRAM (GB)").value === "16" && root.textContent.includes("Models larger than 14.5 GB"), "a figure typed in Settings is shown, and the limit follows it");

fresh({}, { vram: { gb: 12, source: "guess", detected_gb: null, gpu: null } });
root = await mount();
ok(inputOf(root, "VRAM (GB)").value === "" && fieldOf(root, "VRAM (GB)").textContent.includes("Your GPU reported no figure, so 12 GB is assumed until you fill this in"),
  "a GPU that reports no figure: the field says 12 GB is assumed", fieldOf(root, "VRAM (GB)").textContent);

// ================================================================ Remove beside a key: asks first, redraws only its row
fresh();
root = await mount();
const page = root.children[0];
const headroom = inputOf(root, "Keep free (GB)");
headroom.value = "7";                       // typed, not saved yet
inputOf(root, "HuggingFace token").value = "hf_typed_not_saved";
answer = false;
await click(buttons(fieldOf(root, "CivitAI API key"), "Remove")[0]);
await settle();
ok(asked.length === 1 && /CivitAI API key/.test(asked[0]) && posts.length === 0 && buttons(fieldOf(root, "CivitAI API key"), "Remove").length === 1,
  "Remove asks first, naming the key; answered No, nothing is sent", `asked ${asked.length}, sent ${posts.length}`);
answer = true;
await click(buttons(fieldOf(root, "CivitAI API key"), "Remove")[0]);
await settle();
ok(JSON.stringify(posts) === JSON.stringify([{ civitai_token: "" }]), "answered Yes: that key is removed, and nothing else is sent", JSON.stringify(posts));
ok(root.children[0] === page && attached(root, headroom) && inputOf(root, "Keep free (GB)") === headroom && headroom.value === "7"
  && inputOf(root, "HuggingFace token").value === "hf_typed_not_saved",
  "  what was typed in the other fields is still there (before: the whole tab was drawn again and it was gone)");
ok(buttons(fieldOf(root, "CivitAI API key"), "Remove").length === 0 && inputOf(root, "CivitAI API key").placeholder === "CivitAI API key"
  && buttons(fieldOf(root, "HuggingFace token"), "Remove").length === 1,
  "  the key's own row is drawn again: no Remove, an empty field; the other key keeps its Remove");
ok(toasts.some((t) => t.severity === "success" && /CivitAI API key removed/.test(t.summary)), "  and it says the key was removed");

// ================================================================ a Save that doesn't take effect isn't a green "saved"
fresh({ models_root: "X:\\gone\\models", models_root_missing: true });
const WARN = "The Models folder X:\\gone\\models isn't there, so it is ignored until it is. Check the spelling, or connect its drive.";
saveAnswer = () => ({ config: status.config, warnings: [WARN], moved: null });
root = await mount();
ok(fieldOf(root, "Models folder (leave blank to find it)").parentNode.textContent.includes("X:\\gone\\models isn't there, so it is ignored until it is"),
  "a Models folder that isn't there is marked under its field");
await click(buttons(root, "Save settings")[0]);
await settle();
const warned = toasts.find((t) => t.severity === "warn");
ok(warned && warned.summary === "Settings saved, but check this" && warned.detail === WARN && !toasts.some((t) => t.severity === "success"),
  "saving it warns in the server's words, in place of the green “Settings saved”", JSON.stringify(toasts.map((t) => [t.severity, t.summary])));

// ---- the data folder changed with the Save: said once
fresh();
const MOVED = { id: "moved:1", kind: "moved", title: "Your data folder changed", text: "Model Librarian's data is now in F:\\models\\.sm_model_fetcher. Nothing was removed where it was." };
saveAnswer = () => { status.notices = [MOVED]; return { config: status.config, warnings: [], moved: MOVED }; };
root = await mount();
await click(buttons(root, "Save settings")[0]);
await settle();
await settle();
ok(toasts.filter((t) => t.summary === MOVED.title && t.detail.startsWith(MOVED.text)).length === 1 && toasts.some((t) => t.summary === "Settings saved"),
  "a Save that moves the data folder says where the data lives now, once", JSON.stringify(toasts.map((t) => t.summary)));

// ================================================================ why the data stays with this install
fresh({ data_shared: false, data_dir: "E:\\Comfy\\user\\sm_model_fetcher", data_local_why: "unwritable", data_local_folder: "E:\\SM\\Models" });
root = await mount();
ok(root.textContent.includes("Your shared models folder (E:\\SM\\Models) can't be written to, so data stays with this install.")
  && !root.textContent.includes("No shared models folder was found"),
  "a shared folder that was found but can't be written: Settings gives that reason (before: “No shared models folder was found”)");
fresh({ data_shared: false, data_local_why: "none" }, { sm: { mode: "none", models_root: null } });
root = await mount();
ok(root.textContent.includes("No shared models folder was found, so data stays with this install."), "no shared folder found: that is the reason given");
fresh({ share_data: false, data_shared: false, data_local_why: "off" });
root = await mount();
ok(!root.textContent.includes("can't be written to") && !root.textContent.includes("No shared models folder was found"), "sharing unticked: no reason to give");
ok(root.textContent.includes("your lists, recipes and character pictures are brought along; nothing is removed where they were"),
  "the tab says what happens to the data when its folder changes");

// ================================================================ a key set by an environment variable
fresh({ civitai_token_env: "CIVITAI_API_KEY" });
root = await mount();
const civ = fieldOf(root, "CivitAI API key");
ok(civ.textContent.includes("Set by CIVITAI_API_KEY outside ComfyUI") && buttons(civ, "Remove").length === 0 && all(civ, (n) => n.tagName === "INPUT").length === 0,
  "a key from an environment variable says so, with no field or Remove that would do nothing", civ.textContent.slice(0, 120));
ok(buttons(fieldOf(root, "HuggingFace token"), "Remove").length === 1 && all(fieldOf(root, "HuggingFace token"), (n) => n.tagName === "INPUT").length === 1,
  "  the other key keeps its field and its Remove");
await click(buttons(root, "Save settings")[0]);
await settle();
ok(posts.length === 1 && !("civitai_token" in posts[0]), "  and Save sends nothing for it");

// ================================================================ changes that aren't saved
fresh({ has_civitai_token: false });
root = await mount();
Object.defineProperty(root.children[0], "isConnected", { get: () => root.children.length > 0, configurable: true });
ok(S.unsaved() === false && buttons(root, "Save settings").length === 2, "Settings as drawn has nothing unsaved, and a Save beside the keys as well as at the end");
inputOf(root, "CivitAI API key").value = "made-up-key";
ok(S.unsaved() === true, "a key typed and not saved: leaving the tab asks first");
await click(buttons(root, "Save settings")[0]);
ok(posts.at(-1)?.civitai_token === "made-up-key", "the Save beside the keys saves it", JSON.stringify(posts));
await new Promise((r) => setTimeout(r, 20)); // (the tab is drawn again)
Object.defineProperty(root.children[0], "isConnected", { get: () => true, configurable: true });
ok(S.unsaved() === false, "  and nothing is unsaved after that");
const D = await import(pathToFileURL(PLUGIN + "/js/lib/downloads.js").href);
const waits = new Map([["one", "the node"]]);
ok(D.waitingFor(waits, { id: "one", status: "error" }) === "the node" && D.waitingFor(waits, { id: "two", was: ["one"], status: "error" }) === "the node"
  && D.waitingFor(waits, { id: "three", was: ["one", "two"], status: "done" }) === "the node" && !waits.size && D.waitingFor(waits, { id: "four", status: "done" }) === null,
  "a download that failed and arrived after the second Retry is still the one the workflow waits for");
const U = await import(pathToFileURL(PLUGIN + "/js/lib/util.js").href);
ok(U.h("button", { title: "Close" }, "×").attributes["aria-label"] === "Close" && !U.h("button", { title: "x" }, "Save").attributes["aria-label"], "a button that is only a symbol is named by its title");

// ================================================================ a data file that was put aside
const ASIDE = { id: "unreadable:notes.json.unreadable-20261222-101336", kind: "unreadable", title: "notes.json couldn't be read",
  text: "notes.json (your ratings, notes and tags) couldn't be read. It was put aside as notes.json.unreadable-20261222-101336. Both files are in E:\\SM\\Models\\.sm_model_fetcher." };
fresh({}, { notices: [ASIDE] });
localStorage.clear();
if (S.tellNotices) S.tellNotices(status.notices);   // as the panel does when it opens
root = await mount();
const said = toasts.filter((t) => t.summary === ASIDE.title);
ok(said.length === 1 && said[0].severity === "warn" && said[0].detail.startsWith(ASIDE.text) && said[0].life >= 20000,
  "a data file put aside is told as a warning that stays up, once (not again when Settings opens)", JSON.stringify(toasts.map((t) => t.summary)));
ok(root.textContent.includes("Files put aside because they couldn't be read:") && root.textContent.includes("notes.json.unreadable-20261222-101336"),
  "  and Settings keeps listing it, with the name it was put aside under");
let threw = false;
try { for (const bad of [null, undefined, {}, "x", [null, {}, { kind: "moved" }]]) S.tellNotices(bad); } catch { threw = true; }
ok(!threw && toasts.filter((t) => t.summary === ASIDE.title).length === 1, "  a status without notices, or with odd ones, is nothing to say");

console.log(fail ? `\nFAILED: ${fail}` : "\nALL PASSED");
process.exit(fail ? 1 : 0);
