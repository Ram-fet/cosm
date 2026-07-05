#!/usr/bin/env python3
"""
Cosmetics store scraper pipeline.

Input : JSON list of stores, e.g. stores.json
    [{"name": "Store Name", "url": "https://example.com"}, ...]

Output: SQLite database (default: cosmetics.db) with tables
    stores, products, listings  + a price_comparison view.

Usage:
    python pipeline.py --stores stores.json --db cosmetics.db
    python pipeline.py --stores stores.json --db cosmetics.db --max-pages 5

Notes:
- No platform is assumed for any store. scrape_store() auto-detects what's
  actually there at scrape time: Shopify's /products.json, then the
  WooCommerce Store API, then generic sitemap + schema.org JSON-LD - each is
  a live probe, not a guess. If a store returns nothing under all three,
  register a small site-specific scraper for it in CUSTOM_SCRAPERS.
- Be a good citizen: this script sleeps briefly between requests and identifies
  itself with a normal browser User-Agent. Respect each site's robots.txt / ToS.
"""

import argparse
import html
import json
import re
import sqlite3
import sys
import time
import unicodedata
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from rapidfuzz import fuzz

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; CosmeticsResearchBot/1.0; "
                  "+https://example.com/bot-info)"
}
REQUEST_TIMEOUT = 15
SLEEP_BETWEEN_REQUESTS = 0.6

SIZE_PATTERN = re.compile(
    r"\b\d+[.,]?\d*\s?(ml|g|kg|l|oz|fl\.?oz|gr|gm)\b", re.IGNORECASE
)
NOISE_WORDS = {"nouveau", "new", "promo", "sale", "précommander", "en vente"}


# --------------------------------------------------------------------------
# HTTP helpers
# --------------------------------------------------------------------------

def get(url, retries=1, **kwargs):
    """GET with timeout/UA baked in; returns Response or None on failure.
    Retries once on a fresh connection after a transient timeout, since
    single connect/read timeouts are common noise on these sites."""
    for attempt in range(retries + 1):
        try:
            resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT, **kwargs)
            time.sleep(SLEEP_BETWEEN_REQUESTS)
            if resp.status_code == 200:
                return resp
            return None
        except requests.RequestException as e:
            if attempt < retries:
                continue
            print(f"    [warn] request failed for {url}: {e}")
            return None


def parse_price(raw):
    """
    Turn strings like 'DA 4.150,00', '3.900,00 د.ج', '€36,00', '4,500.00'
    into a float. Returns None if nothing numeric found.
    """
    if raw is None:
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    raw_str = str(raw)
    # Extract just the numeric run (must start and end on a digit) so stray
    # punctuation from currency abbreviations - e.g. the '.' inside the
    # Arabic "\u062f.\u062c" (DA) - never leaks into the number.
    match = re.search(r"\d[\d.,]*\d|\d", raw_str)
    if not match:
        return None
    s = match.group(0)
    # Heuristic: if both '.' and ',' present, the last one is the decimal sep
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        # only ',' present -> decimal sep if exactly 2 digits follow it, else thousands sep
        parts = s.split(",")
        if len(parts[-1]) == 2:
            s = "".join(parts[:-1]).replace(",", "") + "." + parts[-1]
        else:
            s = s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def detect_currency(raw):
    if raw is None:
        return "DZD"
    s = str(raw)
    if "€" in s or "EUR" in s.upper():
        return "EUR"
    if "$" in s:
        return "USD"
    if "DA" in s.upper() or "DZD" in s.upper() or "د.ج" in s or "دج" in s:
        return "DZD"
    return "DZD"


def normalize_name(title, brand=None):
    """Lowercase, strip accents/sizes/noise words -> used for fuzzy matching."""
    if not title:
        return ""
    t = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode()
    t = t.lower()
    t = SIZE_PATTERN.sub(" ", t)
    t = re.sub(r"[^a-z0-9\s]", " ", t)
    words = [w for w in t.split() if w not in NOISE_WORDS]
    if brand:
        b = unicodedata.normalize("NFKD", brand).encode("ascii", "ignore").decode().lower()
        words = [w for w in words if w != b]
    return " ".join(words).strip()


# --------------------------------------------------------------------------
# Scrapers - each returns a list of dicts with a common shape:
# {title, brand, price, compare_at_price, currency, description, image_url,
#  product_url, sku, in_stock, category}
#
# scrape_shopify/scrape_woocommerce_store_api are live capability probes,
# not platform assumptions: scrape_store() just tries each store's public
# API and uses whichever one actually responds with real product data.
# --------------------------------------------------------------------------

