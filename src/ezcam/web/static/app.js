"use strict";
const $ = (id) => document.getElementById(id);

// A phone set to "Request Desktop Website" tells the box it is a computer. Its screen gives it
// away. Only when the page was picked automatically: a view picked by hand is left alone.
if (document.body.dataset.view === "desktop" && !new URLSearchParams(location.search).has("view")
    && Math.min(screen.width, screen.height) < 500 && matchMedia("(pointer: coarse)").matches) {
  location.replace("/?device=phone" + location.hash);
}
// Switching between the two pages keeps the tab you are on.
for (const a of document.querySelectorAll(".switch-view a, .view-note a")) {
  a.addEventListener("click", () => { a.href = a.getAttribute("href").split("#")[0] + location.hash; });
}

// While you're live the box refuses a disruptive change until the page has asked: it answers 409
// with what the change would do; ask, and send it again with confirm_live.
//
// Every request gives up after a while. When the WiFi dropped, requests without a limit piled up for
// minutes, and all of them reached the box at once when it was back.
const browserFetch = window.fetch.bind(window);
function rawFetch(url, opts = {}) {
  const long = (opts.method || "GET") !== "GET" || /^\/api\/(logs|report)/.test(url);
  const c = new AbortController(), t = setTimeout(() => c.abort(), long ? 90000 : 10000);
  return browserFetch(url, Object.assign({signal: c.signal}, opts)).finally(() => clearTimeout(t));
}
window.fetch = async (url, opts = {}) => {
  const res = await rawFetch(url, opts);
  if (res.status !== 409 || !["POST", "DELETE"].includes(opts.method)) return res;
  let j;
  try { j = await res.clone().json(); } catch (e) { return res; }
  if (!j || !j.confirm) return res;
  if (!confirm(`You're live. This will ${j.confirm}. Continue?`)) {
    return new Response(JSON.stringify({ok: false, error: "Not changed: you're live."}),
                        {status: 409, headers: {"Content-Type": "application/json"}});
  }
  if (opts.method === "DELETE" || (opts.body && typeof opts.body !== "string")) {      // a picture, or nothing at all
    return rawFetch(url + (url.includes("?") ? "&" : "?") + "confirm_live=1", opts);
  }
  let body = {};
  try { body = opts.body ? JSON.parse(opts.body) : {}; } catch (e) { return res; }
  body.confirm_live = true;
  const headers = Object.assign({}, opts.headers || {}, {"Content-Type": "application/json"});
  return rawFetch(url, Object.assign({}, opts, {headers, body: JSON.stringify(body)}));
};
// What this browser remembers about the page. Where that is switched off, it simply forgets.
const kept = (name) => { try { return localStorage.getItem(name); } catch (e) { return null; } };
const keep = (name, value) => { try { localStorage.setItem(name, value); } catch (e) { /* not kept */ } };

// What a tab shows is loaded when it is opened and again while it stays open; never in the background,
// where it would only take processor time from the stream.
const WATCHED = [];
function keepFresh(tabs, load, every) { WATCHED.push({tabs, load, every, at: 0}); freshen(); }
function freshen() {
  const tab = document.body.dataset.tab, now = Date.now();
  if (document.hidden) return;
  for (const w of WATCHED) if (w.tabs.includes(tab) && now - w.at >= w.every) { w.at = now; w.load(); }
}
setInterval(freshen, 1000);
const PHONE = document.body.dataset.view === "phone";
let loadedSettings = null;   // what the box has saved
let lastDevices = null;      // the device names from the last status, to notice plugging

// ---------- tabs ----------
const TABS = [...document.querySelectorAll('[role=tab][id^="tab-"]')].map((b) => b.id.slice(4));

// Where the settings were up to v0.2.7: bookmarks and links in old notes keep working.
const MOVED = {"camera": "settings/camera", "camera/devices": "settings/camera", "camera/picture": "settings/camera",
  "camera/video": "settings/stream", "camera/extras": "settings/extras", "recordings/recording": "settings/recording",
  "system/wifi": "settings/wifi", "system/protection": "settings/passwords", "system/box": "settings/box",
  "system/twitch": "settings/twitch", "system/live": "settings/twitch", "workspace": "recordings/workspace",
  "workspace/workspace": "recordings/workspace", "workspace/saved": "recordings/saved"};
let topic = "camera";        // the settings topic open on the computer page

// The hash is "#<tab>" or "#<tab>/<card>" (a card opened on the phone page, or jumped to on the desktop).
function showTab(name, remember = true) {
  let [tab, card] = (MOVED[name] || String(name || "")).split("/");
  if (tab === "settings" && !PHONE) {                             // one topic at a time, beside the list
    if (card && $("tile-" + card)) topic = card;
    card = topic;
    for (const c of document.querySelectorAll(".card.topic")) c.hidden = c.id !== "card-" + topic;
    for (const r of document.querySelectorAll(".topic-row")) r.setAttribute("aria-current", String(r.dataset.open === topic));
  }
  const t0 = TABS.includes(tab) ? tab : TABS[0];
  for (const t of TABS) {
    $("tab-" + t).setAttribute("aria-selected", String(t === t0));
    $("tab-" + t).tabIndex = t === t0 ? 0 : -1;
    $("panel-" + t).hidden = t !== t0;
  }
  const place = t0 + (t0 === "settings" ? "/" + card : "");
  if (document.body.dataset.place !== place) scrollTo(0, 0);       // a new tab or topic starts at its top
  document.body.dataset.place = place;
  document.body.dataset.tab = t0;
  freshen();
  if (typeof previewTick === "function" && window.lastStatus) previewTick();
  setTimeout(() => { if (window.placeAllBubbles) placeAllBubbles(); }, 50);
  if (t0 === "settings" && card === "camera") loadCameraControls();
  placePreview(t0 === "settings" && card === "camera");
  if (window.EZ_VIEW_CARD) window.EZ_VIEW_CARD(t0, card);       // the phone page opens the card full-screen
  else if (t0 !== "settings" && card && $("card-" + card) && !$("card-" + card).hidden) {
    const el = $("card-" + card);
    el.scrollIntoView({block: "start", behavior: "smooth"});
    el.classList.remove("flash");
    void el.offsetWidth;                                          // restart the flash if it is still running
    el.classList.add("flash");                                    // shows which card the link meant
  }
  // Keep the place across the reloads that follow some saves; replaceState adds no history entry.
  const hash = "#" + t0 + (card ? "/" + card : "");
  if (remember && location.hash !== hash) history.pushState(null, "", hash);
}

// On a computer the live preview sits beside the camera's controls, so a change is seen while it is made.
function placePreview(beside) {
  const box = document.querySelector(".preview"), slot = beside && !PHONE ? $("camera_preview") : null;
  const home = $("rec_line");
  if (slot ? box.parentElement === slot : box.nextElementSibling === home) return;
  if (slot) slot.append(box); else home.before(box);
  $("preview_video").play().catch(() => {});                      // moving it in the page pauses it
}

for (const t of TABS) $("tab-" + t).addEventListener("click", () => showTab(t));
for (const a of document.querySelectorAll("[data-jump]")) {
  a.addEventListener("click", (e) => { e.preventDefault(); showTab(a.getAttribute("href").slice(1)); });
}
document.querySelector(".tabs").addEventListener("keydown", (e) => {
  const step = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0;
  if (!step || e.target.getAttribute("role") !== "tab") return;
  const now = TABS.findIndex((t) => $("tab-" + t).getAttribute("aria-selected") === "true");
  const next = TABS[(now + step + TABS.length) % TABS.length];
  showTab(next);
  $("tab-" + next).focus();
});

