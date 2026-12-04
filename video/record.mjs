// Records each scene of the demo at 1920x1080 with Playwright. Live scenes drive the deployed site; the rest are branded slides.
import { chromium } from '../brand/node_modules/playwright/index.mjs';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const OUT = path.join(HERE, 'out');
const WEB = 'https://d3a24ufjcfj8es.cloudfront.net';
const API = 'https://5k3qyxt2z2.execute-api.eu-west-1.amazonaws.com/prod';
const SID = 'st_78a0a2b8c1286e55';
const dur = JSON.parse(fs.readFileSync(path.join(OUT, 'durations.json'), 'utf8'));
const only = process.argv[2];
const logo = fs.readFileSync(path.join(HERE, '..', 'apps', 'web', 'public', 'logo.svg'), 'utf8');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const esc = (s) => String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;');

const CSS = `
:root{--paper:#f6f3ec;--paper-2:#efeadf;--card:#fffdf8;--ink:#17140f;--ink-2:#4a443a;--muted:#787163;--line:#e2dccd;--signal:#0e7a4b;--signal-bg:#e4f2e9;--amber:#a4650f;--amber-bg:#f8ecd3}
*{box-sizing:border-box}body{margin:0;width:1920px;height:1080px;background:var(--paper);color:var(--ink);font-family:'Segoe UI',system-ui,sans-serif;overflow:hidden}
.wrap{padding:90px 130px;height:100%;display:flex;flex-direction:column}
.logo svg{height:46px;width:auto}
h1{font-family:Georgia,'Iowan Old Style',serif;font-weight:600;font-size:76px;line-height:1.05;margin:46px 0 20px;letter-spacing:-.01em}
h2{font-family:Georgia,serif;font-size:40px;margin:0 0 10px;font-weight:600}
p.lede{font-size:30px;color:var(--ink-2);max-width:1300px;margin:0 0 40px}
.in{opacity:0;transform:translateY(18px);animation:in .7s cubic-bezier(.2,.7,.2,1) forwards}
@keyframes in{to{opacity:1;transform:none}}
.grid{display:grid;gap:26px}.g2{grid-template-columns:1fr 1fr}.g3{grid-template-columns:repeat(3,1fr)}.g4{grid-template-columns:repeat(4,1fr)}.g5{grid-template-columns:repeat(5,1fr)}
.card{background:var(--card);border:1px solid var(--line);border-radius:20px;padding:30px 34px}
.card b{display:block;font-size:28px;margin-bottom:8px}.card span{font-size:23px;color:var(--ink-2);line-height:1.4}
.kpi b{font-family:Georgia,serif;font-size:58px}.kpi span{font-size:21px}
.tag{display:inline-block;font-size:19px;padding:6px 16px;border-radius:999px;background:var(--signal-bg);color:var(--signal);font-weight:600;margin-bottom:14px}
.tag.amber{background:var(--amber-bg);color:var(--amber)}
.before,.after{font-size:22px;padding:14px 18px;border-radius:12px;margin-top:10px;line-height:1.4}
.before{background:var(--paper-2);color:var(--muted);text-decoration:line-through}.after{background:var(--signal-bg)}
pre{font:21px/1.5 Consolas,ui-monospace,monospace;background:#1d1a15;color:#efe9dc;border-radius:18px;padding:34px 38px;margin:0;white-space:pre-wrap}
pre .k{color:#9fd3b4}pre .hl{background:#3d3422;color:#ffd58a;border-radius:4px}
.btn{display:inline-block;background:var(--ink);color:var(--paper);font-size:24px;padding:16px 28px;border-radius:999px;margin-top:18px}
.foot{margin-top:auto;font-size:22px;color:var(--muted)}`;

function page(body) { return `<!doctype html><html><head><meta charset="utf-8"><style>${CSS}</style></head><body><div class="wrap"><div class="logo in">${logo}</div>${body}</div></body></html>`; }
const d = (i, base = 0.3, step = 0.9) => `style="animation-delay:${(base + i * step).toFixed(2)}s"`;

