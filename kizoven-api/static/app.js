/* Auto-Clipper Workbench — Hybrid Control-Plane API & SSE client */

const state = {
  blocksCatalog: [],
  jobs: [],
  selectedJobId: null,
  lastJsonText: "",
  eventSource: null,
  plansByJobId: {},
  rawByJobId: {},
};

const el = {
  healthStatus: document.getElementById("health-status"),
  healthBackends: document.getElementById("health-backends"),
  healthDisk: document.getElementById("health-disk"),
  healthWorker: document.getElementById("health-worker"),
  newJobForm: document.getElementById("new-job-form"),
  sourceType: document.getElementById("source-type"),
  sourceUri: document.getElementById("source-uri"),
  probeBtn: document.getElementById("probe-btn"),
  uploadFileField: document.getElementById("upload-file-field"),
  mediaFileInput: document.getElementById("media-file-input"),
  processMode: document.getElementById("process-mode"),
  clipDuration: document.getElementById("clip-duration"),
  maxClips: document.getElementById("max-clips"),
  framingMode: document.getElementById("framing-mode"),
  subtitlePreset: document.getElementById("subtitle-preset"),
  jobTitle: document.getElementById("job-title"),
  jobsList: document.getElementById("jobs-list"),
  refreshJobsBtn: document.getElementById("refresh-jobs-btn"),
  blocksCatalog: document.getElementById("blocks-catalog"),
  blocksCount: document.getElementById("blocks-count"),
  detailTitle: document.getElementById("detail-title"),
  detailMeta: document.getElementById("detail-meta"),
  runAllBtn: document.getElementById("run-all-btn"),
  enqueueBtn: document.getElementById("enqueue-btn"),
  cancelJobBtn: document.getElementById("cancel-job-btn"),
  deleteJobBtn: document.getElementById("delete-job-btn"),
  pipelineGrid: document.getElementById("pipeline-grid"),
  reviewSelectionCard: document.getElementById("review-selection-card"),
  reviewSelectionSummary: document.getElementById("review-selection-summary"),
  reviewClipsList: document.getElementById("review-clips-list"),
  confirmClipsBtn: document.getElementById("confirm-clips-btn"),
  renderedClipsCard: document.getElementById("rendered-clips-card"),
  renderedClipsSummary: document.getElementById("rendered-clips-summary"),
  renderedClipsGrid: document.getElementById("rendered-clips-grid"),
  inspectorFilename: document.getElementById("inspector-filename"),
  inspectorContent: document.getElementById("inspector-content"),
  copyJsonBtn: document.getElementById("copy-json-btn"),
  toast: document.getElementById("toast"),
};

function showToast(message, kind = "success") {
  el.toast.textContent = message;
  el.toast.className = `toast ${kind}`;
  setTimeout(() => {
    if (el.toast.textContent === message) {
      el.toast.classList.add("hidden");
    }
  }, 4500);
}

async function apiFetch(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const detail = data && data.detail ? data.detail : `HTTP ${res.status}`;
    const msg =
      typeof detail === "string"
        ? detail
        : detail && typeof detail === "object" && detail.user_message
          ? detail.user_message
          : JSON.stringify(detail);
    throw new Error(msg);
  }
  return data;
}

function syncSourceTypeFields() {
  const isUpload = el.sourceType.value === "uploaded_media";
  if (el.uploadFileField) {
    el.uploadFileField.classList.toggle("hidden", !isUpload);
  }
  el.sourceUri.required = !isUpload;
  el.sourceUri.placeholder = isUpload
    ? "Auto-filled on file select, or paste R2 key (temp/jobs/...)"
    : "https://www.youtube.com/watch?v=...";
}