function fmtUptime(s) {
  s = Math.floor(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h} h ${m} min` : `${m} min ${s % 60} s`;
}

// The box's status, every 2 seconds. One question at a time: asked for while one is under way, the
// next follows it, so an old answer never comes after a new one.
let current = null, savedAt = 0;            // savedAt: when the last save was done, on this page's clock
const PAGE_VERSION = $("header_version").textContent.trim();
function refresh() {
  const next = (current || Promise.resolve()).then(askStatus);
  current = next;
  next.finally(() => { if (current === next) current = null; });
  return next;
}
let tick = 0;
setInterval(() => {
  tick += 1;
  if (!current && (!document.hidden || tick % 15 === 0)) refresh();       // in the background: every 30 seconds
}, 2000);
document.addEventListener("visibilitychange", () => { if (!document.hidden) { refresh(); freshen(); } });

async function askStatus() {
  const asked = performance.now();
  let s;
  try {
    const r = await fetch("/api/status");
    if (r.status === 401 || r.status === 429) return noStatus(r.status === 429 ? "Locked for 5 minutes" : "Password needed: reload the page");
    s = await r.json();
  } catch (e) { return noStatus("Can't reach the box"); }
  if (s.version && s.version !== PAGE_VERSION && !Object.keys(changes()).length && !saving
      && sessionStorageOnce("ezcam_reloaded_for", s.version)) {            // the box was updated: get its new page
    leaving = true;
    location.reload();
    return;
  }
  try { showStatus(s, asked > savedAt); } catch (e) { console.error(e); }
}
function noStatus(text) {
  showRecording(null);                                       // unknown now: no light rather than old news
  $("live").textContent = text;
  $("live").className = "pill pill-off";
}
function sessionStorageOnce(name, value) {
  try {
    if (sessionStorage.getItem(name) === value) return false;
    sessionStorage.setItem(name, value);
    return true;
  } catch (e) { return false; }                              // it can't be told apart from a loop: leave it
}

function showStatus(s, settingsAreNew) {
  const devices = JSON.stringify(s.devices || {});
  if (lastDevices !== null && devices !== lastDevices) {      // a camera or mic was plugged in or out
    loadCameras().catch(() => {});
    loadMics().catch(() => {});
  }
  lastDevices = devices;
  window.lastStatus = s;
  showBusy(s.workspace);
  showLive(s);
  const live = $("live");
  live.textContent = s.camera_label;
  live.className = "pill " + (s.camera_status === "streaming" ? "pill-on" : "pill-off");
  $("stream_url").textContent = s.stream_url || "";
  $("rtsp_block").hidden = !s.stream_url;
  $("srt_url").textContent = s.srt_url || "";
  $("srt_row").hidden = $("srt_hint").hidden = !s.srt_url;
  $("srt_note").textContent = s.srt_note || "";
  $("srt_note").hidden = !s.srt_note;
  $("camera").textContent = (s.camera_name || "None") + (s.camera_fallback_note ? ` (${s.camera_fallback_note})` : "");
  $("resolution").textContent = s.resolution || "–";
  $("pip_label").hidden = $("pip_label_dt").hidden = !s.pip_label;
  $("pip_label").textContent = s.pip_label || "";
  const ph = s.health || {}, pipShown = Boolean(s.pip_label);
  $("health_pip").hidden = $("health_pip_label").hidden = !pipShown;
  if (pipShown) {
    $("health_pip").textContent = ph.pip_fps == null ? "waiting for its first frames"
      : `${ph.pip_fps.toFixed(1)} of ${ph.pip_expected_fps} per second`;
    $("health_pip").classList.toggle("warn", ph.pip_fps != null && ph.pip_fps < 0.85 * ph.pip_expected_fps);
  }
  $("audio").textContent = s.audio_label + (s.audio_fallback_note ? ` (${s.audio_fallback_note})` : "");
  if (s.version) $("header_version").textContent = s.version;
  $("encoder").textContent = s.encoder_label;
  if (s.settings) {
    $("card-brb").hidden = !s.settings.brb_enabled;
    if ($("tile-brb")) $("tile-brb").hidden = $("card-brb").hidden;
    brbOn = s.settings.brb_on;
    $("brb_toggle").textContent = brbOn ? "Back to the camera" : "Show the Be Right Back card";
    $("brb_toggle").classList.toggle("on", brbOn);
    $("card-twitch-live").hidden = s.settings.twitch_mode === "off";
    if ($("tile-twitch-live")) $("tile-twitch-live").hidden = $("card-twitch-live").hidden;
    // The side menu lists only the cards that are shown (a switched-off card has nothing to jump to).
    for (const a of document.querySelectorAll("[data-jump]")) {
      const c = $("card-" + a.dataset.jump);
      a.parentElement.hidden = Boolean(c && c.hidden);
    }
    $("twitch_state").textContent = s.twitch_label;
    $("twitch_go").hidden = s.twitch_live || !["manual", "backup"].includes(s.settings.twitch_mode);
    $("twitch_stop").hidden = !s.twitch_live;
  }
  $("decoding").textContent = s.decode_label || "";
  $("decoding").hidden = $("decoding_label").hidden = !s.decode_label;
  $("bitrate").textContent = s.bitrate_mbps == null ? "–" : `${s.bitrate_mbps} Mbps`;
  $("streamlabs").textContent = s.streamlabs_connected ? "Connected" : "Not connected";
  $("wifi").textContent = s.network_label;
  const src = s.config_source || {};
  $("source").textContent = src.source === "usb" ? `USB stick / SD card${src.stick_label ? " (" + src.stick_label + ")" : ""}`
    : src.source === "saved" ? "Saved on the box" : "Not set up yet";
  $("uptime").textContent = fmtUptime(s.uptime_s);
  const w = $("warnings");
  w.replaceChildren(...(s.warnings || []).map((t) => Object.assign(document.createElement("li"), {textContent: t})));
  const h = s.health || {};
  const frames = $("health_frames");
  frames.textContent = h.camera_fps == null ? "–"
    : `${h.camera_fps}${h.expected_fps ? " of " + h.expected_fps : ""} per second` + (h.stutter ? " (stuttering)" : "");
  frames.className = h.stutter ? "bad" : "";
  $("health_cpu").textContent = h.cpu_percent == null ? "–" : `${h.cpu_percent}%`;
  $("health_temp").textContent = h.temp_c == null ? "–" : `${h.temp_c} °C`;
  $("health_mem").textContent = h.mem_used_mb == null ? "–"
    : `${(h.mem_used_mb / 1024).toFixed(1)} of ${(h.mem_total_mb / 1024).toFixed(1)} GB`;
  const srt = h.srt;
  $("health_srt").hidden = $("health_srt_label").hidden = !srt;
  if (srt) {
    $("health_srt").textContent = `${srt.viewers} viewer${srt.viewers === 1 ? "" : "s"}: ${srt.resent} packets resent `
      + `in the last minute, ${srt.dropped} too late, ${srt.rtt_ms} ms round trip`;
    $("health_srt").classList.toggle("warn", srt.dropped > 0);
  }
  const notes = s.security_notes || [];
  $("security").replaceChildren(...notes.map((t) => Object.assign(document.createElement("li"), {textContent: t})));
  $("security_ok").hidden = notes.length > 0;
  $("tab-settings").classList.toggle("attn", notes.length > 0);    // a dot: something is still open
  const open = s.settings || {};
  $("tile-stream").classList.toggle("attn", !open.stream_password_set || !open.stream_encryption);
  $("tile-passwords").classList.toggle("attn", !open.web_password_set || Boolean(open.hotspot_password_default));
  previewTick();
  if (s.settings && settingsAreNew) takeSettings(s);      // not an answer from before the last save
  showSetup(s.setup);
  showRecording(s.recording_now);
  showKill(s);
  if (window.EZ_PHONE) window.EZ_PHONE(s);
}

async function loadCameras() {
  const cams = await (await fetch("/api/cameras")).json();
  const pip = document.querySelector("select[name=pip_camera]"), keep = pip.value;
  pip.replaceChildren(new Option("None", ""), ...cams.filter((c) => c.kind !== "auto").map((c) => new Option(c.name, c.name)));
  pip.value = keep;
  const sel = $("camera_select"), was = sel.value;
  sel.replaceChildren(...cams.map((c) => {
    const o = document.createElement("option");
    o.value = c.name;
    o.textContent = c.kind === "auto" ? "Automatic (Cam Link first)" : `${c.name} (${c.kind === "camlink" ? "Cam Link" : "webcam"})`;
    return o;
  }));
  keepChoice(sel, was);
}

// After the list is rebuilt, keep what was chosen; a chosen device that is unplugged stays listed.
function keepChoice(sel, value, label = `${value} (not connected)`) {
  if (!value) return;
  if (![...sel.options].some((o) => o.value === value)) sel.add(new Option(label, value));
  sel.value = value;
}

const MIC_LABELS = {"webcam-mic": " (webcam)", "camera-audio": " (camera's HDMI audio)", "usb-mic": ""};

async function loadMics() {
  const mics = await (await fetch("/api/mics")).json(), was = $("mic_select").value;
  $("mic_select").replaceChildren(...mics.map((m) => {
    const o = document.createElement("option");
    o.value = m.name;
    o.textContent = m.kind === "auto" ? "Automatic (USB mic first)"
      : m.kind === "none" ? "No microphone (silent)" : m.name + (MIC_LABELS[m.kind] || "");
    return o;
  }));
  keepChoice($("mic_select"), was);
}

// Copy gives the full address with the real stream password inside (converted, so its symbols
// can't confuse the address); the page itself only ever shows the word PASSWORD.
async function realAddress(kind) {
  const r = await (await fetch("/api/stream-address", {cache: "no-store"})).json();
  if (!r[kind]) throw new Error("no address");
  return r[kind];
}
function copyOldWay(text) {
  const box = Object.assign(document.createElement("textarea"), {value: text, readOnly: true});
  box.style.cssText = "position: fixed; top: 0; opacity: 0;";
  document.body.append(box);
  box.select();
  box.setSelectionRange(0, text.length);
  let ok = false;
  try { ok = document.execCommand("copy"); } catch (e) { /* not allowed */ }
  box.remove();
  return ok;
}
function copyButton(button, source) {
  $(button).addEventListener("click", async () => {
    const real = realAddress(source === "srt_url" ? "srt" : "rtsp");
    const piece = real.then((t) => new Blob([t], {type: "text/plain"}));
    piece.catch(() => {});                                   // said below
    let said = "Copied";
    try {
      // Safari lets a page copy only right after the tap: it gets the promise of the address, not the
      // address, which has to come from the box first.
      await navigator.clipboard.write([new ClipboardItem({"text/plain": piece})]);
    } catch (e) {
      try {
        const text = await real;
        try { await navigator.clipboard.writeText(text); } catch (e2) {
          if (!copyOldWay(text)) prompt("Copy this address:", text);
        }
      } catch (e3) { said = "Not copied"; }                // no answer: never the text with the word PASSWORD in it
    }
    $(button).textContent = said;
    setTimeout(() => ($(button).textContent = "Copy"), 1500);
  });
}
copyButton("copy", "stream_url");
copyButton("copy_srt", "srt_url");

async function loadReport() {
  try {
    const r = await (await fetch("/api/report")).json();
    $("report").tBodies[0].replaceChildren(...r.rows.map((cells) => {
      const tr = document.createElement("tr");
      cells.forEach((text, i) => tr.appendChild(Object.assign(document.createElement(i ? "td" : "th"), {textContent: text})));
      return tr;
    }));
  } catch (e) {
    $("report").tBodies[0].replaceChildren(Object.assign(document.createElement("tr"), {textContent: "Could not be loaded."}));
  }
}
keepFresh(["system"], loadReport, 60000);

function gb(bytes) { return (bytes / 1e9).toFixed(bytes < 10e9 ? 1 : 0) + " GB"; }

// Everywhere in this browser's own time (the box's clock is on UTC).
const when = (ts) => new Date(ts * 1000).toLocaleString([], {month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"});

// The newest recordings; older ones on request. One-minute files kept for a week are 10,000: drawing them
// all froze a phone for seconds, again every half minute.
let listed = 100, listShown = "";

async function loadRecordings() {
  try {
    const r = await (await fetch("/api/recordings")).json();
    const d = r.disk, total = d.total || 1;
    $("storage_meter").querySelector(".meter-rec").style.width = (100 * d.recordings / total) + "%";
    $("storage_meter").querySelector(".meter-other").style.width = (100 * (d.used - d.recordings) / total) + "%";
    const e = r.estimate;
    const hours = (h) => h >= 48 ? `${Math.floor(h / 24)} days ${Math.round(h % 24)} h` : `${h} h`;
    const avail = d.total
      ? `Available for recordings: ${gb(e.available_bytes)}, about ${hours(e.hours)} at the current bitrate.`
      : "No space for recordings: the data partition is not available.";
    const keep = !d.total ? "" : e.fits
      ? ` Keeping the last ${Math.round(e.keep_needs_bytes / e.bytes_per_hour)} h needs about ${gb(e.keep_needs_bytes)}.`
      : ` Not enough for the ${Math.round(e.keep_needs_bytes / e.bytes_per_hour)} h you asked to keep: the oldest go sooner.`;
    $("storage_available").replaceChildren(Object.assign(document.createElement("b"), {textContent: avail}), keep);
    $("storage_available").classList.toggle("warn", d.total > 0 && !e.fits);
    $("recording_estimate").textContent = avail + keep;
    const saved = r.saved || [];
    const savedBytes = saved.reduce((n, v) => n + v.size, 0);
    if (d.total && !e.fits && savedBytes) {
      $("storage_available").append(` Saved videos leave room for less than ${Math.round(e.keep_needs_bytes / e.bytes_per_hour)} h of backup recording.`);
    }
    $("storage_text").textContent = d.total
      ? `Recordings ${gb(d.recordings)}, ` + (savedBytes ? `saved videos ${gb(savedBytes)}, ` : "") +
        `other ${gb(Math.max(0, d.used - d.recordings - savedBytes))}, free ${gb(d.free)} of ${gb(d.total)}`
      : "The data partition is not available, so nothing is recorded.";
    const files = r.files.slice(0, listed), older = r.files.length - files.length;
    const list = JSON.stringify([saved, files, older]);
    if (list === listShown) return;
    listShown = list;
    $("recordings_older").hidden = !older;
    $("recordings_more").textContent = `Show more (${older.toLocaleString()} older)`;
    const savedRows = saved.map((v) => {
      const tr = document.createElement("tr");
      const first = tr.appendChild(document.createElement("td"));
      first.append(Object.assign(document.createElement("span"), {className: "badge saved",
        textContent: ["Saved", v.preset, v.detail].filter(Boolean).join(" · ")}), " " + v.name);
      tr.appendChild(Object.assign(document.createElement("td"), {textContent: gb(v.size)}));
      const cell = tr.appendChild(document.createElement("td"));
      cell.className = "actions";
      cell.appendChild(Object.assign(document.createElement("a"), {href: "/saved/" + v.name, textContent: "Download", download: ""}));
      const del = Object.assign(document.createElement("button"), {type: "button", className: "quiet small", textContent: "Delete"});
      del.addEventListener("click", () => deleteSaved(v.name));
      cell.appendChild(del);
      return tr;
    });
    const rows = files.map((f) => {
      const tr = document.createElement("tr");
      const link = Object.assign(document.createElement("a"), {href: "/recordings/" + f.name, textContent: "Download", download: ""});
      const cell1 = tr.appendChild(Object.assign(document.createElement("td"), {textContent: when(f.start_ts) + (f.current ? " (recording now)" : "")}));
      if (f.live) cell1.append(" ", Object.assign(document.createElement("span"), {className: "badge live", textContent: "Live"}));
      if (f.saved_in) cell1.append(" ", Object.assign(document.createElement("span"), {className: "badge", textContent: "in " + f.saved_in}));
      tr.appendChild(Object.assign(document.createElement("td"), {textContent: gb(f.size)}));
      const cell = tr.appendChild(document.createElement("td"));
      cell.className = "actions";
      cell.appendChild(link);
      if (!f.current) {                                   // the file being written can't be deleted
        const del = Object.assign(document.createElement("button"), {type: "button", className: "quiet small", textContent: "Delete"});
        del.addEventListener("click", () => deleteRecordings({names: [f.name]}, `Delete the recording from ${when(f.start_ts)}?`));
        cell.appendChild(del);
      }
      return tr;
    });
    if (!rows.length && !savedRows.length) {
      const tr = document.createElement("tr");
      tr.appendChild(Object.assign(document.createElement("td"), {colSpan: 3, textContent: "No recordings yet."}));
      rows.push(tr);
    }
    $("recordings").tBodies[0].replaceChildren(...savedRows, ...rows);
  } catch (e) {
    $("storage_text").textContent = "Could not be loaded.";
  }
}
$("recordings_more").addEventListener("click", () => { listed += 200; loadRecordings(); });
keepFresh(["recordings", "settings"], loadRecordings, 30000);

async function deleteRecordings(which, question) {
  if (!confirm(question)) return;
  try {
    const r = await (await fetch("/api/recordings/delete", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify(Object.assign({confirm: true}, which))})).json();
    $("recordings_result").textContent = r.ok ? `${r.deleted} deleted.` : (r.error || "Not deleted.");
  } catch (e) { $("recordings_result").textContent = "Could not reach the box."; }
  loadRecordings();
}
$("recordings_delete_all").addEventListener("click", () =>
  deleteRecordings({all: true}, "Delete all recordings? The one being recorded right now is kept."));

// ---------- settings: one save bar for every topic ----------
const SETTINGS_FORMS = [...document.querySelectorAll("form.settings")];

// Fill every settings field whose name the box sent.
function fillForms(settings) {
  for (const form of SETTINGS_FORMS) {
    for (const el of form.elements) {
      if (!el.name || !(el.name in settings) || el.dataset.secret !== undefined) continue;
      const v = settings[el.name];
      if (el.type === "checkbox") el.checked = Boolean(v);
      else if (el.tagName === "SELECT" && el.name !== "theme" && v !== "" && v != null) {
        // only a device can be "not connected"; any other saved value is listed as it is
        keepChoice(el, String(v), ["pip_camera", "camera", "mic"].includes(el.name) ? undefined : String(v));
      }
      else el.value = String(v ?? "");
    }
    form.classList.toggle("off", form.twitch_mode ? form.twitch_mode.value === "off" : false);
    liveFormVisibility(form);
  }
  document.documentElement.dataset.theme = settings.theme || "default";
  showOptions();
}

// Options that only matter once something is turned on (data-if names it).
function showOptions() {
  for (const el of document.querySelectorAll("[data-if]")) {
    const on = document.querySelector(`form.settings [name=${el.dataset.if}]`);
    el.hidden = !(on.type === "checkbox" ? on.checked : on.value);
  }
  if (window.EZ_REPAGE) window.EZ_REPAGE();
}

// A password box counts only when someone typed or pasted into it. Browsers auto-fill saved
// passwords into empty password boxes; sent with Save, that silently changed passwords (once the
// page password itself, which locked the box's owner out).
for (const el of document.querySelectorAll("[data-secret]")) {
  const typed = () => { el.dataset.typed = "1"; };
  el.addEventListener("keydown", typed);
  el.addEventListener("paste", typed);
  el.addEventListener("drop", typed);
}
function typedSecret(el) {
  let autofilled = false;
  try { autofilled = el.matches(":autofill") || el.matches(":-webkit-autofill"); } catch (e) { /* older browsers */ }
  return Boolean(el.value) && el.dataset.typed === "1" && !autofilled;
}

// What changed in one form compared with the box's saved settings.
function collect(form, was) {
  const values = {};
  for (const el of form.elements) {
    if (!el.name) continue;
    if (el.dataset.clears !== undefined) { if (el.checked) values[el.dataset.clears] = ""; continue; }
    if (el.dataset.secret !== undefined) { if (typedSecret(el) && !(el.name in values)) values[el.name] = el.value; continue; }
    if (!(el.name in was)) continue;
    if (el.type === "checkbox") { if (el.checked !== Boolean(was[el.name])) values[el.name] = el.checked; continue; }
    const empty = !el.value && el.dataset.emptyOk === undefined;
    if (!empty && el.value !== String(was[el.name] ?? "")) values[el.name] = el.value;
  }
  // a remove tick wins over a password typed in the same form
  for (const el of form.querySelectorAll("[data-clears]")) if (el.checked) values[el.dataset.clears] = "";
  return values;
}

const EFFECT_OF = JSON.parse(document.body.dataset.effects), DEFAULT_OF = JSON.parse(document.body.dataset.defaults);
const EFFECT_TEXT = PHONE ? {network: "Reconnects the WiFi.", hostname: "Changes the stream address.", stream: "Restarts the stream.",
  pipeline: "Restarts the stream."} : {network: "Saving reconnects the box's WiFi (about 20 seconds).",
  hostname: "Saving changes the stream address.", stream: "Saving restarts the stream for a few seconds.",
  pipeline: "Saving restarts the stream for a few seconds."};       // strongest first
let saving = false, leaving = false, saidUntil = 0, micTouched = 0;

function changes() {
  return loadedSettings ? Object.assign({}, ...SETTINGS_FORMS.map((f) => collect(f, loadedSettings))) : {};
}

function clearSecrets() {
  for (const form of SETTINGS_FORMS) for (const el of form.elements) {
    if (el.dataset.secret !== undefined) { el.value = ""; delete el.dataset.typed; }
    if (el.dataset.clears !== undefined) el.checked = false;
  }
}

// A word in the bar after saving; it goes away by itself unless there is something left to save.
function saveSay(text, seconds, failed = false) {
  $("savebar_text").textContent = text;
  $("savebar").hidden = false;
  $("savebar").classList.toggle("failed", failed);
  saidUntil = Date.now() + seconds * 1000;
  setTimeout(showSaveBar, seconds * 1000 + 50);
}

function showSaveBar() {
  if (saving) return;
  const names = Object.keys(changes()), n = names.length, bar = $("savebar"), said = Date.now() < saidUntil;
  $("savebar_discard").hidden = $("savebar_save").hidden = !n;
  if (!said) {
    const kinds = names.map((k) => EFFECT_OF[k]), kind = Object.keys(EFFECT_TEXT).find((k) => kinds.includes(k));
    const count = document.createElement("b");
    count.textContent = `${n} change${n === 1 ? "" : "s"}. `;
    $("savebar_text").replaceChildren(count, kind ? EFFECT_TEXT[kind] : "");
    bar.classList.remove("failed");
    bar.hidden = !n;
  }
  document.body.classList.toggle("unsaved", !bar.hidden);
}

function edited() {
  saidUntil = 0;
  showOptions();
  showSaveBar();
}
for (const form of SETTINGS_FORMS) {
  form.addEventListener("input", edited);
  form.addEventListener("change", edited);
  form.addEventListener("submit", (e) => { e.preventDefault(); if (Object.keys(changes()).length) saveChanges(); });   // Enter in a field
}

$("savebar_discard").addEventListener("click", () => {
  clearSecrets();
  fillForms(loadedSettings);
  saidUntil = 0;
  showSaveBar();
});

async function saveChanges() {
  const values = changes();
  if (saving || !Object.keys(values).length) return;
  if (values.web_password && !confirm("Change the page password? Your browser asks for the new one right after saving.")) return;
  saving = true;
  $("savebar_text").textContent = "Saving…";
  $("savebar_save").disabled = $("savebar_discard").disabled = true;
  let d;
  try {
    d = await (await fetch("/api/settings", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(values)})).json();
  } catch (e) { d = {ok: false, error: "Not saved: the box didn't answer. Try again."}; }
  saving = false;
  $("savebar_save").disabled = $("savebar_discard").disabled = false;
  if (!d.ok) { saveSay(d.error || "Not saved.", 3600, true); return; }     // everything typed stays; Save tries again
  savedAt = performance.now();
  clearSecrets();
  for (const k of Object.keys(values)) if (k in loadedSettings) loadedSettings[k] = values[k];
  const more = (d.warnings || []).join(" ");
  saveSay("Saved. " + more, more ? 12 : 2.5);
  showSaveBar();
  // Only the page password needs the page loaded afresh: the browser asks for it.
  if ("web_password" in values) { leaving = true; setTimeout(() => location.reload(), 1500); return; }
  refresh();
}
$("savebar_save").addEventListener("click", saveChanges);
window.addEventListener("beforeunload", (e) => {
  if (!leaving && Object.keys(changes()).length) { e.preventDefault(); e.returnValue = ""; }
});

// With every status: what the box has saved. The fields follow it unless someone is changing them.
function takeSettings(s) {
  const now = s.settings, news = JSON.stringify(now) !== JSON.stringify(loadedSettings);
  overlayNote("logo", now.logo_uploaded ? "A logo is uploaded." : "No logo yet.");
  overlayNote("brb", now.brb_uploaded ? "Your own card is uploaded." : "Using the plain card.");
  if (Date.now() - micTouched > 3000) showMic(now.mic_muted, now.mic_gain_db);    // also when muted on another device
  $("web_password_state").textContent = now.web_password_set ? "(set)" : "(none: anyone on your network can open this page)";
  $("stream_password_state").textContent = now.stream_password_set ? "(set)" : "(none: anyone on your network can watch)";
  $("hotspot_password_state").textContent = now.hotspot_password_default
    ? "(still the shared default, ezcamsetup)" : `(now: ${now.hotspot_password})`;
  document.querySelector("[name=remove_web_password]").disabled = !now.web_password_set;
  document.querySelector("[name=remove_stream_password]").disabled = !now.stream_password_set;
  if (news && !saving && !Object.keys(changes()).length) {
    loadedSettings = now;
    fillForms(now);
    for (const d of document.querySelectorAll("details.adv")) {
      const n = [...d.querySelectorAll("[name]")].filter((e) => e.name in now && String(now[e.name] ?? "") !== String(DEFAULT_OF[e.name] ?? "")).length;
      d.querySelector("summary").textContent = "Advanced" + (n ? ` (${n} changed)` : "");
    }
    showSaveBar();
  }
  showTopicValues(s);
}

// The line under each topic's name: what it is set to now.
function showTopicValues(s) {
  const c = s.settings, say = (t, v) => { if ($("val-" + t).textContent !== v) $("val-" + t).textContent = v; };
  const fps = (s.resolution || "").split("@ ")[1];
  say("camera", s.camera_name ? s.camera_name + (fps ? ", " + fps : "") : "No camera connected");
  say("sound", (s.audio_label || "").replace(/^[^:]*: /, "") + (c.audio_delay_ms ? `, ${c.audio_delay_ms} ms delay` : ""));
  say("stream", `${c.video_bitrate_mbps} Mbps, password ${c.stream_password_set ? "on" : "off"}`);
  say("extras", [c.pip_camera && "second camera", c.logo_enabled && "logo", c.brb_enabled && "Be right back"].filter(Boolean).join(", ").replace(/^./, (x) => x.toUpperCase()) || "None on");
  say("recording", !c.recording ? "Off" : `Keeps the last ${c.recording_keep_hours} hour${c.recording_keep_hours === 1 ? "" : "s"}`);
  say("twitch", [{off: "", manual: "Go live button", backup: "Backup", always: "Always live"}[c.twitch_mode],
    c.live_detection !== "off" && "knows when you're live"].filter(Boolean).join(", ") || "Not set up");
  say("wifi", (s.network_label || "–").replace(/^WiFi: /, ""));
  say("passwords", `Page password ${c.web_password_set ? "on" : "off"}`);
  say("box", `${c.hostname}.local`);
}
for (const r of document.querySelectorAll(".topic-row")) r.addEventListener("click", () => showTab("settings/" + r.dataset.open));

// ---------- find a setting ----------
const ALSO = {video_bitrate_mbps: "bitrate quality blurry sharp", video_codec: "codec hevc h265 h264", camera_framerate: "fps smooth",
  framerate: "fps", audio_delay_ms: "lip sync late early", "Lip-sync test": "lipsync sound delay late", srt_latency_ms: "latency buffer",
  protocol: "rtsp srt", stream_encryption: "encryption security", web_password: "login lock", wifi_ssid: "network name", wifi_band: "5 ghz 2.4",
  wifi_security: "wpa3 wpa2", hostname: "address rename ezcam.local", theme: "colour color dark christmas", twitch_stream_key: "go live",
  recording_keep_hours: "delete old retention", recording_max_gb: "disk drive space", pip_camera: "picture in picture pip", logo_enabled: "watermark overlay",
  brb_enabled: "brb break", mic: "audio input", "Lighting preset": "dark bright night", stream_password: "watch key", "Download backup": "export copy"};
function findable() {
  const out = [];
  for (const card of document.querySelectorAll(".card.topic")) {
    const name = card.dataset.title;
    out.push({label: name, topic: card, text: name});
    for (const el of card.querySelectorAll("label, [data-find]")) {
      const field = el.querySelector("[name], select, input"), own = [...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.data).join(" ");
      const label = (el.dataset.find || own).replace(/\s+/g, " ").replace(/\(.*?\)/g, "").trim();
      if (!label) continue;
      const next = el.nextElementSibling, help = next && next.matches("p.hint") ? next.textContent : "";
      out.push({label, topic: card, el, text: [label, own, help, ALSO[(field && (field.name || field.id)) || label] || "", name].join(" ")});
    }
  }
  return out;
}
function find(query) {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return [];
  return findable().map((f) => ({f, score: words.every((w) => f.text.toLowerCase().includes(w)) ? (words.every((w) => f.label.toLowerCase().includes(w)) ? 2 : 1) : 0}))
    .filter((x) => x.score).sort((a, b) => b.score - a.score).map((x) => x.f);
}
function openSetting(f) {
  $("find").value = "";
  showFound();
  showTab("settings/" + f.topic.id.slice(5));
  if (!f.el) return;
  const fold = f.el.closest("details");
  if (fold) fold.open = true;
  setTimeout(() => {
    let el = f.el;
    if (el.closest("[hidden]")) el = document.querySelector(`[name=${el.closest("[data-if]")?.dataset.if}]`)?.closest("label") || f.topic;   // shown once its switch is on
    if (window.EZ_SHOW) window.EZ_SHOW(el); else el.scrollIntoView({block: "center"});
    el.classList.remove("flash"); void el.offsetWidth; el.classList.add("flash");
    el.querySelector("input, select, button, a")?.focus({preventScroll: true});
  }, 120);
}
function showFound() {
  const q = $("find").value.trim(), hits = find(q).slice(0, 8);
  $("found").hidden = !q;
  $("topic_list").hidden = Boolean(q);
  $("found").replaceChildren(...(hits.length ? hits.map((f) => {
    const b = Object.assign(document.createElement("button"), {type: "button", className: "topic-row"});
    b.append(Object.assign(document.createElement("b"), {textContent: f.label}), Object.assign(document.createElement("span"), {textContent: f.el ? f.topic.dataset.title : "Topic"}));
    b.addEventListener("click", () => openSetting(f));
    return b;
  }) : [Object.assign(document.createElement("p"), {className: "hint", textContent: "Nothing found. Try another word."})]));
}
$("find").addEventListener("input", showFound);
$("find").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { const hit = find($("find").value)[0]; if (hit) openSetting(hit); }
  if (e.key === "Escape") { $("find").value = ""; showFound(); }
});

// ---------- setup checklist on the Live tab, until everything is done ----------
const SETUP = [["camera", "Camera found", "settings/camera"], ["network", "On your network", "settings/wifi"],
  ["viewer", "Stream opened in Streamlabs or OBS", "live/address"], ["password", "Page password set", "settings/passwords"]];
function showSetup(done) {
  if (!done) return;
  const left = SETUP.filter(([k]) => !done[k]).length, show = left > 0 && !kept("ezcam_setup_hidden");
  $("card-setup").hidden = !show;
  if ($("ph_setup")) { $("ph_setup").hidden = !show; $("ph_setup").textContent = `Setup: ${SETUP.length - left} of ${SETUP.length} done`; }
  if ($("nudge")) $("nudge").classList.toggle("covered", show);          // the list says it too
  if ($("setup_list").dataset.done === JSON.stringify(done)) return;
  $("setup_list").dataset.done = JSON.stringify(done);
  $("setup_list").replaceChildren(...SETUP.map(([k, text, place]) => {
    const li = document.createElement("li");
    li.className = done[k] ? "done" : "";
    li.append(done[k] ? text : Object.assign(document.createElement("a"), {href: "#" + place, textContent: text}));
    return li;
  }));
}
$("setup_hide").addEventListener("click", () => {
  keep("ezcam_setup_hidden", "1");
  if (PHONE) showTab("live");
  refresh();
});

// Try a theme straight away; it is only kept once it is saved.
document.querySelector("[name=theme]").addEventListener("change", (e) => { document.documentElement.dataset.theme = e.target.value; });
// Twitch details only matter once a mode is chosen.
document.querySelector("[name=twitch_mode]").addEventListener("change", (e) => {
  e.target.form.classList.toggle("off", e.target.value === "off");
  if (window.EZ_REPAGE) window.EZ_REPAGE();
});

$("reboot").addEventListener("click", async () => {
  if (!confirm("Restart the box now? The stream stops for about a minute.")) return;
  const out = $("reboot_result");
  try {
    const r = await fetch("/api/reboot", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({confirm: true})});
    const data = await r.json();
    out.textContent = data.ok ? "Restarting… this page reconnects by itself in about a minute."
      : (data.error || "Could not restart.");
  } catch (e) {
    out.textContent = "Could not reach the box.";
  }
});

const UPDATE_BUSY = ["downloading", "verifying", "writing", "restarting"];

async function refreshUpdate() {
  let u;
  try { u = await (await fetch("/api/update")).json(); } catch (e) { return; }
  const busy = UPDATE_BUSY.includes(u.phase);
  $("update_installed").textContent = `Version ${u.installed} is installed.`;
  let latest = "";
  if (u.available) latest = `Version ${u.latest} is available.`;
  else if (u.latest) latest = "This is the newest version.";
  else if (u.message) latest = u.message;
  if (u.failed) latest += ` The update to ${u.failed} did not start properly, so the box went back to this version.`;
  $("update_latest").textContent = latest;
  $("update_install").hidden = !(u.available && u.can_install) || busy;
  $("tab-system").classList.toggle("attn", Boolean(u.available || busy || u.failed));
  $("update_check").hidden = busy;
  let progress = "";
  if (busy) progress = (u.message || "Working") + (u.percent != null ? ` (${u.percent}%)` : "") +
    ". Keep the box powered; it restarts by itself when done.";
  else if (u.phase === "error") progress = u.message;
  else if (u.available && !u.can_install) progress = u.reason;
  $("update_result").textContent = progress;
  // Going back: the previous version still on the box (instant), or an older release (download).
  const older = (u.older || []).filter((v) => v !== u.previous);
  const settled = !busy && (!u.booted || u.accepted === u.booted);
  $("go_back").hidden = !settled || !(u.previous || older.length);
  $("go_back_previous").hidden = !u.previous;
  if (u.previous) { $("go_back_previous").textContent = `Go back to ${u.previous}`; $("go_back_previous").dataset.version = u.previous; }
  $("go_back_older_row").hidden = !older.length;
  const sel = $("go_back_older"), keep = sel.value;
  if ([...sel.options].map((o) => o.value).join() !== older.join()) {
    sel.replaceChildren(...older.map((v) => new Option(v, v)));
    if (older.includes(keep)) sel.value = keep;
  }
}

async function goBack(version) {
  if (!version || !confirm(`Go back to ${version}? The stream stops for about a minute while the box restarts.`)) return;
  $("update_result").textContent = `Going back to ${version}…`;
  try {
    const r = await (await fetch("/api/update/go-back", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({version, confirm: true})})).json();
    if (!r.ok) $("update_result").textContent = r.error || "Could not go back.";
  } catch (e) { $("update_result").textContent = "Could not reach the box."; }
  setTimeout(refreshUpdate, 2000);
}
$("go_back_previous").addEventListener("click", (e) => goBack(e.target.dataset.version));
$("go_back_install").addEventListener("click", () => goBack($("go_back_older").value));

$("update_check").addEventListener("click", async () => {
  $("update_latest").textContent = "Checking…";
  try { await fetch("/api/update/check", {method: "POST"}); } catch (e) { /* shown by the next poll */ }
  setTimeout(refreshUpdate, 3000);
});

$("update_install").addEventListener("click", async () => {
  if (!confirm("Install the update now? The stream keeps running during the download, then the box restarts (about a minute).")) return;
  try {
    const r = await fetch("/api/update/install", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({confirm: true})});
    const data = await r.json();
    $("update_result").textContent = data.ok ? "Starting the update…" : (data.error || "Could not start the update.");
  } catch (e) {
    $("update_result").textContent = "Could not reach the box.";
  }
  setTimeout(refreshUpdate, 1500);
});

let logsView = "timeline";
async function loadLogs() {
  if (!$("logs_box").open) return;
  const query = logsView === "timeline" ? "?view=timeline" : "";
  try {
    $("logs").textContent = await (await fetch("/api/logs" + query)).text();
  } catch (e) {
    $("logs").textContent = "The logs could not be loaded.";
  }
}
$("logs_box").addEventListener("toggle", loadLogs);
for (const view of ["timeline", "details"]) {
  $("logs_view_" + view).addEventListener("click", () => {
    logsView = view;
    $("logs_view_timeline").classList.toggle("on", view === "timeline");
    $("logs_view_details").classList.toggle("on", view === "details");
    loadLogs();
  });
}
$("logs_span").addEventListener("change", (e) => {
  $("logs_download").href = "/api/logs/download?span=" + encodeURIComponent(e.target.value);
});

Promise.all([loadCameras().catch(() => {}), loadMics().catch(() => {})]).then(refresh);
keepFresh(["system"], refreshUpdate, 5000);
keepFresh(TABS, refreshUpdate, 60000);                       // the dot on the System tab


// ---------- Microphone: level meter, mute and gain (live, no restart) ----------
let micMuted = false;

async function saveMic(values) {
  micTouched = Date.now();
  try {
    const r = await fetch("/api/settings", {method: "POST", headers: {"Content-Type": "application/json"},
                                            body: JSON.stringify(values)});
    savedAt = performance.now();
    return (await r.json()).ok;
  } catch (e) {
    alert("Not changed: the box didn't answer. Try again.");      // a mute that didn't happen has to be noticed
    return false;
  }
}

function showMic(muted, gain) {
  micMuted = muted;
  $("mic_mute").textContent = muted ? "Unmute" : "Mute";
  $("mic_mute").classList.toggle("on", muted);
  if ($("ph_mute")) { $("ph_mute").textContent = $("mic_mute").textContent; $("ph_mute").classList.toggle("on", muted); }
  $("mic_gain").value = gain;
  $("mic_gain_text").textContent = (gain > 0 ? "+" : "") + gain + " dB";
}

$("mic_mute").addEventListener("click", async () => {
  const want = !micMuted;
  if (await saveMic({mic_muted: want})) showMic(want, Number($("mic_gain").value));
});
$("mic_gain").addEventListener("input", () => {
  micTouched = Date.now();
  const g = Number($("mic_gain").value);
  $("mic_gain_text").textContent = (g > 0 ? "+" : "") + g + " dB";
});
$("mic_gain").addEventListener("change", () => saveMic({mic_gain_db: String($("mic_gain").value)}));

function pct(db) { return db == null ? 0 : Math.max(0, Math.min(100, (db + 60) * 100 / 60)); }

async function pollMic() {
  if (!$("panel-live").hidden && !document.hidden) {
    try {
      const a = await (await fetch("/api/audio")).json();
      $("mic_meter").querySelector(".meter-level").style.width = pct(a.rms_db) + "%";
      $("mic_meter").querySelector(".meter-peak").style.left = pct(a.peak_db) + "%";
      $("mic_meter").classList.toggle("hot", a.peak_db != null && a.peak_db > -3);
      if ($("ph_meter")) {
        $("ph_meter").querySelector(".meter-level").style.width = pct(a.rms_db) + "%";
        $("ph_meter").classList.toggle("hot", a.peak_db != null && a.peak_db > -3);
      }
      $("mic_level").textContent = micMuted ? "Muted" : a.peak_db == null ? "No sound"
        : `Peak ${a.peak_db} dB` + (a.peak_db > -3 ? " (too loud: lower the gain)" : "");
    } catch (e) { /* the next poll tries again */ }
  }
  setTimeout(pollMic, 250);
}
pollMic();


// Send a change and get the box's answer; no answer is one too.
async function send(url, body) {
  try {
    return await (await fetch(url, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)})).json();
  } catch (e) { return {ok: false, error: "The box didn't answer. Try again."}; }
}

// ---------- Camera picture: controls and lighting presets ----------
async function loadCameraControls() {
  let r;
  try { r = await (await fetch("/api/camera/controls")).json(); } catch (e) { return; }
  const fr = $("camera_framerate");
  if (![...fr.options].some((o) => o.value === r.framerate)) fr.add(new Option(r.framerate, r.framerate));
  fr.value = r.framerate || "auto";
  fr.disabled = !r.camera;
  const box = $("camera_controls");
  if (!r.controls.length) {
    box.replaceChildren(Object.assign(document.createElement("p"), {className: "hint",
      textContent: r.camera ? "This camera has no picture settings the box can change." : "No camera connected."}));
    return;
  }
  box.replaceChildren(...r.controls.map((c) => {
    const label = Object.assign(document.createElement("label"), {textContent: c.label + " "});
    let input;
    if (c.type === "menu") {
      input = document.createElement("select");
      for (const [k, v] of Object.entries(c.menu)) input.add(new Option(v, k));
      input.value = String(c.value);
    } else if (c.type === "bool") {
      input = Object.assign(document.createElement("input"), {type: "checkbox", checked: c.value === 1});
      label.classList.add("check");
    } else {
      input = Object.assign(document.createElement("input"), {type: "range", min: c.min, max: c.max, step: c.step,
                                                              value: c.value});
      const shown = Object.assign(document.createElement("span"), {className: "hint", textContent: " " + c.value});
      input.addEventListener("input", () => (shown.textContent = " " + input.value));
      label.appendChild(shown);
    }
    input.disabled = c.inactive;
    input.title = c.inactive ? "Set by the camera while its automatic mode is on" : "";
    input.addEventListener("change", async () => {
      const value = c.type === "bool" ? (input.checked ? 1 : 0) : Number(input.value);
      const d = await send("/api/camera/controls", {name: c.name, value});
      $("camera_result").textContent = d.ok ? "Saved for this camera." : d.error || "The camera did not take that.";
      loadCameraControls();                // an automatic mode switch changes which others can be set
    });
    label.appendChild(input);
    return label;
  }));
}
for (const b of document.querySelectorAll("[data-preset]")) {
  b.addEventListener("click", async () => {
    const d = await send("/api/camera/preset", {preset: b.dataset.preset});
    $("camera_result").textContent = d.ok ? b.textContent + " set." : d.error || "Not set.";
    setTimeout(loadCameraControls, 500);
  });
}
$("camera_reset").addEventListener("click", async () => {
  if (!confirm("Put back the camera's own picture settings?")) return;
  const d = await send("/api/camera/controls/reset", {confirm: true});
  $("camera_result").textContent = d.ok ? "Back to the camera's defaults." : d.error || "Not changed.";
  loadCameraControls();
});


// ---------- Twitch from the box ----------
for (const [id, action] of [["twitch_go", "start"], ["twitch_stop", "stop"]]) {
  $(id).addEventListener("click", async () => {
    if (action === "start" && !confirm("Go live on Twitch straight from the box?")) return;
    const d = await send("/api/twitch", {action});
    $("twitch_result").textContent = d.ok ? (action === "start" ? "Starting…" : "Stopping…") : d.error;
  });
}


// ---------- Picture extras: uploads and the Be Right Back button ----------
let brbOn = false;
// The line beside a picture's buttons: what is there, or for a few seconds what an upload did.
function overlayNote(kind, text, seconds = 0) {
  const el = $(kind + "_note"), now = Date.now();
  if (!seconds && now < Number(el.dataset.until || 0)) return;
  el.textContent = text;
  el.dataset.until = now + seconds * 1000;
}
for (const kind of ["logo", "brb"]) {
  $(kind + "_upload").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    let d;
    try { d = await (await fetch("/api/overlay/" + kind, {method: "POST", headers: {"Content-Type": file.type}, body: file})).json(); }
    catch (err) { d = {error: "Not uploaded: the box didn't answer. Try again."}; }
    overlayNote(kind, d.ok ? "Uploaded." + (d.restarts ? " The stream restarts for a moment to show it." : "") : d.error, 8);
    e.target.value = "";
  });
  $(kind + "_remove").addEventListener("click", async () => {
    let d;
    try { d = await (await fetch("/api/overlay/" + kind, {method: "DELETE"})).json(); }
    catch (err) { d = {error: "Not removed: the box didn't answer. Try again."}; }
    overlayNote(kind, !d.ok ? d.error : kind === "logo" ? "Removed." : "Using the plain card.", 8);
  });
}
$("brb_toggle").addEventListener("click", async () => {
  const want = !brbOn;
  const d = await send("/api/brb", {on: want});
  if (d.ok) {
    brbOn = want;
    $("brb_toggle").textContent = want ? "Back to the camera" : "Show the Be Right Back card";
    $("brb_toggle").classList.toggle("on", want);
    $("brb_result").textContent = d.live ? "" : "It shows from the next stream start.";
  } else {
    $("brb_result").textContent = d.error;
  }
});

$("camera_framerate").addEventListener("change", async (e) => {
  $("camera_result").textContent = "Saving… the stream restarts for a moment.";
  try {
    const r = await (await fetch("/api/camera/framerate", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({value: e.target.value})})).json();
    $("camera_result").textContent = r.ok ? "Saved for this camera." : (r.error || "Could not be saved.");
  } catch (err) { $("camera_result").textContent = "Could not reach the box."; }
});

showTab(location.hash.slice(1), false);
// Back and forward (and the phone's back gesture) move between tabs and cards.
window.addEventListener("hashchange", () => showTab(location.hash.slice(1), false));

// ---------- the phone page: one screen per tab, cards open full-screen, nothing scrolls ----------
if (document.body.dataset.view === "phone") {
  const bar = $("sheet_bar"), pager = $("sheet_pager");
  let open = null, units = [], pages = [], page = 0;

  // What a card is made of, for paging: form fields, controls, table rows; never the heading.
  function unitsOf(card) {
    const out = [];
    const walk = (el) => {
      for (const c of el.children) {
        if (c.matches("h2, .save, [hidden]") || getComputedStyle(c).display === "none") continue;
        if (c.tagName === "DETAILS") {                             // folded: only its title
          out.push(c.querySelector("summary"));
          if (c.open) walk(c);
        }
        else if (c.tagName === "SUMMARY") continue;
        else if (c.matches("form, .controls, .when-on, .when-twitch, .when-streamlabs, .beside, .beside-main, div:not([class]), #go_back")) walk(c);
        else if (c.tagName === "TABLE") out.push(...c.tBodies[0].rows);
        else out.push(c);
      }
    };
    walk(card);
    return out;
  }

  function paginate() {
    units.forEach((u) => u.classList.remove("off-page"));
    pager.hidden = true;
    if (!units.length) return;
    // Each field takes the space from its top to the next one's top (margins and gaps included).
    const tops = units.map((u) => u.getBoundingClientRect().top);
    const sizes = units.map((u, i) => (i + 1 < units.length && tops[i + 1] > tops[i]
      ? tops[i + 1] - tops[i] : u.getBoundingClientRect().height + 12));
    // Room: down to the pager (46 px) above the tab bar.
    const room = innerHeight - $("tab-live").parentElement.offsetHeight - 46 - 6 - tops[0];
    pages = [[]];
    let used = 0;
    units.forEach((u, i) => {
      if (used + sizes[i] > room && pages[pages.length - 1].length) { pages.push([]); used = 0; }
      pages[pages.length - 1].push(u);
      used += sizes[i];
    });
    showPage(Math.min(page, pages.length - 1));
  }

  function showPage(n) {
    page = n;
    pages.forEach((p, i) => p.forEach((u) => u.classList.toggle("off-page", i !== n)));
    pager.hidden = pages.length < 2;
    $("sheet_page").textContent = `${n + 1} of ${pages.length}`;
    $("sheet_prev").disabled = n === 0;
    $("sheet_next").disabled = n === pages.length - 1;
  }

  function openCard(name) {
    setTimeout(() => { if (window.placeAllBubbles) placeAllBubbles(); }, 50);   // the card is on screen by then
    const card = $("card-" + name);
    if (!card) return closeCard();
    if (open && open !== card) closeCard();
    open = card;
    card.classList.add("open");
    document.body.classList.add("sheet");
    bar.hidden = false;
    $("sheet_title").textContent = card.dataset.title;
    page = 0;
    units = unitsOf(card);
    requestAnimationFrame(paginate);
    watcher.disconnect();
    watcher.observe(card, {childList: true, subtree: true});
  }

  function closeCard() {
    watcher.disconnect();
    if (open) { units.forEach((u) => u.classList.remove("off-page")); open.classList.remove("open"); }
    open = null; units = []; pages = [];
    document.body.classList.remove("sheet");
    bar.hidden = pager.hidden = true;
  }

  window.EZ_VIEW_CARD = (tab, card) => (card ? openCard(card) : closeCard());
  for (const t of document.querySelectorAll("[data-open]:not(.topic-row)")) {
    t.addEventListener("click", () => showTab(document.body.dataset.tab + "/" + t.dataset.open));
  }
  $("sheet_back").addEventListener("click", () => showTab(document.body.dataset.tab));
  $("sheet_prev").addEventListener("click", () => showPage(page - 1));
  $("sheet_next").addEventListener("click", () => showPage(page + 1));
  // Lists that grow while a card is open (recordings, camera controls) are paged again. Only the
  // open card is watched: the pager's own text must not set it off.
  const repage = () => {
    if (!open) return;
    units.forEach((u) => u.classList.remove("off-page"));      // hidden pages count too, or they would be lost
    units = unitsOf(open);
    paginate();
  };
  const watcher = new MutationObserver(repage);
  window.EZ_REPAGE = repage;
  document.addEventListener("toggle", repage, true);               // Advanced or More about this, opened or folded
  // Bring a setting's page up (search).
  window.EZ_SHOW = (el) => {
    repage();
    const n = pages.findIndex((p) => p.some((u) => u === el || u.contains(el)));
    if (n >= 0) showPage(n);
  };
  addEventListener("resize", () => open && paginate());

  // The Live screen: one status line, big buttons, the mic meter, one health line.
  $("ph_mute").addEventListener("click", () => $("mic_mute").click());
  $("ph_brb").addEventListener("click", () => $("brb_toggle").click());
  $("ph_go").addEventListener("click", () => $(twitchLive ? "twitch_stop" : "twitch_go").click());
  let twitchLive = false;
  window.EZ_PHONE = (s) => {
    const res = (s.resolution || "").replace(/^\d+x(\d+) @ (\d+(\.\d+)?) fps$/, "$1p$2");
    const parts = [s.camera_name || "No camera", res, s.streamlabs_connected ? "Streamlabs on" : "No viewer"];
    $("ph_status").textContent = parts.filter(Boolean).join(" · ");
    const n = (s.warnings || []).length;
    $("ph_warn").hidden = !n;
    $("ph_warn").textContent = `⚠ ${n} ${n === 1 ? "warning" : "warnings"}`;
    const h = s.health || {};
    $("ph_health").textContent = h.cpu_percent == null ? "–"
      : `Camera ${h.camera_fps ?? "–"} fps · CPU ${h.cpu_percent}% · ${h.temp_c ?? "–"} °C`;
    $("ph_brb").hidden = $("card-brb").hidden;
    $("ph_brb").textContent = $("brb_toggle").textContent.replace("Show the Be Right Back card", "Be right back");
    // Go live, or Stop while the box streams to Twitch (the card itself has no tile on this screen).
    twitchLive = Boolean(s.twitch_live);
    $("ph_go").hidden = $("card-twitch-live").hidden || ($("twitch_go").hidden && !twitchLive);
    $("ph_go").textContent = twitchLive ? "Stop Twitch" : "Go live";
  };
  showTab(location.hash.slice(1), false);
}


// ---------- Workspace: shrink and join recordings (desktop page) ----------

function fmtDur(s) {
  s = Math.max(0, Math.round(s));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h} h ${String(m).padStart(2, "0")} m` : `${m} min`;
}
function hms(s) {
  s = Math.max(0, Math.round(s));
  return [Math.floor(s / 3600), Math.floor((s % 3600) / 60), s % 60].map((n) => String(n).padStart(2, "0")).join(":");
}
function parseHms(text) {
  const parts = String(text).trim().split(":").map(Number);
  if (!parts.length || parts.some((n) => !Number.isFinite(n) || n < 0)) return NaN;
  return parts.reduce((acc, n) => acc * 60 + n, 0);
}

