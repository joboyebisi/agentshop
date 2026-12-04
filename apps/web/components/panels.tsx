'use client';
import { useState } from 'react';
import { AlertTriangle, Check, Copy, FlaskConical, Globe, Loader2, Plug, ShoppingBag, Wallet, Wrench, X } from 'lucide-react';
import type { Analysis, Insights, Readiness, Sandbox, SandboxOrder, StoreStatus } from '@/lib/api';
import { isLocal, simulateAgentPurchase } from '@/lib/sandbox';

export const PLATFORM: Record<string, string> = { woocommerce: 'WooCommerce', shopify: 'Shopify', html: 'a custom website' };
const METHOD: Record<string, string> = {
  'json-ld': 'structured product data', microdata: 'page markup', heuristic: 'page text', llm: 'AI reading', 'woocommerce-api': 'WooCommerce API',
  'shopify-admin-api': 'Shopify API', api: 'the store’s public API',
};
const ORDER = ['DETECTED', 'EXTRACTING', 'SIGNED', 'INDEXED'];

export function CopyField({ value, label }: { value: string; label: string }) {
  const [done, setDone] = useState(false);
  return (
    <div className="field">
      <code title={value}>{value}</code>
      <button className="btn ghost sm copy" aria-label={`Copy ${label}`} onClick={async () => { await navigator.clipboard.writeText(value); setDone(true); setTimeout(() => setDone(false), 1600); }}>
        {done ? <Check size={15} aria-hidden /> : <Copy size={15} aria-hidden />}{done ? 'Copied' : 'Copy'}
      </button>
    </div>
  );
}

export function Progress({ store }: { store: StoreStatus }) {
  const stage = ORDER.indexOf(store.stage ?? 'DETECTED');
  const failed = store.ingestionStatus === 'FAILED';
  const complete = store.ingestionStatus === 'COMPLETE';
  const steps = [
    { label: `Detected ${store.detection?.hostedOn ?? PLATFORM[store.platform ?? 'html']}`, done: true },
    { label: 'Importing your catalogue', done: complete || stage >= 2, meta: complete ? `${store.productCount} products` : '' },
    { label: 'Signing your store’s identity', done: complete || stage >= 2 },
    { label: 'Opening it to agent discovery', done: stage >= 3 || (complete && stage >= 2) },
  ];
  const active = failed ? -1 : steps.findIndex((s) => !s.done);
  return (
    <ol className="steps" aria-live="polite">
      {steps.map((s, i) => (
        <li key={s.label} className={s.done ? 'done' : i === active ? 'on' : failed && i === Math.max(1, active) ? 'bad' : ''}>
          <span className="state">{s.done ? <Check size={13} strokeWidth={3} aria-hidden /> : i === active ? <span className="spin" aria-hidden /> : null}</span>
          <span>{s.label}</span><span className="meta">{s.meta}</span>
        </li>
      ))}
      {store.detection?.evidence?.length ? (
        <li className="evidence"><span /><details><summary>How I know</summary><ul>{store.detection.evidence.map((e) => <li key={e}>{e}</li>)}</ul></details><span /></li>
      ) : null}
      {failed && <li className="bad"><span className="state"><X size={13} strokeWidth={3} aria-hidden /></span><span>{store.ingestionError ?? 'We could not import this store.'}</span><span /></li>}
    </ol>
  );
}

export function Findings({ a }: { a: Analysis }) {
  const methods = Object.keys(a.methods).map((m) => METHOD[m] ?? m).join(', ');
  return (
    <div className="panel">
      <div className="facts">
        <div className="fact"><b>{a.products}</b><span>products imported</span></div>
        <div className="fact"><b>{a.pctImages}%</b><span>have images</span></div>
        <div className="fact"><b>{a.inStock}</b><span>in stock</span></div>
      </div>
      <ul className="items" aria-label="Sample products">
        {a.sample.map((p) => <li key={p.name}><span>{p.name}</span><span className="price">{p.price} {p.currency}</span></li>)}
      </ul>
      <p className="fine">Read from {methods}.{a.stockTracked === 0 ? ' Stock counts are not public on this site, so I will rely on your store for availability.' : ''}</p>
    </div>
  );
}

