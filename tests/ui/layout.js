// Layout check: every phone screen fits an iPhone 16 without scrolling; the desktop page fills wide screens.
// Run from the repository root: node tests/ui/layout.js [screenshot-folder] (needs Playwright and python3).
const { chromium, devices } = require('playwright');
const { spawn } = require('child_process');
const path = require('path');

const PORT = 8093, URL = `http://127.0.0.1:${PORT}/`, SHOTS = process.argv[2];
const TABS = {live: ['setup', 'status', 'address', 'mic', 'brb', 'twitch-live', 'health'], settings: ['camera', 'sound', 'stream', 'extras', 'recording', 'twitch', 'wifi', 'passwords', 'box'],
              recordings: ['storage', 'clip'], system: ['update', 'restart', 'stability', 'logs']};
let failed = false;
function check(name, ok, detail = '') { console.log(`${ok ? 'fits' : 'FAIL'} ${name}${ok ? '' : ' ' + detail}`); if (!ok) failed = true; }

// Real-length sample content: 12 recordings, three warnings, Twitch and the extras on.
async function sampleRoutes(p) {
  await p.route('**/api/recordings', (r) => r.fulfill({json: {
    disk: {total: 100e9, used: 40e9, free: 60e9, recordings: 30e9},
    estimate: {available_bytes: 60e9, bytes_per_hour: 5.4e9, hours: 11, keep_needs_bytes: 43e9, fits: true},
    files: Array.from({length: 12}, (_, i) => ({name: `2026-12-20_${String(10 + i).padStart(2, '0')}-00-00-000000.mp4`,
      start: `2026-12-20 ${10 + i}:00`, size: 2.7e9, current: i === 11}))}}));
  await p.route('**/api/status', async (r) => {
    const j = await (await r.fetch()).json();
    j.warnings = ['The picture is stuttering: the camera is delivering 48 of 60 frames per second.',
      'The microphone has been silent for over a minute. Is it muted on the mic itself, turned down, or unplugged?',
      'HEVC could not keep up at this frame rate on this graphics chip, so the stream switched to H.264.'];
    j.settings = Object.assign(j.settings || {}, {brb_enabled: true, twitch_mode: 'manual', logo_enabled: true});
    await r.fulfill({json: j});
  });
}

// Nothing visible may reach past the bottom limit (the tab bar, or the pager) or the right edge.
async function overflow(p, rootSel, bottom) {
  return p.evaluate(([sel, limit]) => {
    const root = document.querySelector(sel), bad = [];
    for (const el of root.querySelectorAll('*')) {
      const r = el.getBoundingClientRect(), cs = getComputedStyle(el);
      if (!r.width || !r.height || cs.visibility === 'hidden' || el.closest('.off-page')) continue;
      if (r.bottom > limit + 1 || r.right > innerWidth + 1) bad.push(`${el.tagName.toLowerCase()}#${el.id}.${el.className} bottom ${Math.round(r.bottom)}`);
    }
    const inside = [document.querySelector('main.phone'), document.querySelector('.card.open')].filter((e) => e && e.scrollHeight > e.clientHeight + 1);
    return {bad: bad.slice(0, 3), scroll: document.scrollingElement.scrollHeight > innerHeight || inside.map((e) => `${e.id || 'main'} by ${e.scrollHeight - e.clientHeight} px`).join() || false};
  }, [rootSel, bottom]);
}

// Every field stays inside its card, and a ⚠ sits beside the name of its setting, not on a line of its own.
const faults = () => {
  const bad = [], see = (e) => { const r = e.getBoundingClientRect(); return r.width && r.height ? r : null; };
  for (const card of document.querySelectorAll('.card')) {
    const c = see(card); if (!c) continue;
    for (const e of card.querySelectorAll('input, select, button, a.button, .warn')) {
      const r = see(e); if (r && (r.right > c.right - 6 || r.left < c.left + 6)) bad.push(`${card.dataset.title}: ${e.name || e.id || e.textContent.slice(0, 20)} leaves its card`);
    }
    for (const w of card.querySelectorAll('.warn')) {
      const r = see(w); if (!r) continue;
      const before = [...w.parentElement.childNodes].filter((n) => n !== w && (w.compareDocumentPosition(n) & 2) && n.textContent.trim() && !(n.classList && n.classList.contains('hint'))).pop();
      if (!before) { bad.push(`${card.dataset.title}: a ⚠ with nothing in front of it`); continue; }
      const range = document.createRange(); range.selectNodeContents(before); const lines = [...range.getClientRects()], last = lines[lines.length - 1];
      if (last && r.top > last.bottom - 2) bad.push(`${card.dataset.title}: the ⚠ after "${before.textContent.trim().slice(0, 24)}" is on its own line`);
    }
  }
  if (document.documentElement.scrollWidth > innerWidth) bad.push(`the page scrolls sideways by ${document.documentElement.scrollWidth - innerWidth} px`);
  return bad;
};
const smallTargets = (sel) => [...document.querySelectorAll(sel)].filter((e) => !e.closest('.off-page')).map((e) => [e, (e.type === 'checkbox' && e.closest('label')) || e])
  .filter(([, t]) => { const r = t.getBoundingClientRect(); return r.width && r.height && r.height < 43.5; }).map(([e, t]) => `${e.name || e.id || e.textContent.trim().slice(0, 20)} ${Math.round(t.getBoundingClientRect().height)}px`);

