// Live sign-in check against the deployed site (email + password through Cognito SRP).
import { chromium } from 'playwright';
const [, , email, password] = process.argv;
const WEB = 'https://d3a24ufjcfj8es.cloudfront.net';
const b = await chromium.launch();
const p = await b.newPage({ viewport: { width: 1200, height: 900 } });
const errs = [];
p.on('pageerror', (e) => errs.push(String(e)));
await p.goto(`${WEB}/account/`, { waitUntil: 'networkidle' });
console.log('google button shown:', await p.locator('button.google').isVisible());
await p.fill('input[type=email]', email);
await p.fill('input[type=password]', password);
await p.click('form.auth-form button.btn');
await p.waitForSelector('text=Your shops', { timeout: 30000 });
console.log('signed in:', (await p.locator('.row-between .muted').first().innerText()).trim());
console.log('add-a-store card:', await p.locator('.shopcard.add').isVisible());
const rbac = await p.evaluate(async () => {
  const key = Object.keys(localStorage).find((k) => k.endsWith('.idToken'));
  const tok = localStorage.getItem(key);
  const cfg = await (await fetch('/config.json')).json();
  const me = await (await fetch(`${cfg.apiUrl}/v1/me`, { headers: { Authorization: tok } })).json();
  const other = await fetch(`${cfg.apiUrl}/v1/stores/st_4ce2ff982b30690f/settings`, { headers: { Authorization: tok } });
  return { me: { email: me.email, groups: me.groups, stores: me.stores.length }, otherStoreStatus: other.status, otherStoreBody: (await other.json()).error };
});
console.log('me:', JSON.stringify(rbac.me), '| someone else\'s store ->', rbac.otherStoreStatus, rbac.otherStoreBody);
await p.screenshot({ path: 'out/account.png' });
console.log('errors:', JSON.stringify(errs));
await b.close();
