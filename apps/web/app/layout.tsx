import type { ReactNode } from 'react';
import Link from 'next/link';
import { Geist, Geist_Mono, Instrument_Serif } from 'next/font/google';
import { BRAND } from '@/lib/brand';
import './globals.css';

const serif = Instrument_Serif({ subsets: ['latin'], weight: '400', style: ['normal', 'italic'], variable: '--font-serif' });
const sans = Geist({ subsets: ['latin'], variable: '--font-sans' });
const mono = Geist_Mono({ subsets: ['latin'], variable: '--font-mono' });

export const metadata = {
  title: `${BRAND.name}: open your store to AI shoppers`,
  description: 'Paste your store address. We set up agent-ready commerce, let you test it with your own AI, then go live.',
  icons: { icon: [{ url: '/favicon.svg', type: 'image/svg+xml' }, { url: '/favicon-32.png', sizes: '32x32' }], apple: '/apple-touch-icon.png' },
  manifest: '/site.webmanifest',
  openGraph: { title: BRAND.name, description: BRAND.tagline, images: [{ url: '/og.png', width: 1200, height: 630 }] },
  twitter: { card: 'summary_large_image', images: ['/og.png'] },
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className={`${serif.variable} ${sans.variable} ${mono.variable}`}>
      <body>
        <header className="bar">
          <Link href="/" className="brand">{/* eslint-disable-next-line @next/next/no-img-element */}<img src="/mark.svg" width={28} height={28} alt="" aria-hidden />{BRAND.name}</Link>
          <nav aria-label="Primary"><a href="https://modelcontextprotocol.io" rel="noopener noreferrer">About MCP</a><a href="/account/">Your shops</a></nav>
        </header>
        <main>{children}</main>
      </body>
    </html>
  );
}
