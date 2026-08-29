"use strict";

const $ = (id) => document.getElementById(id);
const POLL_MS = 750;
const TYPING_DEBOUNCE_MS = 600;
const TERMINAL = ["completed", "failed", "cancelled"];
const LOOKS_LIKE_YOUTUBE = /(?:youtube\.com|youtu\.be|youtube-nocookie\.com)\/\S/i;

// Errors a browser sign-in can actually fix. COOKIE_ACCESS is included so a
// failed attempt still offers the other browsers.
const SIGN_IN_FIXES = ["AUTH_REQUIRED", "COOKIE_ACCESS"];
const BROWSER_LABELS = { firefox: "Firefox", chrome: "Chrome", edge: "Edge",
                         brave: "Brave", opera: "Opera", vivaldi: "Vivaldi",
                         chromium: "Chromium" };
// Firefox first: Chromium browsers lock their cookie store while running, so
// it is the one most likely to just work.
const BROWSER_ORDER = ["firefox", "chrome", "edge", "brave"];
let offerableBrowsers = BROWSER_ORDER.slice();

const state = {
  url: null,
  formats: [],
  tab: "video",
  jobId: null,
  jobKey: null,        // which format row owns the running job
  jobSnapshot: null,
  savedInRow: null,    // { key, filename } after a success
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
  if (SIGN_IN_FIXES.includes(err.code)) box.appendChild(buildSignInActions());
  box.hidden = false;
}

// ---------- borrowing a browser sign-in ----------

function buildSignInActions() {
  const wrap = document.createElement("div");
  wrap.className = "signin-actions";
  const label = document.createElement("span");
  label.textContent = "Use my sign-in from:";
  wrap.appendChild(label);
  for (const browser of offerableBrowsers) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "ghost";
    button.textContent = BROWSER_LABELS[browser] || browser;
    button.addEventListener("click", () => useBrowserSignIn(browser, button));
    wrap.appendChild(button);
  }
  return wrap;
}

async function useBrowserSignIn(browser, button) {
  for (const b of button.parentElement.querySelectorAll("button")) b.disabled = true;
  button.textContent = "Reading…";
  try {
    const body = await postJSON("/api/cookies", { browser });
    paintSignIn(body.browser);
    clearError();
    const url = state.url || $("url").value.trim();
    if (url) {
      lastProbedUrl = null;          // force the retry through
      await doProbe(url);
    }
  } catch (err) {
    showError(err);                  // re-renders the buttons, so another can be tried
  }
}

function paintSignIn(browser) {
  const row = $("signin-row");
  if (!browser) { row.hidden = true; return; }
  $("signin-browser").textContent = BROWSER_LABELS[browser] || browser;
  row.hidden = false;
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
    renderMedia(data.media);
    renderWarnings(data.warnings);
    renderTabs();
    renderFormats();
    renderRaw(data.raw_formats);
    $("formats").hidden = false;
  } catch (err) {
    showError(err);
    lastProbedUrl = null;   // let them retry the same URL after a failure
    state.formats = [];
    $("media").hidden = $("formats").hidden = $("warnings").hidden = true;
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
  $("media").hidden = false;
}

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
    li.appendChild(buildSaved(state.savedInRow.filename));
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

function buildSaved(filename) {
  const wrap = document.createElement("div");
  wrap.className = "row-saved";
  wrap.title = filename;
  wrap.textContent = `✓ Saved`;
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
  const stats = wrap.querySelector(".row-stats");
  stats.textContent = snap.state === "downloading"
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
    if (snap.state === "completed") state.savedInRow = { key: state.jobKey, filename: snap.filename };
    if (snap.state === "failed") showError(snap.error || { message: "Download failed." });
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

$("clear-signin").addEventListener("click", async () => {
  try {
    await postJSON("/api/cookies", { browser: "" });
    paintSignIn(null);
  } catch (err) { showError(err); }
});

(async function init() {
  try {
    const cookies = await api("/api/cookies");
    if (cookies.browsers && cookies.browsers.length) {
      const supported = new Set(cookies.browsers);
      offerableBrowsers = BROWSER_ORDER.filter((b) => supported.has(b));
    }
    paintSignIn(cookies.browser);
  } catch { /* the sign-in offer is a bonus, not a requirement */ }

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
