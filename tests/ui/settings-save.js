// Browser check: Settings. One save bar for every topic, finding a setting, old addresses, the setup checklist.
// Run from the repository root: node tests/ui/settings-save.js
const { chromium, devices } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');
const PORT = 8092, URL = `http://127.0.0.1:${PORT}/`;
let failed = 0;
const check = (name, ok, extra = '') => { console.log(`${ok ? 'ok' : 'FAIL'} ${name}${extra ? ' ' + extra : ''}`); if (!ok) failed++; };
const J = JSON.stringify;

async function open(b, options, answer = () => ({json: {ok: true}})) {
  const p = await (await b.newContext(options)).newPage();
  p.sent = []; p.asked = []; p.errors = [];
  p.on('pageerror', (e) => p.errors.push(String(e)));
  p.on('dialog', (d) => { p.asked.push(d.type() + ': ' + d.message()); d.accept().catch(() => {}); });
  await p.route('**/api/settings', async (r) => { p.sent.push(r.request().postDataJSON()); await r.fulfill(answer(p)); });
  return p;
}
const bar = async (p) => ((await p.isVisible('#savebar')) ? (await p.textContent('#savebar_text')).trim() : '(hidden)');

async function saving(b) {
  // Before the settings have loaded there is nothing to compare with: nothing can be saved.
  let p = await open(b, {});
  await p.route('**/api/status', () => {});
  await p.goto(URL + '#settings/stream', {waitUntil: 'domcontentloaded'}); await p.waitForTimeout(400);
  await p.fill('[name=video_bitrate_mbps]', '20'); await p.waitForTimeout(100);
  check('no save before the settings load', await bar(p) === '(hidden)');
  await p.context().close();

  let fail = true;
  p = await open(b, {viewport: {width: 1280, height: 850}}, () => (fail ? {status: 400, json: {ok: false, error: 'Not saved. That name is not allowed.'}} : {json: {ok: true}}));
  await p.goto(URL + '#settings/stream'); await p.waitForTimeout(2200);
  check('nothing changed: no bar', await bar(p) === '(hidden)');
  await p.click('#tile-box'); await p.selectOption('[name=theme]', 'christmas');
  check('a harmless change promises no restart', await bar(p) === '1 change.', await bar(p));
  await p.click('#tile-stream'); await p.fill('[name=video_bitrate_mbps]', '20');
  check('changes add up over topics, with what saving does', await bar(p) === '2 changes. Saving restarts the stream for a few seconds.', await bar(p));
  await p.click('#tile-wifi'); await p.fill('[name=wifi_ssid]', 'Studio');
  check('the strongest effect is the one it says', (await bar(p)).startsWith("3 changes. Saving reconnects the box's WiFi"), await bar(p));
  await p.waitForTimeout(2500);                                     // two more status answers
  check('a status answer leaves edits alone', await p.inputValue('[name=wifi_ssid]') === 'Studio');
  await p.click('#savebar_save'); await p.waitForTimeout(300);
  check('a failed save says why and keeps everything', (await bar(p)).includes('That name is not allowed') && await p.inputValue('[name=wifi_ssid]') === 'Studio'
    && await p.isEnabled('#savebar_save'), await bar(p));
  fail = false; p.sent.length = 0;
  await p.click('#savebar_save'); await p.waitForTimeout(300);
  check('Save sends every change, and only those', J(p.sent) === J([{video_bitrate_mbps: '20', wifi_ssid: 'Studio', theme: 'christmas'}]), J(p.sent));
  check('it says Saved', (await bar(p)).startsWith('Saved.'), await bar(p));

  await p.reload(); await p.waitForTimeout(2200);
  await p.click('#tile-box'); await p.selectOption('[name=theme]', 'orange-black');
  await p.click('#tile-passwords'); await p.type('[name=setup_hotspot_password]', 'abc');
  await p.click('#savebar_discard'); await p.waitForTimeout(150);
  check('Discard puts everything back', await bar(p) === '(hidden)' && await p.inputValue('[name=setup_hotspot_password]') === ''
    && await p.evaluate(() => document.documentElement.dataset.theme) === 'default');

  p.sent.length = 0;
  await p.type('[name=web_password]', 'typedpassword');
  await p.evaluate(() => { document.querySelector('[name=remove_web_password]').disabled = false; });      // the sample box has none
  await p.check('[name=remove_web_password]');
  p.asked.length = 0; await p.click('#tile-box');
  const got = p.waitForEvent('download', {timeout: 4000}).then(() => true, () => false); await p.click('#backup_download');
  check('a download with unsaved changes just downloads', await got && !p.asked.length, J(p.asked));
  p.asked.length = 0; await p.reload(); await p.waitForTimeout(1800);
  check('leaving with unsaved changes asks first', p.asked.some((x) => x.startsWith('beforeunload')), J(p.asked));
  await p.click('#tile-passwords'); await p.evaluate(() => { document.querySelector('[name=remove_web_password]').disabled = false; });
  await p.type('[name=web_password]', 'typedpassword'); await p.check('[name=remove_web_password]'); await p.click('#savebar_save'); await p.waitForTimeout(300);
  check('a remove tick wins over a typed password', J(p.sent) === J([{web_password: ''}]), J(p.sent));
  await p.waitForTimeout(2800); await p.click('#tile-stream'); await p.fill('[name=video_bitrate_mbps]', '7'); await p.click('#tile-sound'); p.asked.length = 0;
  await p.click('a[href="/sync"]'); await p.waitForURL('**/sync', {timeout: 5000}).catch(() => {});
  check('the lip-sync link asks first, then opens', p.asked.length === 1 && p.url().endsWith('/sync'), J(p.asked) + p.url());
  check('no page errors', !p.errors.length, J(p.errors));
  await p.context().close();
}

