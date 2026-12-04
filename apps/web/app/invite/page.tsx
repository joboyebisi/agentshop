'use client';
import { Suspense, useCallback, useEffect, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import AuthPanel from '@/components/AuthPanel';
import { api } from '@/lib/api';
import { idToken } from '@/lib/auth';

export default function InvitePage() {
  return <Suspense fallback={<p className="muted">Loading…</p>}><Invite /></Suspense>;
}

function Invite() {
  const token = useSearchParams().get('token') ?? '';
  const [signedIn, setSignedIn] = useState<boolean | undefined>(undefined);
  const [msg, setMsg] = useState(''); const [err, setErr] = useState('');
  const accept = useCallback(async () => {
    const t = await idToken(); setSignedIn(Boolean(t));
    if (!t) return;
    try {
      const r = await api<{ storeId: string; role: string }>(`/v1/invites/${encodeURIComponent(token)}/accept`, { method: 'POST', token: t, json: {} });
      setMsg(`You joined as ${r.role}.`);
      setTimeout(() => window.location.assign(`/dashboard/?id=${r.storeId}`), 900);
    } catch (e) { setErr(e instanceof Error ? e.message : 'Could not accept the invite'); }
  }, [token]);
  useEffect(() => { accept(); }, [accept]);
  if (!token) return <p className="err">This invite link is incomplete.</p>;
  if (signedIn === false) return <><h1>Join the team</h1><p className="muted">Sign in with the email address the invite was sent to.</p><AuthPanel onDone={accept} returnTo={`/invite/?token=${token}`} /></>;
  return <>{msg && <p className="ok" role="status">{msg}</p>}{err && <p className="err" role="alert">{err}</p>}{!msg && !err && <p className="muted">Accepting invite…</p>}</>;
}
