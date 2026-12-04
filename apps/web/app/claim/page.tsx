'use client';
import Link from 'next/link';
import { Suspense, useEffect, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { api } from '@/lib/api';

interface Claim { storeId: string; storeName?: string; domain?: string; orderId?: string }

/** Landing page for the SES magic link: shows what is waiting, then hands off to the claim wizard. */
export default function ClaimPage() {
  return <Suspense fallback={<p className="muted">Loading…</p>}><Claim /></Suspense>;
}

function Claim() {
  const token = useSearchParams().get('token') ?? '';
  const [c, setC] = useState<Claim | null>(null);
  const [err, setErr] = useState('');
  useEffect(() => { api<Claim>(`/v1/claims/${encodeURIComponent(token)}`).then(setC).catch((e) => setErr(e.message)); }, [token]);
  if (err) return <p className="err" role="alert">{err}</p>;
  if (!c) return <p className="muted">Loading…</p>;
  return (
    <>
      <h1>An AI agent paid for an order at {c.storeName ?? c.domain}</h1>
      <p>Claim your store to receive the funds and see the order in your dashboard. It takes about a minute: prove you own <strong>{c.domain}</strong>, then connect your store.</p>
      <Link className="btn" href={`/dashboard/?id=${c.storeId}`}>Claim my store</Link>
    </>
  );
}
