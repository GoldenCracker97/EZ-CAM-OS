"use strict";
const $ = (id) => document.getElementById(id);
let settingsLoaded = false;

function fmtUptime(s) {
  s = Math.floor(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h} h ${m} min` : `${m} min ${s % 60} s`;
}

async function refresh() {
  try {
    const s = await (await fetch("/api/status")).json();
    const live = $("live");
    live.textContent = s.camera_label;
    live.className = "pill " + (s.camera_status === "streaming" ? "pill-on" : "pill-off");
    $("stream_url").textContent = s.stream_url;
    $("camera").textContent = (s.camera_name || "None") + (s.camera_fallback_note ? ` (${s.camera_fallback_note})` : "");
    $("resolution").textContent = s.resolution || "–";
    $("audio").textContent = s.audio_label + (s.audio_fallback_note ? ` (${s.audio_fallback_note})` : "");
    $("encoder").textContent = s.encoder_label;
    $("bitrate").textContent = s.bitrate_mbps == null ? "–" : `${s.bitrate_mbps} Mbps`;
    $("streamlabs").textContent = s.streamlabs_connected ? "Connected" : "Not connected";
    $("wifi").textContent = s.wifi ? `${s.wifi.ssid} (${s.wifi.signal}%)` : "Not on WiFi";
    const src = s.config_source || {};
    $("source").textContent = src.source === "usb" ? `USB stick / SD card${src.stick_label ? " (" + src.stick_label + ")" : ""}`
      : src.source === "saved" ? "Saved on the box" : "Not set up yet";
    $("uptime").textContent = fmtUptime(s.uptime_s);
    const w = $("warnings");
    w.replaceChildren(...(s.warnings || []).map((t) => Object.assign(document.createElement("li"), {textContent: t})));
    const notes = s.security_notes || [];
    $("security").replaceChildren(...notes.map((t) => Object.assign(document.createElement("li"), {textContent: t})));
    $("security_ok").hidden = notes.length > 0;
    if (!settingsLoaded && s.settings) {
      // Prefill from the saved settings, not from whatever network the radio is on right now.
      const form = $("settings"), sel = $("camera_select");
      form.hostname.value = s.settings.hostname;
      form.wifi_ssid.value = s.settings.wifi_ssid;
      form.video_bitrate_mbps.value = s.settings.video_bitrate_mbps;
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
  const sel = $("camera_select");
  sel.replaceChildren(...cams.map((c) => {
    const o = document.createElement("option");
    o.value = c.name;
    o.textContent = c.kind === "auto" ? "Automatic (Cam Link first)" : `${c.name} (${c.kind === "camlink" ? "Cam Link" : "webcam"})`;
    return o;
  }));
}

const MIC_LABELS = {"webcam-mic": " (webcam)", "camera-audio": " (camera's HDMI audio)", "usb-mic": ""};

async function loadMics() {
  const mics = await (await fetch("/api/mics")).json();
  $("mic_select").replaceChildren(...mics.map((m) => {
    const o = document.createElement("option");
    o.value = m.name;
    o.textContent = m.kind === "auto" ? "Automatic (USB mic first)"
      : m.kind === "none" ? "No microphone (silent)" : m.name + (MIC_LABELS[m.kind] || "");
    return o;
  }));
}

async function post(values) {
  const r = await fetch("/api/settings", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(values)});
  const data = await r.json();
  const msgs = [data.ok ? "Saved." : (data.error || "Not saved.")];
  if (data.stick_message) msgs.push(data.stick_message);
  if (data.warnings && data.warnings.length) msgs.push(...data.warnings);
  $("save_result").textContent = msgs.join(" ");
}

$("copy").addEventListener("click", async () => {
  const text = $("stream_url").textContent;
  try { await navigator.clipboard.writeText(text); } catch (e) {
    const r = document.createRange(); r.selectNode($("stream_url"));
    getSelection().removeAllRanges(); getSelection().addRange(r); document.execCommand("copy");
  }
  $("copy").textContent = "Copied";
  setTimeout(() => ($("copy").textContent = "Copy"), 1500);
});

$("camera_select").addEventListener("change", (e) => post({camera: e.target.value}));
$("mic_select").addEventListener("change", (e) => post({mic: e.target.value}));

$("settings").addEventListener("submit", (e) => {
  e.preventDefault();
  const f = e.target, values = {};
  if (f.wifi_ssid.value) values.wifi_ssid = f.wifi_ssid.value;
  if (f.wifi_password.value) values.wifi_password = f.wifi_password.value;
  if (f.video_bitrate_mbps.value) values.video_bitrate_mbps = f.video_bitrate_mbps.value;
  if (f.hostname.value) values.hostname = f.hostname.value;
  post(values);
  f.wifi_password.value = "";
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

$("logs_box").addEventListener("toggle", async (e) => {
  if (e.target.open) $("logs").textContent = await (await fetch("/api/logs")).text();
});

Promise.all([loadCameras().catch(() => {}), loadMics().catch(() => {})]).then(refresh);
setInterval(refresh, 2000);
