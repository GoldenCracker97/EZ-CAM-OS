// Browser check: the page and a box that is slow, frozen or gone; two pages open at once; copying.
// Run from the repository root: node tests/ui/connection.js
const { chromium, devices } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');

const PORT = 8101, URL = `http://127.0.0.1:${PORT}/`;
let failed = false;
function check(name, ok, detail = '') { console.log(`${ok ? 'ok' : 'FAIL'} ${name}${ok ? '' : ' ' + detail}`); if (!ok) failed = true; }
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function frozen(b, server) {                    // the box stops answering for a while, then goes on
  const p = await b.newPage({viewport: {width: 1280, height: 900}}), asked = [];
  p.on('request', (r) => asked.push(r.url().replace(URL, '/').split('?')[0]));
  await p.goto(URL + '#live'); await sleep(2500);
  server.kill('SIGSTOP');
  asked.length = 0;
  await sleep(13000);
  const n = asked.filter((u) => u === '/api/status').length, all = asked.length;
  check('a box that does not answer is asked one thing at a time', n <= 2 && all <= 8, `${n} status questions, ${all} in all: ${asked}`);
  check('and the page says so', (await p.textContent('#live')) === "Can't reach the box", await p.textContent('#live'));
  server.kill('SIGCONT');
  await sleep(3500);
  check('it goes on when the box is back', (await p.textContent('#live')) === 'Streaming', await p.textContent('#live'));
  await p.close();
}

(async () => {
  const run = (port) => spawn('python3', [path.join(__dirname, 'sample_server.py'), String(port)], {stdio: 'ignore'});
  const server = run(PORT), other = run(PORT + 1), URL2 = `http://127.0.0.1:${PORT + 1}/`;
  await sleep(2500);
  const b = await chromium.launch();
  try {
    const freeze = frozen(b, server);

    const ctx = await b.newContext({viewport: {width: 1280, height: 900}});
    const p = await ctx.newPage(), q = await (await b.newContext(devices['iPhone 15'])).newPage();
    const errors = [];
    p.on('pageerror', (e) => errors.push(String(e)));
    p.on('dialog', (d) => d.accept());
    await p.goto(URL2 + '#live'); await q.goto(URL2 + '#live'); await sleep(2500);

    await q.click('#ph_mute'); await sleep(3000);
    check('muted on the phone: the computer page shows it', (await p.textContent('#mic_mute')) === 'Unmute', await p.textContent('#mic_mute'));
    await p.click('#mic_mute'); await sleep(3000);
    check('and the other way round', (await q.textContent('#ph_mute')) === 'Mute', await q.textContent('#ph_mute'));

    // An answer asked for before a save arrives after it.
    await p.goto(URL2 + '#settings/sound'); await sleep(2500);
    let held = 0;
    await p.route('**/api/status', async (route) => {
      const r = await route.fetch();
      if (held++ === 0) await sleep(2500);
      await route.fulfill({response: r}).catch(() => {});
    });
    while (!held) await sleep(50);
    await p.evaluate(() => { document.querySelector('#card-sound details.adv').open = true; });
    await p.fill('[name=audio_delay_ms]', '140');
    await p.evaluate(() => { window.saw = []; setInterval(() => { const v = document.querySelector('[name=audio_delay_ms]').value;
      if (v !== window.saw[window.saw.length - 1]) window.saw.push(v); }, 20); });
    await p.click('#savebar_save'); await sleep(4500);
    check('a late answer never puts the old value back', (await p.evaluate(() => window.saw.join())) === '140', await p.evaluate(() => window.saw.join()));
    await p.unroute('**/api/status');

    // Copy, in a browser that lets a page do it only the old way.
    await p.goto(URL2 + '#live'); await sleep(1500);
    await p.evaluate(() => {
      const no = () => Promise.reject(new Error('not allowed'));
      Object.defineProperty(navigator, 'clipboard', {value: {write: no, writeText: no}});
      document.execCommand = (what) => { window.copied = what === 'copy' && document.activeElement.value; return true; };
    });
    await p.click('#copy'); await sleep(600);
    const text = await p.evaluate(() => window.copied);
    check('the old way copies the real address', /:\/\/(ezcam:Str3am-pw@)?[\w.-]+:\d+\/camera$/.test(text) && !text.includes('PASSWORD'), text);
    await p.route('**/api/stream-address', (r) => r.abort());
    await p.evaluate(() => { window.copied = null; });
    await p.click('#copy'); await sleep(300);
    check('without an answer nothing is copied', (await p.textContent('#copy')) === 'Not copied' && await p.evaluate(() => window.copied) === null);

    // In the background the page leaves the box alone.
    await p.goto(URL2 + '#live'); await sleep(1500);
    const asked = [];
    p.on('request', (r) => asked.push(r.url()));
    const hide = (h) => p.evaluate((v) => { Object.defineProperty(document, 'hidden', {value: v, configurable: true});
      document.dispatchEvent(new Event('visibilitychange')); }, h);
    await hide(true); await sleep(600); asked.length = 0; await sleep(6000);
    check('a page in the background asks next to nothing', asked.length <= 2, asked.join(' '));
    await hide(false); await sleep(500);
    check('and is up to date as soon as it is looked at', asked.some((u) => u.endsWith('/api/status')));

    // The box was updated while the page was open.
    await p.evaluate(() => { window.old = true; });
    await p.request.get(URL2 + 'sample/version/v9.9.9'); await sleep(4500);
    check('after an update the page loads itself afresh, once', await p.evaluate(() => window.old) === undefined
      && (await p.textContent('#header_version')) === 'v9.9.9');

    // While live, a picture that is in use asks first.
    await p.goto(URL2 + '#settings/extras'); await sleep(2500);
    await p.check('[name=logo_enabled]'); await p.click('#savebar_save'); await sleep(2500);
    const asks = [];
    p.on('dialog', (d) => asks.push(d.message()));
    await p.setInputFiles('#logo_upload', path.join(__dirname, 'assets', 'sample-preview.png')); await sleep(1500);
    check('a new logo asks first while live, then is uploaded', asks.length === 1 && /live/.test(asks[0])
      && (await p.textContent('#logo_note')).startsWith('Uploaded. The stream restarts'), asks.join() + ' ' + await p.textContent('#logo_note'));
    check('no errors on the page', !errors.length, errors.join(' '));
    await freeze;
  } finally {
    await b.close(); server.kill('SIGCONT'); server.kill(); other.kill();
  }
  process.exit(failed ? 1 : 0);
})();
