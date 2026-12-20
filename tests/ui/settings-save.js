// Browser check: each settings card saves only its own changed fields.
// Run from the repository root: node tests/ui/settings-save.js (needs Playwright and python3).
const { chromium } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');

const PORT = 8092, URL = `http://127.0.0.1:${PORT}/`;
let failed = false;
function check(name, ok, detail = '') { console.log(`${ok ? 'ok' : 'FAIL'} ${name}${ok ? '' : ' ' + detail}`); if (!ok) failed = true; }

(async () => {
  const server = spawn('python3', [path.join(__dirname, 'sample_server.py'), String(PORT)], {stdio: 'ignore'});
  await new Promise((r) => setTimeout(r, 2500));
  const b = await chromium.launch();
  try {
    // 1. Save before the settings have loaded: nothing is sent.
    let p = await b.newPage();
    const sent = [];
    await p.route('**/api/settings', async (r) => { sent.push(r.request().postDataJSON()); await r.fulfill({json: {ok: true}}); });
    await p.route('**/api/status', () => {});                      // never answers
    await p.goto(URL + '#camera', {waitUntil: 'domcontentloaded'}); await p.waitForTimeout(500);
    await p.click('#card-video button[type=submit]'); await p.waitForTimeout(300);
    check('no save before the settings load', sent.length === 0 &&
      (await p.textContent('#card-video .save-result')).includes("haven't loaded"), JSON.stringify(sent));
    await p.close();

    // 2. Two cards edited, one saved: only its own change is sent; the other edit stays.
    p = await b.newPage();
    sent.length = 0;
    await p.route('**/api/settings', async (r) => { sent.push(r.request().postDataJSON()); await r.fulfill({json: {ok: true}}); });
    await p.goto(URL + '#camera'); await p.waitForTimeout(2500);
    await p.fill('[name=video_bitrate_mbps]', '20');
    await p.click('#tab-system');
    await p.fill('[name=hostname]', 'studio');
    await p.click('#tab-camera');
    await p.click('#card-video button[type=submit]'); await p.waitForTimeout(800);
    check('only the saved card is sent', JSON.stringify(sent) === JSON.stringify([{video_bitrate_mbps: '20'}]), JSON.stringify(sent));
    check('the other card keeps its edit', (await p.inputValue('[name=hostname]')) === 'studio');

    // 3. Passwords: empty boxes send nothing; a remove tick sends an empty password.
    sent.length = 0;
    await p.click('#tab-system');
    await p.click('#card-protection button[type=submit]'); await p.waitForTimeout(300);
    check('empty password boxes send nothing', sent.length === 0, JSON.stringify(sent));
    await p.fill('[name=web_password]', 'typedpassword');
    // (the sample box has no page password, so the tick is greyed out; enable it to test the rule)
    await p.evaluate(() => { document.querySelector('[name=remove_web_password]').disabled = false; });
    await p.check('[name=remove_web_password]');
    await p.click('#card-protection button[type=submit]'); await p.waitForTimeout(300);
    check('a remove tick wins', JSON.stringify(sent) === JSON.stringify([{web_password: ''}]), JSON.stringify(sent));

    await p.close();
  } finally {
    await b.close();
    server.kill();
  }
  process.exit(failed ? 1 : 0);
})();
