"use strict";

const $ = id => document.getElementById(id);
const video = $("player");
const pageSize = 16;
let project = null, rows = [], page = 0, active = null, previewEnd = null;
let initialized = false, posting = false, timer;

function show(id, stage) {
  for (const panel of ["setup", "job", "review", "done"]) $(panel).hidden = panel !== id;
  const current = stage || {setup: "scan", review: "review", done: "export"}[id];
  for (const step of ["scan", "review", "export"]) {
    if (current === step) $("step-" + step).setAttribute("aria-current", "step");
    else $("step-" + step).removeAttribute("aria-current");
  }
  if (id !== "review") video.pause();
  $("back").hidden = !project;
  if (id !== "job") {
    $(id).querySelector("h1").focus({preventScroll: true});
    window.scrollTo(0, 0);
  }
}

function notify(message = "", retry = false) {
  $("message").textContent = message;
  $("retry").hidden = !retry;
  $("dismiss").hidden = retry;
  $("notice").hidden = !message;
  if (message) $("notice").scrollIntoView({block: "nearest"});
}
$("dismiss").onclick = () => notify();
$("retry").onclick = poll;

async function api(action, data) {
  const response = await fetch("/api/" + action, data === undefined ? {cache: "no-store"} : {
    method: "POST",
    headers: {"Content-Type": "application/json", "X-Vodclip": "1"},
    body: JSON.stringify(data)
  });
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || "The request failed.");
  return body;
}

function exportSettings() {
  const counter = $("counter").checked;
  return {height: Number($("height").value), fps: Number($("fps").value), counter,
    font: counter ? $("font").value.trim() : ""};
}

function scanSettings() {
  const data = {height: Number($("scan-height").value), fps: Number($("scan-fps").value), counter: $("counter").checked};
  for (const id of ["source", "keywords", "output", "model", "language", "device", "prompt"]) data[id] = $(id).value.trim();
  for (const id of ["before", "after", "gap"]) data[id] = $(id).valueAsNumber;
  return data;
}

function settingsFromServer(defaults) {
  for (const id of Object.keys({...scanSettings(), ...exportSettings()})) {
    if (defaults[id] == null) continue;
    if (id === "counter") $(id).checked = defaults[id];
    else $(id).value = defaults[id];
  }
  $("scan-height").value = $("height").value;
  $("scan-fps").value = $("fps").value;
  $("font-choice").hidden = !$("counter").checked;
}
$("counter").onchange = () => { $("font-choice").hidden = !$("counter").checked; };

function progress(scanning, log = []) {
  const title = scanning ? "Scanning the source" : "Exporting the montage";
  show("job", scanning ? "scan" : "export");
  $("job-title").textContent = title;
  $("status").textContent = log.at(-1) || "Starting…";
  $("logs").hidden = !log.length;
  $("log-text").textContent = log.slice(-100).join("\n");
}

async function poll() {
  clearTimeout(timer);
  notify();
  try {
    const state = await api("state");
    if (!initialized) {
      settingsFromServer(state.defaults);
      initialized = true;
    }
    if (state.phase === "scanning" || state.phase === "rendering") {
      progress(state.phase === "scanning", state.log);
      timer = setTimeout(poll, 1250);
      return;
    }
    // Keep the user's draft when an export fails or they return to review it.
    if (state.project && !project) {
      project = state.project;
      rows = project.clips.map(rowFromClip);
      page = 0;
      $("time").textContent = "Source " + clock(project.duration);
    }
    if (state.result && state.phase === "done") {
      const {duration, video: path, counts} = state.result;
      $("path").textContent = path;
      $("result").textContent = [runtime(duration), ...Object.entries(counts).map(([w, n]) => w + ": " + n)].join(" · ");
      show("done");
    } else if (project) {
      drawPage();
      show("review");
    } else show("setup");
    if (state.phase === "error") notify(state.error || state.log.at(-1) || "The job failed.");
  } catch (error) {
    notify("Check that the local app is still running. " + error.message, true);
  }
}

