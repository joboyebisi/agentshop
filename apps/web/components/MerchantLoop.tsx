'use client';
import { useCallback, useEffect, useState } from 'react';
import { Bell, CheckCheck, RefreshCw, Sparkles, Wand2 } from 'lucide-react';
import { api } from '@/lib/api';
import { BRAND } from '@/lib/brand';

/** The merchant improvement loop: see the twin, watch what agents do, get told, fix with one click, re-measure. */

interface Twin {
  source: { origin: string; platform?: string; hostedOn?: string | null; connector?: string | null; readsVia: string };
  sync: { lastSyncAt?: string; lastChanged?: number; lastRemoved?: number; lastError?: string | null; every: string };
  catalogue: { products: number; indexedForSearch?: number };
  trust: { tier?: string; handle?: string };
  readiness: { score?: number; history: { at: string; score: number }[] };
  canApplyFixes: boolean;
}
type Day = { day: string } & Record<string, number | string>;
interface Metrics { days: number; series: Day[]; totals: Record<string, number>; funnel: { stage: string; count: number; rate: number | null }[] }
interface Notif { id: string; kind: string; title: string; body?: string; level: string; read: boolean; createdAt: string; link?: string }
interface Change { sku: string; name: string; field: string; before: string; after: string }
interface Improvement { improvementId: string; kind: string; status: string; changes: Change[]; results?: { sku: string; ok: boolean; error?: string }[] }

const STAGE: Record<string, string> = { impressions: 'Shown to agents', searches: 'Matched a search', quotes: 'Quoted', checkouts: 'Checkout started', orders: 'Paid orders' };
const when = (iso?: string) => (iso ? new Date(iso).toLocaleString() : 'never');

