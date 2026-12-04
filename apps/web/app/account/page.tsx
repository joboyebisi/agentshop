'use client';
import { useCallback, useEffect, useState } from 'react';
import { LogOut, Plus, Store } from 'lucide-react';
import AuthPanel from '@/components/AuthPanel';
import { api } from '@/lib/api';
import { BRAND } from '@/lib/brand';
import { idToken, signOut } from '@/lib/auth';

interface Me { email: string; platformAdmin: boolean; groups: string[]; stores: { storeId: string; storeName?: string; domain?: string; handle?: string; role: string }[] }

export default function Account() {
  const [token, setToken] = useState<string | null | undefined>(undefined);
  const [me, setMe] = useState<Me | null>(null);
  const [err, setErr] = useState('');
  const load = useCallback(async () => {
    const t = await idToken(); setToken(t);
    if (t) { try { setMe(await api<Me>('/v1/me', { token: t })); } catch (e) { setErr(e instanceof Error ? e.message : 'Could not load your account'); } }
  }, []);
  useEffect(() => { load(); }, [load]);

  if (token === undefined) return <p className="muted">Loading…</p>;
  if (!token) return <><h1>Your {BRAND.name} account</h1><AuthPanel onDone={load} returnTo="/account/" /></>;
  return (
    <>
      <div className="row-between">
        <div><h1 style={{ marginBottom: 4 }}>Your shops</h1><p className="muted" style={{ margin: 0 }}>{me?.email}{me?.platformAdmin ? ' · platform admin' : ''}</p></div>
        <button className="btn ghost sm" onClick={async () => { await signOut(); setToken(null); setMe(null); }}><LogOut size={15} aria-hidden />Sign out</button>
      </div>
      {err && <p className="err" role="alert">{err}</p>}
      <div className="shoplist">
        {me?.stores.map((s) => (
          <a key={s.storeId} className="shopcard" href={`/dashboard/?id=${s.storeId}`}>
            <span className="ico"><Store size={18} aria-hidden /></span>
            <span><b>{s.storeName ?? s.domain}</b><small>{s.handle ? BRAND.shopPath(s.handle) : s.domain}</small></span>
            <span className="badge">{s.role}</span>
          </a>
        ))}
        <a className="shopcard add" href="/"><span className="ico"><Plus size={18} aria-hidden /></span><span><b>Add a store</b><small>Paste your store address to start</small></span></a>
      </div>
      {me && me.stores.length === 0 && <p className="muted">You have no shops yet. Import your store, then verify it from the dashboard to claim it.</p>}
    </>
  );
}