async function finding(b) {
  const p = await open(b, {viewport: {width: 1280, height: 850}});
  await p.goto(URL + '#settings'); await p.waitForTimeout(2200);
  const missed = await p.evaluate(() => { const out = [];
    for (const l of document.querySelectorAll('.topic label')) { const f = l.querySelector('[name]'); if (!f) continue;
      const own = [...l.childNodes].filter((n) => n.nodeType === 3).map((n) => n.data).join(' ').replace(/\(.*?\)/g, '').replace(/\s+/g, ' ').trim();
      if (!find(own).some((x) => x.el === l)) out.push(f.name); } return out; });
  check('every setting is found by its name', !missed.length, J(missed));
  const words = {'lip sync': 'Lip-sync test', 'blurry': 'Picture quality', 'quality': 'Picture quality', '5 ghz': 'Band', 'rename': 'Box name', 'watermark': 'Show my logo', 'disk': 'Space for recordings', 'dark': 'Page theme'};
  const wrong = [];
  for (const [q, want] of Object.entries(words)) { await p.fill('#find', q); const got = await p.$$eval('#found b', (e) => e.map((x) => x.textContent)); if (!got.includes(want)) wrong.push(q + ' gave ' + J(got)); }
  check('everyday words work', !wrong.length, wrong.join('; '));
  await p.fill('#find', 'latency'); await p.press('#find', 'Enter'); await p.waitForTimeout(400);
  check('Enter opens it, Advanced included', await p.isVisible('[name=srt_latency_ms]') && await p.evaluate(() => document.activeElement.name) === 'srt_latency_ms' && await p.isVisible('#topic_list'));
  await p.fill('#find', 'zzz'); check('no hit says so', (await p.textContent('#found')).includes('Nothing found')); await p.press('#find', 'Escape');
  const lost = [];
  for (const [old, want] of Object.entries({'system/wifi': 'wifi', 'camera/video': 'stream', 'system/protection': 'passwords', 'system/live': 'twitch', 'camera': 'camera', 'recordings/recording': 'recording', 'system/box': 'box'})) {
    await p.goto(URL + '?' + old.length + want + '#' + old); await p.waitForTimeout(250); if (!(await p.isVisible('#card-' + want))) lost.push(old); }
  await p.goto(URL + '?w#workspace'); await p.waitForTimeout(300); if (!(await p.isVisible('#card-workspace'))) lost.push('workspace');
  check('old addresses open the new place', !lost.length, J(lost));
  await p.goto(URL + '?c#settings/camera'); await p.waitForTimeout(800);
  const beside = await p.evaluate(() => { const v = document.querySelector('#preview_video').getBoundingClientRect(), c = document.querySelector('#camera_controls').getBoundingClientRect(); return v.width > 300 && v.left > c.right - 5; });
  await p.click('#tab-live'); await p.waitForTimeout(150);
  check('the preview sits beside the camera controls, and goes back', beside && await p.evaluate(() => Boolean(document.querySelector('#card-preview .preview video'))));
  check('no page errors (finding)', !p.errors.length, J(p.errors));
  await p.context().close();
}