async function refreshHealth() {
  try {
    const data = await apiFetch("/api/health");
    el.healthStatus.textContent = `API: ${data.status.toUpperCase()}`;
    el.healthStatus.className = "pill pill-ok";
    if (el.healthBackends) {
      el.healthBackends.textContent = `DB:${data.db_backend || "postgres"} · Store:${data.storage_backend || "local"} · Comp:${data.compute_backend || "local"}`;
      el.healthBackends.className = "pill pill-ok";
    }
    const gb = (data.disk_free_mb / 1024).toFixed(2);
    el.healthDisk.textContent = `Disk Free: ${gb} GB`;
    el.healthDisk.className = data.disk_free_mb < 1500 ? "pill pill-danger" : "pill pill-ok";
    const qInfo = data.queued_jobs ? ` (Q:${data.queued_jobs})` : "";
    el.healthWorker.textContent = data.busy ? `Worker: BUSY${qInfo}` : `Worker: IDLE${qInfo}`;
    el.healthWorker.className = data.busy ? "pill pill-warn" : "pill pill-ok";
  } catch (err) {
    el.healthStatus.textContent = "API: OFFLINE";
    el.healthStatus.className = "pill pill-danger";
  }
}

async function loadBlocksCatalog() {
  const data = await apiFetch("/api/blocks");
  state.blocksCatalog = data.blocks || [];
  el.blocksCount.textContent = `${state.blocksCatalog.length} blocks`;
  el.blocksCatalog.innerHTML = "";

  for (const blk of state.blocksCatalog) {
    const row = document.createElement("div");
    row.className = "catalog-item";
    row.innerHTML = `
      <div>
        <strong>${blk.order}. ${blk.block_name}</strong>
        <div class="mono muted">${blk.active_adapter}</div>
      </div>
      <span class="badge badge-${blk.mode}">${blk.mode}</span>
    `;
    el.blocksCatalog.appendChild(row);
  }
}

function connectJobSSE(jobId) {
  if (state.eventSource) {
    state.eventSource.close();
    state.eventSource = null;
  }
  if (!jobId || typeof window.EventSource === "undefined") return;
  const es = new EventSource(`/api/jobs/${encodeURIComponent(jobId)}/events`);
  es.addEventListener("job_update", (ev) => {
    try {
      const snapshot = JSON.parse(ev.data);
      updateJobInState(snapshot);
      refreshHealth();
    } catch {
      // ignore malformed frame
    }
  });
  es.onerror = () => {
    es.close();
    if (state.eventSource === es) {
      state.eventSource = null;
    }
  };
  state.eventSource = es;
}

async function loadJobs(selectId = null) {
  const data = await apiFetch("/api/jobs");
  state.jobs = data.jobs || [];
  if (selectId) {
    state.selectedJobId = selectId;
  } else if (
    state.selectedJobId &&
    !state.jobs.some((j) => j.job_id === state.selectedJobId)
  ) {
    state.selectedJobId = state.jobs.length ? state.jobs[0].job_id : null;
  } else if (!state.selectedJobId && state.jobs.length) {
    state.selectedJobId = state.jobs[0].job_id;
  }
  renderJobsList();
  renderSelectedJob();
  connectJobSSE(state.selectedJobId);
}

function renderJobsList() {
  el.jobsList.innerHTML = "";
  if (!state.jobs.length) {
    el.jobsList.innerHTML =
      '<p class="empty-state">No jobs yet. Create one above to test the Lego pipeline.</p>';
    return;
  }
  for (const job of state.jobs) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `job-item ${job.job_id === state.selectedJobId ? "active" : ""}`;
    btn.dataset.jobId = job.job_id;
    btn.innerHTML = `
      <div class="job-item-top">
        <span>${escapeHtml(job.title || job.job_id)}</span>
        <span class="badge badge-${statusBadgeClass(job.status)}">${job.status}</span>
      </div>
      <div class="job-item-sub">${escapeHtml(job.source_uri)}</div>
    `;
    btn.addEventListener("click", () => {
      state.selectedJobId = job.job_id;
      renderJobsList();
      renderSelectedJob();
      connectJobSSE(job.job_id);
    });
    el.jobsList.appendChild(btn);
  }
}

function statusBadgeClass(status) {
  if (status === "completed") return "completed";
  if (
    status === "running" ||
    status === "in_progress" ||
    status === "queued" ||
    status === "awaiting_selection"
  )
    return "running";
  if (status === "failed" || status === "cancelled") return "failed";
  return "pending";
}

