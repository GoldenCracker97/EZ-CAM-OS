// Browser check: the kill switch stops the real stream at once, keeps it off, and starts it again; and the
// recording light. Run from the repository root: node tests/ui/killswitch.js (needs scripts/fetch-mediamtx.sh once).
const { chromium, devices } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');
const PORT = 8088, URL = `http://127.0.0.1:${PORT}/`;
let failed = 0;
const check = (name, ok, extra = '') => { console.log(`${ok ? 'ok' : 'FAIL'} ${name}${extra ? ': ' + extra : ''}`); if (!ok) failed++; };
const text = (p, sel) => p.$eval(sel, (e) => (e.offsetParent || e.getClientRects().length ? e.textContent.trim() : '(hidden)'));
const wait = (p, f, arg, s = 20) => p.waitForFunction(f, arg, {timeout: s * 1000, polling: 100}).then(() => true, () => false);
const NOTE = () => document.querySelector('#preview_note');
const playing = () => document.querySelector('#preview_note').hidden && document.querySelector('#preview_video').videoWidth > 0;
// A viewer like Streamlabs, reading the stream itself: how many seconds until it loses the picture.
const viewer = () => { const v = spawn('ffmpeg', ['-hide_banner', '-loglevel', 'error', '-rtsp_transport', 'tcp', '-i',
  'rtsps://ezcam:Stream-pw%261@127.0.0.1:8322/camera', '-map', '0:v', '-c', 'copy', '-f', 'null', '-'], {stdio: 'ignore'});
  v.gone = new Promise((r) => v.on('exit', () => r(Date.now()))); return v; };
const lost = async (v, from, limit = 6000) => { const t = await Promise.race([v.gone, new Promise((r) => setTimeout(r, limit, null))]);
  v.kill(); return t === null ? null : ((t - from) / 1000).toFixed(1); };

(async () => {
  const server = spawn('python3', [path.join(__dirname, 'preview_server.py'), String(PORT), 'h264'], {stdio: 'ignore'});
  await new Promise((r) => setTimeout(r, 5000));
  const b = await chromium.launch();
  try {
    const login = {httpCredentials: {username: 'x', password: 'page-pw'}};
    const p = await (await b.newContext({...login, viewport: {width: 1280, height: 900}})).newPage();
    const ph = await (await b.newContext({...login, ...devices['iPhone 15'], viewport: {width: 393, height: 659}})).newPage();
    await Promise.all([p.goto(URL + '#live'), ph.goto(URL + '#live')]);
    check('the preview plays before', await wait(p, playing));
    check('the button is ready', await text(p, '#kill') === 'Stop stream' && await text(ph, '#ph_kill') === 'Stop stream');

    check('the recording light is on', await p.isVisible('#rec_badge') && await ph.isVisible('#rec_badge')
      && /^Recording for 0 min$/.test(await text(p, '#rec_text')), await text(p, '#rec_text'));
    let v = viewer(); await p.waitForTimeout(2500);
    await p.click('#tab-system');                                        // it works from any tab
    let from = Date.now();
    await p.click('#kill');
    const s1 = await lost(v, from);
    check('a viewer loses the picture at once', s1 !== null && Number(s1) < 2, `${s1} s`);
    check('the page says it is stopped', await wait(p, () => document.querySelector('#live').textContent === 'Stream stopped', null, 6)
      && await text(p, '#kill') === 'Start stream' && await p.isHidden('#kill_error'));
    await p.click('#tab-live');
    check('the recording light goes out with the stream', await p.isHidden('#rec_badge') && (await p.$eval('#rec_text', (e) => e.textContent)).startsWith('Not recording'),
      await p.$eval('#rec_text', (e) => e.textContent));
    check('the preview says how to start it again', (await p.$eval('#preview_note', (e) => e.textContent)).includes('until you press Start stream'));
    check('the phone shows it too', await wait(ph, () => document.querySelector('#ph_kill').textContent === 'Start stream', null, 8));
    await p.hover('.killbox .warn'); await p.waitForTimeout(300);
    const bubble = await p.$eval('#warn-kill', (e) => { const r = e.getBoundingClientRect(); return {l: r.left, r: r.right, t: r.top, w: innerWidth, shown: getComputedStyle(e).visibility + getComputedStyle(e).display}; });
    check('the ⚠ bubble fits on the screen', bubble.l >= 0 && bubble.r <= bubble.w && bubble.t >= 0 && !/hidden|none/.test(bubble.shown), JSON.stringify(bubble));
    if (process.env.SHOT) { await p.screenshot({path: process.env.SHOT + '-off-desktop.png'}); await ph.screenshot({path: process.env.SHOT + '-off-phone.png'}); }

    v = viewer(); from = Date.now();
    await lost(v, from, 7000);
    const api = await p.evaluate(async () => (await (await fetch('/api/status')).json()));
    check('it stays off', api.stream_off && api.camera_status === 'off', api.camera_label);

    from = Date.now();
    await ph.tap('#ph_kill');
    check('pressing it on the phone starts the stream again', await wait(ph, () => document.querySelector('#live').textContent === 'Streaming', null, 15),
      `${((Date.now() - from) / 1000).toFixed(1)} s`);
    check('and the preview comes back by itself', await wait(p, playing, null, 30), `${((Date.now() - from) / 1000).toFixed(1)} s`);

    server.kill('SIGUSR2');                                              // the root helper is broken: it must still work
    v = viewer(); await p.waitForTimeout(2500);
    from = Date.now();
    await p.click('#kill');
    const s2 = await lost(v, from);
    check('it works without the root helper', s2 !== null && Number(s2) < 2, `${s2} s`);
    await p.waitForTimeout(3500);
    check('and stays off', await text(p, '#live') === 'Stream stopped');

    await p.route('**/api/stream', (r) => r.abort());                    // the network is gone when it is pressed
    await p.route('**/api/status', async (r) => { const a = await r.fetch(); const j = await a.json();
      await r.fulfill({response: a, json: {...j, stream_off: false, camera_status: 'streaming', camera_label: 'Streaming'}}); });
    await wait(p, () => document.querySelector('#kill').textContent === 'Stop stream');
    await p.click('#kill'); await p.waitForTimeout(800);
    check('no answer is never shown as stopped', (await text(p, '#kill_error')).includes('may still be running') && await text(p, '#live') === 'Streaming');
    if (process.env.SHOT) await p.screenshot({path: process.env.SHOT + '-error.png'});
  } catch (e) {
    check('the check ran', false, String(e).slice(0, 300));
  } finally {
    await b.close(); server.kill('SIGTERM');
  }
  process.exit(failed ? 1 : 0);
})();
