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

async function flashes(seconds) {
  for (let i = 0; i < seconds; i++) {
    $("flash").classList.add("on"); beep();
    await sleep(100);
    $("flash").classList.remove("on");
    await sleep(900);
  }
}

$("start").addEventListener("click", async () => {
  ctx = ctx || new (window.AudioContext || window.webkitAudioContext)();
  await ctx.resume();                         // a tap is needed before a page may make sound
  $("result").textContent = "";
  $("apply").hidden = true;
  const r = await fetch("/api/sync/start", {method: "POST"});
  if (!r.ok) { $("result").textContent = (await r.json()).error || "Could not start."; return; }
  $("panel").style.visibility = "hidden";
  await flashes(30);                          // the box records 30 s, then measures
  $("panel").style.visibility = "visible";
  $("result").textContent = "Working it out…";
  for (let i = 0; i < 90; i++) {             // measuring the recording takes up to a minute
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
});

$("apply").addEventListener("click", async () => {
  const post = (body) => fetch("/api/sync/apply", {method: "POST", headers: {"Content-Type": "application/json"},
                                                   body: JSON.stringify(body)});
  let r = await post({});
  let d = await r.json();
  if (r.status === 409 && d.confirm) {          // you're live: the box asks first
    if (!confirm(`You're live. This will ${d.confirm}. Continue?`)) { $("result").textContent = "Not changed."; return; }
    d = await (await post({confirm_live: true})).json();
  }
  $("result").textContent = d.ok ? "Sound delay saved for this camera. Run the test again to check." : (d.error || "Not saved.");
  $("apply").hidden = true;
});
