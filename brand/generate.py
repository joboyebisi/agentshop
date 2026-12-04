#!/usr/bin/env python3
"""Generate the brand kit (logo, favicon, app icons, social card) from one name and one palette.

    python brand/generate.py                 # uses NAME below
    python brand/generate.py --name Shopwise # regenerate everything for a new name

Writes SVGs to brand/out/ and copies the web assets into apps/web/public/. PNG rendering: brand/render.mjs.
The mark is a shopping bag whose handle is a link between two nodes: commerce, carried by a network of agents.
"""
import argparse
import pathlib
import shutil

ROOT = pathlib.Path(__file__).resolve().parent
OUT = ROOT / "out"
PUBLIC = ROOT.parent / "apps" / "web" / "public"

NAME = "AgentShop"
INK, PAPER, SIGNAL, SIGNAL_LIGHT = "#17140F", "#F6F3EC", "#0E7A4B", "#7FD3A6"


def mark(fg: str, accent: str, bg: str | None = None, size: int = 64, radius: int = 14) -> str:
    """64x64 mark. Bag body + handle drawn as an arc between two nodes."""
    tile = f'<rect width="64" height="64" rx="{radius}" fill="{bg}"/>' if bg else ""
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 64 64">{tile}'
            f'<path d="M14 24h36l-3.2 26.4A4 4 0 0 1 42.8 54H21.2a4 4 0 0 1-4-3.6Z" fill="{fg}"/>'
            f'<path d="M23 24v-3a9 9 0 0 1 18 0v3" fill="none" stroke="{accent}" stroke-width="4" stroke-linecap="round"/>'
            f'<circle cx="23" cy="25" r="4.2" fill="{accent}"/><circle cx="41" cy="25" r="4.2" fill="{accent}"/>'
            '</svg>')


def wordmark(name: str, fg: str, accent: str, bg: str | None = None) -> str:
    """Mark + name. The name is set in the display serif, with the second word in italic signal green."""
    split = next((i for i in range(1, len(name)) if name[i].isupper()), len(name))
    a, b = name[:split], name[split:]
    width = 84 + int(len(name) * 23.5)
    bgrect = f'<rect width="{width}" height="80" fill="{bg}"/>' if bg else ""
    inner = mark(fg, accent, None, 56).replace('<svg xmlns="http://www.w3.org/2000/svg" width="56" height="56" viewBox="0 0 64 64">', "").replace("</svg>", "")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="80" viewBox="0 0 {width} 80">{bgrect}'
            f'<g transform="translate(8 10) scale(0.875)">{inner}</g>'
            f'<text x="72" y="54" font-family="Instrument Serif, Georgia, serif" font-size="44" fill="{fg}" letter-spacing="-0.5">{a}'
            f'<tspan font-style="italic" fill="{accent}">{b}</tspan></text></svg>')


def social(name: str, tagline: str) -> str:
    inner = mark(PAPER, SIGNAL_LIGHT, None, 120).replace('<svg xmlns="http://www.w3.org/2000/svg" width="120" height="120" viewBox="0 0 64 64">', "").replace("</svg>", "")
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630">'
            f'<rect width="1200" height="630" fill="{INK}"/>'
            f'<g transform="translate(96 96) scale(1.9)">{inner}</g>'
            f'<text x="96" y="360" font-family="Instrument Serif, Georgia, serif" font-size="96" fill="{PAPER}">{name}</text>'
            f'<text x="96" y="440" font-family="Geist, Helvetica, Arial, sans-serif" font-size="40" fill="#CFC8B8">{tagline}</text>'
            f'<text x="96" y="548" font-family="Geist Mono, monospace" font-size="24" fill="{SIGNAL_LIGHT}">MCP · x402 · verified merchants</text></svg>')


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", default=NAME)
    ap.add_argument("--tagline", default="Let AI agents shop your store.")
    a = ap.parse_args()
    OUT.mkdir(exist_ok=True)
    files = {
        "mark.svg": mark(INK, SIGNAL),
        "mark-reverse.svg": mark(PAPER, SIGNAL_LIGHT),
        "app-icon.svg": mark(PAPER, SIGNAL_LIGHT, INK, 512, 14),
        "favicon.svg": ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><style>.b{fill:%s}.a{fill:%s;stroke:%s}'
                        '@media (prefers-color-scheme:dark){.b{fill:%s}.a{fill:%s;stroke:%s}}</style>'
                        '<path class="b" d="M12 22h40l-3.5 29a4.4 4.4 0 0 1-4.4 3.9H19.9a4.4 4.4 0 0 1-4.4-3.9Z"/>'
                        '<path class="a" d="M22 22v-3a10 10 0 0 1 20 0v3" fill="none" stroke-width="5" stroke-linecap="round" style="fill:none"/>'
                        '<circle class="a" cx="22" cy="23" r="5" style="stroke:none"/><circle class="a" cx="42" cy="23" r="5" style="stroke:none"/></svg>'
                        % (INK, SIGNAL, SIGNAL, PAPER, SIGNAL_LIGHT, SIGNAL_LIGHT)),
        "logo.svg": wordmark(a.name, INK, SIGNAL),
        "logo-reverse.svg": wordmark(a.name, PAPER, SIGNAL_LIGHT, INK),
        "og.svg": social(a.name, a.tagline),
    }
    for fn, svg in files.items():
        (OUT / fn).write_text(svg, encoding="utf-8")
    PUBLIC.mkdir(parents=True, exist_ok=True)
    for fn in ("favicon.svg", "logo.svg", "logo-reverse.svg", "mark.svg"):
        shutil.copy(OUT / fn, PUBLIC / fn)
    (PUBLIC / "site.webmanifest").write_text(
        '{"name":"%s","short_name":"%s","icons":[{"src":"/icon-192.png","sizes":"192x192","type":"image/png"},'
        '{"src":"/icon-512.png","sizes":"512x512","type":"image/png"},{"src":"/icon-512.png","sizes":"512x512","type":"image/png","purpose":"maskable"}],'
        '"theme_color":"%s","background_color":"%s","display":"standalone"}' % (a.name, a.name, INK, PAPER), encoding="utf-8")
    print(f"brand kit for {a.name}: {', '.join(files)} -> {OUT}")


if __name__ == "__main__":
    main()
