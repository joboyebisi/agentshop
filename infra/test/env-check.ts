/**
 * Regression check on synthesized templates (run after `cdk synth`): every Lambda that can sign a manifest
 * (has SIGNING_KEY_ARN) must also receive the x402 network and escrow wallet settings, or new stores would
 * advertise no payment rail.
 */
import * as fs from 'fs';
import * as path from 'path';

const dir = path.join(__dirname, '..', 'cdk.out');
let checked = 0;
const bad: string[] = [];
for (const f of fs.readdirSync(dir).filter((n) => n.endsWith('.template.json'))) {
  const t = JSON.parse(fs.readFileSync(path.join(dir, f), 'utf8'));
  for (const [id, r] of Object.entries<any>(t.Resources ?? {})) {
    const env = r.Type === 'AWS::Lambda::Function' ? r.Properties?.Environment?.Variables : undefined;
    if (env && 'SIGNING_KEY_ARN' in env) {
      checked++;
      for (const k of ['X402_NETWORK', 'PLATFORM_ESCROW_WALLET']) if (!(k in env)) bad.push(`${f}:${id} is missing ${k}`);
    }
  }
}
if (checked < 6) bad.push(`expected at least 6 signing functions, found ${checked}`);
if (bad.length) { console.error(bad.join('\n')); process.exit(1); }
console.log(`env-check ok: ${checked} signing functions have x402 settings`);
