// A week of one-minute recordings, which the settings allow: 10,080 files. The page must stay usable.
// Usage: node tests/ui/recordings.js
const { chromium, devices } = require('playwright'), { spawn } = require('child_process'), path = require('path');
const PORT = 8133, URL_ = `http://127.0.0.1:${PORT}/`;
let failed = 0;
const check = (name, ok, more = '') => { console.log(`${ok ? 'ok  ' : 'FAIL'} ${name} ${ok ? '' : more}`); if (!ok) failed++; };
(async () => {
  const server = spawn('python3', [path.join(__dirname, 'sample_server.py'), String(PORT)], {stdio: 'ignore'});
  await new Promise((r) => setTimeout(r, 2500));
  const b = await chromium.launch();
  try {
    const base = await (await fetch(URL_ + 'api/recordings')).json(), start = Date.UTC(2026, 11, 17);
    const files = Array.from({length: 10080}, (_, i) => ({...base.files[base.files.length - 1], start_ts: start / 1000 + i * 60, live: false, saved_in: null, current: i === 10079,
      name: new Date(start + i * 60000).toISOString().slice(0, 19).replace('T', '_').replace(/:/g, '-') + '-000000.mp4'})).reverse();
    for (const [view, options] of [['phone', {...devices['iPhone 16'], deviceScaleFactor: 1}], ['desktop', {viewport: {width: 1300, height: 900}}]]) {
      const p = await (await b.newContext(options)).newPage(), errors = []; p.on('pageerror', (e) => errors.push(e.message));
      await p.route('**/api/recordings', (r) => r.fulfill({json: {...base, files}}));
      const cdp = await p.context().newCDPSession(p); await cdp.send('Emulation.setCPUThrottlingRate', {rate: 4});      // about as slow as a phone
      await p.goto(URL_ + '#live'); await p.waitForTimeout(2500);
      const seen = await p.evaluate(async () => { const t0 = performance.now(); let worst = 0, last = t0; location.hash = '#recordings/storage';
        while (performance.now() - t0 < 6000) { await new Promise((r) => setTimeout(r, 20)); worst = Math.max(worst, performance.now() - last - 20); last = performance.now(); }
        return {worst: Math.round(worst), rows: document.querySelectorAll('#recordings tbody tr').length}; });
      check(`${view}: opening the list never freezes the page for longer than a second`, seen.worst < 1000, JSON.stringify(seen));
      await cdp.send('Emulation.setCPUThrottlingRate', {rate: 1});
      const files_ = () => p.$$eval('#recordings a[href^="/recordings/"]', (all) => all.map((a) => a.getAttribute('href')));
      const first = await files_();
      check(`${view}: the newest are listed, newest first`, first.length >= 50 && first[0].includes(files[0].name) && first[49].includes(files[49].name), first.slice(0, 2).join());
      check(`${view}: and it says how many older ones there are`, /older/.test(await p.textContent('#recordings_more')), await p.textContent('#recordings_more').catch(() => 'nothing'));
      await p.evaluate(() => document.querySelector('#recordings_more').click()); await p.waitForTimeout(500);
      const more = await files_();
      check(`${view}: a tap shows more of them`, more.length > first.length && more[first.length].includes(files[first.length].name), more.length);
      const kept = await p.evaluate(async () => { const row = document.querySelector('#recordings tbody tr'); await loadRecordings(); return row.isConnected; });
      check(`${view}: nothing is drawn again while nothing changed`, kept);
      check(`${view}: no errors`, !errors.length, errors.join('; '));
      await p.close();
    }
  } finally { await b.close(); server.kill(); }
  process.exit(failed ? 1 : 0);
})();
