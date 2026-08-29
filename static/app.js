"use strict";

const $ = (id) => document.getElementById(id);
const POLL_MS = 750;

let current = null;   // { url, formats: [] }
let pollTimer = null;
let activeJobId = null;

// ---------- helpers ----------

async function api(path, options = {}) {
  const res = await fetch(path, options);
  if (res.status === 204) return null;
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    const err = (body && body.error) || { message: `Request failed (${res.status})` };
    throw err;
  }
  return body;
}

const postJSON = (path, payload) =>
  api(path, { method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify(payload) });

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

// ---------- probe ----------

$("probe-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  clearError();
  const url = $("url").value.trim();
  if (!url) return;
  $("probe-btn").disabled = true;
  $("probe-btn").textContent = "Reading…";
  try {
    const data = await postJSON("/api/probe", { url });
    current = { url, formats: data.formats };
    renderMedia(data.media);
    renderWarnings(data.warnings);
    renderFormats(data.formats);
    renderRaw(data.raw_formats);
  } catch (err) {
    showError(err);
    $("media").hidden = $("formats").hidden = $("warnings").hidden = true;
  } finally {
    $("probe-btn").disabled = false;
    $("probe-btn").textContent = "Get formats";
  }
});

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

function renderFormats(formats) {
  const list = $("format-list");
  list.innerHTML = "";
  for (const fmt of formats) {
    const li = document.createElement("li");

    const main = document.createElement("div");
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

    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "Download";
    button.addEventListener("click", () => startDownload(fmt.key, button));
    li.appendChild(button);

    list.appendChild(li);
  }
  $("formats").hidden = false;
}

function renderRaw(rows) {
  const body = $("raw-table").querySelector("tbody");
  body.innerHTML = "";
  for (const row of rows) {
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

// ---------- download ----------

async function startDownload(formatKey, button) {
  clearError();
  setAllDownloadButtons(true);
  button.textContent = "Starting…";
  try {
    const { job_id } = await postJSON("/api/download",
      { url: current.url, format_key: formatKey });
    attachToJob(job_id);
  } catch (err) {
    showError(err);
    setAllDownloadButtons(false);
  } finally {
    button.textContent = "Download";
  }
}

function setAllDownloadButtons(disabled) {
  for (const b of $("format-list").querySelectorAll("button")) b.disabled = disabled;
}

function attachToJob(jobId) {
  activeJobId = jobId;
  $("job").hidden = false;
  $("job-result").hidden = true;
  $("cancel-btn").disabled = false;
  poll();
}

async function poll() {
  clearTimeout(pollTimer);
  if (!activeJobId) return;
  try {
    const snap = await api(`/api/jobs/${activeJobId}`);
    renderJob(snap);
    if (["completed", "failed", "cancelled"].includes(snap.state)) {
      activeJobId = null;
      setAllDownloadButtons(false);
      return;
    }
  } catch (err) {
    showError(err);
    activeJobId = null;
    setAllDownloadButtons(false);
    return;
  }
  pollTimer = setTimeout(poll, POLL_MS);
}

function renderJob(snap) {
  $("job-phase").textContent = snap.phase;
  $("bar-fill").style.width = `${snap.percent}%`;
  $("job-stats").textContent = snap.state === "downloading"
    ? `${snap.percent}% · ${humanSize(snap.downloaded_bytes)} · ` +
      `${humanSpeed(snap.speed)} · ${humanEta(snap.eta)} left`
    : `${snap.percent}%`;

  const result = $("job-result");
  if (snap.state === "completed") {
    result.textContent = `Saved: ${snap.filename}`;
    result.style.color = "var(--ok)";
    result.hidden = false;
    $("cancel-btn").disabled = true;
  } else if (snap.state === "failed") {
    result.hidden = true;
    showError(snap.error || { message: "Download failed." });
    $("cancel-btn").disabled = true;
  } else if (snap.state === "cancelled") {
    result.textContent = "Cancelled. Nothing was saved.";
    result.style.color = "var(--muted)";
    result.hidden = false;
    $("cancel-btn").disabled = true;
  }
}

$("cancel-btn").addEventListener("click", async () => {
  if (!activeJobId) return;
  $("cancel-btn").disabled = true;
  try {
    renderJob(await api(`/api/jobs/${activeJobId}`, { method: "DELETE" }));
  } catch (err) {
    showError(err);
  }
});

// ---------- startup ----------

(async function init() {
  try {
    const health = await api("/api/health");
    $("footer").textContent =
      `yt-dlp ${health.yt_dlp_version} · ffmpeg ${health.ffmpeg_version || "missing"}` +
      ` · saving to ${health.download_dir}`;
    if (!health.ffmpeg) {
      const banner = $("banner");
      banner.textContent =
        "ffmpeg wasn't found, so 1080p and above can't be merged and MP3 " +
        "conversion is off. Install ffmpeg and put it on PATH, then restart.";
      banner.hidden = false;
    }
  } catch { /* the footer is a nicety, not a requirement */ }

  // Re-attach to a download still running from a previous page load.
  try {
    const active = await api("/api/jobs/active");
    if (active) {
      attachToJob(active.id);
      setAllDownloadButtons(true);
    }
  } catch { /* nothing running */ }
})();
