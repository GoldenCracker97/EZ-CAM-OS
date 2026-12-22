// Browser check: the Clips card builds a clip address from the chosen range and refuses bad ones.
const { chromium } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');
const PORT = 8097, URL = `http://127.0.0.1:${PORT}/`;
let failed = 0;
const check = (name, ok, extra = '') => { console.log(`${ok ? 'ok' : 'FAIL'} ${name}${extra ? ' ' + extra : ''}`); if (!ok) failed++; };

(async () => {
  const server = spawn('python3', [path.join(__dirname, 'sample_server.py'), String(PORT)], {stdio: 'ignore'});
  await new Promise((r) => setTimeout(r, 2500));
  const b = await chromium.launch();
  try {
    const p = await (await b.newContext({viewport: {width: 1280, height: 900}})).newPage();
    await p.goto(URL + '#recordings'); await p.waitForTimeout(2500);
    check('the Clips card is on the Recordings tab', await p.isVisible('#card-clip'));
    const options = await p.$$eval('#clip_stream option', (o) => o.map((x) => x.value).filter(Boolean));
    check('it lists finished recordings', options.length > 0, String(options.length));
    await p.fill('#clip_start', '00:00:10'); await p.fill('#clip_end', '00:01:10');
    const href = await p.getAttribute('#clip_download', 'href');
    check('Download asks for that range', /\/api\/clip\?stream=.+&start=10&end=70&download=1$/.test(href), href);
    await p.fill('#clip_end', '00:00:05');
    check('an end before the start is refused', (await p.textContent('#clip_note')).includes('before the end')
      && await p.isDisabled('#clip_watch'));
    await p.fill('#clip_end', '00:00:40'); await p.click('#clip_watch');
    check('Watch asks for the clip', (await p.getAttribute('#clip_video', 'src')).includes('/api/clip?'));
    await p.waitForTimeout(1000);                       // the sample server has no video: like a browser that can't play it
    check('a clip the browser can\'t play says to download it', await p.isHidden('#clip_video')
      && (await p.textContent('#clip_note')).includes('Press Download'));
  } finally {
    await b.close(); server.kill();
  }
  process.exit(failed ? 1 : 0);
})();