async function slideLoop() {
  // Real drafts produced live by the deployed preview endpoint for this store (Claude Haiku 4.5 on Bedrock).
  const changes = [
    ['Baboon Full Body Hand Puppet Toy', 'L: 24cm; W: 21cm; H: 28cm; Weight: 0.285kg',
      'Baboon Full Body Hand Puppet Toy by Curiosity African Crafts. Measures 24cm L x 21cm W x 28cm H and weighs 0.285kg. Priced at 900.00 ZAR.'],
    ['Buffalo Beanbag Toy', 'L: 28cm; W: 18cm; H: 12.5cm; Weight: 0.190kg',
      'Buffalo Beanbag Toy by Curiosity African Crafts. Measures 28cm L x 18cm W x 12.5cm H and weighs 0.190kg. Priced at 450.00 ZAR.'],
  ];
  const funnel = [['Seen by agents', '1,240'], ['Matched a search', '386'], ['Quoted', '41'], ['Checkout started', '12'], ['Paid', '9']];
  return page(`<h1 class="in" ${d(0, .2)}>See it. Fix it. One click.</h1>
  <div class="grid g5" style="margin-bottom:34px">${funnel.map(([l, v], i) => `<div class="card kpi in" ${d(i, 1.2, .35)}><b>${v}</b><span>${l}</span></div>`).join('')}</div>
  <div class="grid g2">${changes.map(([n, b, a], i) => `<div class="card in" ${d(i, 9, 1.4)}><span class="tag">AI draft · review before apply</span><b>${esc(n)}</b>
    <div class="before">${esc(b)}</div><div class="after">${esc(a)}</div></div>`).join('')}</div>
  <div class="in" ${d(0, 17)}><span class="btn">Apply 2 changes to my Shopify store</span></div>
  <p class="foot in" ${d(0, 20)}>Funnel shown with sample numbers · drafts are real output for curiosityafricanboutique.com</p>`);
}

