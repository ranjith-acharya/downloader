"use strict";

const $ = (id) => document.getElementById(id);
const POLL_MS = 750;
const TYPING_DEBOUNCE_MS = 600;
const TERMINAL = ["completed", "failed", "cancelled"];
const LOOKS_LIKE_YOUTUBE = /(?:youtube\.com|youtu\.be|youtube-nocookie\.com)\/\S/i;

const state = {
  url: null,
  formats: [],
  tab: "video",
  jobId: null,
  jobKey: null,        // which format row owns the running job
  jobSnapshot: null,
  savedInRow: null,    // { key, filename, jobId } after a success
  stalledInRow: null,  // { key, jobId } after the connection dropped mid-file
};

let pollTimer = null;
let typingTimer = null;
let lastProbedUrl = null;

// ---------- transport ----------

async function api(path, options = {}) {
  const res = await fetch(path, options);
  if (res.status === 204) return null;
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    throw (body && body.error) || { message: `Request failed (${res.status})` };
  }
  return body;
}

const postJSON = (path, payload) =>
  api(path, { method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify(payload || {}) });

// ---------- formatting ----------

function humanSize(bytes) {
  if (!bytes) return "size unknown";
  const mb = bytes / 1e6;
  return mb >= 1000 ? `${(mb / 1000).toFixed(2)} GB` : `${mb.toFixed(0)} MB`;
}

function humanSpeed(bytesPerSec) {
  if (!bytesPerSec) return "—";
  const mb = bytesPerSec / 1e6;
  return mb >= 1 ? `${mb.toFixed(1)} MB/s` : `${(bytesPerSec / 1e3).toFixed(0)} KB/s`;
}

function humanEta(seconds) {
  if (seconds === null || seconds === undefined) return "—";
  const m = Math.floor(seconds / 60), s = Math.floor(seconds % 60);
  return m ? `${m}m ${s}s` : `${s}s`;
}

// ---------- errors ----------

function showError(err) {
  const box = $("error");
  box.innerHTML = "";
  const strong = document.createElement("strong");
  strong.textContent = err.message || "Something went wrong.";
  box.appendChild(strong);
  if (err.hint) {
    const span = document.createElement("span");
    span.textContent = err.hint;
    box.appendChild(span);
  }
  box.hidden = false;
}

const clearError = () => { $("error").hidden = true; };

// ---------- probing ----------

async function doProbe(url) {
  clearError();
  lastProbedUrl = url;
  $("probe-btn").disabled = true;
  $("probe-btn").textContent = "Reading…";
  try {
    const data = await postJSON("/api/probe", { url });
    state.url = url;
    state.formats = data.formats;
    state.savedInRow = null;
    state.stalledInRow = null;
    renderMedia(data.media);
    renderDetails(data.media);
    renderWarnings(data.warnings);
    renderTabs();
    renderFormats();
    renderRaw(data.raw_formats);
    $("formats").hidden = false;
  } catch (err) {
    showError(err);
    lastProbedUrl = null;   // let them retry the same URL after a failure
    state.formats = [];
    $("media").hidden = $("formats").hidden = true;
    $("warnings").hidden = $("details").hidden = true;
  } finally {
    $("probe-btn").disabled = false;
    $("probe-btn").textContent = "Get formats";
  }
}

function maybeAutoProbe() {
  const url = $("url").value.trim();
  if (!url || url === lastProbedUrl) return;
  // Only fire once it plausibly looks like a link, so typing doesn't probe
  // half a URL. The server remains the authority on what is valid.
  if (!LOOKS_LIKE_YOUTUBE.test(url)) return;
  doProbe(url);
}

$("url").addEventListener("paste", () => setTimeout(maybeAutoProbe, 0));
$("url").addEventListener("input", () => {
  clearTimeout(typingTimer);
  typingTimer = setTimeout(maybeAutoProbe, TYPING_DEBOUNCE_MS);
});

$("probe-form").addEventListener("submit", (event) => {
  event.preventDefault();
  clearTimeout(typingTimer);
  const url = $("url").value.trim();
  if (url) doProbe(url);
});

// ---------- media + warnings ----------

function renderMedia(media) {
  $("thumb").src = media.thumbnail || "";
  $("title").textContent = media.title;
  $("byline").textContent =
    [media.uploader, media.duration_text].filter(Boolean).join(" · ");
  $("stats").textContent = [
    media.view_count_text && `${media.view_count_text} views`,
    media.like_count_text && `${media.like_count_text} likes`,
    media.upload_date_text,
  ].filter(Boolean).join(" · ");
  $("media").hidden = false;
}

