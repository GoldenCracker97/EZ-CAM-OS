"use strict";
const $ = (id) => document.getElementById(id);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let ctx;

function beep() {
  const o = ctx.createOscillator(), g = ctx.createGain();
  o.frequency.value = 1000; g.gain.value = 0.9;
  o.connect(g).connect(ctx.destination);
  o.start(); o.stop(ctx.currentTime + 0.05);
}

// Phones lock their screen after 30 seconds without a touch, which would end the flashes early.
async function stayOn() {
  try { return await navigator.wakeLock.request("screen"); } catch (e) { return null; }
}

async function flashes(seconds) {
  for (let i = 0; i < seconds; i++) {
    $("flash").classList.add("on"); beep();
    await sleep(100);
    $("flash").classList.remove("on");
    await sleep(900);
  }
}

$("start").addEventListener("click", async () => {
  $("start").disabled = true;
  ctx = ctx || new (window.AudioContext || window.webkitAudioContext)();
  const sound = ctx.resume();                 // first of all: a phone allows sound only right after the tap
  const awake = await stayOn();
  try { await sound; await test(); } catch (e) {
    $("result").textContent = "Lost contact with the box. Check this phone's WiFi and try again.";
  } finally {
    $("panel").style.visibility = "visible";
    $("start").disabled = false;
    if (awake) awake.release().catch(() => {});
  }
});

async function test() {
  $("result").textContent = "";
  $("apply").hidden = true;
  const r = await fetch("/api/sync/start", {method: "POST"});
  if (!r.ok) { $("result").textContent = (await r.json()).error || "Could not start."; return; }
  $("panel").style.visibility = "hidden";
  await flashes(30);                          // the box records 30 s, then measures
  $("panel").style.visibility = "visible";
  $("result").textContent = "Working it out…";
  for (let i = 0; i < 180; i++) {            // measuring takes seconds on the graphics chip, longer on the processor
    const s = await (await fetch("/api/sync")).json();
    if (s.state === "done") {
      $("result").textContent = s.offset_ms < 0
        ? `The sound is ${-s.offset_ms} ms ahead of the picture. Suggested sound delay: ${s.suggested_ms} ms (now ${s.current_ms} ms).`
        : `The sound is ${s.offset_ms} ms behind the picture. ` + (s.suggested_ms < s.current_ms
          ? `Suggested sound delay: ${s.suggested_ms} ms (now ${s.current_ms} ms).`
          : "The box can only hold sound back, so nothing to change here.");
      $("apply").hidden = s.suggested_ms === s.current_ms;
      return;
    }
    if (s.state === "failed") { $("result").textContent = s.error; return; }
    await sleep(1000);
  }
  $("result").textContent = "No result. Try again.";
}

$("apply").addEventListener("click", async () => {
  const post = (body) => fetch("/api/sync/apply", {method: "POST", headers: {"Content-Type": "application/json"},
                                                   body: JSON.stringify(body)});
  let d;
  try {
    const r = await post({});
    d = await r.json();
    if (r.status === 409 && d.confirm) {        // you're live: the box asks first
      if (!confirm(`You're live. This will ${d.confirm}. Continue?`)) { $("result").textContent = "Not changed."; return; }
      d = await (await post({confirm_live: true})).json();
    }
  } catch (e) { $("result").textContent = "Lost contact with the box. Try again."; return; }
  $("result").textContent = d.ok ? "Sound delay saved for this camera. Run the test again to check." : (d.error || "Not saved.");
  $("apply").hidden = true;
});