function showBusy(b) {
  const box = $("busy");
  if (!box) return;
  box.hidden = !b;
  if (!b) return;
  const left = b.left_s != null ? `, about ${fmtDur(b.left_s)} left` : "";
  $("busy_text").textContent = `Stream off: shrinking videos (job ${b.n || 1} of ${b.total || 1}, ${Math.round(b.percent || 0)}%${left})`;
}
$("busy_cancel").addEventListener("click", async () => {
  if (!confirm("Cancel shrinking? The partly made file is deleted and the stream comes back right away.")) return;
  await fetch("/api/workspace/cancel", {method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({confirm: true})}).catch(() => {});
});

async function deleteSaved(name) {
  if (!confirm(`Delete ${name}? Saved videos can't be brought back.`)) return;
  await fetch("/api/saved/delete", {method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({names: [name], confirm: true})}).catch(() => {});
  loadRecordings();
  if (window.loadWorkspace) window.loadWorkspace();
}

if ($("card-workspace")) {
  let ws = null;                          // the last /api/workspace answer
  const STATES = {waiting: "Waiting", running: "Running", done: "Done", failed: "Failed", cancelled: "Cancelled",
                  interrupted: "Interrupted (the box restarted)"};
  const stream = () => (ws ? ws.streams.find((s) => s.id === $("ws_stream").value) : null);
  const preset = () => $("ws_preset").value;
  const isJoin = () => preset() === "join";
  const trim = () => [parseHms($("ws_start").value), parseHms($("ws_end").value)];

  function settings() {
    if (isJoin()) return {preset: "join"};
    return {preset: preset(), resolution: $("ws_resolution").value, codec: $("ws_codec").value,
            mbps: Number($("ws_quality").value)};
  }
  function setRange() {
    const [low, high] = ws.mbps_range[$("ws_resolution").value];
    const q = $("ws_quality");
    q.min = low; q.max = high; q.step = low < 1 ? 0.1 : 0.5;
    if (Number(q.value) > high || Number(q.value) < low) q.value = Math.min(high, Math.max(low, Number(q.value)));
  }
  function update() {
    const s = stream(), [a, b] = trim();
    const join = isJoin();
    $("ws_resolution_row").hidden = $("ws_codec_row").hidden = $("ws_quality_row").hidden = join;
    $("ws_join_note").hidden = !join;
    const len = Number.isFinite(a) && Number.isFinite(b) && b > a ? b - a : 0;
    $("ws_length").textContent = s ? `Length ${fmtDur(len)} of ${fmtDur(s.seconds)}` : "";
    const bytes = join ? (s ? s.size / s.seconds * len : 0) : (Number($("ws_quality").value) + 0.16) * 1e6 / 8 * len;
    $("ws_quality_text").textContent = `${Number($("ws_quality").value)} Mbps ≈ ${gb(bytes)}`;
  }
  function applyPreset() {
    const p = ws.presets[preset()];
    if (p && p.resolution) {
      $("ws_resolution").value = p.resolution;
      $("ws_codec").value = p.codec;
      setRange();
      $("ws_quality").value = p.mbps;
    }
    update();
  }
  function toCustom() { if (!isJoin() && preset() !== "custom") $("ws_preset").value = "custom"; }

  function queueRows() {
    const rows = ws.queue.map((j) => {
      const tr = document.createElement("tr");
      const label = (ws.presets[j.settings.preset] || {label: "Custom"}).label;
      let state = STATES[j.state] || j.state;
      if (j.state === "running") state += ` ${Math.round(j.percent || 0)}%` + (j.left_s != null ? `, about ${fmtDur(j.left_s)} left` : "");
      if (j.state === "failed" && j.error) state += `: ${j.error}`;
      [`${when(j.stream_start_ts)} stream · ${label}`, `≈ ${gb(j.estimate_bytes)}`, state].forEach((t) =>
        tr.appendChild(Object.assign(document.createElement("td"), {textContent: t})));
      const cell = tr.appendChild(document.createElement("td"));
      if (j.state !== "running") {
        const x = Object.assign(document.createElement("button"), {type: "button", className: "quiet small", textContent: "Remove"});
        x.addEventListener("click", async () => {
          await fetch("/api/workspace/jobs/" + encodeURIComponent(j.id), {method: "DELETE"}).catch(() => {});
          loadWorkspace();
        });
        cell.appendChild(x);
      }
      return tr;
    });
    if (!rows.length) {
      const tr = document.createElement("tr");
      tr.appendChild(Object.assign(document.createElement("td"), {textContent: "Nothing queued."}));
      rows.push(tr);
    }
    $("ws_queue").tBodies[0].replaceChildren(...rows);
    const waiting = ws.queue.filter((j) => j.state === "waiting");
    const seconds = waiting.reduce((n, j) => n + (j.trim[1] - j.trim[0]) /
      ((j.settings.preset === "join" ? ws.speed.join : ws.speed.shrink) || (j.settings.preset === "join" ? 20 : 1.5)), 0);
    const shrinking = waiting.some((j) => j.settings.preset !== "join");
    $("ws_run").disabled = !waiting.length || !!ws.busy;
    $("ws_run").dataset.time = fmtDur(seconds);
    $("ws_run_text").textContent = !waiting.length ? "" :
      `≈ ${fmtDur(seconds)}` + (shrinking ? ", the stream stops" : ", the stream keeps running");
  }
  function savedRows() {
    const rows = ws.saved.map((v) => {
      const tr = document.createElement("tr");
      const first = tr.appendChild(document.createElement("td"));
      first.append(Object.assign(document.createElement("span"), {className: "badge saved",
        textContent: ["Saved", v.preset, v.detail].filter(Boolean).join(" · ")}), " " + v.name);
      tr.appendChild(Object.assign(document.createElement("td"), {textContent: gb(v.size)}));
      const cell = tr.appendChild(document.createElement("td"));
      cell.className = "actions";
      cell.appendChild(Object.assign(document.createElement("a"), {href: "/saved/" + v.name, textContent: "Download", download: ""}));
      const del = Object.assign(document.createElement("button"), {type: "button", className: "quiet small", textContent: "Delete"});
      del.addEventListener("click", () => deleteSaved(v.name));
      cell.appendChild(del);
      return tr;
    });
    if (!rows.length) {
      const tr = document.createElement("tr");
      tr.appendChild(Object.assign(document.createElement("td"), {colSpan: 3, textContent: "No saved videos yet."}));
      rows.push(tr);
    }
    $("ws_saved").tBodies[0].replaceChildren(...rows);
  }

  async function loadWorkspace() {
    let r;
    try { r = await (await fetch("/api/workspace")).json(); } catch (e) { return; }
    const first = ws === null;
    ws = r;
    if (first) {
      $("ws_preset").replaceChildren(...Object.entries(ws.presets).map(([k, p]) =>
        Object.assign(document.createElement("option"), {value: k, textContent: p.label})),
        Object.assign(document.createElement("option"), {value: "custom", textContent: "Custom"}));
      $("ws_resolution").replaceChildren(...ws.resolutions.map((k) => Object.assign(document.createElement("option"),
        {value: k, textContent: {"1080p60": "1080p 60 fps (as recorded)", "1080p30": "1080p 30 fps",
                                 "720p30": "720p 30 fps", "480p30": "480p 30 fps"}[k] || k})));
    }
    const picked = $("ws_stream").value;
    $("ws_stream").replaceChildren(...ws.streams.map((s) => Object.assign(document.createElement("option"), {value: s.id,
      textContent: when(s.start_ts) +
                   ` (${fmtDur(s.seconds)}, ${gb(s.size)})` + (s.live ? " · Live" : "")})));
    if (!ws.streams.length) $("ws_stream").replaceChildren(Object.assign(document.createElement("option"), {value: "", textContent: "No finished recordings yet"}));
    if (picked && ws.streams.some((s) => s.id === picked)) $("ws_stream").value = picked;
    if (first || picked !== $("ws_stream").value) {
      const s = stream();
      $("ws_start").value = hms(0);
      $("ws_end").value = hms(s ? s.seconds : 0);
      applyPreset();
    }
    queueRows();
    savedRows();
  }
  window.loadWorkspace = loadWorkspace;

  $("ws_stream").addEventListener("change", () => { const s = stream(); $("ws_start").value = hms(0); $("ws_end").value = hms(s ? s.seconds : 0); update(); });
  $("ws_preset").addEventListener("change", applyPreset);
  $("ws_resolution").addEventListener("change", () => { setRange(); toCustom(); update(); });
  $("ws_codec").addEventListener("change", () => { toCustom(); update(); });
  $("ws_quality").addEventListener("input", () => { toCustom(); update(); });
  $("ws_start").addEventListener("input", update);
  $("ws_end").addEventListener("input", update);
  $("ws_add").addEventListener("click", async () => {
    const s = stream(), [a, b] = trim();
    if (!s) { $("ws_result").textContent = "There is no finished recording to use yet."; return; }
    if (!Number.isFinite(a) || !Number.isFinite(b)) { $("ws_result").textContent = "Write the times as hh:mm:ss."; return; }
    try {
      const r = await (await fetch("/api/workspace/jobs", {method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({stream_id: s.id, start_s: a, end_s: b, settings: settings(), delete_originals: $("ws_delete").checked})})).json();
      $("ws_result").textContent = r.ok ? (isJoin() ? "Added; joining starts right away." : "Added to the queue.") : r.error;
    } catch (e) { $("ws_result").textContent = "Could not reach the box."; }
    loadWorkspace();
  });
  $("ws_run").addEventListener("click", async () => {
    let question = `The stream stops while videos are shrunk, about ${$("ws_run").dataset.time}. Streamlabs or OBS will lose the ` +
      "picture and the backup recording pauses. The stream comes back by itself when the queue ends.";
    if (window.lastStatus && window.lastStatus.streamlabs_connected) question = "Streamlabs or OBS is watching the stream right now.\n\n" + question;
    if (!ws.queue.some((j) => j.state === "waiting" && j.settings.preset !== "join")) question = "Start the queue? Joining doesn't stop the stream.";
    if (!confirm(question)) return;
    try {
      const r = await (await fetch("/api/workspace/start", {method: "POST", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({confirm: true})})).json();
      $("ws_run_text").textContent = r.ok ? "Started." : r.error;
    } catch (e) { $("ws_run_text").textContent = "Could not reach the box."; }
    setTimeout(loadWorkspace, 1500);
  });
  keepFresh(["recordings"], loadWorkspace, 5000);
}


