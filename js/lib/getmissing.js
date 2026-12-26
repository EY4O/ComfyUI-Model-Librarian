// "Get what's missing" (Workflow tab): one search for every missing model, then one sheet to download from, with the
// sizes, the room on each drive, what is here already and what needs a key. Only exact matches start ticked.
import { call, ctx, h, clear, fmtSize, toast, pill, spinner, refreshStatus } from "./util.js";

// ---------------------------------------------------------------- which match is the file that was asked for
// Names that thousands of different models have: the same name says nothing about the file.
const ANY_MODEL = /^(model|pytorch_model|diffusion_pytorch_model|pytorch_lora_weights|adapter_model|lora|weights|checkpoint)([-_.](fp16|fp32|bf16|\d+-of-\d+))*\.[^.]+$/i;
const SHA = /^[0-9a-f]{64}$/i;
const base = (s) => String(s || "").split(/[\\/]/).pop();

const ELSEWHERE = "On a site Model Librarian doesn't download from: open its page";

// -> {exact, why}: is this candidate the very file, and how is that known (or why isn't it)?
export function judge(it, cands, c, picked = false) {
  const want = SHA.test(it.embedded?.hash || "") ? it.embedded.hash.toLowerCase() : "";
  if (want && c.sha256 && c.sha256.toLowerCase() !== want) return { exact: false, why: "Not the file the workflow names: its SHA256 is another" };
  if (want && c.sha256) return { exact: true, why: "The very file the workflow names (SHA256)" };
  if (c.link_only) return { exact: false, why: ELSEWHERE };
  if (picked) return { exact: true, why: "Picked by you" };
  if (c.source === "workflow") return { exact: true, why: "The link in the workflow" };
  if (c.confidence !== "high") return { exact: false, why: c.confidence === "medium" ? "A similar name: check that it's the one" : "Only a guess: check that it's the one" };
  if (ANY_MODEL.test(base(it.search_name || it.value))) return { exact: false, why: "Many different models have this file name: check that it's the one" };
  const others = new Set(cands.filter((x) => x.confidence === "high" && x.sha256).map((x) => x.sha256.toLowerCase()));
  if (others.size > 1) return { exact: false, why: `${others.size} different files have this name: close this and pick one under the model's name` };
  return { exact: true, why: { registry: "Downloaded from here before", template: "From ComfyUI's own template", manager: "In ComfyUI-Manager's model list" }[c.source] || "The same file name" };
}

const onSite = (url, ...hosts) => {
  try {
    const host = new URL(url).hostname.toLowerCase();
    return hosts.some((x) => host === x || host.endsWith("." + x));
  } catch { return false; }
};
export const isCivitai = (url) => onSite(url, "civitai.com", "civitai.red", "civitai.green");

// One line of the sheet: what would be done for this model, and whether it starts ticked.
// has: {civitai_token, hf_token} - which keys are set. open: the workflow on the canvas (a saved one can't be repointed here)
export function line(it, cands, choice, { picked = false, has = {}, open = true } = {}) {
  const list = Array.isArray(cands) ? cands : [];
  const c = list[choice ?? 0];
  if (!c) return { it, act: "none", on: false, note: cands?.error || "" };
  const { exact, why } = judge(it, list, c, picked);
  const l = { it, c, exact, why, act: "download", on: exact, folder: it.folder || c.folder || "" };
  // the file you have is this match. Whether the match is what the workflow asked for is another question
  if (c.local && !it.lm && c.local_sure && !exact) return { ...l, act: open ? "ask" : "here", on: false, mine: true, why: `You have ${c.local}. ${why === ELSEWHERE ? "Check that it's the one" : why}` };
  if (c.local && !it.lm && c.local_sure) return open ? { ...l, act: "use", on: true, why: "" } : { ...l, act: "here", on: false, why: "" };
  if (c.local && !it.lm) return { ...l, act: open ? "ask" : "download", on: false, why: `You have a file with this name (${c.local}). It isn't known to be the same one` };
  if (c.link_only) return { ...l, act: "page", on: false, why: ELSEWHERE };
  if (c.meta?.access) return { ...l, on: false, why: c.meta.access };
  if (c.gated && !has.hf_token) return { ...l, on: false, needs: "hf_token", why: "Needs a HuggingFace token, and its license accepted on its page" };
  if (c.gated) return { ...l, why: `${why}. Accept its license on its page first` };
  if (isCivitai(c.url) && !has.civitai_token) return { ...l, needs: "civitai_token" };
  return l;
}