async function startJob(action, data) {
  if (posting) return;
  posting = true;
  notify();
  const control = action === "scan" ? $("start") : $("render");
  control.disabled = true;
  try {
    await api(action, data);
    if (action === "scan") {
      video.pause();
      video.removeAttribute("src");
      video.load();
      video.hidden = true;
      $("placeholder").hidden = false;
      project = active = previewEnd = null;
      rows = [];
      $("height").value = data.height;
      $("fps").value = data.fps;
    }
    progress(action === "scan");
    await poll();
  } catch (error) {
    notify(error.message);
  } finally {
    control.disabled = posting = false;
  }
}

$("scan").onsubmit = event => {
  event.preventDefault();
  const data = scanSettings();
  if (!data.source) return notify("Paste a Twitch VOD link or choose a file.");
  if (!data.keywords && !/\.json"?$/i.test(data.source)) return notify("Enter a word or phrase to find.");
  startJob("scan", data);
};
$("scan").addEventListener("invalid", event => {
  const settings = event.target.closest("details");
  if (settings) settings.open = true;
}, true);

for (const button of document.querySelectorAll("[data-kind]")) {
  button.onclick = async () => {
    notify();
    const kind = button.dataset.kind;
    button.disabled = true;
    try {
      const {path} = await api("pick", {kind});
      if (path) $(kind === "file" ? "source" : "output").value = path;
    } catch (error) {
      notify(error.message + " You can paste the path into the field instead.");
    } finally { button.disabled = false; }
  };
}
for (const button of document.querySelectorAll(".open")) {
  button.onclick = async () => {
    notify();
    try { await api("open", {}); }
    catch (error) { notify(error.message + " Output folder: " + (project?.folder || $("output").value)); }
  };
}

$("new-scan").onclick = $("again").onclick = () => { notify(); show("setup"); };
$("back").onclick = $("edit").onclick = () => { notify(); drawPage(); show("review"); };

function clock(seconds) {
  const total = Math.floor(seconds);
  return [Math.floor(total / 3600), Math.floor(total / 60) % 60, total % 60]
    .map(n => String(n).padStart(2, "0")).join(":");
}

function displayTime(seconds) {
  return Number.isFinite(seconds) ? Number(seconds.toFixed(3)) : "";
}

function runtime(seconds) {
  return seconds < 60 ? Number(seconds.toFixed(2)) + "s" : clock(Math.round(seconds));
}

function rowFromClip(clip) {
  return {...clip, enabled: true, hits: clip.hits.map(hit => ({...hit, enabled: true}))};
}

function invalidReason(row) {
  if (!(row.start >= 0 && row.end <= project.duration && row.end > row.start))
    return "Set an end after the start, within the source (" + project.duration.toFixed(3) + "s).";
  if ((row.end - row.start) * Number($("fps").value) <= 0.5) return "Extend the clip to at least one frame.";
  if (row.hits.some(hit => hit.enabled && (hit.time < row.start || hit.time >= row.end)))
    return "A checked word falls outside this cut. Uncheck it or adjust the cut.";
  return "";
}

function refreshSummary() {
  const counts = new Map(project.keywords.map(word => [word, 0]));
  let invalid = "", kept = 0, duration = 0;
  rows.forEach((row, index) => {
    if (!row.enabled) return;
    if (!invalid && invalidReason(row)) invalid = "Review clip " + (index + 1) + " before exporting.";
    kept++;
    duration += row.end - row.start;
    for (const hit of row.hits) {
      if (hit.enabled) counts.set(hit.word, counts.get(hit.word) + 1);
    }
  });
  $("summary").textContent = kept + " of " + rows.length + " selected" + (invalid ? "" : " · " + runtime(duration));
  $("tallies").textContent = Array.from(counts, ([word, n]) => word + ": " + n).join(" · ");
  $("invalid").hidden = !invalid;
  $("invalid").textContent = invalid;
  $("render").disabled = !!invalid || !kept;
  $("all").disabled = kept === rows.length;
  $("none").disabled = !kept;
}

function preview(row, card) {
  notify();
  if (row.start < 0 || row.end > project.duration || !(row.start < row.end)) return notify("Check the start and end of this clip.");
  if (!video.hasAttribute("src")) video.src = "/api/video";
  video.hidden = false;
  $("placeholder").hidden = true;
  document.querySelector("article.active")?.classList.remove("active");
  card?.classList.add("active");
  active = card ? row : null;
  video.pause();
  video.currentTime = row.start;
  previewEnd = card ? row.end : null;
  if (video.getBoundingClientRect().top < 0) video.scrollIntoView({block: "center"});
  video.play().catch(error => {
    if (error.name !== "AbortError") notify("Preview unavailable for this source. You can still export. " + error.message);
  });
}
$("play-source").onclick = () => preview({start: 0, end: project.duration});
// Native timeupdate events can be farther apart than a short cut.
let previewFrame;
function checkCut() {
  if (previewEnd !== null && !video.seeking && video.currentTime >= previewEnd) {
    previewEnd = null;
    video.pause();
  }
}
function watchCut() {
  checkCut();
  if (!video.paused && previewEnd !== null) previewFrame = requestAnimationFrame(watchCut);
}
video.onplaying = () => { cancelAnimationFrame(previewFrame); watchCut(); };
video.onpause = () => cancelAnimationFrame(previewFrame);
video.ontimeupdate = () => {
  if (!project) return;
  $("time").textContent = clock(video.currentTime) + " · " + video.currentTime.toFixed(3) + "s";
  checkCut();
};

function clipCard(row, index) {
  const card = $("clip").content.firstElementChild.cloneNode(true);
  const keep = card.querySelector(".keep");
  const start = card.querySelector(".in"), end = card.querySelector(".out");
  const issue = card.querySelector(".issue");
  card.classList.toggle("active", row === active);
  keep.checked = row.enabled;
  card.querySelector(".name").textContent = "Clip " + (index + 1);
  card.querySelector(".excerpt").textContent = row.text || "";
  card.querySelector(".preview").onclick = () => preview(row, card);
  const add = card.querySelector(".add-word");
  add.onclick = () => openEditor(index);
  start.value = displayTime(row.start);
  end.value = displayTime(row.end);
  start.max = end.max = displayTime(project.duration);
  function update(event) {
    row.enabled = keep.checked;
    if (event?.target === start) row.start = start.valueAsNumber;
    if (event?.target === end) row.end = end.valueAsNumber;
    add.disabled = !row.enabled || !(row.start < row.end);
    card.classList.toggle("excluded", !row.enabled);
    issue.textContent = row.enabled ? invalidReason(row) : "";
    issue.hidden = !issue.textContent;
  }
  card.addEventListener("input", event => { update(event); refreshSummary(); });
  for (const hit of row.hits) {
    const label = document.createElement("label");
    label.className = "check";
    const check = document.createElement("input");
    check.type = "checkbox";
    check.checked = hit.enabled;
    check.oninput = () => { hit.enabled = check.checked; };
    const time = document.createElement("span");
    time.textContent = hit.time.toFixed(3) + "s";
    label.append(check, document.createTextNode(hit.word), time);
    add.before(label);
  }
  update();
  return card;
}

function drawPage(scroll = false) {
  const start = page * pageSize;
  $("clips").replaceChildren(...rows.slice(start, start + pageSize).map((row, i) => clipCard(row, start + i)));
  if (!rows.length) $("clips").textContent = "No matches found. Add a clip or try different keywords.";
  const last = Math.ceil(rows.length / pageSize);
  $("pages").hidden = last <= 1;
  $("prev").disabled = !page;
  $("next").disabled = page + 1 >= last;
  $("page").textContent = (page + 1) + " / " + last;
  refreshSummary();
  if (scroll) $("summary").scrollIntoView({block:"start"});
}

$("prev").onclick = () => { page--; drawPage(true); };
$("next").onclick = () => { page++; drawPage(true); };
$("fps").onchange = () => drawPage();
$("all").onclick = () => { for (const r of rows) r.enabled = true; drawPage(); };
$("none").onclick = () => { for (const r of rows) r.enabled = false; drawPage(); };

let editIndex;
function openEditor(index) {
  video.pause();
  editIndex = index;
  const clip = rows[index];
  $("custom").reset();
  $("dialog-title").textContent = clip ? "Add a word to clip " + (index + 1) : "Add a clip";
  $("save").textContent = clip ? "Add word" : "Add clip";
  $("dialog-detail").textContent = clip ?
    "Enter the word’s time in the source, from " + displayTime(clip.start) + "s up to " + displayTime(clip.end) + "s." :
    "Keep a setup or add a missed word. Overlapping clips repeat the shared footage.";
  $("limits").hidden = $("limits").disabled = !!clip;
  const now = displayTime(video.currentTime);
  const start = Math.max(0, Math.min(now, project.duration - 1));
  $("custom-start").value = displayTime(start);
  $("custom-end").value = Math.min(project.duration, displayTime(start + 5));
  $("manual-word").replaceChildren(...project.keywords.map(word => new Option(word, word)));
  if (!clip) {
    $("manual-word").prepend(new Option("None (context only)", ""));
    $("manual-word").value = "";
  }
  $("manual-time-row").hidden = $("manual-time").disabled = !clip;
  if (clip) $("manual-time").value = now >= clip.start && now < clip.end ? now : displayTime(clip.start);
  $("custom-error").hidden = true;
  $("dialog").showModal();
}
$("add").onclick = () => openEditor();
$("cancel").onclick = () => $("dialog").close();
$("manual-word").onchange = () => {
  if (rows[editIndex]) return;
  const count = !!$("manual-word").value;
  if ($("manual-time").disabled && count) {
    $("manual-time").value = $("custom-start").value;
    $("position").value = "time";
  }
  $("manual-time-row").hidden = $("manual-time").disabled = !count;
};
function editorError(reason) {
  $("custom-error").textContent = reason;
  $("custom-error").hidden = false;
}
$("custom").onsubmit = event => {
  event.preventDefault();
  const word = $("manual-word").value, time = $("manual-time").valueAsNumber;
  if (word && !Number.isFinite(time)) return editorError("Enter the word’s time in seconds.");
  let index = editIndex;
  const clip = rows[index];
  if (clip) {
    if (time < clip.start || time >= clip.end) return editorError("Enter a time inside this clip, before its end.");
    const existing = clip.hits.find(hit => hit.word === word && hit.time === time);
    if (existing?.enabled) return editorError("This word is already counted at that time.");
    if (existing) existing.enabled = true;
    else clip.hits.push({word, time, enabled: true});
    clip.hits.sort((a, b) => a.time - b.time);
  } else {
    const row = rowFromClip({start: $("custom-start").valueAsNumber, end: $("custom-end").valueAsNumber,
      text: "", hits: word ? [{word, time}] : []});
    const reason = invalidReason(row);
    if (reason) return editorError(reason);
    const position = $("position").value;
    index = position === "first" ? 0 : rows.length;
    if (position === "time") {
      const next = rows.findIndex(r => r.start > row.start);
      if (next >= 0) index = next;
    }
    rows.splice(index, 0, row);
  }
  page = Math.floor(index / pageSize);
  $("dialog").close();
  drawPage();
  const card = $("clips").children[index % pageSize];
  card.scrollIntoView({block: "center"});
  card.querySelector(".preview").focus({preventScroll:true});
};

$("render").onclick = () => {
  const clips = rows.filter(row => row.enabled).map(({start, end, hits, text}) => ({
    start, end, text, hits: hits.filter(hit => hit.enabled).map(({word, time}) => ({word, time}))
  }));
  startJob("render", {...exportSettings(), clips});
};

poll();
