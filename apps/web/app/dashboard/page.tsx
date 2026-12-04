'use client';
import { Suspense, useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { AtSign, Check, LogOut, UserPlus, X } from 'lucide-react';
import AuthPanel from '@/components/AuthPanel';
import MerchantLoop from '@/components/MerchantLoop';
import { CopyField, Recs, band } from '@/components/panels';
import { api, StoreStatus } from '@/lib/api';
import { BRAND } from '@/lib/brand';
import { idToken, signOut } from '@/lib/auth';

type Json = Record<string, unknown>;
type Role = 'owner' | 'admin' | 'staff';
const RANK: Record<Role, number> = { staff: 1, admin: 2, owner: 3 };
interface Member { sub: string; email?: string; role: Role }

export default function DashboardPage() {
  return <Suspense fallback={<p className="muted">Loading…</p>}><Dashboard /></Suspense>;
}

function Dashboard() {
  const params = useSearchParams();
  const storeId = params.get('id') ?? '';
  const [token, setToken] = useState<string | null | undefined>(undefined);
  const [store, setStore] = useState<StoreStatus | null>(null);
  const [orders, setOrders] = useState<Json[]>([]);
  const [settings, setSettings] = useState<Json | null>(null);
  const [members, setMembers] = useState<Member[]>([]);
  const [dns, setDns] = useState<{ recordName: string; recordValue: string } | null>(null);
  const [handle, setHandle] = useState(''); const [avail, setAvail] = useState<{ ok: boolean; reason?: string } | null>(null);
  const [suggest, setSuggest] = useState<string[]>([]);
  const [invite, setInvite] = useState({ email: '', role: 'staff' }); const [inviteUrl, setInviteUrl] = useState('');
  const [msg, setMsg] = useState(''); const [err, setErr] = useState('');
  const [f, setF] = useState<Record<string, string>>({});
  const set = (k: string) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => setF({ ...f, [k]: e.target.value });

  const load = useCallback(async () => {
    const t = await idToken(); setToken(t);
    setStore(await api<StoreStatus>(`/v1/stores/${storeId}`));
    if (!t) return;
    try {
      const s = await api<Json>(`/v1/stores/${storeId}/settings`, { token: t });
      setSettings(s);
      setOrders((await api<{ orders: Json[] }>(`/v1/stores/${storeId}/orders`, { token: t })).orders);
      setMembers((await api<{ members: Member[] }>(`/v1/stores/${storeId}/members`, { token: t })).members);
      if (s.role === 'owner' && !s.handle) setSuggest((await api<{ suggestions: string[] }>(`/v1/stores/${storeId}/handle`, { method: 'POST', token: t, json: {} })).suggestions ?? []);
    } catch { setSettings(null); /* not a member yet */ }
  }, [storeId]);
  useEffect(() => { if (storeId) load().catch((e) => setErr(String(e.message ?? e))); }, [load, storeId]);
  useEffect(() => { const c = params.get('connected'); if (c) setMsg(`${c === 'shopify' ? 'Shopify' : 'WooCommerce'} connected. Your full catalogue is being re-imported.`); }, [params]);

  // live handle availability
  useEffect(() => {
    if (!token || handle.length < 3) { setAvail(null); return; }
    const t = setTimeout(async () => {
      try { const r = await api<{ available: boolean; reason?: string }>(`/v1/handles/check?handle=${encodeURIComponent(handle)}`, { token }); setAvail({ ok: r.available, reason: r.reason }); }
      catch { setAvail(null); }
    }, 300);
    return () => clearTimeout(t);
  }, [handle, token]);

  async function call(label: string, path: string, json: unknown, method = 'POST') {
    setErr(''); setMsg('');
    try { const r = await api<Json>(`/v1/stores/${storeId}${path}`, { method, token: token ?? undefined, json }); setMsg(label); await load(); return r; }
    catch (e) { setErr(e instanceof Error ? e.message : 'Request failed'); }
  }

  if (!storeId) return <p className="err">Missing store. Open it from <a href="/account/">your account</a>.</p>;
  if (token === undefined || !store) return <p className="muted">Loading…</p>;
  if (!token) return <><h1>Claim {store.name ?? store.domain}</h1><AuthPanel onDone={load} returnTo={`/dashboard/?id=${storeId}`} title="Sign in to claim this store" /></>;
  const role = (settings?.role as Role | undefined) ?? null;
  const can = (r: Role) => Boolean(role && RANK[role] >= RANK[r]);
  const verified = store.trustTier === 'TIER_2_DOMAIN_VERIFIED';
  const shopHandle = settings?.handle as string | undefined;

  return (
    <>
      <div className="row-between">
        <h1 style={{ margin: 0 }}>{store.name} <span className={`badge ${verified ? 'ok' : 'warn'}`}>{verified ? 'Verified' : 'Unclaimed'}</span></h1>
        <span className="row-gap">{role && <span className="badge">{role}</span>}<a className="btn ghost sm" href="/account/">Your shops</a>
          <button className="btn ghost sm" onClick={async () => { await signOut(); setToken(null); }}><LogOut size={15} aria-hidden />Sign out</button></span>
      </div>
      {msg && <p className="ok" role="status">{msg}</p>}{err && <p className="err" role="alert">{err}</p>}

      {!role && (
        <>
          <h2>Prove you own {store.domain}</h2>
          <p className="muted">The first person to prove control of the domain becomes the owner. Owners can then invite their team.</p>
          <div className="card">
            <strong>Option 1: DNS record</strong>
            {!dns && <p><button onClick={async () => { const r = await call('Record generated', '/verify/dns/start', {}); if (r) setDns(r as never); }}>Generate record</button></p>}
            {dns && <><p>Add this TXT record, then check:</p><pre>{dns.recordName}{'\n'}{dns.recordValue}</pre><button onClick={() => call('Domain verified. You are the owner.', '/verify/dns', {})}>Check now</button></>}
          </div>
          <div className="card">
            <strong>Option 2: Connect WooCommerce in one click</strong>
            <p className="muted">Approve access on your own store, then come straight back. We import your full catalogue with real stock counts.</p>
            <button onClick={async () => { const r = await call('Redirecting', '/connect/woocommerce/start', {}); if (r) window.location.href = (r as { authUrl: string }).authUrl; }}>Connect WooCommerce</button>
          </div>
          <div className="card">
            <strong>Option 3: Install on Shopify</strong>
            <p><input placeholder="yourshop.myshopify.com" value={f.shop ?? ''} onChange={set('shop')} aria-label="Shopify address" /></p>
            <button onClick={async () => { const r = await call('Redirecting', '/connect/shopify/start', { shopDomain: f.shop }); if (r) window.location.href = (r as { authUrl: string }).authUrl; }}>Install on Shopify</button>
          </div>
        </>
      )}

      {role && (
        <>
          <h2>Your {BRAND.name}</h2>
          {shopHandle ? (
            <div className="card">
              <strong><AtSign size={15} style={{ verticalAlign: '-2px' }} aria-hidden /> {shopHandle}</strong>
              <p className="muted">Your public shop page and agent connector. Share it anywhere.</p>
              <CopyField value={`${window.location.origin}${BRAND.shopPath(shopHandle)}`} label="shop link" />
            </div>
          ) : can('owner') ? (
            <div className="card">
              <strong>Claim your shop name</strong>
              <p className="muted">A unique name for your {BRAND.name}: people and agents find you at <code>{window.location.host}/s/<b>{handle || 'your-name'}</b></code>.</p>
              <div className="row-gap" style={{ alignItems: 'stretch' }}>
                <input aria-label="Shop name" placeholder="your-name" value={handle} onChange={(e) => setHandle(e.target.value.toLowerCase().replace(/[^a-z0-9-]/g, ''))} maxLength={30} />
                <button disabled={!avail?.ok} onClick={() => call('Shop name claimed', '/handle', { handle })}>Claim</button>
              </div>
              {avail && <p className={avail.ok ? 'ok' : 'err'} style={{ margin: '8px 0 0' }}>{avail.ok ? <><Check size={14} aria-hidden /> Available</> : <><X size={14} aria-hidden /> {avail.reason ?? 'Taken'}</>}</p>}
              {suggest.length > 0 && !handle && <div className="suggest">{suggest.map((s) => <button key={s} className="chip" onClick={() => setHandle(s)}>{s}</button>)}</div>}
            </div>
          ) : <p className="muted">Only an owner can claim the shop name.</p>}
        </>
      )}

      {role && settings && <MerchantLoop storeId={storeId} token={token} canEdit={can('admin')} onChanged={() => { load().catch(() => undefined); }} />}

      {store.readiness && (
        <>
          <h2>Improve your discovery</h2>
          <div className="card"><strong>Agent-readiness {store.readiness.score}/100</strong> <span className={`badge ${band(store.readiness.score).cls}`}>{band(store.readiness.score).label}</span>
            {store.authority && <p className="muted" style={{ marginBottom: 0 }}>Trust and authority: {Math.round(store.authority.score * 100)}/100. {store.authority.reasons[0]}</p>}</div>
          {store.readiness.recommendations.length ? <div className="card"><Recs items={store.readiness.recommendations} /></div> : <p className="ok">Nothing to fix. Your catalogue has everything agents look for.</p>}
        </>
      )}

      {role && settings && (
        <>
          <h2>Get paid</h2>
          {!can('admin') && <p className="muted">You can view these settings. Ask an admin or owner to change them.</p>}
          <fieldset disabled={!can('admin')} className="plainset">
            <div className="card">
              <strong>USDC payout wallet (Base)</strong>
              <p><input placeholder="0x…" defaultValue={(settings.payoutWallet as string) ?? ''} onChange={set('wallet')} /></p>
              <button onClick={() => call('Wallet saved', '/settings', { payoutWallet: f.wallet ?? '' }, 'PUT')}>Save wallet</button>
            </div>
            <div className="card">
              <strong>Card and wallet payments</strong>
              <p className="muted">Currently: {(settings.pspProvider as string) ?? 'not connected'}. Credentials go straight to AWS AgentCore Identity; we never store them.</p>
              <p><input type="password" placeholder="Stripe restricted key (rk_…)" value={f.rk ?? ''} onChange={set('rk')} /> <input placeholder="Publishable key (pk_…)" value={f.pk ?? ''} onChange={set('pk')} /></p>
              <button onClick={() => call('Stripe connected', '/connect/psp', { provider: 'stripe', restrictedKey: f.rk, publishableKey: f.pk })}>Connect Stripe</button>
            </div>
            <div className="card">
              <strong>Negotiation limits</strong>
              <p><label>Max discount % <input type="number" min={0} max={50} defaultValue={String(settings.maxDiscountPercent ?? 15)} onChange={set('disc')} /></label></p>
              <button onClick={() => call('Limits saved', '/settings', { maxDiscountPercent: Number(f.disc ?? settings.maxDiscountPercent) }, 'PUT')}>Save</button>
            </div>
          </fieldset>

          <h2>Team</h2>
          <div className="card">
            <ul className="members">
              {members.map((m) => (
                <li key={m.sub}>
                  <span>{m.email || m.sub}</span>
                  {can('owner') ? (
                    <span className="row-gap">
                      <select aria-label={`Role for ${m.email}`} value={m.role} onChange={(e) => call('Role updated', `/members/${m.sub}`, { role: e.target.value }, 'PUT')}>
                        <option value="owner">owner</option><option value="admin">admin</option><option value="staff">staff</option>
                      </select>
                      <button className="btn ghost sm" aria-label={`Remove ${m.email}`} onClick={() => call('Member removed', `/members/${m.sub}`, undefined, 'DELETE')}><X size={14} aria-hidden /></button>
                    </span>
                  ) : <span className="badge">{m.role}</span>}
                </li>
              ))}
            </ul>
            {can('owner') && (
              <div className="row-gap" style={{ marginTop: 12 }}>
                <input type="email" placeholder="teammate@company.com" value={invite.email} onChange={(e) => setInvite({ ...invite, email: e.target.value })} aria-label="Invite email" />
                <select value={invite.role} onChange={(e) => setInvite({ ...invite, role: e.target.value })} aria-label="Invite role"><option value="staff">staff</option><option value="admin">admin</option></select>
                <button onClick={async () => { const r = await call('Invite created', '/members/invite', invite); if (r) setInviteUrl(String(r.inviteUrl)); }}><UserPlus size={15} aria-hidden /> Invite</button>
              </div>
            )}
            {inviteUrl && <div style={{ marginTop: 10 }}><p className="fine">Send this link if the email does not arrive (valid 7 days):</p><CopyField value={inviteUrl} label="invite link" /></div>}
            <p className="fine" style={{ marginBottom: 0 }}><b>Owner</b> manages team and shop name · <b>Admin</b> changes settings, payments, refunds · <b>Staff</b> views orders and settings.</p>
          </div>

          <h2>Orders</h2>
          {orders.length === 0 && <p className="muted">No orders yet.</p>}
          {orders.map((o) => (
            <div className="card" key={String(o.orderId)}>
              <strong>{String(o.total)} {String(o.currency)}</strong> · {String(o.status)} · {String(o.paymentRail)}{o.escrow ? ' · escrow' : ''}
              <div className="muted">{String(o.orderId)} · fulfilment: {String(o.fulfilmentStatus ?? 'n/a')}</div>
            </div>
          ))}
        </>
      )}
    </>
  );
}
