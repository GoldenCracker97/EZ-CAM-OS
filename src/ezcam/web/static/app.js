"use strict";
const $ = (id) => document.getElementById(id);
let settingsLoaded = false;
let loadedSettings = null;
let lastDevices = null;      // the device names from the last status, to notice plugging   // what the box had saved when the form was filled in

// ---------- tabs ----------
const TABS = ["live", "settings", "system"];

function showTab(name, remember = true) {
  if (!TABS.includes(name)) name = TABS[0];
  for (const t of TABS) {
    $("tab-" + t).setAttribute("aria-selected", String(t === name));
    $("tab-" + t).tabIndex = t === name ? 0 : -1;
    $("panel-" + t).hidden = t !== name;
  }
  // Keep the tab across the reloads that follow some saves; replaceState adds no history entry.
  if (remember) history.replaceState(null, "", "#" + name);
}

for (const t of TABS) $("tab-" + t).addEventListener("click", () => showTab(t));
document.querySelector(".tabs").addEventListener("keydown", (e) => {
  const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
  if (!step) return;
  const now = TABS.findIndex((t) => $("tab-" + t).getAttribute("aria-selected") === "true");
  const next = TABS[(now + step + TABS.length) % TABS.length];
  showTab(next);
  $("tab-" + next).focus();
});
showTab(location.hash.slice(1), false);

