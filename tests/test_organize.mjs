// The pure parts of the Organize and Duplicates tabs (js/lib/organize.js) and of the Storage tab's notices
// (js/lib/storage.js): which duplicates a request names after "Keep this one instead", what Undo says when
// it couldn't put everything back, and what the storage tiers report from the background.
import { pathToFileURL, fileURLToPath } from "node:url";
const PLUGIN = process.argv[2] || fileURLToPath(new URL("..", import.meta.url));
const { dupChoice, undoNotice, undoQuestion, sayFiles } = await import(pathToFileURL(PLUGIN + "/js/lib/organize.js").href);
const { eventNotices } = await import(pathToFileURL(PLUGIN + "/js/lib/storage.js").href);
let fail = 0;
const ok = (c, m, got) => { console.log((c ? "PASS " : "FAIL ") + m + (c || got === undefined ? "" : ` got ${JSON.stringify(got)}`)); if (!c) fail++; };
const eq = (a, b, m) => ok(JSON.stringify(a) === JSON.stringify(b), m, a);

// ---------------------------------------------------------------- duplicates: one list for the rows and the request
const f = (id, size = 10) => ({ id, name: id + ".safetensors", size });
const groups = [
  { sha256: "aa", size: 10, keep: f("a1"), duplicates: [f("a2"), f("a3")] },
  { sha256: "bb", size: 20, keep: f("b1", 20), duplicates: [f("b2", 20)] },
];
let c = dupChoice(groups);
eq([c.ids, c.keep], [["a2", "a3", "b2"], ["a1", "b1"]], "a fresh scan: every duplicate is ticked, the scan's choice is kept");
eq(c.selected.reduce((n, x) => n + x.size, 0), 40, "the size to free is that of the ticked rows");

// "Keep this one instead" on a2: the old kept copy becomes a duplicate, a2 is never sent
c = dupChoice(groups, new Map([["aa", "a2"]]));
eq([c.groups[0].keep.id, c.groups[0].duplicates.map((x) => x.id)], ["a2", ["a1", "a3"]], "Keep this one instead: the chosen copy is the kept one, the scan's choice joins the duplicates");
eq([c.ids, c.keep], [["a1", "a3", "b2"], ["a2", "b1"]], "...the request names the chosen copy as kept and never as one to move");
ok(!c.ids.some((id) => c.keep.includes(id)), "no copy is both kept and sent");

// the same groups fetched again (a tab switch): the choice is applied to what the server sends, nothing is selected out of sight
const again = JSON.parse(JSON.stringify(groups));
c = dupChoice(again, new Map([["aa", "a2"]]), new Set(["a3"]));
eq([c.ids, c.keep], [["a1", "b2"], ["a2", "b1"]], "fetched again: the same choice, an unticked copy stays unticked");
eq(again[0].keep.id, "a1", "the fetched groups themselves are left as the server sent them");
for (const g of c.groups) ok(g.duplicates.every((x) => x.id !== g.keep.id) && new Set([g.keep.id, ...g.duplicates.map((x) => x.id)]).size === g.duplicates.length + 1, `group ${g.sha256}: every copy is shown once`);

// unticking everything in a group, a choice for a copy that isn't in the group any more, no scan yet
c = dupChoice(groups, new Map(), new Set(["a2", "a3", "b2"]));
eq(c.ids, [], "everything unticked: nothing is sent");
c = dupChoice(groups, new Map([["aa", "gone"], ["zz", "a3"]]));
eq([c.groups[0].keep.id, c.ids], ["a1", ["a2", "a3", "b2"]], "a choice that names no copy of the group falls back to the scan's");
eq(dupChoice(undefined), { groups: [], selected: [], ids: [], keep: [] }, "no scan yet");
// every row of a group can never be sent: the kept copy has no tick box
for (const keep of ["a1", "a2", "a3"]) {
  c = dupChoice(groups, new Map([["aa", keep]]));
  ok(c.ids.filter((id) => id.startsWith("a")).length === 2 && !c.ids.includes(keep), `whichever copy is kept (${keep}), the other two are the most that can be sent`);
}

