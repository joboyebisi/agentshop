export interface AppConfig { apiUrl: string; userPoolId: string; userPoolClientId: string; authDomain?: string; googleEnabled?: boolean }

let cached: Promise<AppConfig> | null = null;

/** Runtime config (/config.json is written at deploy time), so one build works for any environment. */
export function getConfig(): Promise<AppConfig> {
  cached ??= (async () => {
    const env: AppConfig = {
      apiUrl: (process.env.NEXT_PUBLIC_API_URL ?? '').replace(/\/$/, ''),
      userPoolId: process.env.NEXT_PUBLIC_USER_POOL_ID ?? '',
      userPoolClientId: process.env.NEXT_PUBLIC_USER_POOL_CLIENT_ID ?? '',
      authDomain: process.env.NEXT_PUBLIC_AUTH_DOMAIN, googleEnabled: Boolean(process.env.NEXT_PUBLIC_AUTH_DOMAIN),
    };
    if (env.apiUrl) return env;
    const res = await fetch('/config.json', { cache: 'no-store' });
    const c = await res.json();
    return { ...c, apiUrl: String(c.apiUrl).replace(/\/$/, '') };
  })();
  return cached;
}