// ---------- video details ----------

// Collapsed by default so the format list stays the first thing you see, but
// the choice sticks across probes for anyone who wants it open.
let detailsOpen = false;

function renderDetails(media) {
  const description = (media.description || "").trim();
  const tags = media.tags || [];
  const categories = media.categories || [];

  $("description").textContent = description;
  $("description-block").hidden = !description;

  fillChips($("tags"), tags);
  $("tag-count").textContent = tags.length ? `(${tags.length})` : "";
  $("tags-block").hidden = !tags.length;

  fillChips($("categories"), categories);
  $("categories-block").hidden = !categories.length;

  $("no-details").hidden = Boolean(description || tags.length || categories.length);
  $("details").hidden = false;
  applyDetailsOpen();
}

function fillChips(container, values) {
  container.innerHTML = "";
  for (const value of values) {
    const chip = document.createElement("span");
    chip.className = "chip";
    chip.textContent = value;
    container.appendChild(chip);
  }
}

function applyDetailsOpen() {
  $("details-body").hidden = !detailsOpen;
  $("toggle-details").textContent = detailsOpen ? "Hide" : "Show";
}

$("toggle-details").addEventListener("click", () => {
  detailsOpen = !detailsOpen;
  applyDetailsOpen();
});

async function copyToClipboard(text, button) {
  const original = button.textContent;
  try {
    await navigator.clipboard.writeText(text);
    button.textContent = "Copied";
  } catch {
    button.textContent = "Couldn't copy";
  }
  setTimeout(() => { button.textContent = original; }, 1500);
}

$("copy-description").addEventListener("click", (event) =>
  copyToClipboard($("description").textContent, event.currentTarget));

$("copy-tags").addEventListener("click", (event) => {
  const tags = [...$("tags").querySelectorAll(".chip")].map((c) => c.textContent);
  copyToClipboard(tags.join(", "), event.currentTarget);
});

function renderWarnings(warnings) {
  const box = $("warnings");
  box.innerHTML = "";
  if (!warnings || !warnings.length) { box.hidden = true; return; }
  for (const text of warnings) {
    const p = document.createElement("p");
    p.textContent = text;
    box.appendChild(p);
  }
  box.hidden = false;
}

// ---------- tabs ----------

const formatsFor = (kind) => state.formats.filter((f) => f.kind === kind);

function renderTabs() {
  for (const tab of document.querySelectorAll(".tab")) {
    const kind = tab.dataset.kind;
    const count = formatsFor(kind).length;
    tab.textContent = `${kind === "video" ? "Video" : "Audio"} (${count})`;
    tab.classList.toggle("is-active", kind === state.tab);
  }
}

for (const tab of document.querySelectorAll(".tab")) {
  tab.addEventListener("click", () => {
    state.tab = tab.dataset.kind;
    renderTabs();
    renderFormats();
  });
}

// ---------- format rows ----------

function renderFormats() {
  const list = $("format-list");
  list.innerHTML = "";
  const rows = formatsFor(state.tab);

  const empty = $("empty-tab");
  if (!rows.length) {
    empty.textContent = state.tab === "audio"
      ? "This video has no audio-only formats."
      : "This video has no downloadable video formats.";
    empty.hidden = false;
    return;
  }
  empty.hidden = true;

  for (const fmt of rows) list.appendChild(buildRow(fmt));
}

function buildRow(fmt) {
  const li = document.createElement("li");
  li.dataset.key = fmt.key;

  const main = document.createElement("div");
  main.className = "row-main";

  const label = document.createElement("div");
  label.className = "label";
  label.textContent = fmt.label;
  main.appendChild(label);

  if (fmt.note) {
    const note = document.createElement("div");
    note.className = "note";
    note.textContent = fmt.note;
    main.appendChild(note);
  }
  li.appendChild(main);

  const size = document.createElement("span");
  size.className = "size";
  size.textContent = (fmt.filesize_is_estimate ? "~" : "") + humanSize(fmt.filesize);
  li.appendChild(size);

  if (state.jobKey === fmt.key && state.jobSnapshot) {
    li.appendChild(buildProgress(state.jobSnapshot));
    li.classList.add("is-running");
  } else if (state.savedInRow && state.savedInRow.key === fmt.key) {
    li.appendChild(buildSaved(state.savedInRow));
  } else if (state.stalledInRow && state.stalledInRow.key === fmt.key) {
    li.appendChild(buildStalled(state.stalledInRow));
  } else {
    li.appendChild(buildDownloadButton(fmt));
  }
  return li;
}