// What is ticked, added up: {n, use, bytes, unknown, drives: [{name, free, after, short}], short}
export function sum(lines) {
  const out = { n: 0, use: 0, bytes: 0, unknown: 0, drives: [], short: false };
  const by = new Map();
  for (const l of lines) {
    if (!l.on) continue;
    if (l.act === "use") { out.use++; continue; }
    out.n++;
    if (l.c.size) out.bytes += l.c.size;
    else out.unknown++;
    if (l.drive) by.set(l.drive, (by.get(l.drive) || 0) + (l.c.size || 0));
  }
  for (const [d, need] of by) {
    const after = d.free - (d.waiting || 0) - need;
    out.drives.push({ name: d.name, free: d.free, waiting: d.waiting || 0, after });
    if (after < 0) out.short = true;
  }
  return out;
}

// ---------------------------------------------------------------- the API keys, asked for where they are missing
export const KEYS = {
  civitai_token: { name: "CivitAI API key", site: "CivitAI", url: "https://civitai.com/user/account", where: "On civitai.com, in your account settings, under API Keys" },
  hf_token: { name: "HuggingFace token", site: "HuggingFace", url: "https://huggingface.co/settings/tokens", where: "On huggingface.co, in your settings, under Access Tokens (one that can read is enough)" },
};

// A small window that takes one key and saves it. done() is called once it is saved.
export function askKey(which, done) {
  const k = KEYS[which];
  const host = document.querySelector(".smf-modal") || document.body;
  const back = document.activeElement;
  const input = h("input.smf-input", { type: "password", placeholder: k.name, autocomplete: "off", "aria-label": k.name, style: { flex: "1" },
    onkeydown: (e) => { if (e.key === "Enter") save(); } });
  const err = h("div.err");
  const close = () => { box.remove(); back?.focus?.(); };
  const save = async () => {
    const v = input.value.trim();
    if (!v) return input.focus();
    try {
      await call("/config", { method: "POST", body: { [which]: v } });
      await refreshStatus();
    } catch (e) {
      clear(err, `Not saved: ${e.message}`);
      return;
    }
    close();
    toast("success", `${k.name} saved`, "It stays on this PC and is only sent to " + k.site, 4000);
    done?.();
  };
  const box = h("div.smf-hf-pop", { onclick: (e) => e.target === box && close() },
    h("div.smf-hf-card", { role: "dialog", "aria-modal": "true", "aria-label": k.name },
      h("div.smf-row", h("b", k.name), h("span.smf-spacer"), h("button.smf-btn.small.ghost", { onclick: close, title: "Close" }, "×")),
      h("div.smf-dim.small", k.where + ". ", h("a.smf-link", { href: k.url, target: "_blank", rel: "noopener" }, "Open that page ↗")),
      h("div.smf-row", input, h("button.smf-btn.primary", { onclick: save }, "Save")), err));
  host.append(box);
  input.focus();
}