export function band(score: number): { label: string; cls: string } {
  if (score >= 75) return { label: 'Agent-ready', cls: 'ok' };
  if (score >= 45) return { label: 'Findable, with gaps', cls: 'warn' };
  return { label: 'Hard for agents to use', cls: 'warn' };
}

export function Recs({ items, limit }: { items: Readiness['recommendations']; limit?: number }) {
  return (
    <ul className="recs">
      {items.slice(0, limit ?? items.length).map((r) => (
        <li key={r.id}>
          <div className="rec-head"><b>{r.title}</b><span className="badge ok">+{Math.round(r.gain)} pts</span></div>
          <p>{r.why}</p>
          <p className="fix"><Wrench size={14} aria-hidden />{r.fix}{r.affected > 1 ? ` (${r.affected} products)` : ''}</p>
        </li>
      ))}
    </ul>
  );
}

export function ReadinessPanel({ r }: { r: Readiness }) {
  const b = band(r.score);
  return (
    <div className="panel">
      <div className="score-row">
        <div className="score" role="img" aria-label={`Agent-readiness ${r.score} out of 100`}>
          <svg viewBox="0 0 44 44" width="84" height="84" aria-hidden><circle cx="22" cy="22" r="19" className="track" /><circle cx="22" cy="22" r="19" className="arc" style={{ strokeDasharray: `${(r.score / 100) * 119.4} 119.4` }} /></svg>
          <b>{r.score}</b>
        </div>
        <div><h3 style={{ marginBottom: 6 }}>Agent-readiness</h3><span className={`badge ${b.cls}`}>{b.label}</span>
          <p className="sub" style={{ margin: '8px 0 0' }}>How easily AI agents can find, trust and buy from your catalogue.</p></div>
      </div>
      {r.recommendations.length > 0 && <><p className="fine" style={{ margin: '16px 0 4px' }}>Biggest improvements first</p><Recs items={r.recommendations} limit={3} /></>}
    </div>
  );
}

export function InsightsPanel({ i }: { i: Insights }) {
  return (
    <div className="panel">
      <h3 style={{ fontFamily: 'var(--serif)', fontWeight: 400, fontSize: '1.35rem', lineHeight: 1.25, marginBottom: 8 }}>{i.headline}</h3>
      <p className="sub" style={{ color: 'var(--ink)' }}>{i.summary}</p>
      <div className="two">
        {i.strengths.length > 0 && <div><p className="fine" style={{ margin: '0 0 6px' }}>Working for you</p><ul className="plain ok-list">{i.strengths.map((s) => <li key={s}><Check size={14} aria-hidden />{s}</li>)}</ul></div>}
        {i.risks.filter(Boolean).length > 0 && <div><p className="fine" style={{ margin: '0 0 6px' }}>Holding you back</p><ul className="plain risk-list">{i.risks.filter(Boolean).map((s) => <li key={s}><AlertTriangle size={14} aria-hidden />{s}</li>)}</ul></div>}
      </div>
      {i.agentQueries.length > 0 && <p className="fine" style={{ marginBottom: 0 }}>Agents should find you for: {i.agentQueries.map((q) => `“${q}”`).join('  ·  ')}</p>}
      <p className="fine" style={{ margin: '8px 0 0' }}>{i.by === 'llm' ? 'Written by AI from your catalogue data.' : 'Summary from your catalogue data.'}</p>
    </div>
  );
}

type Tab = 'here' | 'chatgpt' | 'claude' | 'cursor';