async function checklist(b) {
  const p = await open(b, {viewport: {width: 1280, height: 850}});
  await p.goto(URL); await p.waitForTimeout(2200);
  const items = await p.$$eval('#setup_list li', (e) => e.map((x) => (x.className ? '✓ ' : '○ ') + x.textContent));
  check('the checklist ticks what is done', J(items) === J(['✓ Camera found', '✓ On your network', '✓ Stream opened in Streamlabs or OBS', '○ Page password set']), J(items));
  check('it replaces the yellow bar', await p.isHidden('#nudge'));
  await p.click('#setup_list a'); await p.waitForTimeout(200);
  check('an open step leads to where it is done', await p.isVisible('[name=web_password]'));
  await p.click('#tab-live'); await p.click('#setup_hide'); await p.reload(); await p.waitForTimeout(2000);
  check('Hide this keeps it away', await p.isHidden('#card-setup') && await p.isVisible('#nudge'));
  await p.context().close();
}

async function phone(b) {
  const p = await open(b, {...devices['iPhone 16'], defaultBrowserType: undefined});
  await p.goto(URL + '#settings'); await p.waitForTimeout(2200);
  await p.tap('#tile-stream'); await p.waitForTimeout(300);
  await p.fill('[name=video_bitrate_mbps]', '9');
  check('phone: the bar fits, with Back still there', await p.evaluate(() => { const t = document.querySelector('#savebar_text'), r = document.querySelector('#savebar').getBoundingClientRect(), k = document.querySelector('#sheet_back').getBoundingClientRect();
    return t.scrollHeight <= t.clientHeight + 1 && r.right <= innerWidth && r.left >= k.right - 1; }), await bar(p));
  await p.tap('#sheet_back'); await p.waitForTimeout(200); await p.tap('#tab-live'); await p.waitForTimeout(200);
  check('phone: the kill switch stays in reach with unsaved changes', await p.isVisible('#ph_kill') && await p.isVisible('#savebar_save'));
  await p.tap('#savebar_save'); await p.waitForTimeout(300);
  check('phone: saved from another tab', J(p.sent) === J([{video_bitrate_mbps: '9'}]), J(p.sent));
  await p.tap('#tab-settings'); await p.fill('#find', 'backup minutes'); await p.tap('#found button'); await p.waitForTimeout(500);
  check('phone: a found setting is on the page that opens', await p.isVisible('[name=twitch_backup_minutes]'));
  check('phone: no page errors', !p.errors.length, J(p.errors));
  await p.context().close();
}

(async () => {
  const server = spawn('python3', [path.join(__dirname, 'sample_server.py'), String(PORT)], {stdio: 'ignore'});
  await new Promise((r) => setTimeout(r, 2500));
  const b = await chromium.launch();
  try { await Promise.all([saving(b), finding(b), checklist(b), phone(b)]); } catch (e) { check('the check ran', false, String(e).slice(0, 400)); }
  await b.close(); server.kill();
  process.exit(failed ? 1 : 0);
})();
