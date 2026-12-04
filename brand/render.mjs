// Render brand/out/*.svg to PNG (favicons, app icons, social card) with headless Chromium.
// Usage: node brand/render.mjs   (needs `npm i playwright` somewhere on NODE_PATH and `npx playwright install chromium`)
import { chromium } from 'playwright';
import fs from 'fs';
import path from 'path';
import url from 'url';

const here = path.dirname(url.fileURLToPath(import.meta.url));
const out = path.join(here, 'out');
const pub = path.join(here, '..', 'apps', 'web', 'public');
const fonts = '<link href="https://fonts.googleapis.com/css2?family=Instrument+Serif:ital@0;1&family=Geist:wght@400;600&family=Geist+Mono&display=swap" rel="stylesheet">';

const jobs = [
  ['app-icon.svg', 512, 512, ['icon-512.png']],
  ['app-icon.svg', 192, 192, ['icon-192.png']],
  ['app-icon.svg', 180, 180, ['apple-touch-icon.png']],
  ['favicon.svg', 32, 32, ['favicon-32.png']],
  ['favicon.svg', 16, 16, ['favicon-16.png']],
  ['og.svg', 1200, 630, ['og.png']],
  ['logo.svg', 0, 0, ['logo.png']],
];

const b = await chromium.launch();
for (const [svg, w, h, names] of jobs) {
  const markup = fs.readFileSync(path.join(out, svg), 'utf8');
  const vb = markup.match(/viewBox="0 0 (\d+) (\d+)"/);
  const width = w || Number(vb[1]) * 2, height = h || Number(vb[2]) * 2;
  const p = await b.newPage({ viewport: { width, height }, deviceScaleFactor: 1 });
  await p.setContent(`<html><head>${fonts}<style>html,body{margin:0;background:transparent}svg{width:${width}px;height:${height}px;display:block}</style></head><body>${markup}</body></html>`, { waitUntil: 'networkidle' });
  await p.waitForTimeout(400);
  for (const n of names) {
    await p.screenshot({ path: path.join(out, n), omitBackground: true });
    if (n !== 'logo.png') fs.copyFileSync(path.join(out, n), path.join(pub, n));
  }
  await p.close();
}
await b.close();
console.log('rendered', jobs.flatMap((j) => j[3]).join(', '));