function buildDownloadButton(fmt) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "download-btn";
  button.textContent = "Download";
  button.disabled = Boolean(state.jobId);
  button.addEventListener("click", () => startDownload(fmt.key));
  return button;
}

function buildSaved(saved) {
  const wrap = document.createElement("div");
  wrap.className = "row-saved";

  const tick = document.createElement("span");
  tick.className = "saved-tick";
  tick.title = saved.filename || "";
  tick.textContent = "✓ Saved";
  wrap.appendChild(tick);

  const open = document.createElement("button");
  open.type = "button";
  open.className = "ghost";
  open.textContent = "Open folder";
  open.addEventListener("click", () => revealSaved(open, saved.jobId));
  wrap.appendChild(open);
  return wrap;
}

async function revealSaved(button, jobId) {
  button.disabled = true;
  try {
    await postJSON("/api/reveal", { job_id: jobId });
  } catch (err) {
    showError(err);
  } finally {
    button.disabled = false;
  }
}

function buildStalled(stalled) {
  const wrap = document.createElement("div");
  wrap.className = "row-stalled";

  const label = document.createElement("span");
  label.className = "stalled-label";
  label.textContent = "Paused — no connection";
  wrap.appendChild(label);

  const resume = document.createElement("button");
  resume.type = "button";
  resume.className = "download-btn";
  resume.textContent = "Resume";
  resume.disabled = Boolean(state.jobId);
  resume.addEventListener("click", () => resumeDownload(stalled));
  wrap.appendChild(resume);
  return wrap;
}

function buildProgress(snap) {
  const wrap = document.createElement("div");
  wrap.className = "row-progress";

  const bar = document.createElement("div");
  bar.className = "row-bar";
  const fill = document.createElement("div");
  fill.className = "row-bar-fill";
  bar.appendChild(fill);

  const stats = document.createElement("div");
  stats.className = "row-stats";

  const cancel = document.createElement("button");
  cancel.type = "button";
  cancel.className = "row-cancel";
  cancel.title = "Cancel";
  cancel.textContent = "✕";
  cancel.addEventListener("click", cancelActiveJob);

  const barRow = document.createElement("div");
  barRow.className = "row-bar-line";
  barRow.appendChild(bar);
  barRow.appendChild(cancel);

  wrap.appendChild(barRow);
  wrap.appendChild(stats);
  paintProgress(wrap, snap);
  return wrap;
}

function paintProgress(wrap, snap) {
  wrap.querySelector(".row-bar-fill").style.width = `${snap.percent}%`;
  // A stalled transfer has no speed and no ETA, so showing "— · — left"
  // would read as broken. Say what's actually happening instead.
  wrap.classList.toggle("is-retrying", Boolean(snap.retrying));
  const stats = wrap.querySelector(".row-stats");
  const moving = snap.state === "downloading" && !snap.retrying;
  stats.textContent = moving
    ? `${snap.percent}% · ${humanSpeed(snap.speed)} · ${humanEta(snap.eta)} left`
    : `${snap.percent}% · ${snap.phase}`;
}

// Patch the live row in place so the bar doesn't flicker on every poll.
function updateRunningRow() {
  if (!state.jobKey || !state.jobSnapshot) return;
  const li = $("format-list").querySelector(`li[data-key="${CSS.escape(state.jobKey)}"]`);
  const wrap = li && li.querySelector(".row-progress");
  if (wrap) paintProgress(wrap, state.jobSnapshot);
  else renderFormats();   // the row isn't on screen (tab switched); rebuild
}

// ---------- download lifecycle ----------

async function startDownload(formatKey) {
  clearError();
  state.savedInRow = null;
  state.stalledInRow = null;
  state.jobKey = formatKey;
  state.jobSnapshot = { state: "queued", percent: 0, phase: "Starting…",
                        speed: null, eta: null };
  renderFormats();
  try {
    const { job_id } = await postJSON("/api/download",
      { url: state.url, format_key: formatKey });
    state.jobId = job_id;
    renderFormats();
    poll();
  } catch (err) {
    showError(err);
    resetJob();
  }
}

