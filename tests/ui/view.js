// Browser check: a phone gets the phone page and a computer the desktop page on every visit, and a view
// picked by hand can be switched back. Run from the repository root: node tests/ui/view.js
const { chromium, devices } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');
const PORT = 8085, URL = `http://127.0.0.1:${PORT}/`;
let failed = 0;
const check = (name, ok, extra = '') => { console.log(`${ok ? 'ok' : 'FAIL'} ${name}${extra ? ': ' + extra : ''}`); if (!ok) failed++; };
const at = async (p) => { await p.waitForLoadState('load'); await p.waitForTimeout(900);
  return p.evaluate(() => { const n = document.querySelector('.view-note'); return `${document.body.dataset.view}${n ? ' +bar' : ''} ${location.search}${location.hash}`; }); };
const is = async (p, name, want) => { const got = await at(p); check(name, got === want, got); };

(async () => {
  const server = spawn('python3', [path.join(__dirname, 'sample_server.py'), String(PORT)], {stdio: 'ignore'});
  await new Promise((r) => setTimeout(r, 2500));
  const b = await chromium.launch();
  const phone = {...devices['iPhone 16'], defaultBrowserType: undefined};
  const computer = async () => {
    const p = await (await b.newContext({viewport: {width: 1280, height: 800}})).newPage();
    await p.goto(URL); await is(p, 'a computer gets the desktop page', 'desktop ');
    await p.click('#tab-recordings'); await p.click('.switch-view a');
    await is(p, 'computer: Phone view opens the phone page on the same tab', 'phone +bar ?view=phone#recordings');
    check('computer: the bar is in view', await p.isVisible('.view-note a'));
    await p.click('.view-note a'); await is(p, 'computer: Switch back', 'desktop #recordings');
  };
  const iphone = async () => {
    const c = await b.newContext(phone);
    await c.addCookies([{name: 'ezcam_view', value: 'desktop', url: URL}]);          // picked once, under an older version
    const p = await c.newPage();
    await p.goto(URL); await is(p, 'a phone gets the phone page, whatever it picked before', 'phone ');
    check('the old choice is forgotten', (await c.cookies()).length === 0);
    await p.click('#tab-system'); await p.click('.switch-view a');
    await is(p, 'phone: Desktop view opens the desktop page', 'desktop +bar ?view=desktop#system');
    await p.reload(); await is(p, 'phone: it stays while that page is open', 'desktop +bar ?view=desktop#system');
    const box = await p.$eval('.view-note a', (e) => { const r = e.getBoundingClientRect(); return r.top >= 0 && r.bottom < innerHeight && r.right <= innerWidth && r.height >= 24; });
    check('phone: Switch back is on the screen and big enough to tap', box);
    if (process.env.SHOT) await p.screenshot({path: process.env.SHOT + '-view.png'});
    await p.tap('.view-note a'); await is(p, 'phone: Switch back', 'phone #system');
    await p.goto(URL + '?view=desktop'); const q = await c.newPage(); await q.goto(URL);
    await is(q, 'phone: a new visit is automatic again', 'phone ');
  };
  const posing = async () => {
    const p = await (await b.newContext({...phone, userAgent: devices['Desktop Safari'].userAgent})).newPage();
    await p.goto(URL + '#camera'); await is(p, 'a phone that says it is a computer still gets the phone page', 'phone ?device=phone#camera');
    await p.click('#tab-system'); await p.click('.switch-view a');
    await is(p, 'and can pick the desktop page without being sent back', 'desktop +bar ?view=desktop&device=phone#system');
    await p.tap('.view-note a'); await is(p, 'and switch back', 'phone ?device=phone#system');
  };
  const tablet = async () => {
    const p = await (await b.newContext({...devices['iPad Mini'], defaultBrowserType: undefined, userAgent: devices['Desktop Safari'].userAgent})).newPage();
    await p.goto(URL); await is(p, 'a tablet gets the desktop page', 'desktop ');
  };
  try { await Promise.all([computer(), iphone(), posing(), tablet()]); } catch (e) { check('the check ran', false, String(e).slice(0, 300)); }
  await b.close(); server.kill();
  process.exit(failed ? 1 : 0);
})();