function fmtUptime(s) {
  s = Math.floor(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h} h ${m} min` : `${m} min ${s % 60} s`;
}

async function refresh() {
  try {
    const s = await (await fetch("/api/status")).json();
    const devices = JSON.stringify(s.devices || {});
    if (lastDevices !== null && devices !== lastDevices) {      // a camera or mic was plugged in or out
      loadCameras().catch(() => {});
      loadMics().catch(() => {});
    }
    lastDevices = devices;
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
    if (s.version) $("header_version").textContent = s.version;   // stays right if the page is open across an update
    $("encoder").textContent = s.encoder_label;
    if (s.settings) {
      $("brb_card").hidden = !s.settings.brb_enabled;
      brbOn = s.settings.brb_on;
      $("brb_toggle").textContent = brbOn ? "Back to the camera" : "Show the Be Right Back card";
      $("brb_toggle").classList.toggle("on", brbOn);
      $("twitch_card").hidden = s.settings.twitch_mode === "off";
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
    $("tab-settings").classList.toggle("attn", notes.length > 0);      // a dot: something is still open
    if (!settingsLoaded && s.settings) {
      // Prefill from the saved settings, not from whatever network the radio is on right now.
      const form = $("settings"), sel = $("camera_select");
      form.hostname.value = s.settings.hostname;
      form.wifi_ssid.value = s.settings.wifi_ssid;
      form.video_bitrate_mbps.value = s.settings.video_bitrate_mbps;
      form.audio_delay_ms.value = s.settings.audio_delay_ms;
      form.video_codec.value = s.settings.video_codec;
      form.srt_latency_ms.value = s.settings.srt_latency_ms;
      form.protocol.value = s.settings.protocol;
      if (s.settings.pip_camera && ![...form.pip_camera.options].some((o) => o.value === s.settings.pip_camera)) {
        form.pip_camera.add(new Option(s.settings.pip_camera + " (not connected)", s.settings.pip_camera));
      }
      form.pip_camera.value = s.settings.pip_camera;
      form.pip_corner.value = s.settings.pip_corner;
      form.pip_size_pct.value = s.settings.pip_size_pct;
      form.logo_enabled.checked = s.settings.logo_enabled;
      form.logo_corner.value = s.settings.logo_corner;
      form.logo_size_pct.value = s.settings.logo_size_pct;
      form.brb_enabled.checked = s.settings.brb_enabled;
      $("logo_note").textContent = s.settings.logo_uploaded ? "A logo is uploaded." : "No logo yet.";
      $("brb_note").textContent = s.settings.brb_uploaded ? "Your own card is uploaded." : "Using the plain card.";
      form.twitch_mode.value = s.settings.twitch_mode;
      form.twitch_server.value = s.settings.twitch_server;
      form.twitch_bitrate_mbps.value = s.settings.twitch_bitrate_mbps;
      form.twitch_backup_minutes.value = s.settings.twitch_backup_minutes;
      if (!micLoaded) { showMic(s.settings.mic_muted, s.settings.mic_gain_db); micLoaded = true; }
      form.recording.checked = s.settings.recording;
      form.recording_mode.value = s.settings.recording_mode;
      form.recording_keep_hours.value = s.settings.recording_keep_hours;
      form.recording_file_minutes.value = s.settings.recording_file_minutes;
      form.recording_max_gb.value = s.settings.recording_max_gb;
      form.wifi_country.value = s.settings.wifi_country;
      form.wifi_band.value = s.settings.wifi_band;
      if (![...form.framerate.options].some((o) => o.value === s.settings.framerate)) {
        form.framerate.add(new Option(s.settings.framerate, s.settings.framerate));
      }
      form.framerate.value = s.settings.framerate;
      form.stream_encryption.checked = s.settings.stream_encryption;
      loadedSettings = s.settings;
      $("web_password_state").textContent = s.settings.web_password_set ? "(set)" : "(none: anyone on your network can open this page)";
      $("stream_password_state").textContent = s.settings.stream_password_set ? "(set)" : "(none: anyone on your network can watch)";
      $("hotspot_password_state").textContent = s.settings.hotspot_password_default ? "(still the default, ezcamsetup)" : "(changed)";
      form.remove_web_password.disabled = !s.settings.web_password_set;
      form.remove_stream_password.disabled = !s.settings.stream_password_set;
      if (![...sel.options].some((o) => o.value === s.settings.camera)) {
        sel.add(new Option(`${s.settings.camera} (not connected)`, s.settings.camera));
      }
      sel.value = s.settings.camera;
      const mic = $("mic_select");
      if (![...mic.options].some((o) => o.value === s.settings.mic)) {
        mic.add(new Option(`${s.settings.mic} (not connected)`, s.settings.mic));
      }
      mic.value = s.settings.mic;
      settingsLoaded = true;
    }
  } catch (e) {
    $("live").textContent = "Can't reach the box";
    $("live").className = "pill pill-off";
  }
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
function keepChoice(sel, value) {
  if (!value) return;
  if (![...sel.options].some((o) => o.value === value)) sel.add(new Option(`${value} (not connected)`, value));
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

async function post(values) {
  const r = await fetch("/api/settings", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(values)});
  const data = await r.json();
  const msgs = [data.ok ? "Saved." : (data.error || "Not saved.")];
  if (data.stick_message) msgs.push(data.stick_message);
  if (data.warnings && data.warnings.length) msgs.push(...data.warnings);
  $("save_result").textContent = msgs.join(" ");
  return data;
}

function copyButton(button, source) {
  $(button).addEventListener("click", async () => {
    const text = $(source).textContent;
    try { await navigator.clipboard.writeText(text); } catch (e) {
      const r = document.createRange(); r.selectNode($(source));
      getSelection().removeAllRanges(); getSelection().addRange(r); document.execCommand("copy");
    }
    $(button).textContent = "Copied";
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
loadReport();
setInterval(loadReport, 60000);

function gb(bytes) { return (bytes / 1e9).toFixed(bytes < 10e9 ? 1 : 0) + " GB"; }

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
    $("storage_text").textContent = d.total
      ? `Recordings ${gb(d.recordings)}, other ${gb(d.used - d.recordings)}, free ${gb(d.free)} of ${gb(d.total)}`
      : "The data partition is not available, so nothing is recorded.";
    const rows = r.files.map((f) => {
      const tr = document.createElement("tr");
      const link = Object.assign(document.createElement("a"), {href: "/recordings/" + f.name, textContent: "Download"});
      [f.start + (f.current ? " (recording now)" : ""), gb(f.size)].forEach((t) =>
        tr.appendChild(Object.assign(document.createElement("td"), {textContent: t})));
      tr.appendChild(document.createElement("td")).appendChild(link);
      return tr;
    });
    if (!rows.length) {
      const tr = document.createElement("tr");
      tr.appendChild(Object.assign(document.createElement("td"), {colSpan: 3, textContent: "No recordings yet."}));
      rows.push(tr);
    }
    $("recordings").tBodies[0].replaceChildren(...rows);
  } catch (e) {
    $("storage_text").textContent = "Could not be loaded.";
  }
}
loadRecordings();
setInterval(loadRecordings, 30000);

$("camera_select").addEventListener("change", (e) => post({camera: e.target.value}));
$("mic_select").addEventListener("change", (e) => post({mic: e.target.value}));

$("settings").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = e.target, values = {}, was = loadedSettings;
  if (!was) {                    // never send the form's blank defaults over the saved settings
    $("save_result").textContent = "The current settings haven't loaded yet. Try again in a moment.";
    return;
  }
  // Only what was changed on this page is sent, so nothing else is touched.
  for (const name of ["wifi_ssid", "hostname", "wifi_country", "wifi_band", "video_bitrate_mbps", "audio_delay_ms", "video_codec",
                      "srt_latency_ms", "protocol", "recording_mode", "recording_keep_hours",
                      "recording_file_minutes", "recording_max_gb", "twitch_mode", "twitch_server",
                      "twitch_bitrate_mbps", "twitch_backup_minutes", "pip_camera", "pip_corner", "pip_size_pct",
                      "logo_corner", "logo_size_pct", "framerate",
                      "theme"]) {
    if (f[name].value && f[name].value !== String(was[name])) values[name] = f[name].value;
  }
  if (f.stream_encryption.checked !== was.stream_encryption) values.stream_encryption = f.stream_encryption.checked;
  if (f.recording.checked !== was.recording) values.recording = f.recording.checked;
  if (f.logo_enabled.checked !== was.logo_enabled) values.logo_enabled = f.logo_enabled.checked;
  if (f.brb_enabled.checked !== was.brb_enabled) values.brb_enabled = f.brb_enabled.checked;
  if (f.pip_camera.value !== was.pip_camera) values.pip_camera = f.pip_camera.value;      // empty: none
  // Password boxes: empty means "leave as it is"; the tick boxes remove a password.
  if (f.wifi_password.value) values.wifi_password = f.wifi_password.value;
  if (f.setup_hotspot_password.value) values.setup_hotspot_password = f.setup_hotspot_password.value;
  if (f.remove_web_password.checked) values.web_password = "";
  else if (f.web_password.value) values.web_password = f.web_password.value;
  if (f.remove_twitch_key.checked) values.twitch_stream_key = "";
  else if (f.twitch_stream_key.value) values.twitch_stream_key = f.twitch_stream_key.value;
  if (f.remove_stream_password.checked) values.stream_password = "";
  else if (f.stream_password.value) values.stream_password = f.stream_password.value;
  if (!Object.keys(values).length) {
    $("save_result").textContent = "Nothing was changed.";
    return;
  }
  const protection = "web_password" in values || "stream_password" in values || "stream_encryption" in values;
  post(values).then((data) => {
    if (!data.ok) return;
    for (const name of ["wifi_password", "web_password", "stream_password", "setup_hotspot_password", "twitch_stream_key"]) f[name].value = "";
    f.remove_web_password.checked = f.remove_stream_password.checked = false;
    // The stream address, the preview and the login all follow these: load the page afresh.
    if (protection) setTimeout(() => location.reload(), 1500);
    else { settingsLoaded = false; refresh(); }
  }).catch(() => { $("save_result").textContent = "Could not reach the box."; });
});

// Try a theme straight away; it is only kept once Save is pressed.
$("settings").theme.addEventListener("change", (e) => { document.documentElement.dataset.theme = e.target.value; });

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
setInterval(refresh, 2000);
refreshUpdate();
setInterval(refreshUpdate, 5000);


// ---------- Microphone: level meter, mute and gain (live, no restart) ----------
let micMuted = false, micLoaded = false;

async function saveMic(values) {
  const r = await fetch("/api/settings", {method: "POST", headers: {"Content-Type": "application/json"},
                                          body: JSON.stringify(values)});
  return (await r.json()).ok;
}

function showMic(muted, gain) {
  micMuted = muted;
  $("mic_mute").textContent = muted ? "Unmute" : "Mute";
  $("mic_mute").classList.toggle("on", muted);
  $("mic_gain").value = gain;
  $("mic_gain_text").textContent = (gain > 0 ? "+" : "") + gain + " dB";
}

$("mic_mute").addEventListener("click", async () => {
  const want = !micMuted;
  if (await saveMic({mic_muted: want})) showMic(want, Number($("mic_gain").value));
});
$("mic_gain").addEventListener("input", () => {
  const g = Number($("mic_gain").value);
  $("mic_gain_text").textContent = (g > 0 ? "+" : "") + g + " dB";
});
$("mic_gain").addEventListener("change", () => saveMic({mic_gain_db: String($("mic_gain").value)}));

function pct(db) { return db == null ? 0 : Math.max(0, Math.min(100, (db + 60) * 100 / 60)); }

async function pollMic() {
  if (!$("panel-live").hidden) {
    try {
      const a = await (await fetch("/api/audio")).json();
      $("mic_meter").querySelector(".meter-level").style.width = pct(a.rms_db) + "%";
      $("mic_meter").querySelector(".meter-peak").style.left = pct(a.peak_db) + "%";
      $("mic_meter").classList.toggle("hot", a.peak_db != null && a.peak_db > -3);
      $("mic_level").textContent = micMuted ? "Muted" : a.peak_db == null ? "No sound"
        : `Peak ${a.peak_db} dB` + (a.peak_db > -3 ? " (too loud: lower the gain)" : "");
    } catch (e) { /* the next poll tries again */ }
  }
  setTimeout(pollMic, 250);
}
pollMic();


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
      const res = await fetch("/api/camera/controls", {method: "POST", headers: {"Content-Type": "application/json"},
                                                       body: JSON.stringify({name: c.name, value})});
      $("camera_result").textContent = (await res.json()).ok ? "Saved for this camera." : "The camera did not take that.";
      loadCameraControls();                // an automatic mode switch changes which others can be set
    });
    label.appendChild(input);
    return label;
  }));
}
for (const b of document.querySelectorAll("[data-preset]")) {
  b.addEventListener("click", async () => {
    const res = await fetch("/api/camera/preset", {method: "POST", headers: {"Content-Type": "application/json"},
                                                   body: JSON.stringify({preset: b.dataset.preset})});
    $("camera_result").textContent = (await res.json()).ok ? b.textContent + " set." : "Not set.";
    setTimeout(loadCameraControls, 500);
  });
}
$("camera_reset").addEventListener("click", async () => {
  if (!confirm("Put back the camera's own picture settings?")) return;
  await fetch("/api/camera/controls/reset", {method: "POST", headers: {"Content-Type": "application/json"},
                                             body: JSON.stringify({confirm: true})});
  $("camera_result").textContent = "Back to the camera's defaults.";
  loadCameraControls();
});
$("tab-settings").addEventListener("click", loadCameraControls);
loadCameraControls();


// ---------- Twitch from the box ----------
for (const [id, action] of [["twitch_go", "start"], ["twitch_stop", "stop"]]) {
  $(id).addEventListener("click", async () => {
    if (action === "start" && !confirm("Go live on Twitch straight from the box?")) return;
    const r = await fetch("/api/twitch", {method: "POST", headers: {"Content-Type": "application/json"},
                                         body: JSON.stringify({action})});
    const d = await r.json();
    $("twitch_result").textContent = d.ok ? (action === "start" ? "Starting…" : "Stopping…") : d.error;
  });
}


// ---------- Picture extras: uploads and the Be Right Back button ----------
let brbOn = false;
for (const kind of ["logo", "brb"]) {
  $(kind + "_upload").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    const r = await fetch("/api/overlay/" + kind, {method: "POST", headers: {"Content-Type": file.type}, body: file});
    const d = await r.json();
    $(kind + "_note").textContent = d.ok ? "Uploaded. The stream restarts for a moment to show it." : d.error;
    e.target.value = "";
  });
  $(kind + "_remove").addEventListener("click", async () => {
    await fetch("/api/overlay/" + kind, {method: "DELETE"});
    $(kind + "_note").textContent = kind === "logo" ? "Removed." : "Using the plain card.";
  });
}
$("brb_toggle").addEventListener("click", async () => {
  const want = !brbOn;
  const r = await fetch("/api/brb", {method: "POST", headers: {"Content-Type": "application/json"},
                                     body: JSON.stringify({on: want})});
  const d = await r.json();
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
