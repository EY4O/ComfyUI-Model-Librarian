import { call, ctx, h, clear, fmtSize, toast, lmRescan } from "./util.js";
import { askKey, KEYS } from "./getmissing.js";

const listeners = new Set();
let timer = null;
let lastJobs = [];
let trayEl = null;
const announced = new Set();
let firstPoll = true;

export function onJobsChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

// What was waiting for this download (map: job id -> whatever it was for). Retry gives a download a new number and
// keeps the old ones in `was`; one that failed goes on waiting, so a Retry that works still does what it was for.
export function waitingFor(map, job) {
  const id = [job.id, ...(job.was || [])].find((x) => map.has(x));
  if (id === undefined) return null;
  const it = map.get(id);
  map.delete(id);
  if (job.status !== "done") map.set(job.id, it);
  return it;
}

export const isRunning = (j) => ["queued", "downloading", "verifying"].includes(j.status);

export function jobs() {
  return lastJobs;
}

export async function startDownload(payload) {
  const { job } = await call("/download", { method: "POST", body: payload });
  poll();
  return job;
}

export async function poll() {
  clearTimeout(timer);
  try {
    const { jobs } = await call("/jobs");
    if (firstPoll) {
      firstPoll = false;
      jobs.filter((j) => ["done", "error"].includes(j.status)).forEach((j) => announced.add(j.id));
    }
    const finishedNow = jobs.filter(
      (j) => ["done", "error"].includes(j.status) && !announced.has(j.id)
    );
    lastJobs = jobs;
    for (const j of finishedNow) {
      announced.add(j.id);
      if (j.status === "done") toast("success", "Downloaded", j.rel, 3000);
      else toast("error", "Download failed", `${j.rel}: ${j.error}`, 8000);
    }
    const doneNow = finishedNow.filter((j) => j.status === "done");
    if (doneNow.length) {
      lmRescan(doneNow.map((j) => j.folder));
      try {
        await ctx.app.refreshComboInNodes?.();
      } catch (e) {
        console.warn(e);
      }
    }
    renderTray();
    listeners.forEach((fn) => fn(jobs, finishedNow));
    const active = jobs.some((j) => ["queued", "downloading", "verifying"].includes(j.status));
    timer = setTimeout(poll, active ? 1000 : 5000);
  } catch (e) {
    timer = setTimeout(poll, 5000);
  }
}

export function mountTray(el) {
  trayEl = el;
  renderTray();
}

const retry = (j) => call(`/jobs/${j.id}/retry`, { method: "POST" }).then(poll).catch((e) => toast("error", "Retry failed", e.message));

function renderTray() {
  if (!trayEl) return;
  const isActive = (j) => ["queued", "downloading", "verifying"].includes(j.status);
  const retryable = (j) => ["error", "cancelled", "interrupted"].includes(j.status);
  // active and retryable ones need attention; show just the last few finished
  const shown = lastJobs.filter((j) => isActive(j) || retryable(j))
    .concat(lastJobs.filter((j) => j.status === "done").slice(0, 3));
  if (!shown.length) {
    clear(trayEl);
    trayEl.style.display = "none";
    return;
  }
  trayEl.style.display = "";
  clear(
    trayEl,
    h("div.smf-tray-head",
      h("b", "Downloads"),
      h("button.smf-btn.small", { title: "Remove finished, failed and interrupted downloads from this list (partial files stay; clean them up in Settings)",
        onclick: async () => { await call("/jobs/clear", { method: "POST" }); poll(); } }, "Clear list")
    ),
    shown.map((j) => {
      const pct = j.total ? Math.min(100, (100 * j.done) / j.total) : 0;
      const active = ["queued", "downloading", "verifying"].includes(j.status);
      return h("div.smf-job." + j.status,
        h("div.smf-job-row",
          h("span.smf-job-name", { title: j.dest }, j.rel),
          h("span.smf-job-meta",
            j.status === "downloading"
              ? `${fmtSize(j.done)} / ${j.total ? fmtSize(j.total) : "?"} · ${fmtSize(j.speed)}/s`
              : j.status === "error" ? "Failed" : j.status),
          active ? h("button.smf-btn.small.ghost", { onclick: () => call(`/jobs/${j.id}/cancel`, { method: "POST" }).then(poll) }, "Cancel") : null,
          retryable(j) ? h("button.smf-btn.small", {
            title: j.partial_gone ? "Starts from the beginning" : "Goes on from the part already downloaded while it can be checked against the file at the link; otherwise it starts again and says so",
            onclick: () => retry(j),
          }, "Retry") : null,
          // refused for something you can do from here
          retryable(j) && KEYS[j.needs] ? h("button.smf-btn.small.primary", { title: `Add your ${KEYS[j.needs].name}, then every download that needs it is tried again`,
            onclick: () => askKey(j.needs, () => lastJobs.filter((x) => retryable(x) && x.needs === j.needs).forEach(retry)) }, "Add key") : null,
          retryable(j) && j.needs === "license" && /^https:\/\//.test(j.page_url || "") ? h("a.smf-btn.small.primary", { href: j.page_url, target: "_blank", rel: "noopener",
            title: "Accept the license on this page, then press Retry" }, "Open license page ↗") : null
        ),
        h("div.smf-bar", h("div", { style: { width: (j.status === "done" ? 100 : pct) + "%" } })),
        // a Retry that couldn't go on with the part it had says why it began again
        j.restarted ? h("div.smf-job-meta", j.restarted) : null,
        j.error ? h("div.smf-job-err", j.error) : null
      );
    })
  );
}
