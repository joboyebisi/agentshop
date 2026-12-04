'use client';
import { FormEvent, useCallback, useEffect, useRef, useState } from 'react';
import { ArrowUp, Bot, FlaskConical, Globe, Rocket, Search } from 'lucide-react';
import { api, Sandbox, SandboxOrder, StoreStatus } from '@/lib/api';
import Rich from './Rich';
import { Findings, GoLive, InsightsPanel, PLATFORM, Progress, ReadinessPanel, SandboxPanel } from './panels';

const DEMO = process.env.NEXT_PUBLIC_DEMO_SHOP_URL ?? '';
const URLISH = /^(https?:\/\/)?([a-z0-9-]+\.)+[a-z]{2,}(:\d+)?(\/\S*)?$/i;
const SUGGESTIONS = ['What should I fix first?', 'How do I rank higher in agent search?', 'What would an agent buy from me?'];

interface QA { q: string; a?: string; by?: string }

function Agent({ children }: { children: React.ReactNode }) {
  return <div className="row agent"><span className="avatar"><Bot size={18} aria-hidden /></span><div>{children}</div></div>;
}

export default function Chat() {
  const [input, setInput] = useState('');
  const [sent, setSent] = useState('');
  const [error, setError] = useState('');
  const [store, setStore] = useState<StoreStatus | null>(null);
  const [sandbox, setSandbox] = useState<Sandbox | null>(null);
  const [orders, setOrders] = useState<SandboxOrder[]>([]);
  const [qa, setQa] = useState<QA[]>([]);
  const [busy, setBusy] = useState(false);
  const endRef = useRef<HTMLDivElement>(null);

  const submit = useCallback(async (raw: string) => {
    const url = raw.trim();
    if (!url) return;
    setInput('');
    setBusy(true); setError(''); setSent(url); setStore(null); setSandbox(null); setOrders([]); setQa([]);
    try { setStore(await api<StoreStatus>('/v1/stores/ingest', { method: 'POST', json: { url } })); }
    catch (e) { setError(e instanceof Error ? e.message : 'Something went wrong'); setSent(''); }
    setBusy(false);
  }, []);

  const id = store?.storeId, status = store?.ingestionStatus;

  const ask = useCallback(async (question: string) => {
    if (!id) return;
    setInput('');
    setQa((x) => [...x, { q: question }]);
    try {
      const r = await api<{ answer: string; by: string }>(`/v1/stores/${id}/ask`, { method: 'POST', json: { question } });
      setQa((x) => x.map((e, i) => (i === x.length - 1 ? { ...e, a: r.answer, by: r.by } : e)));
    } catch (e) {
      setQa((x) => x.map((en, i) => (i === x.length - 1 ? { ...en, a: e instanceof Error ? e.message : 'I could not answer that.' } : en)));
    }
  }, [id]);

  useEffect(() => {
    if (!id || status !== 'INGESTING') return;
    const t = setInterval(async () => { try { setStore(await api<StoreStatus>(`/v1/stores/${id}`)); } catch { /* retry next tick */ } }, 1500);
    return () => clearInterval(t);
  }, [id, status]);

  useEffect(() => {
    if (!id || status !== 'COMPLETE' || sandbox) return;
    api<Sandbox>(`/v1/stores/${id}/sandbox`, { method: 'POST', json: {} }).then(setSandbox).catch(() => setError('Could not create your test connector.'));
  }, [id, status, sandbox]);

  const ordersUrl = sandbox?.ordersUrl;
  useEffect(() => {
    if (!ordersUrl) return;
    const tick = async () => { try { setOrders((await (await fetch(ordersUrl, { cache: 'no-store' })).json()).orders ?? []); } catch { /* ignore */ } };
    tick();
    const t = setInterval(tick, 2500);
    return () => clearInterval(t);
  }, [ordersUrl]);

  useEffect(() => { endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' }); }, [store?.stage, status, sandbox, orders.length, qa]);

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    const v = input.trim();
    if (!v) return;
    if (status === 'COMPLETE' && !URLISH.test(v)) ask(v); else submit(v);
  };

  const started = Boolean(sent);
  const host = (() => { try { return new URL(/^https?:\/\//.test(sent) ? sent : `https://${sent}`).host; } catch { return sent; } })();
  const first = store?.analysis?.sample?.[0]?.name ?? 'a product';
  const prompt = `Search my store for “${first}”, ask the seller for a discount on 3 of them, and buy them.`;
  const asking = status === 'COMPLETE';

  return (
    <>
      {!started && (
        <section className="hero">
          <span className="eyebrow"><i aria-hidden />Agentic commerce, set up for you</span>
          <h1 className="display">Let AI agents <em>shop</em> your store.</h1>
          <p className="lede">Paste your store address. I read your catalogue, give it a verified identity, and open it to ChatGPT, Claude and any agent that speaks MCP. You test it with your own AI before anything goes live.</p>
        </section>
      )}

      {started && (
        <div className="thread">
          <div className="row"><div className="me">{sent}</div></div>
          <Agent>
            <p className="say">{status === 'COMPLETE' ? <>Done. I found <strong>{store?.productCount} products</strong> on {PLATFORM[store?.platform ?? 'html']}{store?.basePath ? <> (the <code>{store.basePath}</code> market)</> : null}.</>
              : status === 'FAILED' ? <>I could not finish importing <strong>{host}</strong>.</> : <>Reading <strong>{host}</strong>…</>}</p>
            {store && <div className="panel"><Progress store={store} /></div>}
            {status === 'FAILED' && <p className="fine">Check the address and try again. If your site blocks automated visitors, sign in later and connect your store with one click instead.</p>}
          </Agent>
          {status === 'COMPLETE' && store?.insights && <Agent><p className="say">Here is my read on your store.</p><InsightsPanel i={store.insights} /></Agent>}
          {status === 'COMPLETE' && store?.analysis && <Agent><p className="say">And what an agent will see.</p><Findings a={store.analysis} /></Agent>}
          {status === 'COMPLETE' && store?.readiness && <Agent><p className="say">I also checked how <strong>ready your catalogue is for agents</strong>. Fixing the top items makes you easier to find.</p><ReadinessPanel r={store.readiness} /></Agent>}
          {sandbox && store && (
            <Agent>
              <p className="say">{orders.length ? <>Your AI just bought from your store. <strong>That is the whole loop.</strong></> : <>Now let’s prove it works. I made a <strong>private test connector</strong>. Add it to your AI and ask it to buy something.</>}</p>
              <SandboxPanel sandbox={sandbox} orders={orders} prompt={prompt} sampleQuery={first} />
            </Agent>
          )}
          {orders.length > 0 && store && <Agent><p className="say">Ready when you are.</p><GoLive store={store} /></Agent>}
          {asking && (
            <Agent>
              <p className="say">Ask me anything about your store, or paste another address.</p>
              <div className="suggest">{qa.length === 0 && SUGGESTIONS.map((s) => <button key={s} className="chip" onClick={() => ask(s)}>{s}</button>)}</div>
            </Agent>
          )}
          {qa.map((e, i) => (
            <div key={i} className="thread" style={{ gap: 12 }}>
              <div className="row"><div className="me" style={{ font: '.95rem var(--sans)' }}>{e.q}</div></div>
              <Agent>{e.a ? <div className="say answer"><Rich text={e.a} /></div> : <p className="wait" style={{ margin: 0 }}><span className="pulse" aria-hidden />Thinking…</p>}</Agent>
            </div>
          ))}
          <div ref={endRef} />
        </div>
      )}

      <form className="composer" onSubmit={onSubmit} style={started ? { marginTop: 28 } : undefined}>
        <Globe className="lead" size={19} aria-hidden />
        <input value={input} onChange={(e) => setInput(e.target.value)} aria-label={asking ? 'Ask a question or enter another store address' : 'Store address'}
               placeholder={asking ? 'Ask about your store, or paste another address' : started ? 'Try another store address' : 'yourstore.com'}
               inputMode="url" autoCapitalize="off" autoCorrect="off" spellCheck={false} autoFocus />
        <button className="send" disabled={busy || !input.trim()} aria-label="Send">{busy ? <span className="spin" style={{ borderColor: 'var(--paper)', borderTopColor: 'transparent' }} aria-hidden /> : <ArrowUp size={20} aria-hidden />}</button>
      </form>
      {error && <p className="err" role="alert" style={{ marginTop: 12 }}>{error}</p>}
      {!started && (
        <>
          {DEMO && <div className="chips"><button className="chip" onClick={() => { setInput(DEMO); submit(DEMO); }}><FlaskConical size={15} aria-hidden />Try a demo shop</button></div>}
          <p className="fine">Works with WooCommerce, Shopify and traditional websites. No plugin, no code changes. Include a market path like <code>/en-us</code> if your prices differ by market.</p>
          <ol className="path" aria-label="How it works">
            <li><span className="ico"><Search size={19} aria-hidden /></span><div><h3>I read your store</h3><p>I detect the platform, import products, prices and stock, and sign a machine-readable identity agents can verify.</p></div></li>
            <li><span className="ico"><FlaskConical size={19} aria-hidden /></span><div><h3>You test it with your own AI</h3><p>Add a private test connector to ChatGPT or Claude and watch it find, negotiate and buy. Test money only.</p></div></li>
            <li><span className="ico"><Rocket size={19} aria-hidden /></span><div><h3>You go live in one click</h3><p>Connect WooCommerce or Shopify, verify your domain, choose how you get paid. Orders land in your dashboard.</p></div></li>
          </ol>
        </>
      )}
    </>
  );
}
