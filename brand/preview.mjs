// Contact sheet of the brand kit, for review.
import { chromium } from 'playwright';
import fs from 'fs';
import path from 'path';
import url from 'url';
const here = path.dirname(url.fileURLToPath(import.meta.url));
const r = (f) => fs.readFileSync(path.join(here, 'out', f), 'utf8');
const html = `<html><head><link href="https://fonts.googleapis.com/css2?family=Instrument+Serif:ital@0;1&family=Geist:wght@400;600&family=Geist+Mono&display=swap" rel="stylesheet">
<style>body{margin:0;font-family:Geist,sans-serif;background:#F6F3EC;color:#17140F}.row{display:flex;gap:28px;align-items:center;padding:24px 32px;border-bottom:1px solid #E2DCCD}
.dark{background:#17140F;color:#F6F3EC}small{font:12px 'Geist Mono';opacity:.6;width:120px}.og svg{width:600px;height:315px}</style></head><body>
<div class="row"><small>logo</small>${r('logo.svg')}</div>
<div class="row dark"><small>logo reverse</small>${r('logo-reverse.svg').replace(/<rect[^>]*fill="#17140F"\/>/, '')}</div>
<div class="row"><small>mark · app icon · favicons</small>${r('mark.svg')}${r('app-icon.svg').replace('width="512" height="512"', 'width="96" height="96"')}
<img src="favicon-32.png" width="32"><img src="favicon-16.png" width="16"></div>
<div class="row og"><small>social card</small>${r('og.svg')}</div></body></html>`;
fs.writeFileSync(path.join(here, 'out', 'preview.html'), html);
const b = await chromium.launch();
const p = await b.newPage({ viewport: { width: 1000, height: 760 } });
await p.goto(url.pathToFileURL(path.join(here, 'out', 'preview.html')).href, { waitUntil: 'networkidle' });
await p.waitForTimeout(500);
await p.screenshot({ path: path.join(here, 'out', 'preview.png'), fullPage: true });
await b.close();
console.log('preview ok');