async function slideManifest() {
  const m = await (await fetch(`${API}/v1/agents/${SID}/.well-known/agent.json`)).json();
  const show = { storeId: m.storeId, domain: m.domain, platform: m.platform, trustTier: m.trustTier, mcpEndpoint: m.mcpEndpoint.replace(API, '…'),
    x402: m.x402, issuedAt: m.issuedAt, signature: m.signature };
  let json = JSON.stringify(show, null, 2).replace(/"(\w+)":/g, '<span class="k">"$1"</span>:');
  json = json.replace(/(<span class="k">"signature"<\/span>: )("[^"]+")/, '$1<span class="hl">$2</span>').replace(/(<span class="k">"x402"<\/span>)/, '<span class="hl">$1</span>');
  return page(`<h1 class="in" ${d(0, .2)}>A signed identity for every shop</h1>
  <div class="grid" style="grid-template-columns:1.35fr 1fr;align-items:start">
    <pre class="in" ${d(0, 1)}>${json}</pre>
    <div class="grid">
      <div class="card in" ${d(0, 4)}><b>Signed with AWS KMS</b><span>ECDSA P-256. Agents verify with the public key alone.</span></div>
      <div class="card in" ${d(1, 4, 3.5)}><b>Payout address is signed</b><span>Swap the wallet and the signature breaks. Buying agents refuse.</span></div>
      <div class="card in" ${d(2, 4, 4.5)}><b>MCP connector + private sandbox</b><span>Test with your own AI before you go live.</span></div>
    </div>
  </div>`);
}

function slidePay() {
  return page(`<h1 class="in" ${d(0, .2)}>Agents pay. People pay. Nobody waits.</h1>
  <div class="grid g3">
    <div class="card in" ${d(0, 1.5)}><span class="tag">Agents</span><b>USDC over x402</b><span>HTTP 402 challenge, verify, settle on Base. Stock reserved in one transaction, replays rejected.</span></div>
    <div class="card in" ${d(1, 1.5, 5)}><span class="tag">People</span><b>Card · PayPal · Amazon Pay</b><span>Through Amazon Bedrock AgentCore payments in eu-west-1. Keys never touch our database.</span></div>
    <div class="card in" ${d(2, 1.5, 5)}><span class="tag amber">Unclaimed shop</span><b>Escrow + claim email</b><span>Money waits safely. The owner proves the domain and gets paid.</span></div>
  </div>
  <p class="foot in" ${d(0, 12)}>Paid orders are pushed into the merchant's own Shopify or WooCommerce admin.</p>`);
}

function slideKiro() {
  const items = [['Specs', 'EARS requirements for money, identity and writes to merchant stores. Every criterion maps to a test.'],
    ['Steering', 'product · tech · security · structure. Each production incident became a rule.'],
    ['Hooks', 'Block a deploy with a stale Lambda layer. Block commits that contain secrets. Tests on save.'],
    ['Custom agent', 'deploy-verifier: read-only checks of stacks, site, API and alarms after each deploy.']];
  return page(`<h1 class="in" ${d(0, .2)}>Built with Kiro</h1>
  <div class="grid g2">${items.map(([t, s], i) => `<div class="card in" ${d(i, 1.2, 4.6)}><b>${t}</b><span>${s}</span></div>`).join('')}</div>
  <p class="foot in" ${d(0, 19)}>.kiro/specs · .kiro/steering · .kiro/hooks · .kiro/agents, all in the public repo</p>`);
}

function slideEnd() {
  return `<!doctype html><html><head><meta charset="utf-8"><style>${CSS}
  .c{height:100%;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center}.c svg{height:110px;width:auto}</style></head>
  <body><div class="c"><div class="in">${logo}</div>
  <p class="lede in" style="animation-delay:1s;margin-top:40px">10 AWS stacks · 167 tests · live in eu-west-1</p>
  <h2 class="in" style="animation-delay:4.5s">Your shop, ready for the agents.</h2>
  <p class="foot in" style="animation-delay:6s;margin-top:30px">github.com/joboyebisi/agentshop · by WanderWrap</p></div></body></html>`;
}

async function scene(browser, id, run) {
  const ms = Math.round((dur[id] + 1.2) * 1000);
  const ctx = await browser.newContext({ viewport: { width: 1920, height: 1080 }, recordVideo: { dir: path.join(OUT, 'raw'), size: { width: 1920, height: 1080 } } });
  const p = await ctx.newPage();
  const t0 = Date.now();
  const ready = await run(p, ms);
  const lead = (ready - t0) / 1000;
  const rest = ms - (Date.now() - ready);
  if (rest > 0) await sleep(rest);
  await ctx.close();
  const vid = await p.video().path();
  fs.renameSync(vid, path.join(OUT, `${id}.webm`));
  fs.writeFileSync(path.join(OUT, `${id}.lead`), String(lead.toFixed(2)));
  console.log(id, 'lead', lead.toFixed(2), 'ms', ms);
}

async function html(p, content) { await p.setContent(content, { waitUntil: 'load' }); return Date.now(); }

const scenes = {
  s1: async (p, ms) => {
    await p.goto(WEB + '/', { waitUntil: 'networkidle' }); await sleep(300); const t = Date.now();
    setTimeout(() => p.mouse.wheel(0, 500).catch(() => {}), ms * 0.55);
    setTimeout(() => p.mouse.wheel(0, -500).catch(() => {}), ms * 0.85);
    return t;
  },
  s2: async (p, ms) => {
    await p.goto(WEB + '/', { waitUntil: 'networkidle' }); await sleep(300); const t = Date.now();
    const box = p.getByRole('textbox').first();
    await sleep(1800); await box.click();
    await box.pressSequentially('curiosityafricanboutique.com', { delay: 70 });
    await sleep(500); await p.keyboard.press('Enter');
    // Let the agents answer, then glide down the conversation in step with the narration.
    await sleep(2500);
    await p.evaluate(() => window.scrollTo(0, 0));
    const start = Date.now(), end = t + ms - 1200;
    const total = await p.evaluate(() => document.documentElement.scrollHeight - window.innerHeight);
    while (Date.now() < end) {
      const f = Math.min(1, (Date.now() - start) / (end - start));
      const ease = f < 0.5 ? 2 * f * f : 1 - Math.pow(-2 * f + 2, 2) / 2;
      await p.evaluate((y) => window.scrollTo(0, y), Math.round(total * ease));
      await sleep(80);
    }
    return t;
  },
  s3: async (p) => html(p, await slideManifest()),
  s4: async (p) => html(p, await slideLoop()),
  s5: async (p) => html(p, slidePay()),
  s6: async (p) => html(p, slideKiro()),
  s7: async (p) => html(p, slideEnd()),
};

const browser = await chromium.launch();
for (const [id, run] of Object.entries(scenes)) if (!only || only === id) await scene(browser, id, run);
await browser.close();