export default function MerchantLoop({ storeId, token, canEdit, onChanged }: { storeId: string; token: string; canEdit: boolean; onChanged: () => void }) {
  const [twin, setTwin] = useState<Twin | null>(null);
  const [m, setM] = useState<Metrics | null>(null);
  const [notifs, setNotifs] = useState<{ notifications: Notif[]; unread: number } | null>(null);
  const [draft, setDraft] = useState<Improvement | null>(null);
  const [pick, setPick] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(''); const [err, setErr] = useState(''); const [ok, setOk] = useState('');
  const [shop, setShop] = useState('');
  const base = `/v1/stores/${storeId}`;

  const load = useCallback(async () => {
    const [t, mm, n] = await Promise.all([
      api<Twin>(`${base}/twin`, { token }), api<Metrics>(`${base}/metrics?days=14`, { token }),
      api<{ notifications: Notif[]; unread: number }>(`${base}/notifications`, { token })]);
    setTwin(t); setM(mm); setNotifs(n);
  }, [base, token]);
  useEffect(() => { load().catch((e) => setErr(e.message)); }, [load]);

  async function run<T>(label: string, fn: () => Promise<T>): Promise<T | undefined> {
    setBusy(label); setErr(''); setOk('');
    try { return await fn(); } catch (e) { setErr(e instanceof Error ? e.message : 'Request failed'); } finally { setBusy(''); }
  }

  async function preview(kind: 'descriptions' | 'brand') {
    const d = await run(kind, () => api<Improvement>(`${base}/improvements/preview`, { method: 'POST', token, json: { kind } }));
    if (d) { setDraft(d); setPick(Object.fromEntries(d.changes.map((c) => [c.sku, true]))); }
  }
  async function apply() {
    if (!draft) return;
    const skus = draft.changes.filter((c) => pick[c.sku]).map((c) => c.sku);
    const r = await run('apply', () => api<{ applied: number; failed: number; readiness: number; results: { sku: string; ok: boolean; error?: string }[] }>(
      `${base}/improvements/${draft.improvementId}/apply`, { method: 'POST', token, json: { skus } }));
    if (r) {
      const failed = r.results.filter((x) => !x.ok);
      setOk(`Applied ${r.applied} change${r.applied === 1 ? '' : 's'} to your store. Agent-readiness is now ${r.readiness}/100.` +
        (failed.length ? ` ${failed.length} not applied: ${failed[0].error}` : ''));
      setDraft(null); await load(); onChanged();
    }
  }
  async function markRead() { await run('read', () => api(`${base}/notifications/read`, { method: 'POST', token, json: {} })); await load(); }
  async function connect(kind: 'woocommerce' | 'shopify') {
    const r = await run(kind, () => api<{ authUrl: string }>(`${base}/connect/${kind}/start`, { method: 'POST', token, json: kind === 'shopify' ? { shopDomain: shop } : {} }));
    if (r) window.location.href = r.authUrl;
  }

  if (!twin || !m) return err ? <p className="err">{err}</p> : <p className="muted">Loading your agent activity…</p>;
  const peak = Math.max(1, ...m.series.map((d) => Number(d.impressions) + Number(d.searches)));
  const hist = twin.readiness.history.slice(-8);

  return (
    <>
      <h2>Agent activity <span className="fine">last {m.days} days</span></h2>
      <div className="card">
        <div className="funnel">
          {m.funnel.map((f) => (
            <div key={f.stage}><b>{f.count.toLocaleString()}</b><span>{STAGE[f.stage] ?? f.stage}</span>
              {f.rate !== null && <em>{Math.round(f.rate * 100)}% of previous</em>}</div>
          ))}
          <div><b>{m.totals.revenue.toLocaleString(undefined, { minimumFractionDigits: 2 })}</b><span>Revenue from agents</span></div>
        </div>
        <div className="bars" role="img" aria-label="Daily agent impressions and searches">
          {m.series.map((d) => (
            <span key={d.day} title={`${d.day}: ${d.impressions} shown, ${d.searches} searches, ${d.orders} orders`}
              style={{ height: `${Math.max(3, ((Number(d.impressions) + Number(d.searches)) / peak) * 100)}%` }} className={Number(d.orders) ? 'has-order' : ''} />
          ))}
        </div>
        <p className="fine" style={{ marginBottom: 0 }}>Counted when an agent sees your shop in search results, opens a product, asks for a quote or pays. Test orders from your sandbox: {m.totals.sandboxOrders}.</p>
      </div>

      <h2><Bell size={18} style={{ verticalAlign: '-2px' }} aria-hidden /> Notifications {notifs && notifs.unread > 0 && <span className="badge warn">{notifs.unread} new</span>}</h2>
      <div className="card">
        {!notifs?.notifications.length && <p className="muted" style={{ margin: 0 }}>Nothing yet. We tell you when agents order, when a sync changes your catalogue, and when something needs you.</p>}
        <ul className="notifs">
          {notifs?.notifications.slice(0, 8).map((n) => (
            <li key={n.id} className={n.read ? '' : 'unread'}>
              <span className={`dot ${n.level}`} aria-hidden /><div><strong>{n.title}</strong>{n.body && <div className="muted">{n.body}</div>}
                <div className="fine" style={{ margin: 0 }}>{when(n.createdAt)}</div></div>
            </li>
          ))}
        </ul>
        {notifs && notifs.unread > 0 && <button className="btn ghost sm" onClick={markRead} disabled={busy === 'read'}><CheckCheck size={14} aria-hidden /> Mark all read</button>}
      </div>

      <h2>Your twin on {BRAND.name}</h2>
      <div className="card twin">
        <dl>
          <dt>Source</dt><dd>{twin.source.origin}{twin.source.hostedOn ? ` · ${twin.source.hostedOn}` : ''}</dd>
          <dt>Reads via</dt><dd>{twin.source.readsVia}</dd>
          <dt>Products</dt><dd>{twin.catalogue.products.toLocaleString()}{twin.catalogue.indexedForSearch ? ` (${twin.catalogue.indexedForSearch} searchable)` : ''}</dd>
          <dt>Last sync</dt><dd>{when(twin.sync.lastSyncAt)}{twin.sync.lastChanged !== undefined ? ` · ${twin.sync.lastChanged} changed, ${twin.sync.lastRemoved ?? 0} removed` : ''} · every {twin.sync.every}</dd>
          {twin.sync.lastError && <><dt>Sync problem</dt><dd className="err">{twin.sync.lastError}</dd></>}
          <dt>Readiness</dt><dd>{twin.readiness.score ?? '?'}/100{hist.length > 1 && <> · trend {hist.map((h) => h.score).join(' → ')}</>}</dd>
        </dl>
      </div>

      <h2><Wand2 size={18} style={{ verticalAlign: '-2px' }} aria-hidden /> One-click fixes</h2>
      {ok && <p className="ok" role="status">{ok}</p>}{err && <p className="err" role="alert">{err}</p>}
      {!twin.canApplyFixes ? (
        <div className="card">
          <strong>Connect your store to fix things from here</strong>
          <p className="muted">With a connection we write approved fixes straight into your WooCommerce or Shopify admin, and read live stock. You approve every change first.</p>
          <fieldset disabled={!canEdit || Boolean(busy)} className="plainset row-gap">
            <button onClick={() => connect('woocommerce')}>Connect WooCommerce</button>
            <input placeholder="yourshop.myshopify.com" value={shop} onChange={(e) => setShop(e.target.value.trim())} aria-label="Shopify address" />
            <button onClick={() => connect('shopify')} disabled={!shop}>Connect Shopify</button>
          </fieldset>
        </div>
      ) : !canEdit ? <p className="muted">An admin or owner can preview and apply fixes.</p> : !draft ? (
        <div className="card">
          <p className="muted" style={{ marginTop: 0 }}>We draft the change, you review the before and after, then we write it to your {twin.source.connector === 'shopify' ? 'Shopify' : 'WooCommerce'} store.
            We never invent barcodes (GTINs); add those in your store admin.</p>
          <div className="row-gap">
            <button onClick={() => preview('descriptions')} disabled={Boolean(busy)}><Sparkles size={15} aria-hidden /> {busy === 'descriptions' ? 'Drafting…' : 'Improve short descriptions'}</button>
            <button className="btn ghost" onClick={() => preview('brand')} disabled={Boolean(busy)}>{busy === 'brand' ? 'Preparing…' : 'Fill missing brand'}</button>
          </div>
        </div>
      ) : (
        <div className="card">
          <div className="row-between"><strong>Review {draft.changes.length} change{draft.changes.length === 1 ? '' : 's'}</strong>
            <button className="btn ghost sm" onClick={() => setDraft(null)}>Discard</button></div>
          <ul className="diff">
            {draft.changes.map((c) => (
              <li key={c.sku}>
                <label><input type="checkbox" checked={Boolean(pick[c.sku])} onChange={(e) => setPick({ ...pick, [c.sku]: e.target.checked })} /> <b>{c.name}</b> <span className="fine">{c.field}</span></label>
                <div className="before">{c.before || <i>empty</i>}</div><div className="after">{c.after}</div>
              </li>
            ))}
          </ul>
          <button onClick={apply} disabled={busy === 'apply' || !Object.values(pick).some(Boolean)}>
            <RefreshCw size={15} aria-hidden /> {busy === 'apply' ? 'Applying…' : `Apply ${Object.values(pick).filter(Boolean).length} to my store`}</button>
          <p className="fine" style={{ marginBottom: 0 }}>AI-drafted from your own product data. Read each one: you are publishing it.</p>
        </div>
      )}
    </>
  );
}
