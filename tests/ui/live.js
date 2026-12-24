// Browser check: the When live card shows only the chosen source's fields, the LIVE badge counts,
// and live recordings carry a Live badge. Run from the repository root: node tests/ui/live.js
const { chromium } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');

const PORT = 8095, URL = `http://127.0.0.1:${PORT}/`;
let failed = false;
function check(name, ok, detail = '') { console.log(`${ok ? 'ok' : 'FAIL'} ${name}${ok ? '' : ' ' + detail}`); if (!ok) failed = true; }

(async () => {
  const server = spawn('python3', [path.join(__dirname, 'sample_server.py'), String(PORT)], {stdio: 'ignore'});
  await new Promise((r) => setTimeout(r, 2500));
  const b = await chromium.launch();
  try {
    const p = await b.newPage({viewport: {width: 1280, height: 900}});
    await p.goto(URL + '#settings/twitch'); await p.waitForTimeout(2500);
    const badge = await p.textContent('#live_badge');
    check('the recording light is on next to the version', await p.isVisible('#rec_badge')
      && await p.$eval('#header_version', (e) => e.nextElementSibling.id) === 'rec_badge');
    check('the Live tab says for how long', /^Recording for 1 h 12 m$/.test((await p.textContent('#rec_text')).trim()), await p.textContent('#rec_text'));
    const real = await p.evaluate(async () => (await (await fetch('/api/status')).json()).recording_now);
    // Set and read in one go: the page's own refresh, every 2 seconds, must not come in between.
    const show = (r) => p.evaluate((x) => { showRecording(x);
      return [document.querySelector('#rec_badge').hidden, document.querySelector('#rec_light').className, document.querySelector('#rec_text').textContent].join('|'); }, r);
    const q = await b.newPage({viewport: {width: 1280, height: 700}});
    await q.goto(URL + '#live'); await q.waitForTimeout(1200);
    check('opening the page at #live shows its top', await q.evaluate(() => scrollY) === 0, String(await q.evaluate(() => scrollY)));
    await q.close();
    check('off and problem look different', await show({...real, on: false, text: 'Not recording. X'}) === 'true|light|Not recording. X'
      && await show({...real, on: false, problem: true, text: 'Should be'}) === 'true|light problem|Should be');
    check('no contact with the box: no light', await show(null) === 'true|light|–');
    check('the LIVE badge counts from going live', /^LIVE 1:12:(0[5-9]|[1-5]\d)$/.test(badge) && await p.isVisible('#live_badge'), badge);
    check('Twitch fields show, Streamlabs fields hide', await p.isVisible('[name=twitch_channel]') && await p.isHidden('[name=streamlabs_token]'));
    check('the Twitch delay notes show', (await p.isVisible("text=Twitch is checked about once a minute")) &&
      (await p.isVisible("text=so the first minute of a stream may not be recorded")));
    check('the status line says how long', (await p.textContent('#live_status')).startsWith('Live for 1 h 12 m'), await p.textContent('#live_status'));
    await p.selectOption('[name=live_detection]', 'streamlabs'); await p.waitForTimeout(200);
    check('Streamlabs fields show after switching', await p.isVisible('[name=streamlabs_token]') && await p.isHidden('[name=twitch_channel]'));
    check('the Streamlabs computer is found automatically',
      (await p.textContent('#live_streamlabs_computer')) === 'Streamlabs computer: 192.168.1.20 (found automatically)',
      await p.textContent('#live_streamlabs_computer'));
    await p.selectOption('[name=live_detection]', 'off'); await p.waitForTimeout(200);
    check('Off hides the live switches', await p.isHidden('[name=live_record_only]'));
    await p.goto(URL + '#recordings'); await p.waitForTimeout(2000);
    check('live recordings carry a Live badge', (await p.$$eval('#recordings .badge.live', (els) => els.length)) >= 1);
    await p.goto(URL + '#recordings/workspace'); await p.waitForTimeout(2000);
    check('the Workspace marks live streams', (await p.textContent('#ws_stream')).includes('· Live'), await p.textContent('#ws_stream'));
  } finally {
    await b.close(); server.kill();
  }
  process.exit(failed ? 1 : 0);
})();
