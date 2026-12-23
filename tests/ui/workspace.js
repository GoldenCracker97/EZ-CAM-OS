// Browser check: the Workspace tab (presets, quality, queue, Start warning), the busy banner, and the
// Saved badges in Recordings. Run from the repository root: node tests/ui/workspace.js
const { chromium } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');

const PORT = 8094, URL = `http://127.0.0.1:${PORT}/`;
let failed = false;
function check(name, ok, detail = '') { console.log(`${ok ? 'ok' : 'FAIL'} ${name}${ok ? '' : ' ' + detail}`); if (!ok) failed = true; }

(async () => {
  const server = spawn('python3', [path.join(__dirname, 'sample_server.py'), String(PORT)], {stdio: 'ignore'});
  await new Promise((r) => setTimeout(r, 2500));
  const b = await chromium.launch();
  try {
    let p = await b.newPage({viewport: {width: 1280, height: 900}});
    const started = [];
    await p.route('**/api/workspace/start', async (r) => { started.push(1); await r.fulfill({json: {ok: true}}); });
    await p.goto(URL + '#recordings/workspace'); await p.waitForTimeout(2000);
    check('the 4-hour stream is offered', (await p.textContent('#ws_stream')).includes('4 h 00 m'), await p.textContent('#ws_stream'));
    await p.selectOption('#ws_preset', 'archive'); await p.waitForTimeout(200);
    check('Archive fills 720p30 and 2.5 Mbps', (await p.inputValue('#ws_resolution')) === '720p30' &&
      (await p.inputValue('#ws_quality')) === '2.5', `${await p.inputValue('#ws_resolution')} ${await p.inputValue('#ws_quality')}`);
    const size = await p.textContent('#ws_quality_text');
    check('the size estimate is shown live', size.includes('2.5 Mbps') && size.includes('4.8 GB'), size);
    await p.click('#ws_add'); await p.waitForTimeout(800);
    check('Add to queue lists the job', (await p.textContent('#ws_queue')).includes('Archive'), await p.textContent('#ws_queue'));
    await p.fill('#ws_quality', '4'); await p.dispatchEvent('#ws_quality', 'input'); await p.waitForTimeout(200);
    check('moving the slider makes it Custom', (await p.inputValue('#ws_preset')) === 'custom');
    let message = null;
    p.once('dialog', async (d) => { message = d.message(); await d.dismiss(); });
    await p.click('#ws_run'); await p.waitForTimeout(500);
    check('Start warns first with the exact text', message !== null && message.includes(
      'The stream stops while videos are shrunk, about ') && message.includes(
      'Streamlabs or OBS will lose the picture and the backup recording pauses. The stream comes back by itself when the queue ends.'), String(message));
    check('Cancel in the warning sends nothing', started.length === 0);
    await p.selectOption('#ws_preset', 'join'); await p.waitForTimeout(200);
    check('Join only hides resolution and quality', await p.isHidden('#ws_quality_row') && await p.isVisible('#ws_join_note'));
    await p.close();

    // The banner, from a status that says a job is running.
    p = await b.newPage({viewport: {width: 1280, height: 900}});
    await p.route('**/api/status', async (r) => {
      const res = await r.fetch(); const j = await res.json();
      j.workspace = {job: 'j1', n: 1, total: 2, percent: 40, left_s: 3000};
      await r.fulfill({json: j});
    });
    await p.goto(URL + '#live'); await p.waitForTimeout(2500);
    check('the busy banner shows progress', (await p.isVisible('#busy')) &&
      (await p.textContent('#busy_text')) === 'Stream off: shrinking videos (job 1 of 2, 40%, about 50 min left)',
      await p.textContent('#busy_text'));
    await p.close();

    // Recordings: Saved badge and the "in ..." note.
    p = await b.newPage({viewport: {width: 1280, height: 900}});
    await p.goto(URL + '#recordings'); await p.waitForTimeout(2000);
    const table = await p.textContent('#recordings');
    check('saved videos carry a Saved badge', table.includes('Saved · Archive · 720p30 HEVC'), table);
    check('used pieces say which saved video they are in', table.includes('in 2026-12-20_1000-1009_archive.mp4'), table);
    await p.close();

    // The phone page has no Workspace tab.
    p = await b.newPage({viewport: {width: 393, height: 659}, userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)'});
    await p.goto(URL); await p.waitForTimeout(1500);
    check('no Workspace on the phone', (await p.$('#card-workspace')) === null);
    await p.close();
  } finally {
    await b.close(); server.kill();
  }
  process.exit(failed ? 1 : 0);
})();
