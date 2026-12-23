// Retakes the README pictures from the sample server. Run from the repository root: node tests/ui/screenshots.js
const { chromium, devices } = require('playwright');
const { spawn } = require('child_process');
const fs = require('fs');
const OUT = require('path').join(__dirname, '..', '..', 'docs', 'images') + '/';
// The sample preview: a neutral head-and-shoulders silhouette (tests/ui/assets/sample-preview.png).
const frame = 'data:image/png;base64,' + fs.readFileSync(require('path').join(__dirname, 'assets', 'sample-preview.png')).toString('base64');
(async () => {
  const s = spawn('python3', [require('path').join(__dirname, 'sample_server.py'), '8099'], {stdio: 'ignore'});
  await new Promise((r) => setTimeout(r, 2500));
  const b = await chromium.launch();
  const fakePreview = async (p) => p.evaluate((src) => {
    document.querySelector('#preview_note').hidden = true;
    clearInterval(previewTimer); previewTick = () => {};
    const img = document.createElement('img'); img.src = src; img.style.width = '100%'; img.style.display = 'block';
    document.querySelector('#preview_video').replaceWith(img);
  }, frame);
  let p = await b.newPage({viewport: {width: 1360, height: 860}, deviceScaleFactor: 2});
  await p.addInitScript(() => { localStorage.setItem('ezcam_nudge_until', String(Date.now() + 864e5)); localStorage.setItem('ezcam_setup_hidden', '1'); });  // README pictures: no reminder banner
  await p.goto('http://127.0.0.1:8099/#live'); await p.waitForTimeout(3000); await fakePreview(p); await p.waitForTimeout(500);
  await p.screenshot({path: OUT + 'status-page.png'});
  await p.goto('http://127.0.0.1:8099/#recordings/workspace'); await p.waitForTimeout(2500);
  await p.selectOption('#ws_preset', 'archive'); await p.waitForTimeout(300);
  await p.screenshot({path: OUT + 'status-page-workspace.png'});
  await p.close();
  p = await b.newPage({viewport: {width: 393, height: 760}, deviceScaleFactor: 2, isMobile: true, hasTouch: true,
                       userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Mobile/15E148 Safari/604.1'});
  await p.addInitScript(() => { localStorage.setItem('ezcam_nudge_until', String(Date.now() + 864e5)); localStorage.setItem('ezcam_setup_hidden', '1'); });
  await p.goto('http://127.0.0.1:8099/#live'); await p.waitForTimeout(3000); await fakePreview(p); await p.waitForTimeout(500);
  await p.screenshot({path: OUT + 'status-page-phone.png'});
  await p.goto('http://127.0.0.1:8099/#settings/stream'); await p.waitForTimeout(2500);
  await p.screenshot({path: OUT + 'status-page-phone-card.png'});
  await b.close(); s.kill();
})();