export function SandboxPanel({ sandbox, orders, prompt, sampleQuery }: { sandbox: Sandbox; orders: SandboxOrder[]; prompt: string; sampleQuery: string }) {
  const [tab, setTab] = useState<Tab>(isLocal(sandbox.mcpUrl) ? 'here' : 'chatgpt');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const local = isLocal(sandbox.mcpUrl);
  const tabs: [Tab, string][] = [['chatgpt', 'ChatGPT'], ['claude', 'Claude'], ['cursor', 'Cursor'], ['here', 'Test here']];
  const cursor = JSON.stringify({ mcpServers: { 'my-store': { url: sandbox.mcpUrl } } }, null, 2);
  return (
    <div className="panel">
      <h3><FlaskConical size={16} style={{ verticalAlign: '-2px', marginRight: 8 }} aria-hidden />Test it with your own AI</h3>
      <p className="sub">A private connector for your store. Test money only: nothing is charged and your stock is untouched.</p>
      <CopyField value={sandbox.mcpUrl} label="connector URL" />
      <div className="tabs" role="tablist" aria-label="Where to add the connector">
        {tabs.map(([k, l]) => <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>{l}</button>)}
      </div>
      {tab === 'chatgpt' && <ol className="howto"><li>Open ChatGPT → Settings → Connectors, and turn on Developer mode.</li><li>Add a custom connector, paste the URL above, and choose no authentication.</li><li>Start a chat with the connector enabled and send the prompt below.</li></ol>}
      {tab === 'claude' && <ol className="howto"><li>Open Claude → Settings → Connectors → Add custom connector.</li><li>Paste the URL above and save.</li><li>Enable it in a chat and send the prompt below.</li></ol>}
      {tab === 'cursor' && <><p className="howto" style={{ margin: 0 }}>Add this to your Cursor MCP settings:</p><pre className="code">{cursor}</pre></>}
      {tab === 'here' && (
        <div>
          <p className="howto" style={{ marginTop: 0, marginBottom: 12 }}>No AI app handy? I will play the buyer: search, negotiate a discount, and place a test order.</p>
          <button className="btn" disabled={busy} onClick={async () => {
            setBusy(true); setErr('');
            try { await simulateAgentPurchase(sandbox.mcpUrl, sampleQuery); } catch (e) { setErr(e instanceof Error ? e.message : 'Test failed'); }
            setBusy(false);
          }}>{busy ? <Loader2 size={16} className="spin-icon" aria-hidden /> : <FlaskConical size={16} aria-hidden />}{busy ? 'Buying…' : 'Run a test purchase'}</button>
          {err && <p className="err" role="alert">{err}</p>}
        </div>
      )}
      {tab !== 'here' && (<><p className="fine" style={{ marginBottom: 6 }}>Try this prompt</p><CopyField value={prompt} label="prompt" /></>)}
      {local && tab !== 'here' && <div className="note"><AlertTriangle size={16} aria-hidden /><span>This is running on your computer, so ChatGPT and Claude cannot reach it. Use <b>Test here</b>, or expose it with a tunnel (for example <code>npx localtunnel --port 8787</code>).</span></div>}
      {orders.length === 0
        ? <p className="wait"><span className="pulse" aria-hidden />Waiting for your first test order…</p>
        : orders.slice(0, 3).map((o) => (
          <div className="receipt" key={o.orderId} role="status">
            <span className="badge ok"><Check size={13} aria-hidden />Test order received</span>
            <b>{o.total} {o.currency}</b>
            <span>{o.items.map((i) => `${i.qty} × ${i.name}`).join(', ')}{o.listTotal && o.listTotal !== o.total ? ` · negotiated down from ${o.listTotal}` : ''}</span>
          </div>))}
    </div>
  );
}

export function GoLive({ store }: { store: StoreStatus }) {
  const platform = store.platform;
  const opts = [
    { icon: <Globe size={18} aria-hidden />, t: 'Prove the store is yours', d: 'Adds the verified badge agents look for and unlocks payouts.' },
    { icon: <Plug size={18} aria-hidden />, t: platform === 'shopify' ? 'Connect Shopify' : platform === 'woocommerce' ? 'Connect WooCommerce' : 'Connect your store', d: 'One click. Paid orders appear in your own dashboard, ready to ship.' },
    { icon: <Wallet size={18} aria-hidden />, t: 'Choose how you get paid', d: 'USDC to your wallet, plus cards, PayPal or Amazon Pay.' },
  ];
  return (
    <div className="panel">
      <h3><ShoppingBag size={16} style={{ verticalAlign: '-2px', marginRight: 8 }} aria-hidden />Ready to go live?</h3>
      <p className="sub">Three quick steps. I will set up the rest once you sign in.</p>
      <div className="golive">
        {opts.map((o) => <div className="opt" key={o.t}><span className="ico">{o.icon}</span><div><h4>{o.t}</h4><p>{o.d}</p></div><span /></div>)}
      </div>
      <p style={{ marginBottom: 0, marginTop: 16 }}><a className="btn" href={`/dashboard/?id=${store.storeId}`}>Create account and go live</a></p>
    </div>
  );
}
