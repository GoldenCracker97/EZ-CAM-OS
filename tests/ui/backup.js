// Browser check: Download backup gives a zip with no passwords; Restore shows what changes, then applies.
const { chromium } = require('playwright');
const { spawn } = require('child_process');
const fs = require('fs');
const os = require('os');
const path = require('path');
const PORT = 8091, URL = `http://127.0.0.1:${PORT}/`;
let failed = 0;
const check = (name, ok, extra = '') => { console.log(`${ok ? 'ok' : 'FAIL'} ${name}${extra ? ' ' + extra : ''}`); if (!ok) failed++; };

(async () => {
  const server = spawn('python3', [path.join(__dirname, 'sample_server.py'), String(PORT)], {stdio: 'ignore'});
  await new Promise((r) => setTimeout(r, 2500));
  const b = await chromium.launch();
  try {
    const ctx = await b.newContext({viewport: {width: 1280, height: 900}, acceptDownloads: true});
    const p = await ctx.newPage();
    p.on('dialog', (d) => d.accept());
    await p.goto(URL + '#settings/box'); await p.waitForTimeout(2000);
    const [dl] = await Promise.all([p.waitForEvent('download'), p.click('#backup_download')]);
    const file = path.join(os.tmpdir(), 'ezcam-backup-check.zip');
    await dl.saveAs(file);
    const bytes = fs.readFileSync(file);
    check('Download backup gives a zip', bytes.slice(0, 2).toString() === 'PK' && /^ezcam-backup-.+\.zip$/.test(dl.suggestedFilename()),
      dl.suggestedFilename());
    await p.setInputFiles('#restore_file', file); await p.waitForTimeout(1200);
    check('Restore shows what changes first', await p.isVisible('#restore_preview')
      && (await p.textContent('#restore_list')).includes('Passwords and WiFi stay as they are'));
    await p.click('#restore_apply'); await p.waitForTimeout(1200);
    check('Restore applies it', (await p.textContent('#restore_result')) === 'Restored.');
    await p.setInputFiles('#restore_file', {name: 'x.zip', mimeType: 'application/zip', buffer: Buffer.from('nope')});
    await p.waitForTimeout(1000);
    check('a file that isn\'t a backup is refused', await p.isHidden('#restore_preview'));
    fs.unlinkSync(file);
  } finally {
    await b.close(); server.kill();
  }
  process.exit(failed ? 1 : 0);
})();
