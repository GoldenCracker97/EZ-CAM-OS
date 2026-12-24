// The lip-sync test on a phone, from the tap on Start to the saved delay. Usage: node tests/ui/sync.js
const { chromium, devices } = require('playwright'), { spawn } = require('child_process'), path = require('path');
const PORT = 8132, URL = `http://127.0.0.1:${PORT}/sync`;
let failed = 0;
const check = (name, ok, more = '') => { console.log(`${ok ? 'ok  ' : 'FAIL'} ${name} ${ok ? '' : more}`); if (!ok) failed++; };
(async () => {
  const server = spawn('python3', [path.join(__dirname, 'sample_server.py'), String(PORT)], {stdio: 'ignore'});
  await new Promise((r) => setTimeout(r, 2500));
  const b = await chromium.launch({args: ['--autoplay-policy=document-user-activation-required']});
  try {
    const p = await (await b.newContext({...devices['iPhone 16'], deviceScaleFactor: 1})).newPage();
    const errors = []; p.on('pageerror', (e) => errors.push(e.message));
    let state = {state: 'idle'}, live = false; const posts = [];
    await p.route('**/api/sync', (r) => r.fulfill({json: state}));
    await p.route('**/api/sync/start', (r) => { posts.push('start'); state = {state: 'measuring'}; return r.fulfill({json: {ok: true}}); });
    await p.route('**/api/sync/apply', (r) => {
      const body = JSON.parse(r.request().postData() || '{}'); posts.push(['apply', body]);
      if (live && !body.confirm_live) return r.fulfill({status: 409, json: {ok: false, confirm: 'restart the stream for about 5 seconds'}});
      return r.fulfill({json: {ok: true}});
    });
    await p.addInitScript(() => {                                  // count the flashes, and the beeps that really play
      window.flashCount = 0;
      addEventListener('DOMContentLoaded', () => new MutationObserver((all) => { for (const m of all) if (m.target.classList.contains('on')) window.flashCount++; })
        .observe(document.getElementById('flash'), {attributes: true, attributeFilter: ['class']}));
      window.beepCount = 0; const start = OscillatorNode.prototype.start;
      OscillatorNode.prototype.start = function () { if (this.context.state === 'running') window.beepCount++; return start.apply(this, arguments); };
    });
    await p.clock.install(); await p.goto(URL);
    const fits = () => p.evaluate(() => document.scrollingElement.scrollHeight <= innerHeight && document.scrollingElement.scrollWidth <= innerWidth);
    check('the page fits the screen', await fits());
    const run = async (result) => {
      await p.click('#start'); await p.waitForTimeout(400);
      for (let i = 0; i < 31; i++) { await p.clock.runFor(100); await p.clock.runFor(900); }
      const dark = await p.$eval('#flash', (e) => !e.classList.contains('on'));
      state = result; await p.clock.runFor(1500); await p.waitForTimeout(200); await p.clock.runFor(1500);
      return dark;
    };
    const text = () => p.textContent('#result');
    const dark = await run({state: 'done', offset_ms: -180, suggested_ms: 180, current_ms: 0, pairs: 18});
    check('it flashes 30 times and then stays dark', dark && await p.evaluate(() => window.flashCount) === 30, await p.evaluate(() => window.flashCount));
    check('and beeps each time', await p.evaluate(() => window.beepCount) === 30, await p.evaluate(() => window.beepCount));
    check('sound ahead: it suggests a delay', /180 ms ahead .*Suggested sound delay: 180 ms/.test(await text()), await text());
    check('and still fits', await fits());
    await p.click('#apply'); await p.waitForTimeout(200);
    check('one tap saves it', /saved for this camera/.test(await text()) && posts.filter((x) => x[0] === 'apply').length === 1, await text());
    live = true; await run({state: 'done', offset_ms: -40, suggested_ms: 220, current_ms: 180, pairs: 18});
    p.once('dialog', (d) => { check('while live it asks first', /You're live/.test(d.message()), d.message()); d.accept(); });
    await p.click('#apply'); await p.waitForTimeout(300);
    check('and saves after a yes', /saved for this camera/.test(await text()), await text());
    await run({state: 'done', offset_ms: 90, suggested_ms: 0, current_ms: 0, pairs: 18});
    check('sound late and nothing to take away: it says so, without a button', /only hold sound back/.test(await text()) && await p.$eval('#apply', (e) => e.hidden), await text());
    await run({state: 'failed', error: 'Saw 0 flashes and heard 0 beeps.', offset_ms: null});
    check('a failed test says why', /Saw 0 flashes/.test(await text()), await text());
    check('Start can be pressed again', await p.$eval('#start', (e) => !e.disabled));
    check('no errors', !errors.length, errors.join('; '));
  } finally { await b.close(); server.kill(); }
  process.exit(failed ? 1 : 0);
})();