function escapeHtml(str) {
  return String(str)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

async function ensureClipsPlanLoaded(job) {
  const artifactsSet = new Set(job.artifacts || []);
  if (!artifactsSet.has("03_clips_plan.json")) return null;
  if (state.plansByJobId[job.job_id]) return state.plansByJobId[job.job_id];
  try {
    const plan = await apiFetch(
      `/api/jobs/${encodeURIComponent(job.job_id)}/artifacts/03_clips_plan.json`
    );
    state.plansByJobId[job.job_id] = plan;
    return plan;
  } catch {
    return null;
  }
}

async function ensureRawClipsLoaded(job) {
  const artifactsSet = new Set(job.artifacts || []);
  if (!artifactsSet.has("04_clips_raw.json")) return null;
  if (state.rawByJobId[job.job_id]) return state.rawByJobId[job.job_id];
  try {
    const raw = await apiFetch(
      `/api/jobs/${encodeURIComponent(job.job_id)}/artifacts/04_clips_raw.json`
    );
    state.rawByJobId[job.job_id] = raw;
    return raw;
  } catch {
    return null;
  }
}

function renderSkippedClipsBox(container, rawData) {
  if (!container) return;
  const skipped = (rawData && Array.isArray(rawData.skipped_clips) && rawData.skipped_clips) || [];
  if (!skipped.length) {
    container.classList.add("hidden");
    container.innerHTML = "";
    return;
  }
  const rows = skipped
    .map(
      (s) =>
        `<div class="block-skipped-item"><span class="mono">${escapeHtml(
          s.clip_id || "unknown"
        )}</span>: ${escapeHtml(s.reason || "Skipped")}</div>`
    )
    .join("");
  container.innerHTML = `<div class="block-skipped-title">Skipped Clips (${skipped.length})</div>${rows}`;
  container.classList.remove("hidden");
}

async function renderReviewSelectionPanel(job) {
  if (!el.reviewSelectionCard) return;
  if (job.status !== "awaiting_selection") {
    el.reviewSelectionCard.classList.add("hidden");
    el.reviewClipsList.innerHTML = "";
    return;
  }
  const plan = await ensureClipsPlanLoaded(job);
  const candidates = (plan && Array.isArray(plan.clips) && plan.clips) || [];
  if (!candidates.length) {
    el.reviewSelectionCard.classList.add("hidden");
    return;
  }

  el.reviewSelectionCard.classList.remove("hidden");
  el.reviewSelectionSummary.textContent = `${candidates.length} candidate clip(s) ready — choose which clips to render`;
  el.reviewClipsList.innerHTML = "";

  for (const clip of candidates) {
    const dur = Math.max(0, Math.round((clip.end || 0) - (clip.start || 0)));
    const item = document.createElement("label");
    item.className = "review-item";
    item.innerHTML = `
      <div class="review-item-top">
        <input type="checkbox" class="review-clip-checkbox" value="${escapeHtml(clip.clip_id)}" checked />
        <strong>${escapeHtml(clip.title || clip.clip_id)}</strong>
        <span class="badge badge-completed">Score ${Number(clip.virality_score || 0)}</span>
        <span class="mono muted">${dur}s</span>
      </div>
      <div class="review-item-hook">${escapeHtml(clip.hook || "")}</div>
      ${clip.reason ? `<div class="muted">${escapeHtml(clip.reason)}</div>` : ""}
    `;
    el.reviewClipsList.appendChild(item);
  }
}

function renderSelectedJob() {
  const job = state.jobs.find((j) => j.job_id === state.selectedJobId);
  if (!job) {
    el.detailTitle.textContent = "Select or Create a Job";
    el.detailMeta.textContent = "No job selected";
    el.runAllBtn.disabled = true;
    if (el.enqueueBtn) el.enqueueBtn.disabled = true;
    if (el.cancelJobBtn) el.cancelJobBtn.disabled = true;
    el.deleteJobBtn.disabled = true;
    if (el.reviewSelectionCard) el.reviewSelectionCard.classList.add("hidden");
    el.renderedClipsCard.classList.add("hidden");
    el.renderedClipsGrid.innerHTML = "";
    el.pipelineGrid.innerHTML =
      '<p class="empty-state">Select a job on the left to run individual Lego blocks (1 → 6) and inspect their JSON contracts.</p>';
    return;
  }

  el.detailTitle.textContent = job.title || job.job_id;
  const cfg = job.job_config || {};
  const minDur = Math.round(job.min_clip_sec ?? cfg.min_clip_sec ?? 30);
  const maxDur = Math.round(job.max_clip_sec ?? cfg.max_clip_sec ?? 75);
  const framing = cfg.framing_mode || "single_smart";
  const subPreset = cfg.subtitle_preset || "viral_pop";
  const procMode = cfg.process_mode || "auto";
  el.detailMeta.textContent = `${job.job_id} · ${job.source_type} · ${procMode} · ${minDur}s–${maxDur}s · ${framing} · ${subPreset}`;
  const isJobActive = job.status === "queued" || job.status === "running";
  el.runAllBtn.disabled = isJobActive;
  if (el.enqueueBtn) el.enqueueBtn.disabled = isJobActive;
  if (el.cancelJobBtn) el.cancelJobBtn.disabled = false;
  el.deleteJobBtn.disabled = isJobActive;

  const artifactsSet = new Set(job.artifacts || []);
  el.pipelineGrid.innerHTML = "";

  job.blocks.forEach((blk, index) => {
    const hasArtifact = blk.output_artifact && artifactsSet.has(blk.output_artifact);
    const durTag = blk.duration_ms != null ? ` (${(blk.duration_ms / 1000).toFixed(1)}s)` : "";
    const card = document.createElement("div");
    card.className = "block-card";
    card.dataset.blockName = blk.block_name;
    card.innerHTML = `
      <div class="block-card-top">
        <span class="block-title">${index + 1}. ${blk.block_name}</span>
        <div>
          <span class="badge badge-${blk.mode || "stub"}">${blk.mode || "stub"}</span>
          <span class="badge badge-${statusBadgeClass(blk.status)}">${blk.status}${durTag}</span>
        </div>
      </div>
      <div class="block-meta">adapter: ${escapeHtml(blk.adapter_name || "—")}</div>
      <div class="block-meta">output: ${escapeHtml(blk.output_artifact || "—")}</div>
      ${blk.error_message ? `<div class="block-error">${escapeHtml(blk.error_message)}</div>` : ""}
      ${blk.block_name === "clip_fetcher" ? '<div class="block-skipped-box hidden"></div>' : ""}
      <div class="block-actions">
        <button type="button" class="btn btn-primary btn-sm run-block-btn">▶ Run</button>
        <button type="button" class="btn btn-sm inspect-btn" ${hasArtifact ? "" : "disabled"}>
          Inspect ${escapeHtml(blk.output_artifact || "JSON")}
        </button>
      </div>
    `;

    card.querySelector(".run-block-btn").addEventListener("click", () => {
      runSingleBlock(job.job_id, blk.block_name);
    });
    card.querySelector(".inspect-btn").addEventListener("click", () => {
      inspectArtifact(job.job_id, blk.output_artifact);
    });

    if (blk.block_name === "clip_fetcher" && artifactsSet.has("04_clips_raw.json")) {
      const skippedBox = card.querySelector(".block-skipped-box");
      if (state.rawByJobId[job.job_id]) {
        renderSkippedClipsBox(skippedBox, state.rawByJobId[job.job_id]);
      } else {
        ensureRawClipsLoaded(job).then((raw) => {
          if (state.selectedJobId === job.job_id && raw) {
            const liveBox = el.pipelineGrid.querySelector(
              '[data-block-name="clip_fetcher"] .block-skipped-box'
            );
            renderSkippedClipsBox(liveBox || skippedBox, raw);
          }
        });
      }
    }

    el.pipelineGrid.appendChild(card);
  });

  renderReviewSelectionPanel(job);
  renderOutputGallery(job);
}

async function renderOutputGallery(job) {
  const mp4s = (job.artifacts || []).filter(
    (name) => name.startsWith("output/") && name.endsWith(".mp4")
  );
  if (!mp4s.length) {
    el.renderedClipsCard.classList.add("hidden");
    el.renderedClipsGrid.innerHTML = "";
    return;
  }

  el.renderedClipsCard.classList.remove("hidden");
  el.renderedClipsSummary.textContent = `${mp4s.length} vertical clip(s) ready in output/`;
  el.renderedClipsGrid.innerHTML = "";

  // Build metadata lookup from PostgreSQL job_clips or 03_clips_plan.json
  const metaByClipId = {};
  for (const c of job.clips || []) {
    metaByClipId[c.clip_id] = c;
  }
  if (Object.keys(metaByClipId).length < mp4s.length) {
    const plan = await ensureClipsPlanLoaded(job);
    for (const c of (plan && plan.clips) || []) {
      if (!metaByClipId[c.clip_id]) {
        metaByClipId[c.clip_id] = c;
      }
    }
  }

  const artifactsSet = new Set(job.artifacts || []);
  for (const mp4Rel of mp4s) {
    const clipId = mp4Rel.replace(/^output\//, "").replace(/\.mp4$/, "");
    const assRel = `output/${clipId}.ass`;
    const mp4Url = `/api/jobs/${encodeURIComponent(job.job_id)}/artifacts/${mp4Rel}`;
    const assUrl = `/api/jobs/${encodeURIComponent(job.job_id)}/artifacts/${assRel}`;
    const meta = metaByClipId[clipId] || {};
    const hashtags = Array.isArray(meta.hashtags) ? meta.hashtags.join(" ") : "";

    const card = document.createElement("div");
    card.className = "rendered-card";
    card.innerHTML = `
      <div class="block-card-top">
        <span class="block-title">${escapeHtml(meta.title || clipId)}</span>
        ${meta.virality_score != null ? `<span class="badge badge-completed">${Number(meta.virality_score)}</span>` : ""}
      </div>
      ${meta.hook ? `<div class="clip-hook">"${escapeHtml(meta.hook)}"</div>` : ""}
      <video class="rendered-video" controls preload="metadata" src="${mp4Url}"></video>
      ${meta.reason ? `<div class="muted">${escapeHtml(meta.reason)}</div>` : ""}
      ${meta.social_caption ? `<div class="clip-caption">${escapeHtml(meta.social_caption)}</div>` : ""}
      ${hashtags ? `<div class="mono muted">${escapeHtml(hashtags)}</div>` : ""}
      <div class="rendered-links">
        <a class="btn btn-primary btn-sm" href="${mp4Url}" download="${escapeHtml(clipId)}.mp4">⬇ Download MP4</a>
        ${
          artifactsSet.has(assRel)
            ? `<a class="btn btn-sm" href="${assUrl}" download="${escapeHtml(clipId)}.ass">⬇ .ass</a>`
            : ""
        }
      </div>
    `;
    el.renderedClipsGrid.appendChild(card);
  }
}

async function runSingleBlock(jobId, blockName) {
  try {
    showToast(`Running block '${blockName}'…`, "success");
    const updated = await apiFetch(`/api/jobs/${jobId}/run/${blockName}`, {
      method: "POST",
    });
    updateJobInState(updated);
    await refreshHealth();
    showToast(`Block '${blockName}' completed.`, "success");
  } catch (err) {
    showToast(`Block '${blockName}' failed: ${err.message}`, "error");
    await loadJobs(jobId);
  }
}

async function runAllBlocks() {
  if (!state.selectedJobId) return;
  const jobId = state.selectedJobId;
  el.runAllBtn.disabled = true;
  if (el.cancelJobBtn) el.cancelJobBtn.disabled = false;
  try {
    showToast("Queueing all 6 Lego blocks (non-blocking)…", "success");
    const updated = await apiFetch(
      `/api/jobs/${encodeURIComponent(jobId)}/run-all?async_mode=true`,
      {
        method: "POST",
      }
    );
    updateJobInState(updated);
    connectJobSSE(jobId);
    await refreshHealth();
    showToast(`Pipeline queued (${updated.status}) — streaming live progress.`, "success");
  } catch (err) {
    showToast(`Pipeline failed: ${err.message}`, "error");
    await loadJobs(jobId);
  } finally {
    const cur = state.jobs.find((j) => j.job_id === jobId);
    const active = Boolean(cur && (cur.status === "queued" || cur.status === "running"));
    el.runAllBtn.disabled = active;
    if (el.cancelJobBtn) el.cancelJobBtn.disabled = false;
  }
}

async function confirmReviewSelection() {
  if (!state.selectedJobId || !el.reviewClipsList) return;
  const jobId = state.selectedJobId;
  const selectedIds = Array.from(
    el.reviewClipsList.querySelectorAll(".review-clip-checkbox:checked")
  ).map((cb) => cb.value);

  if (!selectedIds.length) {
    showToast("Select at least one clip before confirming.", "error");
    return;
  }
  el.confirmClipsBtn.disabled = true;
  try {
    showToast(`Resuming Blocks 4 → 6 for ${selectedIds.length} clip(s)…`, "success");
    const updated = await apiFetch(`/api/jobs/${encodeURIComponent(jobId)}/select-clips`, {
      method: "POST",
      body: JSON.stringify({ selected_clip_ids: selectedIds, async_mode: false }),
    });
    updateJobInState(updated);
    await refreshHealth();
    showToast(`Selected clips rendered (${updated.status}).`, "success");
  } catch (err) {
    showToast(`Clip selection failed: ${err.message}`, "error");
    await loadJobs(jobId);
  } finally {
    el.confirmClipsBtn.disabled = false;
  }
}

async function enqueueSelectedJob() {
  if (!state.selectedJobId) return;
  const jobId = state.selectedJobId;
  try {
    const updated = await apiFetch(`/api/jobs/${jobId}/enqueue`, {
      method: "POST",
    });
    updateJobInState(updated);
    connectJobSSE(jobId);
    await refreshHealth();
    showToast(`Job '${jobId}' enqueued (${updated.status}).`, "success");
  } catch (err) {
    showToast(`Enqueue failed: ${err.message}`, "error");
  }
}

async function cancelSelectedJob() {
  if (!state.selectedJobId) return;
  const jobId = state.selectedJobId;
  try {
    const updated = await apiFetch(`/api/jobs/${jobId}/cancel`, {
      method: "POST",
    });
    updateJobInState(updated);
    await refreshHealth();
    showToast(`Job '${jobId}' cancelled.`, "success");
  } catch (err) {
    showToast(`Cancel failed: ${err.message}`, "error");
  }
}

async function inspectArtifact(jobId, artifactName) {
  try {
    const data = await apiFetch(`/api/jobs/${jobId}/artifacts/${artifactName}`);
    const formatted = JSON.stringify(data, null, 2);
    state.lastJsonText = formatted;
    el.inspectorFilename.textContent = `${jobId}/${artifactName}`;
    el.inspectorContent.textContent = formatted;
    el.copyJsonBtn.disabled = false;
  } catch (err) {
    showToast(`Failed to inspect ${artifactName}: ${err.message}`, "error");
  }
}

async function deleteSelectedJob() {
  if (!state.selectedJobId) return;
  const jobId = state.selectedJobId;
  if (!window.confirm(`Delete job '${jobId}' and its workspace files?`)) {
    return;
  }
  try {
    await apiFetch(`/api/jobs/${jobId}`, { method: "DELETE" });
    delete state.plansByJobId[jobId];
    delete state.rawByJobId[jobId];
    el.inspectorFilename.textContent = 'Click "Inspect" on any completed block';
    el.inspectorContent.textContent = "// JSON artifact payload will appear here.";
    el.copyJsonBtn.disabled = true;
    state.selectedJobId = null;
    await loadJobs();
    await refreshHealth();
    showToast(`Deleted job '${jobId}'.`, "success");
  } catch (err) {
    showToast(`Delete failed: ${err.message}`, "error");
  }
}

function updateJobInState(updatedJob) {
  const idx = state.jobs.findIndex((j) => j.job_id === updatedJob.job_id);
  const prevJob = idx >= 0 ? state.jobs[idx] : null;
  const prevFetcher = prevJob && (prevJob.blocks || []).find((b) => b.block_name === "clip_fetcher");
  const nextFetcher = (updatedJob.blocks || []).find((b) => b.block_name === "clip_fetcher");
  if (
    !prevJob ||
    (prevFetcher && prevFetcher.status) !== (nextFetcher && nextFetcher.status) ||
    (prevFetcher && prevFetcher.duration_ms) !== (nextFetcher && nextFetcher.duration_ms)
  ) {
    delete state.rawByJobId[updatedJob.job_id];
  }
  if (idx >= 0) {
    state.jobs[idx] = updatedJob;
  } else {
    state.jobs.unshift(updatedJob);
  }
  renderJobsList();
  renderSelectedJob();
}

function populateDynamicClipRanges(options) {
  if (!el.maxClips || !Array.isArray(options) || !options.length) return;
  el.maxClips.innerHTML = "";
  for (const opt of options) {
    const o = document.createElement("option");
    o.value = `${opt.min_clips},${opt.max_clips}`;
    o.textContent = opt.label;
    if (opt.recommended) o.selected = true;
    el.maxClips.appendChild(o);
  }
}

async function probeSourceDuration(durationSec = null) {
  const [minSec, maxSec] = (el.clipDuration.value || "30,75")
    .split(",")
    .map((v) => Number(v));
  const effMin = Number.isFinite(minSec) ? minSec : 30;
  const effMax = Number.isFinite(maxSec) ? maxSec : 75;
  const body = { min_clip_sec: effMin, max_clip_sec: effMax };
  if (durationSec != null) {
    body.duration_sec = durationSec;
  } else {
    const uri = el.sourceUri.value.trim();
    if (!uri) {
      showToast("Enter a video URL before probing.", "error");
      return;
    }
    body.source_url = uri;
  }
  try {
    const data = await apiFetch("/api/probe", {
      method: "POST",
      body: JSON.stringify(body),
    });
    populateDynamicClipRanges(data.clip_range_options);
    if (data.title && !el.jobTitle.value.trim()) {
      el.jobTitle.value = data.title;
    }
    showToast(
      `Probed ${Math.round(data.duration_sec)}s — clip ranges updated.`,
      "success"
    );
  } catch (err) {
    showToast(`Probe failed: ${err.message}`, "error");
  }
}

el.sourceType.addEventListener("change", syncSourceTypeFields);
if (el.probeBtn) {
  el.probeBtn.addEventListener("click", () => probeSourceDuration(null));
}
if (el.mediaFileInput) {
  el.mediaFileInput.addEventListener("change", () => {
    const f = el.mediaFileInput.files && el.mediaFileInput.files[0];
    if (f && !el.sourceUri.value.trim()) {
      const extMatch = f.name.match(/\.[a-zA-Z0-9]+$/);
      const ext = extMatch ? extMatch[0].toLowerCase() : ".mp4";
      el.sourceUri.value = `input${ext}`;
    }
    if (f && typeof document !== "undefined") {
      const tmpVideo = document.createElement("video");
      tmpVideo.preload = "metadata";
      tmpVideo.onloadedmetadata = () => {
        if (Number.isFinite(tmpVideo.duration) && tmpVideo.duration >= 10) {
          probeSourceDuration(tmpVideo.duration);
        }
        URL.revokeObjectURL(tmpVideo.src);
      };
      tmpVideo.src = URL.createObjectURL(f);
    }
  });
}

el.newJobForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const [minSec, maxSec] = (el.clipDuration.value || "30,75")
    .split(",")
    .map((v) => Number(v));
  const effMin = Number.isFinite(minSec) ? minSec : 30;
  const effMax = Number.isFinite(maxSec) ? maxSec : 75;
  const rawClipRange = el.maxClips ? String(el.maxClips.value || "1,5") : "1,5";
  const rangeParts = rawClipRange.split(",").map((v) => Number(v));
  const effMinClips = rangeParts.length === 2 && Number.isFinite(rangeParts[0]) ? rangeParts[0] : 1;
  const effMaxClips = rangeParts.length === 2 && Number.isFinite(rangeParts[1]) ? rangeParts[1] : (Number.isFinite(rangeParts[0]) ? rangeParts[0] : 5);
  const sourceType = el.sourceType.value;
  const fileObj =
    sourceType === "uploaded_media" && el.mediaFileInput && el.mediaFileInput.files
      ? el.mediaFileInput.files[0]
      : null;

  let uploadFilename = "input.mp4";
  if (fileObj) {
    const extMatch = fileObj.name.match(/\.[a-zA-Z0-9]+$/);
    uploadFilename = `input${extMatch ? extMatch[0].toLowerCase() : ".mp4"}`;
  }

  const sourceUri = el.sourceUri.value.trim() || (fileObj ? uploadFilename : "");
  if (!sourceUri) {
    showToast("Provide a Source URI or select a file to upload.", "error");
    return;
  }

  const payload = {
    source_type: sourceType,
    source_uri: sourceUri,
    title: el.jobTitle.value.trim() || (fileObj ? fileObj.name : null),
    min_clip_sec: effMin,
    max_clip_sec: effMax,
    job_config: {
      process_mode: el.processMode ? el.processMode.value : "auto",
      min_clips: effMinClips,
      max_clips: effMaxClips,
      min_clip_sec: effMin,
      max_clip_sec: effMax,
      framing_mode: el.framingMode ? el.framingMode.value : "single_smart",
      subtitle_preset: el.subtitlePreset ? el.subtitlePreset.value : "viral_pop",
    },
  };

  try {
    const created = await apiFetch("/api/jobs", {
      method: "POST",
      body: JSON.stringify(payload),
    });

    if (fileObj) {
      showToast(`Uploading '${fileObj.name}' directly to storage…`, "success");
      const upInfo = await apiFetch(`/api/jobs/${encodeURIComponent(created.job_id)}/upload-url`, {
        method: "POST",
        body: JSON.stringify({ filename: uploadFilename }),
      });
      const putRes = await fetch(upInfo.upload_url, {
        method: "PUT",
        headers: { "Content-Type": fileObj.type || "application/octet-stream" },
        body: fileObj,
      });
      if (!putRes.ok) {
        throw new Error(`Direct upload failed (HTTP ${putRes.status})`);
      }
      el.mediaFileInput.value = "";
    }

    el.sourceUri.value = "";
    el.jobTitle.value = "";
    await loadJobs(created.job_id);
    await refreshHealth();
    showToast(
      created.deduplicated
        ? `Using existing active job '${created.job_id}'.`
        : `Created job '${created.job_id}'.`,
      "success"
    );
  } catch (err) {
    showToast(`Failed to create job: ${err.message}`, "error");
  }
});

el.refreshJobsBtn.addEventListener("click", () => {
  loadJobs();
  refreshHealth();
});
el.runAllBtn.addEventListener("click", runAllBlocks);
if (el.confirmClipsBtn) el.confirmClipsBtn.addEventListener("click", confirmReviewSelection);
if (el.enqueueBtn) el.enqueueBtn.addEventListener("click", enqueueSelectedJob);
if (el.cancelJobBtn) el.cancelJobBtn.addEventListener("click", cancelSelectedJob);
el.deleteJobBtn.addEventListener("click", deleteSelectedJob);
el.copyJsonBtn.addEventListener("click", async () => {
  if (!state.lastJsonText) return;
  await navigator.clipboard.writeText(state.lastJsonText);
  showToast("Copied JSON to clipboard.", "success");
});

(async function init() {
  syncSourceTypeFields();
  await Promise.all([refreshHealth(), loadBlocksCatalog(), loadJobs()]);
})();