// ---------- When live: the card, the status line and the LIVE badge ----------

function liveFormVisibility(form) {
  if (!form || !form.live_detection) return;
  const src = form.live_detection.value;
  for (const el of form.querySelectorAll(".when-twitch")) el.hidden = src !== "twitch";
  for (const el of form.querySelectorAll(".when-streamlabs")) el.hidden = src !== "streamlabs";
  for (const el of form.querySelectorAll(".when-on")) el.hidden = src === "off";
}
const LIVE_FORM = document.querySelector("[name=live_detection]").form;
if (LIVE_FORM) {
  LIVE_FORM.live_detection.addEventListener("change", () => { liveFormVisibility(LIVE_FORM); if (window.EZ_REPAGE) window.EZ_REPAGE(); });
  liveFormVisibility(LIVE_FORM);
}

function fmtClock(sec) {
  sec = Math.max(0, Math.floor(sec));
  return `${Math.floor(sec / 3600)}:${String(Math.floor((sec % 3600) / 60)).padStart(2, "0")}:${String(sec % 60).padStart(2, "0")}`;
}
function updateBadge() {
  const b = $("live_badge");
  if (b && !b.hidden && b.dataset.since) b.textContent = "LIVE " + fmtClock(Date.now() / 1000 - Number(b.dataset.since));
}
function showLive(s) {
  const l = s.live || {}, st = s.settings || {};
  const badge = $("live_badge");
  if (badge) {
    const show = Boolean(l.on) && st.live_badge !== false && l.live_for_s != null;
    badge.hidden = !show;
    if (show) badge.dataset.since = String(Date.now() / 1000 - l.live_for_s); else delete badge.dataset.since;
    updateBadge();
  }
  const line = $("live_status");
  if (line) {
    line.textContent = !l.source || l.source === "off" ? "" :
      l.problem ? `${l.problem}. Until that's fixed the box acts as if this were off.` :
      l.on ? `Live for ${fmtDur(l.live_for_s || 0)} ✓` : "Not live";
    line.classList.toggle("warn", Boolean(l.problem));
  }
  const pc = $("live_streamlabs_computer");
  if (pc) {
    pc.textContent = l.streamlabs_computer
      ? `Streamlabs computer: ${l.streamlabs_computer}` + (st.streamlabs_address ? "" : " (found automatically)")
      : "Streamlabs computer: found automatically once Streamlabs watches the stream";
  }
}
setInterval(updateBadge, 1000);


