'use client';
import { useEffect, useState } from 'react';
import { BadgeCheck, Bot, ShieldAlert } from 'lucide-react';
import { CopyField } from '@/components/panels';
import { api, Product, StoreStatus } from '@/lib/api';
import { BRAND } from '@/lib/brand';

/** Public AgentShop page: /s/<handle> (CloudFront serves this file for every handle). */
export default function Shop() {
  const [handle, setHandle] = useState('');
  const [shop, setShop] = useState<StoreStatus | null>(null);
  const [products, setProducts] = useState<Product[]>([]);
  const [err, setErr] = useState('');
  useEffect(() => {
    const h = (window.location.pathname.match(/^\/s\/([a-z0-9-]+)/i)?.[1] ?? new URLSearchParams(window.location.search).get('h') ?? '').toLowerCase();
    setHandle(h);
    if (!h) { setErr('No shop name in this address.'); return; }
    api<StoreStatus>(`/v1/shops/${h}`).then(setShop).catch(() => setErr(`There is no ${BRAND.name} called “${h}”.`));
    api<{ products: Product[] }>(`/v1/shops/${h}/catalog?limit=60`).then((r) => setProducts(r.products)).catch(() => {});
  }, []);
  if (err) return <p className="err" role="alert">{err}</p>;
  if (!shop) return <p className="muted">Loading…</p>;
  const verified = shop.trustTier === 'TIER_2_DOMAIN_VERIFIED';
  const mcp = `${shop.agentEndpoint?.replace(/\/v1\/agents\/.*/, '')}/v1/shops/${handle}/mcp`;
  return (
    <>
      <span className="eyebrow"><i aria-hidden />{BRAND.name} · {handle}</span>
      <h1 className="display" style={{ fontSize: 'clamp(2.2rem,5vw,3.4rem)', marginBottom: 10 }}>{shop.name}</h1>
      <p><span className={`badge ${verified ? 'ok' : 'warn'}`}>{verified ? <BadgeCheck size={13} aria-hidden /> : <ShieldAlert size={13} aria-hidden />}{verified ? 'Verified merchant' : 'Unclaimed'}</span>{' '}
        <a className="muted" href={`https://${shop.domain}`} rel="noopener noreferrer">{shop.domain}</a> · {shop.productCount} products</p>
      <div className="panel">
        <h3><Bot size={16} style={{ verticalAlign: '-2px', marginRight: 8 }} aria-hidden />Shop here with your AI</h3>
        <p className="sub">Add this connector to ChatGPT, Claude or any MCP agent, then ask it to find and buy something.</p>
        <CopyField value={mcp} label="shop connector" />
      </div>
      <div className="grid" style={{ marginTop: 18 }}>
        {products.map((p) => (
          <div className="card" key={p.sku}>
            {p.images[0] && /* eslint-disable-next-line @next/next/no-img-element */ <img src={p.images[0]} alt={p.name} loading="lazy" referrerPolicy="no-referrer" />}
            <strong style={{ display: 'block', marginTop: 8 }}>{p.name}</strong>
            <span className="muted">{p.price} {p.currency}</span>
          </div>
        ))}
      </div>
    </>
  );
}
