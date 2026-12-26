// librarian.eternalpose.io: copy buttons, videos that play only while they're on screen, the top bar's current tab,
// wires between node pins and the sample workflow's "Download all". The page reads fine without any of it.
// Each part below stands on its own: the copy buttons, the videos and the top bar's tabs are set up first, so they
// work even where the sample workflow isn't on the page.
(() => {
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;
  // the stylesheet's own breakpoints, asked the same way (max-width), so the two agree at exactly 960 and 720px
  const oneColumn = matchMedia("(max-width: 960px)"), phone = matchMedia("(max-width: 720px)");

  // ---------------------------------------------------------------- copy buttons
  // (the button holds both its labels in one cell, so it keeps its width; the status line is emptied each time, or a
  // second copy would say the same words and not be read out)
  const say = document.getElementById("copy-status");
  const tell = (words) => { if (say) say.textContent = words; };
  document.querySelectorAll("[data-copy]").forEach((btn) => {
    const answer = btn.querySelector(".swap > :last-child"), code = document.getElementById(btn.dataset.copy);
    if (!answer || !code) return;
    let back = 0;
    btn.addEventListener("click", async () => {
      let done = "Copied", said = "Install command copied";
      try { await navigator.clipboard.writeText(code.textContent); }
      catch { getSelection().selectAllChildren(code); done = "Selected"; said = "Install command selected; press Ctrl+C to copy"; }
      answer.textContent = done;
      btn.classList.add("copied");
      tell("");
      setTimeout(() => tell(said), 60);
      clearTimeout(back);
      back = setTimeout(() => { btn.classList.remove("copied"); answer.textContent = "Copied"; tell(""); }, 1600);
    });
  });

  // ---------------------------------------------------------------- the changelog: everything, what was added or what was fixed
  const log = document.querySelector(".changes"), choose = document.querySelector(".log-show");
  if (log && choose) {
    choose.hidden = false;
    choose.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-show]");
      if (!btn) return;
      log.dataset.show = btn.dataset.show;
      for (const b of choose.children) b.setAttribute("aria-pressed", String(b === btn));
    });
  }

  // ---------------------------------------------------------------- videos play only while visible
  // (each lies over its still picture and carries its own controls in the markup, for a browser without scripts)
  document.querySelectorAll("video[data-autoplay]").forEach((v) => {
    const toggle = v.parentElement.querySelector(".media-toggle");
    if (reduce || !toggle || !("IntersectionObserver" in window)) { v.preload = "metadata"; return; }  // (its own controls stay)
    v.controls = false;
    // a loop longer than five seconds needs a way to stop it (WCAG 2.2.2). The button says what the video is doing,
    // whoever paused or started it
    let held = false;   // the reader pressed Pause: it waits for their Play
    let asked = false;  // the reader pressed Play with less than 40% of it on screen: it plays until it has left the screen
    let ratio = 0;
    let soon = 0;       // it starts once it has been on screen for a moment, so scrolling past fetches nothing
    const show = () => {
      toggle.querySelector("use").setAttribute("href", v.paused ? "#i-resume" : "#i-pause");
      toggle.querySelector("span").textContent = v.paused ? "Play" : "Pause";
    };
    v.addEventListener("play", show);
    v.addEventListener("pause", show);
    toggle.hidden = false;
    toggle.addEventListener("click", () => {
      // (a play cut short by a pause says AbortError: nothing is wrong. Anything else: the browser's own controls, alone)
      if (v.paused) { held = false; asked = ratio < 0.4; v.play().catch((e) => { if (e.name !== "AbortError") { v.controls = true; toggle.hidden = true; } }); }
      else { held = true; asked = false; v.pause(); }
    });
    new IntersectionObserver((entries) => {
      ratio = entries[entries.length - 1].intersectionRatio;
      clearTimeout(soon);
      if (ratio <= 0) { asked = false; v.pause(); }
      else if (ratio >= 0.4) { if (!held) soon = setTimeout(() => v.play().catch(() => {}), 300); }  // (refused: the button says Play)
      else if (!asked) v.pause();
    }, { threshold: [0, 0.4] }).observe(v);
    show();
  });

  // ---------------------------------------------------------------- the top bar's current tab follows the reader
  const tabs = [...document.querySelectorAll('.tabs a[href^="#"]')];
  const sections = tabs.map((t) => document.getElementById(t.hash.slice(1))).filter((s) => s && s.id !== "top");  // (those with a tab here, in page order)
  function currentTab() {
    if (!sections.length) return;
    const past = sections.filter((s) => s.getBoundingClientRect().top < innerHeight * 0.5);  // the last one reached
    const at = past.length ? `#${past[past.length - 1].id}` : "#top";
    for (const t of tabs) t.getAttribute("href") === at ? t.setAttribute("aria-current", "location") : t.removeAttribute("aria-current");
  }
  addEventListener("scroll", () => requestAnimationFrame(currentTab), { passive: true });
  addEventListener("hashchange", currentTab);
  currentTab();

  // ---------------------------------------------------------------- wires and the sample workflow: only where both are
  const main = document.querySelector("main");
  const svg = document.querySelector("svg.wires");
  const graph = document.getElementById("graph");
  if (!main || !svg || !graph || !document.getElementById("run")) return;
  const NS = "http://www.w3.org/2000/svg";
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();

  // from pin, to pin, wire colour (ComfyUI slot-type colours: a link only joins slots of one type), kind: "hero" wires wait for the models; "flow" wires draw as you reach them
  const WIRES = [
    ["p-ckpt-model", "p-lora-in", "--w-model", "hero"],
    ["p-lora-model", "p-ks-in", "--w-model", "hero"],
    ["p-ks-out", "p-dec-samples", "--w-latent", "hero"],
    ["p-ckpt-vae", "p-dec-vae", "--w-vae", "hero"],
    ["p-dec-out", "p-save-in", "--w-image", "hero"],
    ["p-panel-out", "p-wf-in", "--w-model", "flow"],
    ["p-wf-out", "p-ext-in", "--w-model", "flow"],
    ["p-ext-out", "p-lib-in", "--w-model", "flow"],
    ["p-lib-out", "p-st-in", "--w-library", "flow"],
    ["p-st-out", "p-rec-in", "--w-library", "flow"],
    ["p-rec-out", "p-info-in", "--w-image", "flow"],
    ["p-info-out", "p-gal-in", "--w-image", "flow"],
  ];
  const paths = new Map();
  const drawn = new Set();

  function point(id) {
    const el = document.getElementById(id);
    if (!el || !el.offsetParent) return null;
    const r = el.getBoundingClientRect(), m = main.getBoundingClientRect();
    return { x: r.left + r.width / 2 - m.left, y: r.top + r.height / 2 - m.top };
  }

  const wireGroup = document.createElementNS(NS, "g");
  const mask = document.createElementNS(NS, "mask");
  mask.id = "wire-cut";
  mask.setAttribute("maskUnits", "userSpaceOnUse");
  mask.setAttribute("x", "0");  // the default region starts at -10%, which would clip the page's right-hand tenth
  mask.setAttribute("y", "0");
  const defs = document.createElementNS(NS, "defs");
  defs.appendChild(mask);
  svg.append(defs, wireGroup);
  wireGroup.setAttribute("mask", "url(#wire-cut)");

  function cutAroundText() {
    const m = main.getBoundingClientRect(), pad = 14;
    const rects = [`<rect x="0" y="0" width="${main.scrollWidth}" height="${main.scrollHeight}" fill="#fff"/>`];
    // one column (960px and under) puts text between the nodes a wire joins; side by side, wires only ever pass the caption
    const cut = oneColumn.matches ? ".step-text, .graph .caption" : ".graph .caption";
    document.querySelectorAll(cut).forEach((el) => {
      const r = el.getBoundingClientRect();
      if (!r.width) return;
      rects.push(`<rect x="${r.left - m.left - pad}" y="${r.top - m.top - pad}" width="${r.width + pad * 2}" height="${r.height + pad * 2}" rx="12" fill="#000"/>`);
    });
    mask.setAttribute("width", main.scrollWidth);
    mask.setAttribute("height", main.scrollHeight);
    mask.innerHTML = rects.join("");
  }

  // a polyline with its corners rounded (radius r, smaller where a segment is short)
  function rounded(pts, r) {
    let d = `M${pts[0][0]},${pts[0][1]}`;
    for (let i = 1; i < pts.length - 1; i++) {
      const [px, py] = pts[i - 1], [x, y] = pts[i], [nx, ny] = pts[i + 1];
      const k = Math.min(r, Math.hypot(x - px, y - py) / 2, Math.hypot(nx - x, ny - y) / 2);
      const ux = Math.sign(x - px), uy = Math.sign(y - py), vx = Math.sign(nx - x), vy = Math.sign(ny - y);
      d += ` L${x - ux * k},${y - uy * k} Q${x},${y} ${x + vx * k},${y + vy * k}`;
    }
    const [lx, ly] = pts[pts.length - 1];
    return d + ` L${lx},${ly}`;
  }

  // back-links that share a column on phones (everything stacks) get separate lanes so their verticals don't overlap
  const backLanes = new Map([["p-ckpt-vaep-dec-vae", 1]]);

  function layout() {
    svg.setAttribute("width", main.scrollWidth);
    svg.setAttribute("height", main.scrollHeight);
    cutAroundText();
    const narrow = phone.matches;
    for (const [from, to, colour, kind] of WIRES) {
      const a = point(from), b = point(to);
      let p = paths.get(from + to);
      if (!a || !b) { if (p) p.style.display = "none"; continue; }
      if (!p) {
        p = document.createElementNS(NS, "path");
        p.setAttribute("stroke", css(colour));
        p.dataset.kind = kind;
        p.dataset.from = from;
        p.dataset.to = to;
        wireGroup.appendChild(p);
        paths.set(from + to, p);
      }
      p.style.display = "";
      if ((kind === "hero" || narrow) && b.x < a.x + 40) {
        // the target sits below or left of the source (same column): a curve would run behind both nodes,
        // so go round them through the gaps, like ComfyUI's straight links. Each back-link gets its own lane.
        const lane = backLanes.get(from + to) || 0, off = (narrow ? 14 : 18) + lane * 8;
        const gapY = nodeOf(to).getBoundingClientRect().top - main.getBoundingClientRect().top - (narrow ? 11 : 12);
        p.setAttribute("d", rounded([[a.x, a.y], [a.x + off, a.y], [a.x + off, gapY], [b.x - off, gapY], [b.x - off, b.y], [b.x, b.y]], 8));
      } else {
        // like ComfyUI's own wires: out to the right, in from the left, but never looping off the page
        const dx = Math.min(narrow ? 44 : 160, Math.max(narrow ? 36 : 70, Math.abs(b.x - a.x) * 0.45));
        p.setAttribute("d", `M${a.x},${a.y} C${a.x + dx},${a.y} ${b.x - dx},${b.y} ${b.x},${b.y}`);
      }
      if (kind === "flow" && !reduce) {
        const len = p.getTotalLength();
        p.style.strokeDasharray = len;
        if (!drawn.has(p)) p.style.strokeDashoffset = len;
      }
    }
    heroWires();
    reveal();
  }

  // ---------------------------------------------------------------- flow wires draw when their target node comes up the screen
  // (a plain scroll check: it also holds on phones, where the page is many screens tall)
  const nodeOf = (pinId) => document.getElementById(pinId)?.closest(".node");
  const onScreen = (el, at) => { const r = el.getBoundingClientRect(); return r.top < innerHeight * at && r.bottom > 0; };
  let nudged = false;

  function reveal() {
    if (reduce) return;
    for (const p of paths.values()) {
      if (p.dataset.kind !== "flow" || drawn.has(p)) continue;
      const node = nodeOf(p.dataset.to);
      if (node && onScreen(node, 0.85)) {
        drawn.add(p);
        p.classList.add("drawing");
        p.addEventListener("transitionend", (e) => {
          if (e.propertyName !== "stroke-dashoffset") return;
          document.getElementById(p.dataset.to)?.animate([{ transform: "scale(1)" }, { transform: "scale(1.6)" }, { transform: "scale(1)" }],
            { duration: 360, easing: "cubic-bezier(0.23, 1, 0.32, 1)" });
        }, { once: true });
        requestAnimationFrame(() => { p.style.strokeDashoffset = 0; });
      }
    }
    // the sample workflow waits for the reader; when its button is on screen it glows: twice until it's first
    // played in this browser, once on a visit after that
    if (state === "missing" && !nudged && onScreen(runBtn, 0.92)) {
      nudged = true;
      setTimeout(() => { if (state === "missing") runBtn.classList.add(played() ? "nudge" : "beckon"); }, 900);
    }
  }
  addEventListener("scroll", () => requestAnimationFrame(reveal), { passive: true });

  // ---------------------------------------------------------------- the sample workflow
  const runBtn = document.getElementById("run");
  const status = document.getElementById("run-status");
  const count = document.getElementById("ml-count");
  const ksBar = document.getElementById("ks-bar");
  let state = "missing"; // missing | running | done
  graph.classList.add("armed"); // without this script the sample picture simply shows
  // what the workflow makes: one of these at random, and another each time it runs again (site/hero, krea2-01 to -11),
  // with a seed of its own (always 10 digits, so the KSampler node keeps its width). The page's own <img> holds an
  // empty picture until here, so the one picked is the only one fetched; without scripts a <noscript> shows the first
  const PICTURES = ["a grumpy sunflower holding an umbrella in the rain", "a frog in a raincoat photographing dragonflies in the rain",
    "a Siamese cat in a yellow raincoat pruning tulips", "a fairy holding an armful of dandelions", "a skeleton in a polka-dot dress with a pink ice cream and umbrella",
    "a lion cub in purple sunglasses lounging on a turtle", "a green goblin grinning up through wild pale hair", "a steam train pushing through a blizzard",
    "a frog mage in a white robe with a golden staff", "a demon girl with glowing horns and veins", "a koala in a police uniform, smoking"];
  const picture = document.getElementById("ks-picture"), seed = document.getElementById("ks-seed");
  let shown = -1;
  function pickPicture(after = 0) {
    let k = Math.floor(Math.random() * PICTURES.length);
    if (k === shown) k = (k + 1) % PICTURES.length;  // (never the same one twice in a row)
    shown = k;
    seed.textContent = String(1e9 + Math.floor(Math.random() * 3294967295));  // (1,000,000,000 to 4,294,967,294)
    const swap = () => {
      picture.src = `site/hero/krea2-${String(k + 1).padStart(2, "0")}.webp`;
      picture.alt = `The picture this workflow makes: ${PICTURES[k]}.`;
    };
    if (after) setTimeout(swap, after); else swap();  // (on Run again: once the last picture has faded out)
  }
  pickPicture();
  const PLAYED = "ml-site-played"; // (this browser has played the sample workflow: its button stops beckoning)
  const played = () => { try { return localStorage.getItem(PLAYED) === "1"; } catch { return false; } };

  // a loader's wires light as soon as its model is in place; the rest light when the workflow can run
  function heroWires() {
    for (const p of paths.values()) {
      if (p.dataset.kind !== "hero") continue;
      const from = nodeOf(p.dataset.from);
      p.classList.toggle("dim", from.hasAttribute("data-missing") ? from.classList.contains("is-missing") : state !== "done");
    }
  }

  const wait = (ms) => new Promise((done) => setTimeout(done, ms));
  // steady progress, like a real download; started by the reader, so it plays under reduced motion too
  const tween = (ms, step) => new Promise((done) => {
    const t0 = performance.now();
    const tick = (t) => {
      const k = Math.min(1, (t - t0) / ms);
      step(k);
      k < 1 ? requestAnimationFrame(tick) : done();
    };
    requestAnimationFrame(tick);
  });

  function setPill(pill, ok) {
    pill.classList.toggle("missing", !ok);
    pill.classList.toggle("ok", ok);
    pill.textContent = ok ? "OK" : "Missing";
  }

  function reset() {
    state = "missing";
    graph.classList.remove("done");
    graph.querySelectorAll("[data-missing]").forEach((n) => n.classList.add("is-missing"));
    graph.querySelectorAll("[data-pill]").forEach((p) => setPill(p, false));
    graph.querySelectorAll("[data-row]").forEach((row) => {
      row.classList.remove("verifying");
      const size = row.querySelector(".size");
      row.querySelector(".bar-fill").style.transform = "scaleX(0)";
      size.textContent = `0 of ${size.dataset.size}`;
    });
    ksBar.style.transform = "scaleX(0)";
    pickPicture(450);  // a new seed, and another picture for when this run's done (the last one's fade is 400ms)
    count.textContent = "2 missing";
    heroWires();
  }

  async function run() {
    if (state === "running") return;
    if (state === "done") reset();
    state = "running";
    runBtn.setAttribute("aria-disabled", "true");  // (not disabled: that would take the keyboard's place on the page away)
    runBtn.classList.remove("nudge", "beckon");
    try { localStorage.setItem(PLAYED, "1"); } catch {}
    status.textContent = "Downloading from CivitAI into checkpoints and loras…";
    // both download side by side; each is checked, then its loader node comes good on its own
    await Promise.all([...graph.querySelectorAll("[data-row]")].map(async (row) => {
      const size = row.querySelector(".size"), fill = row.querySelector(".bar-fill");
      const [num, unit] = size.dataset.size.split(" ");
      const total = parseFloat(num), dp = unit === "GB" ? 2 : 0;
      await tween(+row.dataset.ms, (k) => {
        fill.style.transform = `scaleX(${k})`;
        size.textContent = `${(total * k).toFixed(dp)} of ${size.dataset.size}`;
      });
      row.classList.add("verifying");
      await wait(800);
      row.classList.remove("verifying");
      setPill(row.querySelector("[data-pill]"), true);
      const node = document.getElementById(row.dataset.node);
      node.classList.remove("is-missing");
      setPill(node.querySelector("[data-pill]"), true);
      count.textContent = `${graph.querySelectorAll("[data-row] [data-pill].missing").length} missing`;
      heroWires();
    }));
    state = "done";
    heroWires();
    status.textContent = "Both in place and checked. Queueing the workflow…";
    await wait(400);
    await tween(2200, (k) => { ksBar.style.transform = `scaleX(${k})`; });
    graph.classList.add("done");
    status.textContent = "Done: the workflow runs.";
    runBtn.removeAttribute("aria-disabled");
    runBtn.classList.add("ran");
  }

  runBtn.addEventListener("click", run);

  // ---------------------------------------------------------------- keep the wires on their pins
  let raf = 0;
  const relayout = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(layout); };
  new ResizeObserver(relayout).observe(main);
  addEventListener("load", relayout);
  if (document.fonts) document.fonts.ready.then(relayout);
  layout();
})();
