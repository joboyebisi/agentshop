import sys
import pathlib

from agentmesh_common import extract, structured
from agentmesh_common.ssrf import FetchResult

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "scripts"))
import tradshop  # noqa: E402

ORIGIN = "http://shop.test"


def fetch(url, **kw):
    path = url.replace(ORIGIN, "").split("?")[0] or "/"
    hit = tradshop.make_site(ORIGIN).get(path)
    if not hit:
        return FetchResult(404, {}, b"", url)
    return FetchResult(200, {"content-type": hit[0]}, hit[1].encode(), url)


def test_traditional_store_imports_without_any_llm():
    products = extract.extract_html(ORIGIN, fetch, None, "none")
    by = {p["sku"]: p for p in products}
    assert len(products) == 8, sorted(by)
    assert by["TOTE-BAG"]["priceMin"] == "129.00" and by["TOTE-BAG"]["images"] == [f"{ORIGIN}/img/tote-bag.jpg"]
    assert by["WALLET-BIFOLD"]["inStock"] is False                      # JSON-LD OutOfStock honoured
    assert by["key-fob"]["priceMin"] == "12.00" and by["key-fob"]["name"] == "Leather Key Fob"   # microdata
    assert by["laptop-sleeve"]["priceMin"] == "79.00" and by["laptop-sleeve"]["priceCurrency"] == "USD"  # bare HTML heuristic
    assert all(p["sourceUrl"].startswith(ORIGIN) for p in products)


def test_methods_are_reported_per_page():
    site = tradshop.make_site(ORIGIN)
    got = {slug: structured.extract_page(site[f"/products/{slug}.html"][1], f"{ORIGIN}/products/{slug}.html")[1]
           for slug in ("tote-bag", "key-fob", "laptop-sleeve")}
    assert got == {"tote-bag": "json-ld", "key-fob": "microdata", "laptop-sleeve": "heuristic"}


def test_listing_and_home_pages_are_not_mistaken_for_products():
    site = tradshop.make_site(ORIGIN)
    for path in ("/shop.html", "/"):
        assert structured.extract_page(site[path][1], ORIGIN + path)[0] == []


def test_json_ld_graph_and_opengraph_variants():
    graph = '<script type="application/ld+json">{"@graph":[{"@type":"WebSite"},{"@type":["Product"],"name":"Lamp","offers":[{"price":"19.5","priceCurrency":"EUR"}]}]}</script>'
    p = structured.from_json_ld(graph, "https://x.com/p/lamp")[0]
    assert p["priceMin"] == "19.50" and p["priceCurrency"] == "EUR" and p["sku"] == "lamp"
    og = '<meta property="og:type" content="product"><meta property="og:title" content="Mug"><meta property="product:price:amount" content="8.00">'
    assert structured.from_opengraph(og, "https://x.com/mug")[0]["priceMin"] == "8.00"
