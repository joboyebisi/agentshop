import { getConfig } from './config';

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) { super(message); }
}

export async function api<T>(path: string, init: RequestInit & { token?: string; json?: unknown } = {}): Promise<T> {
  const headers: Record<string, string> = { ...(init.headers as Record<string, string>) };
  if (init.json !== undefined) headers['Content-Type'] = 'application/json';
  if (init.token) headers['Authorization'] = init.token;
  const { apiUrl } = await getConfig();
  const res = await fetch(`${apiUrl}${path}`, {
    ...init, headers, body: init.json !== undefined ? JSON.stringify(init.json) : init.body, cache: 'no-store',
  });
  const text = await res.text();
  const data = text ? JSON.parse(text) : null;
  if (!res.ok) throw new ApiError(res.status, data?.error ?? 'error', data?.message ?? `Request failed (${res.status})`);
  return data as T;
}

export interface StoreStatus {
  storeId: string; name?: string; domain?: string; platform?: string; ingestionStatus: 'INGESTING' | 'COMPLETE' | 'FAILED';
  ingestionError?: string | null; trustTier?: string; productCount: number; paymentRails: string[];
  agentEndpoint?: string; mcpEndpoint?: string; manifestEndpoint?: string; catalogEndpoint?: string; ordersEndpoint?: string;
  hostedUrl?: string; existing?: boolean; stage?: 'DETECTED' | 'EXTRACTING' | 'SIGNED' | 'INDEXED' | 'CONNECTED';
  insights?: Insights | null; basePath?: string; detection?: { evidence: string[]; hostedOn?: string | null; cdn?: string | null } | null; analysis?: Analysis | null; readiness?: Readiness | null; authority?: { score: number; reasons: string[]; buyers: number } | null;
}

export interface Insights { headline: string; summary: string; strengths: string[]; risks: string[]; agentQueries: string[]; by: 'llm' | 'rules' }

export interface Recommendation { id: string; title: string; gain: number; affected: number; why: string; fix: string }
export interface Readiness { score: number; recommendations: Recommendation[] }

export interface Analysis {
  products: number; withImages: number; withDescription: number; inStock: number; stockTracked: number; pctImages: number;
  currency: string; methods: Record<string, number>; sample: { name: string; price: string; currency: string }[];
}

export interface Sandbox { token: string; mcpUrl: string; ordersUrl: string; expiresInDays: number }
export interface SandboxOrder { orderId: string; status: string; total: string; listTotal?: string; currency: string; createdAt: string; items: { name: string; qty: number }[] }

export interface Product {
  sku: string; name: string; description: string; price: string; currency: string; images: string[]; inStock: boolean;
}
