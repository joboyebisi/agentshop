#!/usr/bin/env python3
"""A deliberately 'old school' online shop for testing: plain HTML, no JSON API, no Shopify/Woo.

Product pages use three different markups (JSON-LD, microdata, bare HTML) like real traditional sites do.
    python scripts/tradshop.py            # serves http://127.0.0.1:8081
"""
import http.server
import sys

SHOP = "Kano Leather & Co"
PRODUCTS = [  # slug, name, price, description, stock?, markup
    ("tote-bag", "Handwoven Leather Tote", "129.00", "Full-grain leather tote with brass fittings.", True, "jsonld"),
    ("card-holder", "Slim Card Holder", "34.50", "Holds six cards. Vegetable-tanned leather.", True, "jsonld"),
    ("belt-brown", "Classic Brown Belt", "49.00", "Hand-stitched 35mm belt.", True, "jsonld"),
    ("wallet-bifold", "Bifold Wallet", "58.00", "Eight card slots and a coin pocket.", False, "jsonld"),
    ("key-fob", "Leather Key Fob", "12.00", "Solid brass ring.", True, "micro"),
    ("passport-cover", "Passport Cover", "27.00", "Fits all standard passports.", True, "micro"),
    ("laptop-sleeve", "13 inch Laptop Sleeve", "79.00", "Felt-lined, magnetic closure.", True, "bare"),
    ("dog-lead", "Braided Dog Lead", "31.00", "Strong braided leather, 1.2m.", True, "bare"),
]


def _page(title: str, body: str, head: str = "") -> str:
    return (f"<!doctype html><html><head><meta charset='utf-8'><title>{title} | {SHOP}</title>{head}</head><body>"
            f"<header><a href='/'>{SHOP}</a> <nav><a href='/shop.html'>Shop</a></nav></header>{body}"
            f"<footer>&copy; {SHOP}</footer></body></html>")


def _product(slug, name, price, desc, stock, markup, origin) -> str:
    avail = "https://schema.org/InStock" if stock else "https://schema.org/OutOfStock"
    img = f"{origin}/img/{slug}.jpg"
    cart = "<button class='add_to_cart'>Add to cart</button>" if stock else "<p>Out of stock</p>"
    if markup == "jsonld":
        ld = ('{"@context":"https://schema.org","@type":"Product","name":"%s","sku":"%s","description":"%s","image":"%s",'
              '"offers":{"@type":"Offer","price":"%s","priceCurrency":"USD","availability":"%s"}}' % (name, slug.upper(), desc, img, price, avail))
        return _page(name, f"<h1>{name}</h1><p>{desc}</p><p>${price}</p>{cart}", f"<script type='application/ld+json'>{ld}</script>")
    if markup == "micro":
        return _page(name, f"<div itemscope itemtype='https://schema.org/Product'><h1 itemprop='name'>{name}</h1>"
                           f"<img itemprop='image' src='{img}'><p itemprop='description'>{desc}</p>"
                           f"<div itemprop='offers' itemscope itemtype='https://schema.org/Offer'><meta itemprop='priceCurrency' content='USD'>"
                           f"<span itemprop='price' content='{price}'>${price}</span><link itemprop='availability' href='{avail}'></div>{cart}</div>")
    return _page(name, f"<h1>{name}</h1><img src='{img}'><p>{desc}</p><p class='price'>Price: ${price}</p>{cart}")


def make_site(origin: str = "http://127.0.0.1:8081") -> dict[str, tuple[str, str]]:
    site = {}
    for p in PRODUCTS:
        site[f"/products/{p[0]}.html"] = ("text/html", _product(*p, origin))
    items = "".join(f"<li><a href='/products/{p[0]}.html'>{p[1]}</a> from ${p[2]}</li>" for p in PRODUCTS)
    site["/shop.html"] = ("text/html", _page("Shop", f"<h1>All products</h1><ul>{items}</ul>"))
    site["/"] = ("text/html", _page("Home", f"<h1>Welcome to {SHOP}</h1><p>Handmade leather goods from Kano since 1998.</p><a href='/shop.html'>Browse the shop</a>"))
    site["/sitemap.xml"] = ("application/xml", "<urlset>" + "".join(f"<url><loc>{origin}/products/{p[0]}.html</loc></url>" for p in PRODUCTS) + f"<url><loc>{origin}/shop.html</loc></url></urlset>")
    site["/robots.txt"] = ("text/plain", "User-agent: *\nAllow: /\n")
    return site


class Handler(http.server.BaseHTTPRequestHandler):
    site: dict = {}

    def do_GET(self):
        path = self.path.split("?")[0]
        hit = self.site.get(path)
        if not hit:
            self.send_response(404); self.end_headers(); return
        self.send_response(200)
        self.send_header("Content-Type", hit[0] + "; charset=utf-8"); self.end_headers()
        self.wfile.write(hit[1].encode())

    def log_message(self, *a):
        pass


def start_background(port: int = 0):
    """Start the shop on a free port in a thread; returns (server, origin)."""
    import threading
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    origin = f"http://127.0.0.1:{srv.server_address[1]}"
    Handler.site = make_site(origin)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, origin


def serve(port: int = 8081):
    Handler.site = make_site(f"http://127.0.0.1:{port}")
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"{SHOP} test store on http://127.0.0.1:{port}")
    srv.serve_forever()


if __name__ == "__main__":
    serve(int(sys.argv[1]) if len(sys.argv) > 1 else 8081)