// ---------- ⚠ bubbles: hover or focus on a computer, tap on a phone; kept on screen ----------
function placeBubble(w) {
  const b = w.querySelector(".bubble");
  if (!b || !w.getClientRects().length) return;      // not on screen right now
  const shown = getComputedStyle(b).display !== "none";
  if (!shown) Object.assign(b.style, {display: "block", visibility: "hidden"});   // measure it unseen
  w.classList.remove("below");
  Object.assign(b.style, {left: "", top: ""});
  const icon = w.getBoundingClientRect(), width = b.getBoundingClientRect().width;
  // Sideways: starts at the icon, moved left as far as it takes to stay on the screen.
  b.style.left = Math.max(6, Math.min(icon.left - 10, window.innerWidth - width - 6)) - icon.left + "px";
  // Above the icon; without room there, below. Never over the field it explains.
  const card = w.closest(".card.open"), top = card ? card.getBoundingClientRect().top + 4 : 6;
  if (b.getBoundingClientRect().top < top) {
    w.classList.add("below");
    const label = w.closest("label"), field = label && label.querySelector("input, select");
    if (field && field.getBoundingClientRect().top >= icon.bottom - 4) {
      b.style.top = field.getBoundingClientRect().bottom - icon.top + 6 + "px";
    }
  }
  if (!shown) Object.assign(b.style, {display: "", visibility: ""});
}
// Placed ahead of time too: a card can open right under a resting finger or pointer, with no
// hover event to place the bubble first.
window.placeAllBubbles = placeAllBubbles;
function placeAllBubbles() { for (const w of document.querySelectorAll(".warn")) placeBubble(w); }
window.addEventListener("resize", placeAllBubbles);
window.addEventListener("hashchange", () => setTimeout(placeAllBubbles, 50));
setTimeout(placeAllBubbles, 300);
function closeBubbles(except) {
  for (const w of document.querySelectorAll(".warn.open")) if (w !== except) w.classList.remove("open");
}
for (const w of document.querySelectorAll(".warn")) {
  w.addEventListener("mouseenter", () => placeBubble(w));
  w.addEventListener("focus", () => placeBubble(w));
  w.addEventListener("click", (e) => {
    e.preventDefault();                   // inside a label: don't touch the field
    e.stopPropagation();
    const open = !w.classList.contains("open");
    closeBubbles(w);
    w.classList.toggle("open", open);
    if (open) placeBubble(w);
  });
}
document.addEventListener("click", () => closeBubbles(null));