(async () => {
  const server = spawn('python3', [path.join(__dirname, 'sample_server.py'), String(PORT)], {stdio: 'ignore'});
  await new Promise((r) => setTimeout(r, 2500));
  const b = await chromium.launch();
  try {
    const phone = async () => {
    const p = await b.newPage({...devices['iPhone 16'], deviceScaleFactor: 1});
    await sampleRoutes(p);
    await p.goto(URL); await p.waitForTimeout(1500);
    const small = await p.evaluate(() => [...document.querySelectorAll('input:not([type=checkbox]):not([type=range]):not([type=file]), select, textarea')]
      .filter((e) => parseFloat(getComputedStyle(e).fontSize) < 16).map((e) => e.name || e.id));
    check('phone: tapping a field does not zoom the page (an iPhone does that below 16 px)', !small.length, small.join(', '));
    for (const [tab, cards] of Object.entries(TABS)) {
      await p.goto(URL + '#' + tab); await p.waitForTimeout(2200);
      const tabbar = await p.$eval('.tabbar', (e) => e.getBoundingClientRect().top);
      let o = await overflow(p, `#panel-${tab}`, tabbar);
      check(`phone ${tab}`, !o.scroll && !o.bad.length, JSON.stringify(o));
      if (SHOTS) await p.screenshot({path: path.join(SHOTS, `phone-${tab}.png`)});
      let t = await p.evaluate(smallTargets, `#panel-${tab} > .tiles button, #panel-${tab} .topic-row, #panel-${tab} #find, #panel-${tab} .phone-live button, .tabbar button`);
      check(`phone ${tab}: buttons are big enough to tap`, !t.length, t.join(', '));
      for (const card of cards) {
        if (!(await p.$(`#tile-${card}`)) || await p.$eval(`#card-${card}`, (e) => e.hidden)) continue;
        await p.click(`#tile-${card}`); await p.waitForTimeout(500);
        await p.evaluate((c) => { for (const d of document.querySelectorAll(`#card-${c} details`)) d.open = true; }, card); await p.waitForTimeout(300);
        await p.waitForFunction((c) => !/Loading…/.test(document.querySelector(`#card-${c}`).textContent), card, {timeout: 8000}).catch(() => check(`phone ${tab}/${card} has loaded`, false));
        await p.waitForTimeout(100);
        const limit = await p.evaluate(() => {
          const pg = document.getElementById('sheet_pager');
          return (pg.hidden ? document.querySelector('.tabbar') : pg).getBoundingClientRect().top;
        });
        const pages = await p.$eval('#sheet_pager', (e) => (e.hidden ? 1 : Number(e.querySelector('#sheet_page').textContent.split(' of ')[1])));
        if (pages > 1) {                                  // something on the card updates while it is open
          const after = await p.evaluate(async (c) => { const t = document.querySelector(`#card-${c} .hint, #card-${c} label`);
            t.append(' '); await new Promise((r) => setTimeout(r, 150)); const e = document.querySelector('#sheet_pager');
            return e.hidden ? 1 : Number(e.querySelector('#sheet_page').textContent.split(' of ')[1]); }, card);
          check(`phone ${tab}/${card}: all ${pages} pages are still there after an update`, after === pages, `${after} left`);
        }
        for (let n = 0; n < pages; n++) {
          o = await overflow(p, `#card-${card}`, limit);
          check(`phone ${tab}/${card} page ${n + 1} of ${pages}`, !o.scroll && !o.bad.length, JSON.stringify(o));
          const f = (await p.evaluate(faults)).concat(await p.evaluate(smallTargets, `#card-${card} :is(button, a.button, select, input:not([type=range])), .sheet-bar button, .sheet-pager button`));
          check(`phone ${tab}/${card} page ${n + 1}: fields and ⚠ in place, big enough to tap`, !f.length, f.join('; '));
          if (SHOTS) await p.screenshot({path: path.join(SHOTS, `phone-${tab}-${card}-${n + 1}.png`)});
          if (n + 1 < pages) {
            if (await p.isDisabled('#sheet_next')) {       // a value on the card got shorter while we looked, and with it the card
              console.log(`note phone ${tab}/${card}: ${pages} pages became ${await p.textContent('#sheet_page')}`); break;
            }
            await p.click('#sheet_next', {timeout: 5000}); await p.waitForTimeout(200);
          }
        }
        await p.click('#sheet_back'); await p.waitForTimeout(300);
      }
    }
    };
    // Sideways, and on a phone smaller than an iPhone 16, not everything fits: it can then be scrolled to, not cut off.
    const small = async (name, device) => {
      const p = await b.newPage({...device, deviceScaleFactor: 1});
      await sampleRoutes(p); await p.goto(URL); await p.waitForTimeout(2200);
      const reach = (root) => p.evaluate((sel) => {
        const lost = [], bar = document.querySelector('.tabbar').getBoundingClientRect().top;
        for (const e of document.querySelectorAll(`${sel} :is(button, a, input, select, summary)`)) {
          if (!e.getClientRects().length || !e.checkVisibility() || e.closest('.off-page') || (sel.startsWith('#panel') && e.closest('.card:not(#card-preview)'))) continue;
          e.scrollIntoView({block: 'nearest'});
          for (let a = e.parentElement; a; a = a.parentElement) if (a.scrollTop && getComputedStyle(a).overflowY === 'hidden') a.scrollTop = 0;     // a finger can't scroll that
          const r = e.getBoundingClientRect();
          const at = document.elementFromPoint(Math.min(innerWidth - 1, Math.max(0, r.left + r.width / 2)), r.top + r.height / 2);
          if (r.bottom > bar + 1 || r.top < 0 || r.left < 0 || r.right > innerWidth || !at || !(e.contains(at) || at.contains(e))) lost.push((e.id || e.name || e.textContent.trim().slice(0, 20)) + ' ' + Math.round(r.top) + '-' + Math.round(r.bottom));
        }
        return lost;
      }, root);
      const lost = [];
      for (const [tab, cards] of Object.entries(TABS)) {
        await p.click(`#tab-${tab}`); await p.waitForTimeout(300);
        lost.push(...(await reach(`#panel-${tab}`)).map((x) => `${tab}: ${x}`));
        for (const card of cards) {
          if (!(await p.$(`#card-${card}`)) || await p.$eval(`#card-${card}`, (e) => e.hidden)) continue;
          await p.evaluate(([t, c]) => { location.hash = `#${t}/${c}`; for (const d of document.querySelectorAll(`#card-${c} details`)) d.open = true; }, [tab, card]); await p.waitForTimeout(400);
          for (let n = 0; n < 40; n++) {
            lost.push(...(await reach(`#card-${card}`)).map((x) => `${card}: ${x}`));
            if (!(await p.isVisible('#sheet_next')) || await p.isDisabled('#sheet_next')) break;
            await p.click('#sheet_next', {timeout: 2000}).catch(() => {}); await p.waitForTimeout(80);
          }
          await p.click('#sheet_back'); await p.waitForTimeout(150);
        }
      }
      check(`${name}: every button and field can be reached`, !lost.length, `${lost.length}: ${lost.slice(0, 6).join('; ')}`);
      await p.close();
    };
    const wide = async (w) => {
      const d = await b.newPage({viewport: {width: w, height: 900}}), f = [];
      await d.goto(URL + '#live'); await d.waitForTimeout(1500);
      for (const tab of ['live', 'recordings', 'system', ...TABS.settings.map((t) => 'settings/' + t)]) {
        await d.evaluate((h) => { location.hash = h; }, tab); await d.waitForTimeout(tab.endsWith('camera') || tab === 'system' ? 600 : 200);
        await d.evaluate(() => { for (const e of document.querySelectorAll('.topic:not([hidden]) details')) e.open = true; });
        f.push(...(await d.evaluate(faults)).map((x) => `${tab}: ${x}`));
        if (SHOTS && w === 1440) await d.screenshot({path: path.join(SHOTS, `faults-${tab.replace('/', '-')}.png`), fullPage: true});
      }
      check(`desktop ${w} wide: fields and ⚠ in place on every tab`, !f.length, f.join('; '));
      await d.close();
    };
    await Promise.all([phone(), small('phone sideways', devices['iPhone 16 landscape']), small('small phone', devices['iPhone SE']), wide(1100).then(() => wide(1440)), wide(1280).then(() => wide(1920))]);
    for (const [w, h] of [[1366, 768], [1920, 1080]]) {
      const d = await b.newPage({viewport: {width: w, height: h}});
      await d.goto(URL + '#live'); await d.waitForTimeout(1500);
      const side = await d.$eval('.layout > .tabs', (e) => e.getBoundingClientRect().width < 260);
      const cols = await d.$eval('#panel-live', (e) => getComputedStyle(e).gridTemplateColumns.split(' ').length);
      check(`desktop ${w}x${h}: side menu, ${cols} columns`, side && cols >= (w >= 1900 ? 4 : 3));
      if (SHOTS) await d.screenshot({path: path.join(SHOTS, `desktop-${w}.png`)});
      await d.close();
    }
  } finally {
    await b.close();
    server.kill();
  }
  process.exit(failed ? 1 : 0);
})();
