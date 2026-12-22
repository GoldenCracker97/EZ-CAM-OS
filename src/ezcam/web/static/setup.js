"use strict";
document.getElementById("setup").addEventListener("submit", async (e) => {
  e.preventDefault();
  const f = new FormData(e.target);
  const out = document.getElementById("setup_result");
  const done = "Saved. The box is restarting; reconnect your phone to your normal WiFi and open the status page in a minute.";
  try {
    const r = await fetch("/api/setup-wifi", {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({wifi_ssid: f.get("wifi_ssid"), wifi_password: f.get("wifi_password")})});
    const data = await r.json();
    out.textContent = data.ok ? done : (data.error || "Something went wrong.");
  } catch (err) {
    out.textContent = "The hotspot dropped before the box could answer. If the box is restarting, your details were saved; otherwise rejoin EZCam-Setup and try again.";
  }
});
