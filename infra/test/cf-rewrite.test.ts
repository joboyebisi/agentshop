/**
 * Guards the CloudFront viewer-request function: extracts the inline code from web-stack.ts exactly as CDK will ship it,
 * runs it, and checks the routing. Run: npx ts-node test/cf-rewrite.test.ts
 */
import * as fs from 'fs';
import * as path from 'path';

const src = fs.readFileSync(path.join(__dirname, '..', 'lib', 'web-stack.ts'), 'utf8');
const m = src.match(/fromInline\(`([\s\S]*?)`\)/);
if (!m) throw new Error('inline function not found');
const code: string = eval('`' + m[1] + '`'); // same template-string processing TypeScript applies
// eslint-disable-next-line @typescript-eslint/no-implied-eval
const handler = new Function(`${code}; return handler;`)();
const cases: [string, string][] = [
  ['/', '/index.html'], ['/dashboard/', '/dashboard/index.html'], ['/dashboard', '/dashboard/index.html'],
  ['/s/mawu', '/s/index.html'], ['/s/mawu/', '/s/index.html'], ['/s/', '/s/index.html'], ['/og.png', '/og.png'],
  ['/_next/static/x.js', '/_next/static/x.js'], ['/s/mawu/extra', '/s/mawu/extra/index.html'],
];
let bad = 0;
for (const [inp, want] of cases) {
  const got = handler({ request: { uri: inp } }).uri;
  if (got !== want) { bad++; console.error(`FAIL ${inp} -> ${got} (want ${want})`); }
}
if (bad) process.exit(1);
console.log(`cf-rewrite ok (${cases.length} cases)`);
