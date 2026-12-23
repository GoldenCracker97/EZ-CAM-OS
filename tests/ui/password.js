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
    await p.goto(URL + '#settings/passwords'); await p.waitForTimeout(2000);
    p.once('dialog', (d) => d.dismiss());
    await p.click('#tile-stream'); await p.click('#make_stream_password'); await p.waitForTimeout(400);
    check('Make one for me asks first; Cancel sends nothing', made.length === 0);
    p.on('dialog', (d) => d.accept());
    await p.click('#make_stream_password'); await p.waitForTimeout(1200);
    check('Make one for me makes a password', made.length >= 1 &&
      (await p.textContent('#make_stream_password_result')).startsWith('Saved.'), await p.textContent('#make_stream_password_result'));
    // A browser auto-filling its saved password into the empty boxes must not change anything on Save.
    const posts = [];
    p.on('request', (r) => { if (r.url().endsWith('/api/settings') && r.method() === 'POST') posts.push(r.postData()); });
    await p.evaluate(() => { for (const n of ['web_password', 'stream_password', 'setup_hotspot_password'])
      document.querySelector(`[name=${n}]`).value = 'autofilled-pw-1'; });
    await p.evaluate(() => { if (!document.querySelector('#savebar').hidden) document.querySelector('#savebar_save').click(); }); await p.waitForTimeout(800);
    check('auto-filled password boxes are not saved', posts.length === 0
      && await p.isHidden('#savebar'), JSON.stringify(posts));
    await p.evaluate(() => { for (const n of ['web_password', 'stream_password', 'setup_hotspot_password'])
      document.querySelector(`[name=${n}]`).value = ''; });
    await p.click('#tile-passwords'); await p.type('[name=setup_hotspot_password]', 'Typed-pw-123');
    await p.evaluate(() => { if (!document.querySelector('#savebar').hidden) document.querySelector('#savebar_save').click(); }); await p.waitForTimeout(1000);
    check('a typed password is saved, and only that one', posts.length === 1
      && JSON.parse(posts[0]).setup_hotspot_password === 'Typed-pw-123' && !('web_password' in JSON.parse(posts[0])), posts[0]);
    await p.evaluate(() => localStorage.setItem('ezcam_setup_hidden', '1')); await p.waitForTimeout(2300);      // the checklist says it otherwise
    check('the page-password nudge shows', await p.isVisible('#nudge'));
    await p.click('#nudge_later'); await p.reload(); await p.waitForTimeout(1500);
    check('Not now keeps it hidden after a reload', await p.isHidden('#nudge'));
    await p.goto(URL + '#live'); await p.waitForTimeout(2500);
    await p.click('#copy'); await p.waitForTimeout(500);
    const copied = await p.evaluate(() => navigator.clipboard.readText());
    check('Copy gives the address with a real password', /^rtsps?:\/\/ezcam:[A-Za-z0-9]{20}@/.test(copied) && !copied.includes('PASSWORD'), copied);
    await p.goto(URL + '#settings/passwords'); await p.waitForTimeout(2000);
    await p.evaluate(() => { window.__stillHere = true; });
    await p.click('#tile-stream'); await p.type('[name=stream_password]', 'Typed-stream-pw-1');
    await p.evaluate(() => { if (!document.querySelector('#savebar').hidden) document.querySelector('#savebar_save').click(); }); await p.waitForTimeout(3500);
    check('a new stream password leaves the page alone (no reload, no login)',
      await p.evaluate(() => window.__stillHere === true));
  } finally {
    await b.close(); server.kill();
  }
  process.exit(failed ? 1 : 0);
})();
