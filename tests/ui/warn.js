// Browser check: the ⚠ next to a disruptive setting explains itself in a bubble on hover (desktop)
// and on tap (phone); the bubble stays on screen and doesn't cover its field. While you're live, a
// disruptive save asks first. Run from the repository root: node tests/ui/warn.js
const { chromium } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');

const PORT = 8096, URL = `http://127.0.0.1:${PORT}/`;
let failed = false;
function check(name, ok, detail = '') { console.log(`${ok ? 'ok' : 'FAIL'} ${name}${ok ? '' : ' ' + detail}`); if (!ok) failed = true; }
const inside = (r, w, h) => r.x >= 0 && r.y >= 0 && r.x + r.width <= w && r.y + r.height <= h;
const overlap = (a, b) => !(a.x + a.width <= b.x || b.x + b.width <= a.x || a.y + a.height <= b.y || b.y + b.height <= a.y);

(async () => {
  const server = spawn('python3', [path.join(__dirname, 'sample_server.py'), String(PORT)], {stdio: 'ignore'});
  await new Promise((r) => setTimeout(r, 2500));
  const b = await chromium.launch();
  try {
    // Desktop: hover.
    let p = await b.newPage({viewport: {width: 1280, height: 900}});
    await p.goto(URL + '#settings/stream'); await p.waitForTimeout(2000);
    const icon = p.locator('#card-stream label:has([name=video_bitrate_mbps]) .warn');
    await icon.scrollIntoViewIfNeeded(); await icon.hover(); await p.waitForTimeout(200);
    const bubble = icon.locator('.bubble');
    const text = (await bubble.textContent()) || '';
    check('hovering shows the bubble', await bubble.isVisible() && text.startsWith('Saving this restarts the stream.'), text);
    let br = await bubble.boundingBox(), fr = await p.locator('[name=video_bitrate_mbps]').boundingBox();
    check('the bubble stays on screen (desktop)', inside(br, 1280, 900), JSON.stringify(br));
    check("the bubble doesn't cover its field (desktop)", !overlap(br, fr), JSON.stringify([br, fr]));
    await p.mouse.move(5, 5); await p.waitForTimeout(200);
    check('moving away hides it', !(await bubble.isVisible()));

    // While you're live (the sample is live on Twitch), a disruptive save asks first; Cancel sends nothing more.
    const posts = [];
    await p.route('**/api/settings', async (r) => { posts.push(r.request().postDataJSON()); await r.continue(); });
    let asked = null;
    p.once('dialog', async (d) => { asked = d.message(); await d.dismiss(); });
    await p.fill('[name=video_bitrate_mbps]', '20');
    await p.click('#savebar_save'); await p.waitForTimeout(800);
    check('a disruptive save asks while live', asked === "You're live. This will restart the stream (a few seconds without picture). Continue?", String(asked));
    check('Cancel sends no confirmed save', posts.length === 1 && !posts[0].confirm_live, JSON.stringify(posts));
    await p.close();

    // Phone: tap opens, tap elsewhere closes.
    p = await b.newPage({viewport: {width: 393, height: 659}, userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)', hasTouch: true});
    await p.goto(URL + '#settings/stream'); await p.waitForTimeout(2000);
    const picon = p.locator('#card-stream label:has([name=video_bitrate_mbps]) .warn');
    await picon.scrollIntoViewIfNeeded(); await picon.tap(); await p.waitForTimeout(200);
    const pb = picon.locator('.bubble');
    check('tapping opens the bubble (phone)', await pb.isVisible());
    br = await pb.boundingBox(); fr = await p.locator('[name=video_bitrate_mbps]').boundingBox();
    check('the bubble stays on screen (phone)', inside(br, 393, 659), JSON.stringify(br));
    check("the bubble doesn't cover its field (phone)", !overlap(br, fr), JSON.stringify([br, fr]));
    // The same for every ⚠ on every settings screen.
    const all = async (page, where) => { const bad = await page.evaluate(() => { const bad = [];
      for (const w of document.querySelectorAll('.warn')) { if (!w.getClientRects().length || w.closest('.off-page')) continue;
        w.classList.add('open'); placeBubble(w);
        const r = w.querySelector('.bubble').getBoundingClientRect(), l = w.closest('label'), f = l && l.querySelector('input, select'), q = f && f.getBoundingClientRect();
        const card = w.closest('.card.open'), top = card ? card.getBoundingClientRect().top : 0;
        if (r.left < 0 || r.right > innerWidth || r.top < top) bad.push(`${w.getAttribute('aria-describedby')} leaves the screen`);
        if (q && r.left < q.right && q.left < r.right && r.top < q.bottom && q.top < r.bottom) bad.push(`${w.getAttribute('aria-describedby')} covers its field`);
        w.classList.remove('open'); } return bad; });
      if (bad.length) failedOn.push(`${where}: ${bad.join(', ')}`); };
    const failedOn = [];
    for (const card of ['camera', 'sound', 'stream', 'extras', 'recording', 'wifi', 'passwords', 'box'].map((t) => 'settings/' + t)) {
      await p.goto(URL + '#' + card); await p.reload(); await p.waitForTimeout(900); await all(p, card);
    }
    const w2 = await b.newPage({viewport: {width: 1280, height: 900}}); await w2.goto(URL); await w2.waitForTimeout(1200);
    for (const tab of ['live', 'recordings', 'system', 'settings/camera', 'settings/sound', 'settings/stream', 'settings/extras', 'settings/recording', 'settings/wifi', 'settings/box']) { await w2.evaluate((h) => { location.hash = h; }, tab); await w2.waitForTimeout(300); await w2.evaluate(() => { for (const d of document.querySelectorAll('.topic details')) d.open = true; }); await all(w2, `desktop ${tab}`); }
    await w2.close();
    check('every ⚠ bubble stays on screen and off its field, on every settings screen', !failedOn.length, failedOn.join('; '));
    await p.goto(URL + '#settings/stream'); await p.reload(); await p.waitForTimeout(1500);
    await picon.tap(); await p.waitForTimeout(200);
    await p.touchscreen.tap(br.x + br.width / 2, Math.min(640, br.y + br.height + 120)); await p.waitForTimeout(200);
    check('tapping elsewhere closes it', !(await pb.isVisible()));
    await p.close();
  } finally {
    await b.close(); server.kill();
  }
  process.exit(failed ? 1 : 0);
})();
