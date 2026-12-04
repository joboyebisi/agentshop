/** Plays the part of an AI agent against the sandbox MCP URL, so merchants can test without leaving the page. */
export async function simulateAgentPurchase(mcpUrl: string, query: string, qty = 3): Promise<{ summary: string }> {
  let id = 0;
  const rpc = async (method: string, params: object = {}) => {
    const res = await fetch(mcpUrl, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ jsonrpc: '2.0', id: ++id, method, params }),
    });
    const j = await res.json();
    if (j.error) throw new Error(j.error.message);
    return j.result;
  };
  const call = async (name: string, args: object) => {
    const r = await rpc('tools/call', { name, arguments: args });
    if (r.isError) throw new Error(r.content?.[0]?.text ?? 'The store refused that step');
    return r.structuredContent;
  };
  await rpc('initialize', { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'agentmesh-demo', version: '1' } });
  const found = (await call('search_catalog', { query })).products;
  if (!found.length) throw new Error(`Nothing matched “${query}”`);
  const p = found.find((x: { inStock: boolean }) => x.inStock) ?? found[0];
  const quote = await call('negotiate_quote', { items: [{ sku: p.sku, qty }], askPercent: 10 });
  const receipt = await call('buy', { items: [{ sku: p.sku, qty }], quoteToken: quote.token });
  return { summary: `${qty} × ${p.name} for ${receipt.total} ${receipt.currency}` };
}

export const isLocal = (url: string) => /^https?:\/\/(localhost|127\.0\.0\.1)/.test(url);