// A resume is a new job on the old job's staging folder, so the server needs
// the id of the attempt that failed, not the URL.
async function resumeDownload(stalled) {
  clearError();
  state.stalledInRow = null;
  state.jobKey = stalled.key;
  state.jobSnapshot = { state: "queued", percent: 0, retrying: false,
                        phase: "Picking up where it stopped…", speed: null, eta: null };
  renderFormats();
  try {
    const { job_id } = await postJSON(`/api/jobs/${stalled.jobId}/resume`, {});
    state.jobId = job_id;
    renderFormats();
    poll();
  } catch (err) {
    showError(err);
    resetJob();
  }
}

function resetJob() {
  clearTimeout(pollTimer);
  state.jobId = null;
  state.jobKey = null;
  state.jobSnapshot = null;
  renderFormats();
}

async function cancelActiveJob() {
  if (!state.jobId) return;
  try {
    const snap = await api(`/api/jobs/${state.jobId}`, { method: "DELETE" });
    state.jobSnapshot = snap;
    if (TERMINAL.includes(snap.state)) resetJob();
    else updateRunningRow();
  } catch (err) {
    showError(err);
    resetJob();
  }
}

async function poll() {
  clearTimeout(pollTimer);
  if (!state.jobId) return;
  let snap;
  try {
    snap = await api(`/api/jobs/${state.jobId}`);
  } catch (err) {
    showError(err);
    resetJob();
    return;
  }
  state.jobSnapshot = snap;

  if (TERMINAL.includes(snap.state)) {
    if (snap.state === "completed") {
      state.savedInRow = { key: state.jobKey, filename: snap.filename, jobId: snap.id };
    }
    if (snap.state === "failed") {
      showError(snap.error || { message: "Download failed." });
      // The bytes are still staged server-side, so offer to carry on.
      if (snap.resumable) state.stalledInRow = { key: state.jobKey, jobId: snap.id };
    }
    // Cancelled leaves nothing behind, exactly as the server does.
    resetJob();
    return;
  }
  updateRunningRow();
  pollTimer = setTimeout(poll, POLL_MS);
}

// ---------- raw table (hidden for now, kept working) ----------

function renderRaw(rows) {
  const body = $("raw-table").querySelector("tbody");
  body.innerHTML = "";
  for (const row of rows || []) {
    const tr = document.createElement("tr");
    for (const value of [row.format_id, row.ext, row.resolution, row.fps,
                         row.vcodec, row.acodec, row.tbr, row.note, row.protocol]) {
      const td = document.createElement("td");
      td.textContent = value === null || value === undefined ? "—" : String(value);
      tr.appendChild(td);
    }
    body.appendChild(tr);
  }
}

$("show-all").addEventListener("change", (event) => {
  $("raw-wrap").hidden = !event.target.checked;
});

// ---------- save location ----------

function paintFolder(path) {
  $("folder-path").textContent = path;
  $("folder-path").title = path;
}

$("change-folder").addEventListener("click", async () => {
  const button = $("change-folder");
  button.disabled = true;
  button.textContent = "Choose…";
  clearError();
  try {
    const body = await postJSON("/api/folder/browse");
    if (body && body.download_dir) paintFolder(body.download_dir);
  } catch (err) {
    showError(err);
  } finally {
    button.disabled = false;
    button.textContent = "Change…";
  }
});

// ---------- startup ----------

(async function init() {
  try {
    const settings = await api("/api/settings");
    paintFolder(settings.download_dir);
    if (!settings.ffmpeg) {
      const banner = $("banner");
      banner.textContent =
        "ffmpeg wasn't found, so 1080p and above can't be merged and MP3 " +
        "conversion is off. Install ffmpeg and put it on PATH, then restart.";
      banner.hidden = false;
    }
  } catch { /* nothing worth interrupting the user for */ }

  // Re-attach to a download still running from a previous page load. Probe the
  // job's own URL first so there is a format list for its row to live in.
  try {
    const active = await api("/api/jobs/active");
    if (active) {
      state.jobId = active.id;
      state.jobKey = active.format_key || null;
      state.jobSnapshot = active;
      if (active.url) {
        $("url").value = active.url;
        await doProbe(active.url);
      }
      poll();
    }
  } catch { /* nothing running */ }
})();