def scrape_shopify(base_url, max_pages=20):
    items = []
    for page in range(1, max_pages + 1):
        url = urljoin(base_url, f"/products.json?limit=250&page={page}")
        resp = get(url)
        if not resp:
            break
        try:
            data = json.loads(resp.content)
        except ValueError:
            break
        products = data.get("products", [])
        if not products:
            break
        for p in products:
            variants = p.get("variants", [])
            prices = [parse_price(v.get("price")) for v in variants if v.get("price")]
            compare_prices = [parse_price(v.get("compare_at_price"))
                               for v in variants if v.get("compare_at_price")]
            price = min([x for x in prices if x is not None], default=None)
            compare_price = max([x for x in compare_prices if x is not None], default=None)
            in_stock = any(v.get("available") for v in variants) if variants else None
            image = p.get("images", [{}])[0].get("src") if p.get("images") else None
            desc = BeautifulSoup(p.get("body_html") or "", "html.parser").get_text(" ", strip=True)
            items.append({
                "title": p.get("title"),
                "brand": p.get("vendor"),
                "price": price,
                "compare_at_price": compare_price,
                "currency": "DZD",
                "description": desc[:2000],
                "image_url": image,
                "product_url": urljoin(base_url, f"/products/{p.get('handle')}"),
                "sku": (variants[0].get("sku") if variants else None),
                "in_stock": in_stock,
                "category": p.get("product_type"),
            })
        if len(products) < 250:
            break
    if items:
        print(f"    shopify: {len(items)} products")
    return items


def scrape_woocommerce_store_api(base_url, max_pages=20):
    items = []
    for page in range(1, max_pages + 1):
        url = urljoin(base_url, f"/wp-json/wc/store/v1/products?per_page=100&page={page}")
        resp = get(url)
        if not resp:
            break
        try:
            products = json.loads(resp.content)
        except ValueError:
            break
        if not isinstance(products, list) or not products:
            break
        for p in products:
            prices = p.get("prices", {}) or {}
            raw_minor_unit = prices.get("currency_minor_unit")
            minor_unit = int(raw_minor_unit) if raw_minor_unit is not None else 2
            divisor = 10 ** minor_unit

            def to_amount(v):
                try:
                    return float(v) / divisor if v not in (None, "") else None
                except (TypeError, ValueError):
                    return None

            price = to_amount(prices.get("price"))
            regular = to_amount(prices.get("regular_price"))
            desc = BeautifulSoup(p.get("description") or p.get("short_description") or "",
                                  "html.parser").get_text(" ", strip=True)
            image = None
            if p.get("images"):
                image = p["images"][0].get("src")
            categories = ", ".join(c.get("name", "") for c in p.get("categories", []) or [])
            items.append({
                "title": html.unescape(p.get("name") or ""),
                "brand": None,
                "price": price,
                "compare_at_price": regular if regular and regular != price else None,
                "currency": prices.get("currency_code", "DZD"),
                "description": desc[:2000],
                "image_url": image,
                "product_url": p.get("permalink"),
                "sku": p.get("sku"),
                "in_stock": (p.get("is_in_stock") if "is_in_stock" in p
                             else (p.get("stock_status") == "instock")),
                "category": categories,
            })
        if len(products) < 100:
            break
    if items:
        print(f"    woocommerce-api: {len(items)} products")
    return items


def extract_breadcrumb_category(soup):
    """Look for schema.org BreadcrumbList JSON-LD and join crumb names into
    a 'Cat > Subcat' string, skipping the first crumb (home/root)."""
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except (ValueError, TypeError):
            continue
        candidates = data if isinstance(data, list) else [data]
        for entry in candidates:
            graph = entry.get("@graph") if isinstance(entry, dict) else None
            nodes = graph if graph else [entry]
            for node in nodes:
                if not isinstance(node, dict):
                    continue
                if node.get("@type") in ("BreadcrumbList", ["BreadcrumbList"]):
                    items = sorted(
                        node.get("itemListElement", []),
                        key=lambda el: el.get("position", 0),
                    )
                    names = [el.get("name") or (el.get("item") or {}).get("name")
                             for el in items]
                    names = [n for n in names if n]
                    if len(names) > 1:
                        return " > ".join(names[1:-1] or names[1:])
    return None


