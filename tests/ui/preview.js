// Browser check: the live preview plays the real stream right on the page, with only the page's login.
// Run from the repository root: node tests/ui/preview.js (needs scripts/fetch-mediamtx.sh once).
// "node tests/ui/preview.js hevc" checks what a browser that can't play HEVC is told.
const { chromium, devices } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');
const codec = process.argv[2] || 'h264';
const PORT = 8089, URL = `http://127.0.0.1:${PORT}/`;
let failed = 0;
const check = (name, ok, extra = '') => { console.log(`${ok ? 'ok' : 'FAIL'} ${name}${extra ? ': ' + extra : ''}`); if (!ok) failed++; };
const LOGIN = {username: 'x', password: 'page-pw'};
const state = (p) => p.evaluate(() => { const v = document.querySelector('#preview_video'), n = document.querySelector('#preview_note');
  return {t: v.getVideoPlaybackQuality().totalVideoFrames, w: v.videoWidth, note: n.hidden ? '' : n.textContent, muted: v.muted,
    kinds: v.srcObject ? v.srcObject.getTracks().map((t) => t.kind).sort().join(' ') : ''}; });
// Seconds until the picture moves, or null.
async function plays(p, limit = 30) {
  const from = Date.now();
  while (Date.now() - from < limit * 1000) {
    const a = await state(p); await p.waitForTimeout(400); const b = await state(p);
    if (b.w && b.t > a.t && !b.note) return Math.round((Date.now() - from) / 100) / 10;
  }
  return null;
}

async function open(b, options) {
  const p = await (await b.newContext({httpCredentials: LOGIN, ...options})).newPage();
  p.problems = []; p.asked = [];
  p.on('console', (m) => { if (m.type() === 'error') p.problems.push(m.text().slice(0, 160)); });
  p.on('pageerror', (e) => p.problems.push(String(e).slice(0, 160)));
  p.on('request', (r) => p.asked.push(r.url()));
  await p.goto(URL + '#live');
  return p;
}

async function desktop(b, server) {
  const p = await open(b, {viewport: {width: 1280, height: 900}});
  const first = await plays(p);
  const s = await state(p);
  check('the picture plays on the page with only the page login', first !== null, `after ${first} s, ${s.w} wide, "${s.note}"`);
  check('it comes with sound, muted at first', s.kinds === 'audio video' && s.muted, s.kinds);
  await p.click('#preview_video').catch(() => {});                    // a click may pause: play again
  await p.evaluate(() => { const v = document.querySelector('#preview_video'); v.muted = false; return v.play(); });
  await p.waitForTimeout(2000);
  const heard = await p.evaluate(async () => { const x = [...(await preview.pc.getStats()).values()].find((r) => r.type === 'inbound-rtp' && r.kind === 'audio');
    return x ? {level: x.audioLevel, samples: x.totalSamplesReceived} : null; });
  check('the sound arrives', Boolean(heard) && heard.level > 0.01, JSON.stringify(heard));
  await p.evaluate(() => { document.querySelector('#preview_video').muted = true; });
  check('the browser asks nothing but this page', p.asked.every((u) => u.startsWith(URL)));
  check('the stream password is nowhere on the page', !(await p.content()).includes('Stream-pw'));

  await p.evaluate(() => { window.before = preview.pc; });
  const from = Date.now();
  server.kill('SIGUSR1');                                             // the stream server restarts, like on a settings change
  await p.waitForFunction(() => preview.pc && preview.pc !== window.before, null, {timeout: 30000}).catch(() => {});
  const noticed = ((Date.now() - from) / 1000).toFixed(1);
  const back = await p.evaluate(() => preview.pc !== window.before) && await plays(p, 40);
  check('it comes back by itself after the stream restarts', Boolean(back), `noticed after ${noticed} s, back after ${((Date.now() - from) / 1000).toFixed(1)} s`);

  await p.click('#tab-recordings'); await p.waitForTimeout(3000);
  check('a quick look at another tab keeps it connected', await p.evaluate(() => Boolean(preview.pc)));
  await p.waitForTimeout(10500);
  check('it pauses on other tabs', await p.evaluate(() => !preview.pc));
  await p.click('#tab-live');
  let early = false;                                                  // the note must stay until there is a picture
  for (let i = 0; i < 40; i++) {
    const s2 = await state(p);
    if (!s2.note && !s2.t) early = true;
    if (!s2.note) break;
    await p.waitForTimeout(100);
  }
  const again = await plays(p);
  check('and starts again on the Live tab', again !== null && !early, `after ${again} s${early ? ', but the note went away before the picture came' : ''}`);
  check('no browser errors', !p.problems.filter((t) => !t.includes('503')).length, p.problems.join(' | '));
}

async function phone(b) {
  const p = await open(b, {...devices['iPhone 15'], defaultBrowserType: undefined, viewport: {width: 393, height: 659}});
  const first = await plays(p);
  check('phone: the picture plays with only the page login', first !== null, `after ${first} s`);
  const fits = await p.evaluate(() => ({page: document.scrollingElement.scrollHeight, screen: innerHeight,
    video: document.querySelector('#preview_video').getBoundingClientRect().toJSON()}));
  check('phone: no scrolling', fits.page <= fits.screen, `${fits.page} of ${fits.screen}`);
  check('phone: the picture is as wide as the screen allows', fits.video.width > 330 && Math.abs(fits.video.width / fits.video.height - 16 / 9) < 0.03,
    `${Math.round(fits.video.width)}x${Math.round(fits.video.height)}`);
  if (process.env.SHOT) await p.screenshot({path: process.env.SHOT + '-phone.png'});
}

async function camera_off(b) {
  const p = await (await b.newContext({httpCredentials: LOGIN})).newPage();
  await p.route('**/api/status', async (r) => { const a = await r.fetch(); const s = await a.json();
    await r.fulfill({response: a, json: {...s, camera_status: 'no_camera', camera_label: 'No camera connected'}}); });
  let asked = 0; p.on('request', (r) => { if (r.url().endsWith('/api/preview')) asked++; });
  await p.goto(URL + '#live'); await p.waitForTimeout(4000);
  check('without a camera it says so and does not keep trying', (await state(p)).note === 'No camera connected' && asked === 0, (await state(p)).note);
}

(async () => {
  const server = spawn('python3', [path.join(__dirname, 'preview_server.py'), String(PORT), codec], {stdio: 'ignore'});
  await new Promise((r) => setTimeout(r, 5000));
  const b = await chromium.launch({args: ['--autoplay-policy=no-user-gesture-required']});
  try {
    if (codec === 'hevc') {
      const p = await open(b, {}); await p.waitForTimeout(6000);
      const s = await state(p);
      check('HEVC: the page says why there is no picture', s.note.includes("can't show HEVC video") && s.note.includes('H.264'), s.note);
    } else {
      const d = desktop(b, server);
      await new Promise((r) => setTimeout(r, 200));
      await Promise.all([d, camera_off(b)]);
      await phone(b);
      if (process.env.SHOT) { const p = await open(b, {viewport: {width: 1280, height: 860}}); await plays(p); await p.screenshot({path: process.env.SHOT + '-desktop.png'}); }
    }
  } catch (e) {
    check('the check ran', false, String(e).slice(0, 300));
  } finally {
    await b.close(); server.kill('SIGTERM');
  }
  process.exit(failed ? 1 : 0);
})();
