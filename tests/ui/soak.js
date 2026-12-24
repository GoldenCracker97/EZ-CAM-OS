// The status page left open: hours pass quickly, and its memory must not grow. Usage: node tests/ui/soak.js [desktop|phone] [updates]
const { chromium, devices } = require('playwright'), { spawn } = require('child_process'), path = require('path');
const VIEW = process.argv[2] || 'desktop', UPDATES = Number(process.argv[3] || 1500), PORT = VIEW === 'phone' ? 8131 : 8130;
(async () => {
  const server = spawn('python3', [path.join(__dirname, 'sample_server.py'), String(PORT)], {stdio: 'ignore'});
  await new Promise((r) => setTimeout(r, 2500));
  const b = await chromium.launch({args: ['--js-flags=--expose-gc']});
  let failed = 0;
  const check = (name, ok, more = '') => { console.log(`${ok ? 'ok  ' : 'FAIL'} ${name} ${ok ? '' : more}`); if (!ok) failed++; };
  try {
    const p = await (await b.newContext(VIEW === 'phone' ? {...devices['iPhone 16'], deviceScaleFactor: 1} : {viewport: {width: 1280, height: 800}})).newPage();
    const errors = []; p.on('pageerror', (e) => errors.push(e.message));
    let asked = 0; p.on('request', (r) => { if (r.url().endsWith('/api/status')) asked++; });
    await p.clock.install();
    const cdp = await p.context().newCDPSession(p);
    await p.goto(`http://127.0.0.1:${PORT}/#live`); await p.clock.runFor(4000);
    const measure = async () => {
      for (let i = 0; i < 3; i++) await cdp.send('HeapProfiler.collectGarbage');
      const {usedSize} = await cdp.send('Runtime.getHeapUsage'), {nodes, jsEventListeners} = await cdp.send('Memory.getDOMCounters');
      return {mb: usedSize / 1e6, nodes, listeners: jsEventListeners};
    };
    const pass = async (n) => { const goal = asked + n; while (asked < goal) { await p.clock.runFor(2000); await p.evaluate(() => new Promise((r) => { const c = new MessageChannel(); c.port1.onmessage = r; c.port2.postMessage(0); })); } };
    const TABS = ['live', 'settings', 'recordings', 'system'];
    const look = async () => { for (const t of TABS) { await p.evaluate((x) => { location.hash = '#' + x; }, t); await pass(5); } };
    await look(); await pass(Math.round(UPDATES / 5)); await look();
    const before = await measure();
    await pass(UPDATES); for (let i = 0; i < 10; i++) await look();
    const after = await measure();
    console.log(`     ${asked} updates: ${before.mb.toFixed(1)} -> ${after.mb.toFixed(1)} MB, ${before.nodes} -> ${after.nodes} nodes, ${before.listeners} -> ${after.listeners} listeners`);
    check(`${VIEW}: memory stays the same`, after.mb < before.mb * 1.25 + 0.5, JSON.stringify([before, after]));
    check(`${VIEW}: so does the page's content`, after.nodes < before.nodes * 1.2 + 200 && after.listeners < before.listeners * 1.2 + 50, JSON.stringify([before, after]));
    check(`${VIEW}: no errors`, !errors.length, errors.slice(0, 3).join('; '));
  } finally { await b.close(); server.kill(); }
  process.exit(failed ? 1 : 0);
})();