// ---------- Make one for me: a strong stream password ----------
if ($("make_stream_password")) {
  $("make_stream_password").addEventListener("click", async () => {
    const out = $("make_stream_password_result");
    if (!confirm("Make a new stream password? Streamlabs or OBS will need the new address: press Copy on the " +
                 "Live tab and paste it in.")) return;
    try {
      const r = await (await fetch("/api/stream-password/generate", {method: "POST",
        headers: {"Content-Type": "application/json"}, body: JSON.stringify({confirm: true})})).json();
      out.textContent = r.ok ? "Saved. Now press Copy on the Live tab and paste the address into Streamlabs or OBS."
                             : (r.error || "Not changed.");
    } catch (e) { out.textContent = "Could not reach the box."; }
  });
}


// ---------- the page-password nudge: "Not now" hides it for a day ----------
if ($("nudge")) {
  const until = Number(kept("ezcam_nudge_until") || 0);
  if (until > Date.now()) $("nudge").hidden = true;
  $("nudge_later").addEventListener("click", () => {
    keep("ezcam_nudge_until", String(Date.now() + 24 * 3600 * 1000));
    $("nudge").hidden = true;
  });
  $("nudge").querySelector("a").addEventListener("click", (e) => { e.preventDefault(); showTab("system/protection"); });
}