def extract_jsonld_products(html, page_url):
    """Look for schema.org Product markup embedded as JSON-LD."""
    soup = BeautifulSoup(html, "html.parser")
    found = []
    breadcrumb_category = extract_breadcrumb_category(soup)
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except (ValueError, TypeError):
            continue
        candidates = data if isinstance(data, list) else [data]
        for entry in candidates:
            graph = entry.get("@graph") if isinstance(entry, dict) else None
            nodes = graph if graph else [entry]
            for node in nodes:
                if not isinstance(node, dict):
                    continue
                if node.get("@type") in ("Product", ["Product"]):
                    offers = node.get("offers", {})
                    if isinstance(offers, list):
                        offers = offers[0] if offers else {}
                    found.append({
                        "title": node.get("name"),
                        "brand": (node.get("brand", {}) or {}).get("name")
                                 if isinstance(node.get("brand"), dict) else node.get("brand"),
                        "price": parse_price(offers.get("price")),
                        "compare_at_price": None,
                        "currency": offers.get("priceCurrency", "DZD"),
                        "description": (node.get("description") or "")[:2000],
                        "image_url": node.get("image") if isinstance(node.get("image"), str)
                                     else (node.get("image", [None]) or [None])[0],
                        "product_url": node.get("url", page_url),
                        "sku": node.get("sku"),
                        "in_stock": "instock" in str(offers.get("availability", "")).lower()
                                    if offers.get("availability") else None,
                        "category": node.get("category") or breadcrumb_category,
                    })
    return found


def _path_matches(url, keywords):
    """Check keywords against the URL's path only, not the full URL - a
    domain like minasbeauty.shop otherwise falsely matches every URL on it
    just because 'shop' appears in the hostname."""
    path = urlparse(url).path.lower()
    return any(k in path for k in keywords)


def discover_sitemap_urls_from_robots(base_url):
    """Read the 'Sitemap:' directives from robots.txt, if any - the
    standards-based way a site advertises its real sitemap location(s),
    which is often not at any of the commonly-guessed paths."""
    resp = get(urljoin(base_url, "/robots.txt"))
    if not resp:
        return []
    return [
        line.split(":", 1)[1].strip()
        for line in resp.text.splitlines()
        if line.lower().startswith("sitemap:")
    ]


def discover_urls_from_sitemap(base_url, keyword_filters=("product", "produit", "shop")):
    """Try robots.txt-declared sitemaps, then common guessed locations, and
    pull out likely product page URLs."""
    candidates = discover_sitemap_urls_from_robots(base_url) + [
        urljoin(base_url, p)
        for p in ("/sitemap.xml", "/sitemap_index.xml", "/product-sitemap.xml")
    ]
    product_urls = []
    for sitemap_url in candidates:
        resp = get(sitemap_url)
        if not resp:
            continue
        soup = BeautifulSoup(resp.content, "xml")
        locs = [loc.get_text(strip=True) for loc in soup.find_all("loc")]
        # If this is a sitemap index, recurse into sub-sitemaps that look
        # product-related first (a site can have far more than 10 sub-sitemaps
        # and the product ones aren't always at the front of the list).
        sub_sitemaps = [u for u in locs if u.endswith(".xml")]
        sub_sitemaps.sort(key=lambda u: not _path_matches(u, ("product", "shop")))
        for sm in sub_sitemaps[:20]:
            if _path_matches(sm, ("product", "shop")):
                sresp = get(sm)
                if sresp:
                    ssoup = BeautifulSoup(sresp.content, "xml")
                    locs += [loc.get_text(strip=True) for loc in ssoup.find_all("loc")]
        product_urls += [u for u in locs if _path_matches(u, keyword_filters)]
        if product_urls:
            break
    return list(dict.fromkeys(product_urls))  # dedupe, keep order


def scrape_generic_jsonld(base_url, max_products=150):
    items = []
    urls = discover_urls_from_sitemap(base_url)
    if not urls:
        print("    [warn] no sitemap product URLs found for generic scrape")
        return items
    for u in urls[:max_products]:
        resp = get(u)
        if not resp:
            continue
        found = extract_jsonld_products(resp.content, u)
        items.extend(found)
    print(f"    generic JSON-LD: {len(items)} products from {min(len(urls), max_products)} pages")
    return items


# Site-specific scrapers for stores whose pages don't expose sitemap-visible
# JSON-LD. Register a function here keyed by the store's url (as it appears
# in stores.json) to override the generic scraper for that one store, e.g.:
#   CUSTOM_SCRAPERS = {"https://example.com": my_custom_scrape_function}
CUSTOM_SCRAPERS = {}


def scrape_store(store, max_pages=20):
    """Use a registered custom scraper for this store if there is one.
    Otherwise auto-detect: try Shopify's public API, then WooCommerce's,
    using whichever one actually responds with real product data - no
    platform hint needed - and fall back to generic sitemap + JSON-LD."""
    base_url = store["url"].rstrip("/")
    custom = CUSTOM_SCRAPERS.get(base_url) or CUSTOM_SCRAPERS.get(store["url"])
    if custom:
        return custom(base_url, max_pages=max_pages)

    items = scrape_shopify(base_url, max_pages=max_pages)
    if items:
        return items

    items = scrape_woocommerce_store_api(base_url, max_pages=max_pages)
    if items:
        return items

    return scrape_generic_jsonld(base_url)


# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------