// ---------------------------------------------------------------- Undo: what it says
let n = undoNotice({ ok: true, restored: 4, failed: [], left: 0 });
eq([n.severity, n.title], ["success", "Undone"], "everything back: a green notice");
n = undoNotice({ ok: true, restored: 0, failed: [], left: 0 });
eq([n.severity, n.text], ["success", "Everything was already back."], "nothing to do: said so");
n = undoNotice({ ok: false, restored: 0, failed: [{ name: "a.safetensors", reason: "drive F: isn't connected" }], left: 1, error: "…" });
eq([n.severity, n.title], ["warn", "Nothing was put back"], "nothing could be put back: a warning, not green");
ok(n.text.includes("a.safetensors (drive F: isn't connected)") && n.text.includes("stays in the history"), "...with the file, the reason, and that the run is kept", n.text);
n = undoNotice({ ok: false, restored: 2, failed: [1, 2, 3, 4, 5].map((i) => ({ name: `m${i}.safetensors`, reason: "in use by ComfyUI or another app" })), left: 5 });
eq([n.severity, n.title], ["warn", "Not everything was put back"], "some put back, some not: a warning");
ok(n.text.startsWith("2 file(s) put back. 5 left where they are: m1.safetensors (in use by ComfyUI or another app)") && n.text.includes("and 2 more"), "...the first reasons are shown and the rest counted", n.text);
n = undoNotice({ ok: false, error: "Nothing to undo" });
eq([n.severity, n.title, n.text], ["error", "Undo failed", "Nothing to undo"], "no run to undo: the server's message");
eq(sayFiles([{ name: "a", reason: "x" }, { reason: "y" }], 1), "a (x) and 1 more", "a list of files with reasons, cut after the first few");

let q = undoQuestion({ id: "r1", kind: "organize", time: 1766400000, count: 3, unfinished: false });
ok(q.startsWith("Put 3 model(s) back where they were before this run (organize, ") && !q.includes("cut short") && !q.includes("archive drive"), "the question names what will happen: how many, which run", q);
q = undoQuestion({ id: "r2", kind: "archive", time: 1766400000, count: 12, unfinished: true });
ok(q.includes("cut short") && q.includes("copied between the SSD and the archive drive") && q.includes("minutes"), "an archive run: it copies between drives and takes a while; a cut-short run is named as one", q);

// ---------------------------------------------------------------- storage tiers: what happened in the background
let ev = eventNotices([{ kind: "restored", auto: true, name: "a.safetensors" }]);
eq(ev, [], "a model that came back by itself has its own notice (not from here)");
ev = eventNotices([{ kind: "error", after_use: true, no_room: true, name: "big.safetensors", error: "Not enough room on C:: 3.0 GB is free and this copy needs 23.5 GB. big.safetensors stays on the archive drive, where it still loads" }]);
eq([ev.length, ev[0].severity, ev[0].title], [1, "warn", "No room on the SSD to bring a model back"], "no room on the SSD: one warning");
ok(ev[0].text.includes("big.safetensors") && ev[0].text.includes("Nothing was copied") && ev[0].text.includes("free some space"), "...that says nothing was copied and what to do", ev[0].text);
ev = eventNotices([{ kind: "error", after_use: true, name: "a.safetensors", error: "restore after use failed: in use" }]);
eq([ev.length, ev[0].title, ev[0].text], [1, "Couldn't bring back", "a.safetensors: restore after use failed: in use"], "another failure after use keeps its notice");
ev = eventNotices([{ kind: "error", name: "a.safetensors", error: "restore after use failed: x" }]);
eq(ev.length, 1, "...also as an older server reports it");
ev = eventNotices([{ kind: "error", name: "a.safetensors", error: "Not enough space on the archive drive" }]);
eq(ev, [], "a failed job is shown by the job itself, not here");
ev = eventNotices([{ kind: "stayed", name: "a.safetensors", files: ["C:/loras/a.txt"] }]);
eq([ev.length, ev[0].severity], [1, "warn"], "notes that couldn't follow their model: one warning");
ok(ev[0].text.includes("a.safetensors") && ev[0].text.includes("C:/loras/a.txt"), "...that says which file is still where", ev[0].text);
ev = eventNotices([{ kind: "connected", folders: 3 }]);
eq([ev.length, ev[0].title], [1, "Archive drive connected"], "the archive drive was plugged in: said once");

console.log(fail ? `\nFAILED: ${fail}` : "\nALL PASSED");
process.exit(fail ? 1 : 0);
