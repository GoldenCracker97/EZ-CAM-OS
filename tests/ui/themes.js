// Readable in every theme: text against what is really behind it, on every tab and topic, and the ⚠ bubbles.
// Run from the repository root: node tests/ui/themes.js [screenshot-folder] (needs Playwright and python3).
const { chromium, devices } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');
const PORT = 8086, URL = `http://127.0.0.1:${PORT}/`, SHOTS = process.argv[2];
let failed = false;
const check = (name, ok, detail = '') => { console.log(`${ok ? 'ok' : 'FAIL'} ${name}${ok ? '' : ': ' + detail}`); if (!ok) failed = true; };

// The WCAG contrast of every visible text inside `root`: 4.5 for normal text, 3 for large.
function lowContrast(root) {
  const cv = document.createElement('canvas').getContext('2d', {willReadFrequently: true}); cv.canvas.width = cv.canvas.height = 1;
  const rgba = (c) => { cv.clearRect(0, 0, 1, 1); cv.fillStyle = c; cv.fillRect(0, 0, 1, 1); const d = cv.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
  const over = (a, b) => [0, 1, 2].map((i) => a[i] * a[3] + b[i] * (1 - a[3])).concat(1);
  const lum = (c) => { const f = (v) => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }; return .2126 * f(c[0]) + .7152 * f(c[1]) + .0722 * f(c[2]); };
  const behind = (e) => { const all = []; for (; e; e = e.parentElement) { const c = rgba(getComputedStyle(e).backgroundColor); if (c[3]) all.push(c); if (c[3] === 1) break; } return all.reverse().reduce((b, c) => over(c, b), [255, 255, 255, 1]); };
  const bad = new Map();                                 // not the note on the preview: it lies over the black picture
  for (const e of document.querySelectorAll(`${root}, ${root} *`)) {
    if (![...e.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim()) || !e.checkVisibility({checkOpacity: true, checkVisibilityCSS: true}) || e.closest(':disabled, .disabled, #preview_note')) continue;
    const s = getComputedStyle(e), b = behind(e), t = over(rgba(s.color), b), [x, y] = [lum(t), lum(b)].sort((p, q) => q - p), r = (x + .05) / (y + .05);
    const px = parseFloat(s.fontSize), big = px >= 24 || (px >= 18.66 && s.fontWeight >= 700);
    if (r < (big ? 3 : 4.5)) bad.set(`${e.tagName.toLowerCase()}${e.id ? '#' + e.id : e.className ? '.' + String(e.className).split(' ')[0] : ''} "${e.textContent.trim().slice(0, 24)}"`, r.toFixed(1));
  }
  return [...bad].map(([k, v]) => `${k} ${v}`);
}

(async () => {
  const server = spawn('python3', [path.join(__dirname, 'sample_server.py'), String(PORT)], {stdio: 'ignore'});
  await new Promise((r) => setTimeout(r, 2500));
  const b = await chromium.launch();
  try {
    const p = await b.newPage({viewport: {width: 1280, height: 900}}), q = await b.newPage({...devices['iPhone 16'], deviceScaleFactor: 1});
    for (const page of [p, q]) { await page.goto(URL + '#settings/box'); await page.waitForTimeout(2200); }
    // The usual look follows the device: light, or dark.
    const themes = ['default (dark device)', ...await p.$$eval('[name=theme] option', (os) => os.map((o) => o.value))];
    for (const theme of themes) {
      for (const page of [p, q]) await page.emulateMedia({colorScheme: theme.includes('dark device') ? 'dark' : 'light'});
      for (const [page, view] of [[p, 'desktop'], [q, 'phone']]) {
        const bad = new Set();
        await page.evaluate((t) => { document.documentElement.dataset.theme = t; document.querySelectorAll('#ph_mute, #mic_mute, #mute').forEach((x) => x.classList.add('on')); }, theme.split(' ')[0]);
        const places = view === 'phone' ? ['live', 'recordings', 'settings', 'system', 'settings/stream', 'settings/twitch', 'system/update']
          : ['live', 'recordings', 'system', ...['camera', 'sound', 'stream', 'extras', 'recording', 'twitch', 'wifi', 'passwords', 'box'].map((t) => 'settings/' + t)];
        for (const place of places) {
          await page.evaluate((h) => { location.hash = h; }, place); await page.waitForTimeout(120);
          for (const x of await page.evaluate(lowContrast, 'body')) bad.add(x);
          if (SHOTS && view === 'desktop' && place === 'live') await page.screenshot({path: path.join(SHOTS, `theme-${theme.split(' ').join('-')}.png`)});
        }
        check(`${theme}, ${view}: all text is readable`, !bad.size, [...bad].slice(0, 14).join('; '));
      }
      await p.evaluate(() => { location.hash = 'settings/stream'; }); await p.waitForTimeout(150);
      await p.hover('#card-stream .warn'); await p.waitForTimeout(250);
      const low = await p.evaluate(lowContrast, '#card-stream .warn .bubble');
      check(`${theme}: the ⚠ bubble is readable`, !low.length, low.join('; '));
      if (SHOTS) await p.screenshot({path: path.join(SHOTS, `bubble-${theme.split(' ').join('-')}.png`), clip: {x: 230, y: 60, width: 620, height: 260}});
      await p.mouse.move(5, 5);
    }
  } finally { await b.close(); server.kill(); }
  process.exit(failed ? 1 : 0);
})();