def init_db(db_path, schema_path="schema.sql"):
    conn = sqlite3.connect(db_path)
    with open(schema_path, "r", encoding="utf-8") as f:
        conn.executescript(f.read())
    conn.commit()
    return conn


def upsert_store(conn, name, url):
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO stores (name, url, scraped_at) VALUES (?, ?, ?) "
        "ON CONFLICT(url) DO UPDATE SET scraped_at=excluded.scraped_at",
        (name, url, datetime.now(timezone.utc).isoformat()),
    )
    conn.commit()
    cur.execute("SELECT id FROM stores WHERE url = ?", (url,))
    return cur.fetchone()[0]


def insert_listing(conn, store_id, item):
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO listings
           (store_id, title_raw, brand, price, currency, compare_at_price,
            description, image_url, product_url, sku, in_stock, category, scraped_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            store_id, item.get("title"), item.get("brand"), item.get("price"),
            item.get("currency", "DZD"), item.get("compare_at_price"),
            item.get("description"), item.get("image_url"), item.get("product_url"),
            item.get("sku"), item.get("in_stock"), item.get("category"),
            datetime.now(timezone.utc).isoformat(),
        ),
    )
    conn.commit()
    return cur.lastrowid


def _most_common(values):
    """Most common non-null/non-empty value in an iterable, or None."""
    counts = {}
    for v in values:
        if v:
            counts[v] = counts.get(v, 0) + 1
    if not counts:
        return None
    return max(counts, key=counts.get)


def match_products(conn, threshold=88):
    """
    Fuzzy-match listings without a product_id against existing canonical
    products (and each other), linking same product across stores.
    """
    cur = conn.cursor()
    cur.execute("SELECT id, title_raw, brand FROM listings WHERE product_id IS NULL")
    unmatched = cur.fetchall()

    cur.execute("SELECT id, canonical_name, normalized_name FROM products")
    existing_products = cur.fetchall()  # (id, canonical_name, normalized_name)

    touched_product_ids = set()
    for listing_id, title_raw, brand in unmatched:
        norm = normalize_name(title_raw, brand)
        if not norm:
            continue
        best_id, best_score = None, 0
        for pid, cname, pnorm in existing_products:
            score = fuzz.token_sort_ratio(norm, pnorm)
            if score > best_score:
                best_id, best_score = pid, score
        if best_id and best_score >= threshold:
            product_id = best_id
        else:
            cur.execute(
                "INSERT INTO products (canonical_name, brand, normalized_name) VALUES (?,?,?)",
                (title_raw, brand, norm),
            )
            product_id = cur.lastrowid
            existing_products.append((product_id, title_raw, norm))
        cur.execute("UPDATE listings SET product_id = ? WHERE id = ?", (product_id, listing_id))
        touched_product_ids.add(product_id)
    conn.commit()

    # Recompute canonical brand/category as the most common non-null value
    # among each touched product's matched listings.
    for product_id in touched_product_ids:
        cur.execute(
            "SELECT brand, category FROM listings WHERE product_id = ?", (product_id,)
        )
        rows = cur.fetchall()
        brand = _most_common(b for b, _ in rows)
        category = _most_common(c for _, c in rows)
        cur.execute(
            "UPDATE products SET brand = ?, category = ? WHERE id = ?",
            (brand, category, product_id),
        )
    conn.commit()
    print(f"  matched {len(unmatched)} listings into {len(existing_products)} canonical products")


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--stores", default="stores.json", help="JSON file listing stores to scrape")
    ap.add_argument("--db", default="cosmetics.db", help="Output SQLite database path")
    ap.add_argument("--schema", default="schema.sql", help="SQL schema file")
    ap.add_argument("--max-pages", type=int, default=20, help="Max paginated pages per store")
    args = ap.parse_args()

    with open(args.stores, "r", encoding="utf-8") as f:
        stores = json.load(f)

    conn = init_db(args.db, args.schema)

    for store in stores:
        print(f"\n== {store['name']} ({store['url']}) ==")
        store_id = upsert_store(conn, store["name"], store["url"])
        items = scrape_store(store, max_pages=args.max_pages)
        if not items:
            print("  [warn] no products found - this store may need a custom scraper "
                  "registered in CUSTOM_SCRAPERS")
            continue
        for item in items:
            insert_listing(conn, store_id, item)
        print(f"  saved {len(items)} listings")

    print("\nMatching products across stores...")
    match_products(conn)

    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM listings")
    n_listings = cur.fetchone()[0]
    cur.execute("SELECT COUNT(*) FROM products")
    n_products = cur.fetchone()[0]
    print(f"\nDone. {n_listings} listings across {n_products} canonical products -> {args.db}")
    conn.close()


if __name__ == "__main__":
    sys.exit(main())