// ---------- Make one for me: the setup hotspot's password ----------
$("make_hotspot_password").addEventListener("click", async () => {
  if (!confirm("Make a new setup hotspot password? The old one stops working.")) return;
  try {
    const r = await fetch("/api/hotspot-password/generate", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({confirm: true})});
    if (r.ok) { refresh(); alert("Saved. The new password is shown beside Setup hotspot password."); }
  } catch (e) { /* the next refresh shows the state */ }
});


// ---------- Clips: watch or download part of a recording ----------
if ($("card-clip")) {
  let clipStreams = [];
  const clipRange = () => {
    const s = clipStreams.find((x) => x.id === $("clip_stream").value);
    const a = parseHms($("clip_start").value), b = parseHms($("clip_end").value);
    if (!s) return {error: "No finished recordings yet."};
    if (!(a >= 0 && b > a && b <= s.seconds + 1)) return {error: "Choose a start before the end, inside the recording."};
    if (b - a > 7200) return {error: "A clip can be at most 2 hours."};
    return {url: `/api/clip?stream=${encodeURIComponent(s.id)}&start=${a}&end=${b}`};
  };
  const clipUpdate = () => {
    const r = clipRange();
    $("clip_note").textContent = r.error || "";
    $("clip_download").href = r.url ? r.url + "&download=1" : "#";
    $("clip_download").classList.toggle("disabled", !r.url);
    $("clip_watch").disabled = !r.url;
  };
  async function loadClipStreams() {
    try {
      const w = await (await fetch("/api/workspace")).json();
      const picked = $("clip_stream").value;
      clipStreams = w.streams || [];
      $("clip_stream").replaceChildren(...(clipStreams.length ? clipStreams.map((s) => Object.assign(
        document.createElement("option"), {value: s.id, textContent: `${when(s.start_ts)} (${fmtDur(s.seconds)})`}))
        : [Object.assign(document.createElement("option"), {value: "", textContent: "No finished recordings yet"})]));
      if (picked && clipStreams.some((s) => s.id === picked)) $("clip_stream").value = picked;
      else { const s = clipStreams[0]; $("clip_start").value = hms(0); $("clip_end").value = hms(s ? Math.min(s.seconds, 60) : 0); }
    } catch (e) { /* tried again with the recordings list */ }
    clipUpdate();
  }
  $("clip_stream").addEventListener("change", () => {
    const s = clipStreams.find((x) => x.id === $("clip_stream").value);
    $("clip_start").value = hms(0); $("clip_end").value = hms(s ? Math.min(s.seconds, 60) : 0); clipUpdate();
  });
  $("clip_start").addEventListener("input", clipUpdate);
  $("clip_end").addEventListener("input", clipUpdate);
  $("clip_download").addEventListener("click", (e) => { if (!clipRange().url) e.preventDefault(); });
  $("clip_watch").addEventListener("click", () => {
    const r = clipRange();
    if (!r.url) return;
    $("clip_video").hidden = false;
    $("clip_video").src = r.url;
    $("clip_video").play().catch(() => {});
  });
  $("clip_video").addEventListener("error", () => {      // Safari on an iPhone, or HEVC in some browsers
    $("clip_video").hidden = true;
    $("clip_note").textContent = "This browser can't play the clip here. Press Download instead.";
  });
  keepFresh(["recordings"], loadClipStreams, 60000);
}


