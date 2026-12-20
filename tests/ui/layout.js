// Layout check: every phone screen fits an iPhone 16 without scrolling; the desktop page fills wide screens.
// Run from the repository root: node tests/ui/layout.js [screenshot-folder] (needs Playwright and python3).
const { chromium, devices } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');

const PORT = 8093, URL = `http://127.0.0.1:${PORT}/`, SHOTS = process.argv[2];
const TABS = {live: ['status', 'address', 'mic', 'brb', 'twitch-live', 'health'], camera: ['devices', 'video', 'picture', 'extras'],
              recordings: ['storage', 'recording'], system: ['update', 'wifi', 'protection', 'box', 'twitch', 'restart', 'stability', 'logs']};
let failed = false;
function check(name, ok, detail = '') { console.log(`${ok ? 'fits' : 'FAIL'} ${name}${ok ? '' : ' ' + detail}`); if (!ok) failed = true; }

// Real-length sample content: 12 recordings, three warnings, Twitch and the extras on.
async function sampleRoutes(p) {
  await p.route('**/api/recordings', (r) => r.fulfill({json: {
    disk: {total: 100e9, used: 40e9, free: 60e9, recordings: 30e9},
    estimate: {available_bytes: 60e9, bytes_per_hour: 5.4e9, hours: 11, keep_needs_bytes: 43e9, fits: true},
    files: Array.from({length: 12}, (_, i) => ({name: `2026-12-20_${String(10 + i).padStart(2, '0')}-00-00-000000.mp4`,
      start: `2026-12-20 ${10 + i}:00`, size: 2.7e9, current: i === 11}))}}));
  await p.route('**/api/status', async (r) => {
    const j = await (await r.fetch()).json();
    j.warnings = ['The picture is stuttering: the camera is delivering 48 of 60 frames per second.',
      'The microphone has been silent for over a minute. Is it muted on the mic itself, turned down, or unplugged?',
      'HEVC could not keep up at this frame rate on this graphics chip, so the stream switched to H.264.'];
    j.settings = Object.assign(j.settings || {}, {brb_enabled: true, twitch_mode: 'manual', logo_enabled: true});
    await r.fulfill({json: j});
  });
}

// Nothing visible may reach past the bottom limit (the tab bar, or the pager) or the right edge.
async function overflow(p, rootSel, bottom) {
  return p.evaluate(([sel, limit]) => {
    const root = document.querySelector(sel), bad = [];
    for (const el of root.querySelectorAll('*')) {
      const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
      if (!r.width || !r.height || cs.visibility === 'hidden' || el.closest('.off-page')) continue;
      if (r.bottom > limit + 1 || r.right > innerWidth + 1) bad.push(`${el.tagName.toLowerCase()}#${el.id}.${el.className} bottom ${Math.round(r.bottom)}`);
    }
    return {bad: bad.slice(0, 3), scroll: document.scrollingElement.scrollHeight > innerHeight};
  }, [rootSel, bottom]);
}

(async () => {
  const server = spawn('python3', [path.join(__dirname, 'sample_server.py'), String(PORT)], {stdio: 'ignore'});
  await new Promise((r) => setTimeout(r, 2500));
  const b = await chromium.launch();
  try {
    const p = await b.newPage({...devices['iPhone 16'], deviceScaleFactor: 1});
    await sampleRoutes(p);
    for (const [tab, cards] of Object.entries(TABS)) {
      await p.goto(URL + '#' + tab); await p.waitForTimeout(2200);
      const tabbar = await p.$eval('.tabbar', (e) => e.getBoundingClientRect().top);
      let o = await overflow(p, `#panel-${tab}`, tabbar);
      check(`phone ${tab}`, !o.scroll && !o.bad.length, JSON.stringify(o));
      if (SHOTS) await p.screenshot({path: path.join(SHOTS, `phone-${tab}.png`)});
      for (const card of cards) {
        if (!(await p.$(`#tile-${card}`)) || await p.$eval(`#card-${card}`, (e) => e.hidden)) continue;
        await p.click(`#tile-${card}`); await p.waitForTimeout(700);
        const limit = await p.evaluate(() => {
          const pg = document.getElementById('sheet_pager');
          return (pg.hidden ? document.querySelector('.tabbar') : pg).getBoundingClientRect().top;
        });
        const pages = await p.$eval('#sheet_pager', (e) => (e.hidden ? 1 : Number(e.querySelector('#sheet_page').textContent.split(' of ')[1])));
        for (let n = 0; n < pages; n++) {
          o = await overflow(p, `#card-${card}`, limit);
          check(`phone ${tab}/${card} page ${n + 1} of ${pages}`, !o.scroll && !o.bad.length, JSON.stringify(o));
          if (SHOTS) await p.screenshot({path: path.join(SHOTS, `phone-${tab}-${card}-${n + 1}.png`)});
          if (n + 1 < pages) { await p.click('#sheet_next'); await p.waitForTimeout(200); }
        }
        await p.click('#sheet_back'); await p.waitForTimeout(300);
      }
    }
    for (const [w, h] of [[1366, 768], [1920, 1080]]) {
      const d = await b.newPage({viewport: {width: w, height: h}});
      await d.goto(URL + '#live'); await d.waitForTimeout(1500);
      const side = await d.$eval('.layout > .tabs', (e) => e.getBoundingClientRect().width < 260);
      const cols = await d.$eval('#panel-live', (e) => getComputedStyle(e).gridTemplateColumns.split(' ').length);
      check(`desktop ${w}x${h}: side menu, ${cols} columns`, side && cols >= (w >= 1900 ? 4 : 3));
      if (SHOTS) await d.screenshot({path: path.join(SHOTS, `desktop-${w}.png`)});
      await d.close();
    }
  } finally {
    await b.close();
    server.kill();
  }
  process.exit(failed ? 1 : 0);
})();