// ---------------------------------------------------------------- the sheet
// w: what the Workflow tab lends it
//   items()                     the missing models
//   cands(it), choice(it), picked(it), unasked(it)
//   resolve(it)                 searches for one
//   link(it, url)               takes a pasted link as its source -> did it work?
//   rel(it, c)                  the name its download gets
//   download(it, c)             starts it -> did it start?
//   use(it, name)               points the workflow at a file that is here -> in how many places
//   back()                      the button to go back to when the sheet closes
//   open                        the workflow on the canvas (not the saved ones)
//   done()                      something was changed or started
export async function openSheet(w) {
  const host = document.querySelector(".smf-modal") || document.body;
  let alive = true, busy = false;
  const back = document.activeElement;
  const close = () => { alive = false; box.remove(); (back?.isConnected ? back : w.back?.())?.focus?.(); }; // (a search redraws the tab, button and all)
  const body = h("div.smf-get");
  const box = h("div.smf-hf-pop", { onclick: (e) => e.target === box && close() },
    h("div.smf-hf-card.smf-get-card", { role: "dialog", "aria-modal": "true", "aria-label": "Get what's missing" },
      h("div.smf-row", h("b", "Get what's missing"), h("span.smf-spacer"), h("button.smf-btn.small.ghost", { onclick: close, title: "Close" }, "×")),
      body));
  host.append(box);

  const items = w.items();
  // what was found before is used again; what failed or wasn't complete is searched again, unless you picked one of them
  const todo = items.filter((it) => !Array.isArray(w.cands(it)) || (w.unasked(it) && !w.picked(it)));
  let at = 0, ready = 0;
  const said = h("span");
  const tell = () => clear(said, ` Looking for ${todo.length === 1 ? "it" : `${todo.length} models`}: ${ready} of ${todo.length} done`);
  if (todo.length) {
    tell();
    clear(body, h("div.smf-empty", { role: "status" }, spinner(), said));
    const worker = async () => {
      while (alive && box.isConnected && at < todo.length) { // (the whole window can be closed under it)
        await w.resolve(todo[at++]);
        ready++;
        tell();
      }
    };
    await Promise.all([worker(), worker(), worker()]);
  }
  if (!alive || !box.isConnected) return;

  let lines = [], drawing = 0;
  const typed = new Map(); // links in the boxes, kept while the sheet is drawn again
  const has = () => ({ civitai_token: !!ctx.status?.config?.has_civitai_token, hf_token: !!ctx.status?.config?.has_hf_token });
  const make = () => items.map((it) => line(it, w.cands(it), w.choice(it), { picked: w.picked(it), has: has(), open: w.open }));
  // What you ticked or chose stays, also while the new lines were being worked out
  const keep = (next) => {
    const old = new Map(lines.map((l) => [l.it, l]));
    for (const l of next) {
      const o = old.get(l.it);
      if (!o?.touched) continue;
      l.touched = true;
      if (["download", "use", "ask"].includes(o.act) && ["download", "use", "ask"].includes(l.act) && !(l.mine && o.act === "download")) l.act = o.act;
      l.on = o.on && l.act !== "ask" && !(l.stop && l.act === "download");
    }
  };
  // Where each one would go, and the room there
  const place = async (next) => {
    const ask = next.filter((l) => l.c && l.folder && ["download", "ask"].includes(l.act));
    const p = await call("/download-plan", { method: "POST", body: { files: ask.map((l) => ({ folder: l.folder, rel: w.rel(l.it, l.c), size: l.c.size })) } });
    ask.forEach((l, i) => {
      const f = p.files[i];
      l.dest = f.dest;
      l.drive = f.drive === undefined ? null : p.drives[f.drive];
      if (f.running) return Object.assign(l, { act: "running", on: false });
      l.stop = f.error || (f.exists ? "Another file has this name in that folder. Rename or move it first" : "");
      if (l.stop && l.act === "download") l.on = false;
    });
  };
  const draw = async (first) => {
    const turn = ++drawing;
    const next = make();
    try {
      await place(next);
    } catch (e) {
      if (alive && turn === drawing) clear(body, h("div.err", `Couldn't look at your drives: ${e.message}`), h("div.smf-toolbar", h("button.smf-btn", { onclick: () => draw(first) }, "Try again")));
      return;
    }
    if (!alive || turn !== drawing) return; // (drawn again since, with more that is known)
    keep(next);
    lines = next;
    const foot = h("div.smf-get-foot", { "aria-live": "polite" });
    const go = h("button.smf-btn.primary", { onclick: () => start(go) });
    const count = () => {
      const s = sum(lines);
      const size = s.bytes ? ` (${s.unknown ? "over " : ""}${fmtSize(s.bytes)})` : "";
      clear(go, s.n ? `Download ${s.n}${size}` : "", s.n && s.use ? " and " : "", s.use ? `${s.n ? "use" : "Use"} ${s.use} you have` : "", !s.n && !s.use ? "Nothing ticked" : "");
      go.disabled = busy || (!s.n && !s.use) || s.short;
      clear(foot,
        s.drives.map((d) => h("div" + (d.after < 0 ? ".err" : ".smf-dim"), d.after < 0
          ? `Not enough room on ${d.name} (${fmtSize(-d.after)} too little). Untick something or free up space.`
          : `${d.name} ${fmtSize(d.free)} free` + (d.waiting ? `, ${fmtSize(d.waiting)} of it for downloads that are running` : "") + `, ${fmtSize(d.after)} left after this`)),
        s.unknown ? h("div.smf-dim", `${s.unknown === 1 ? "One file doesn't" : `${s.unknown} files don't`} say how big ${s.unknown === 1 ? "it is" : "they are"}, so ${s.unknown === 1 ? "it isn't" : "they aren't"} counted.`) : null);
    };
    const keyLine = (which) => {
      const n = lines.filter((l) => l.needs === which).length;
      if (!n) return null;
      const some = n === 1 ? "One of these" : `${n} of these`;
      return h("div.smf-warnline.smf-row.wrap", h("span", which === "civitai_token" ? `${some} may need your CivitAI API key.` : `${some} ${n === 1 ? "needs" : "need"} your HuggingFace token.`),
        h("button.smf-btn.small", { onclick: () => askKey(which, () => draw()) }, "Add key"));
    };
    const found = lines.filter((l) => l.c).length;
    clear(body,
      h("div.smf-dim.small", `${items.length} missing, ${found} found.${found ? " Exact matches are ticked; look at the others before you tick them." : ""}`),
      keyLine("civitai_token"), keyLine("hf_token"),
      h("div.smf-get-rows", lines.map((l) => row(l, count))),
      foot,
      h("div.smf-toolbar", go, h("button.smf-btn", { onclick: close }, "Cancel")));
    count();
    if (first) (go.disabled ? body.querySelector("input:not(:disabled)") || go : go).focus?.();
  };

  const row = (l, count) => {
    const { it, c } = l;
    const can = () => l.act === "use" || (l.act === "download" && l.folder && !l.stop);
    const tick = h("input", { type: "checkbox", checked: l.on && can(), disabled: !can(), "aria-label": `Get ${base(it.value)}`,
      onchange: () => { l.on = tick.checked; l.touched = true; count(); } });
    if (!can()) l.on = false;
    const set = () => { tick.disabled = !can(); if (!can()) l.on = false; tick.checked = l.on; count(); };
    const page = c?.page_url && /^https:\/\//.test(c.page_url) ? h("a.smf-link", { href: c.page_url, target: "_blank", rel: "noopener" }, "page ↗") : null;
    let note, say = l.why;
    if (l.act === "none") {
      say = l.note ? `The search failed: ${l.note}` : w.unasked(it) ? `Nothing found yet. ${w.unasked(it)}` : "No source found. If you know its page or download link, paste it here";
      const url = h("input.smf-input", { placeholder: "https:// link on CivitAI or HuggingFace", "aria-label": `Link for ${base(it.value)}`, value: typed.get(it) || "", oninput: () => typed.set(it, url.value), onkeydown: (e) => { if (e.key === "Enter") take(); } });
      const take = async () => {
        if (await w.link(it, url.value)) {
          l.touched = false;
          typed.delete(it);
          draw();
        }
      };
      note = h("div.smf-row", url, h("button.smf-btn.small", { onclick: take }, "Use link"));
    } else if (l.act === "running") {
      say = "Downloading now";
    } else if (l.mine && l.act === "here") {
      say = `${l.why}. Open the workflow to use it`;
    } else if (l.mine && l.act === "use") {
      say = l.why;
    } else if (l.act === "use" || l.act === "here") {
      say = l.act === "use" ? `Already here as ${c.local}: the workflow will use it` : `Already here as ${c.local}. Open the workflow to use it`;
    } else if (l.stop && l.folder && l.act === "download") say = l.stop;
    if (!l.folder && l.act === "download") {
      note = h("select.smf-select", { "aria-label": `Folder for ${base(it.value)}`, onchange: (e) => { it.folder = e.target.value || null; draw(); } },
        h("option", { value: "" }, "— choose folder —"), w.folders.map((f) => h("option", { value: f }, f)));
    } else if (c?.local && !it.lm && (l.mine || !c.local_sure) && w.open && l.act !== "running") {
      note = h("select.smf-select", { "aria-label": `What to do for ${base(it.value)}`,
        onchange: (e) => {
          l.act = e.target.value;
          l.touched = true;
          l.on = l.act !== "ask";
          set();
        } },
      [["ask", "— choose —"], ["use", "Use the one you have"], ...(l.mine ? [] : [["download", "Download this one"]])].map(([v, t]) => h("option", { value: v, selected: l.act === v, disabled: v === "download" && !!l.stop }, t)));
    }
    return h("div.smf-get-row", { title: l.dest || "" },
      tick,
      h("div.smf-get-main",
        h("b", { title: it.value }, base(it.value)),
        c && base(c.filename).toLowerCase() !== base(it.value).toLowerCase() && l.act !== "use" ? h("div.small", "→ ", c.filename) : null,
        h("div.small." + (l.act === "none" || l.stop || (c && !l.exact && l.act !== "running" && (l.mine || (l.act !== "use" && l.act !== "here"))) ? "smf-warnline" : "smf-dim"), say),
        note ? h("div", note) : null),
      h("div.smf-get-side.small",
        h("div", l.act === "running" ? pill("downloading") : l.act === "use" || l.act === "here" ? pill("already here", "ok") : c ? (c.size ? fmtSize(c.size) : "size unknown") : ""),
        h("div.smf-dim", l.folder, l.folder && page ? " · " : "", page)));
  };

  const start = async (go) => {
    if (busy) return;
    busy = true;
    go.disabled = true;
    const todoNow = lines.filter((l) => l.on);
    let started = 0, used = 0;
    for (const l of todoNow) {
      if (l.act === "use") {
        if (w.use(l.it, l.c.local)) used++;
      } else if (l.act === "download") {
        if (await w.download(l.it, { ...l.c, folder: l.folder })) started++;
      }
    }
    const failed = todoNow.length - started - used;
    if (started || used) {
      toast(failed ? "warn" : "success", [started ? `${started} downloading` : "", used ? `${used} already here` : ""].filter(Boolean).join(", "),
        (started ? "The workflow is pointed at each file when it arrives. " : "The workflow now uses the files you have. ") + (failed ? `${failed} couldn't be done.` : ""), 6000);
      close();
      w.done();
    } else {
      busy = false;
      if (todoNow.some((l) => l.act === "use")) toast("warn", "Nothing was changed", "The open workflow doesn't name these models any more.", 6000);
      draw();
    }
  };
  await draw(true);
}