// ---------- backup and restore (no passwords) ----------
if ($("restore_file")) {
  const send = async (confirmIt, confirmLive) => {
    const form = new FormData();
    form.append("backup", $("restore_file").files[0]);
    if (confirmIt) form.append("confirm", "1");
    if (confirmLive) form.append("confirm_live", "1");
    const r = await rawFetch("/api/restore", {method: "POST", body: form});
    return [r.status, await r.json().catch(() => ({}))];
  };
  $("restore_file").addEventListener("change", async () => {
    $("restore_preview").hidden = true;
    if (!$("restore_file").files.length) return;
    const [status, d] = await send(false);
    if (status !== 200) { $("restore_result").textContent = ""; alert(d.error || "That file couldn't be read."); return; }
    const parts = [];
    parts.push(d.changes.length ? "Settings that change: " + d.changes.join(", ") + "." : "No setting changes.");
    if (d.files.length) parts.push("Also restores: " + d.files.join(", ") + ".");
    parts.push("Passwords and WiFi stay as they are on this box.");
    $("restore_list").textContent = (d.made ? `Backup from ${d.made}. ` : "") + parts.join(" ");
    $("restore_preview").hidden = false;
  });
  $("restore_cancel").addEventListener("click", () => { $("restore_file").value = ""; $("restore_preview").hidden = true; });
  $("restore_apply").addEventListener("click", async () => {
    let [status, d] = await send(true);
    if (status === 409 && d.confirm) {
      if (!confirm(`You're live. This will ${d.confirm}. Continue?`)) return;
      [status, d] = await send(true, true);
    }
    $("restore_result").textContent = d.ok ? ["Restored.", ...(d.warnings || [])].join(" ") : (d.error || "Not restored.");
    if (d.ok) { $("restore_file").value = ""; setTimeout(() => { $("restore_preview").hidden = true; refresh(); }, 1500); }
  });
}


// ---------- the recording light: in the header on every tab, and with words on the Live tab ----------
function showRecording(r) {
  $("rec_badge").hidden = !(r && r.on);
  $("rec_light").className = "light" + (r && r.on ? " on" : r && r.problem ? " problem" : "");
  $("rec_text").textContent = !r ? "–" : r.on ? `Recording for ${fmtDur(r.for_s)}` : r.text;
}

// ---------- the kill switch: the stream off at once, until pressed again or the box restarts ----------
const killButtons = ["kill", "ph_kill"].map($).filter(Boolean);
let streamOff = false, killBusy = false;

function showKill(s) {
  if (killBusy) return;
  streamOff = Boolean(s.stream_off);
  for (const b of killButtons) {
    b.disabled = false;
    b.textContent = streamOff ? "Start stream" : "Stop stream";
    b.classList.toggle("start", streamOff);
  }
}

async function pressKill() {
  const off = !streamOff;
  let error = "";
  killBusy = true;
  for (const b of killButtons) { b.disabled = true; b.textContent = off ? "Stopping…" : "Starting…"; }
  if (off) { previewStop(); previewSay("Stopping the stream…"); }
  try {
    const r = await fetch("/api/stream", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({off})});
    const d = await r.json();
    if (!d.ok) error = d.error;
  } catch (e) {
    error = off ? "Can't reach the box, so the stream may still be running. Unplug the camera or the box to stop it now."
      : "Can't reach the box. Try again.";
  }
  killBusy = false;
  $("kill_error").textContent = error;
  $("kill_error").hidden = !error;
  await refresh();
  for (const b of killButtons) b.disabled = false;              // also when the box didn't answer: press again
}
for (const b of killButtons) b.addEventListener("click", pressKill);

// ---------- the live preview: plays the stream here, with the page's own login ----------
// The page gets the box to connect this browser to the stream; no stream password is needed.
const preview = {pc: null, busy: false, nextTry: 0, fails: 0, unwantedSince: 0, seen: 0, seenAt: 0, frames: 0, moved: false};

function previewWanted(s) {
  const v = $("preview_video");
  if (!s || s.camera_status !== "streaming" || s.stream_off || killBusy) return false;
  if (document.pictureInPictureElement === v) return true;
  // In the background it would only take WiFi away from the stream; listening keeps it on.
  if (document.hidden) return !v.muted && Boolean(preview.pc);
  return document.body.dataset.tab === "live" || v.closest("#camera_preview") !== null && document.body.dataset.tab === "settings";
}

// Pictures decoded so far, as the connection counts them. The player's own numbers are no use: its
// clock runs on when the picture is frozen, and Firefox counts no frames for a live connection.
async function countFrames() {
  const pc = preview.pc;
  try {
    for (const r of (await pc.getStats()).values()) {
      if (r.type === "inbound-rtp" && r.kind === "video" && preview.pc === pc) preview.frames = r.framesDecoded || 0;
    }
  } catch (e) { /* closed meanwhile */ }
}

function previewSay(text) {
  $("preview_note").textContent = text || "";
  $("preview_note").hidden = !text;
}

function previewStop() {
  if (preview.pc) {
    preview.pc.onconnectionstatechange = preview.pc.ontrack = null;
    preview.pc.close();
  }
  preview.pc = null;
  $("preview_video").srcObject = null;
  $("preview_video").controls = false;                       // nothing to play or unmute
}

function previewRetry(text, wait) {
  previewStop();
  preview.fails += 1;
  preview.nextTry = Date.now() + (wait || Math.min(2000 * preview.fails, 10000));
  previewSay(text);
}

async function previewStart() {
  if (!window.RTCPeerConnection) { previewSay("This browser can't show the preview."); return; }
  const v = $("preview_video"), pc = new RTCPeerConnection(), media = new MediaStream();
  preview.pc = pc;
  preview.busy = true;
  preview.frames = 0;
  v.controls = true;                                         // a phone may need a tap on play
  previewSay("Connecting…");
  pc.addTransceiver("video", {direction: "recvonly"});
  pc.addTransceiver("audio", {direction: "recvonly"});
  pc.ontrack = (e) => {
    media.addTrack(e.track);
    if (v.srcObject !== media) v.srcObject = media;
    // Browsers may refuse to start with sound on by itself: then start without.
    v.play().catch(() => { v.muted = true; v.play().catch(() => {}); });
  };
  pc.onconnectionstatechange = () => {
    if (preview.pc === pc && ["failed", "closed"].includes(pc.connectionState)) previewRetry("Reconnecting…");
  };
  try {
    const offer = await pc.createOffer();
    // Ask for stereo: browsers otherwise mix the sound down to mono.
    offer.sdp = offer.sdp.replace(/(a=fmtp:\d+ minptime=10;useinbandfec=1)/, "$1;stereo=1");
    await pc.setLocalDescription(offer);
    const r = await fetch("/api/preview", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({sdp: offer.sdp})});
    const d = await r.json().catch(() => ({}));
    if (preview.pc !== pc) return;                         // stopped meanwhile
    if (!d.ok) { previewRetry(d.error || "No picture yet. Trying again.", r.status === 415 ? 60000 : 0); return; }
    await pc.setRemoteDescription({type: "answer", sdp: d.sdp});
    previewSay("Starting the preview. This takes a few seconds.");
    preview.moved = false;
    preview.seen = 0;
    preview.seenAt = Date.now();
  } catch (e) {
    if (preview.pc === pc) previewRetry("No picture yet. Trying again.");
  } finally {
    preview.busy = false;
  }
}

// Called with every status, and when the tab or the page's visibility changes.
function previewTick() {
  const s = window.lastStatus, v = $("preview_video"), now = Date.now();
  if (!v || !s) return;
  if (!previewWanted(s)) {
    preview.seenAt = now;
    if (killBusy) return;
    if (s.camera_status !== "streaming") {
      if (preview.pc && !preview.busy) previewStop();
      previewSay(s.stream_off ? "The stream is stopped. It stays off until you press Start stream or the box restarts."
        : s.camera_label || "No picture");
      preview.fails = preview.nextTry = 0;
    } else if (preview.pc && !preview.busy) {              // a moment's grace: tabs are flipped back and forth
      preview.unwantedSince = preview.unwantedSince || now;
      if (now - preview.unwantedSince > 10000) { previewStop(); previewSay("Paused"); }
    }
    return;
  }
  preview.unwantedSince = 0;
  if (!preview.pc) { if (!preview.busy && now >= preview.nextTry) previewStart(); return; }
  if (preview.busy) return;
  countFrames();                                           // for the next look, a second from now
  const frames = preview.frames;
  if (frames < preview.seen) preview.seen = frames;        // a new connection counts from zero
  if (frames > preview.seen) {                             // the picture moves
    preview.seen = frames;
    preview.seenAt = now;
    preview.fails = 0;
    preview.moved = true;
    previewSay("");
  } else if (v.paused || document.hidden) preview.seenAt = now;   // paused by hand, or nothing is drawn: leave it
  else if (now - preview.seenAt > (preview.moved ? 4000 : 15000)) previewRetry("Reconnecting…");
}
document.addEventListener("visibilitychange", previewTick);
const previewTimer = setInterval(previewTick, 1000);
