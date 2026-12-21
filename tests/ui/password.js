// Browser check: Make one for me asks first, then saves; Copy copies the address with the real
// password inside, converted. Run from the repository root: node tests/ui/password.js
const { chromium } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');

const PORT = 8098, URL = `http://127.0.0.1:${PORT}/`;
let failed = false;
function check(name, ok, detail = '') { console.log(`${ok ? 'ok' : 'FAIL'} ${name}${ok ? '' : ' ' + detail}`); if (!ok) failed = true; }

(async () => {
  const server = spawn('python3', [path.join(__dirname, 'sample_server.py'), String(PORT)], {stdio: 'ignore'});
  await new Promise((r) => setTimeout(r, 2500));
  const b = await chromium.launch();
  try {
    const ctx = await b.newContext({viewport: {width: 1280, height: 900}});
    await ctx.grantPermissions(['clipboard-read', 'clipboard-write'], {origin: URL.slice(0, -1)});
    const p = await ctx.newPage();
    const made = [];
    await p.route('**/api/stream-password/generate', async (r) => { made.push(r.request().postDataJSON()); await r.continue(); });
    await p.goto(URL + '#system/protection'); await p.waitForTimeout(2000);
    p.once('dialog', (d) => d.dismiss());
    await p.click('#make_stream_password'); await p.waitForTimeout(400);
    check('Make one for me asks first; Cancel sends nothing', made.length === 0);
    p.on('dialog', (d) => d.accept());
    await p.click('#make_stream_password'); await p.waitForTimeout(1200);
    check('Make one for me makes a password', made.length >= 1 &&
      (await p.textContent('#make_stream_password_result')).startsWith('Done.'), await p.textContent('#make_stream_password_result'));
    check('the page-password nudge shows', await p.isVisible('#nudge'));
    await p.click('#nudge_later'); await p.reload(); await p.waitForTimeout(1500);
    check('Not now keeps it hidden after a reload', await p.isHidden('#nudge'));
    await p.goto(URL + '#live'); await p.waitForTimeout(2500);
    await p.click('#copy'); await p.waitForTimeout(500);
    const copied = await p.evaluate(() => navigator.clipboard.readText());
    check('Copy gives the address with a real password', /^rtsps?:\/\/ezcam:[A-Za-z0-9]{20}@/.test(copied) && !copied.includes('PASSWORD'), copied);
  } finally {
    await b.close(); server.kill();
  }
  process.exit(failed ? 1 : 0);
})();
