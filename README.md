# Algerian Cosmetics Price-Comparison Pipeline

Scrapes products + prices from a list of e-commerce stores and stores them
in SQLite, matching the same product across stores for price comparison.
An included API + React frontend let you search a product and see it
side-by-side across every store that carries it.

## Docker (easiest way to run the API + frontend)
```bash
docker compose up --build
```
Starts the API on `http://localhost:8000` and the React frontend on
`http://localhost:3000`. This is the recommended path if you don't want to
deal with `sentence-transformers`/PyTorch conflicting with other Python ML
setups on your machine (see below) - the backend image installs the
CPU-only PyTorch wheel (~200MB instead of the ~2GB+ default CUDA wheel) and
everything is isolated in the container.

- `cosmetics.db` is bind-mounted from the project root into the backend
  container, so it's the same file whether you scrape/embed/tag from Docker
  or locally, and survives `docker compose down`. If it doesn't exist yet,
  create an empty file first (`touch cosmetics.db`) - otherwise Docker will
  mount an empty *directory* at that path instead of a file.
- The downloaded CLIP model is cached in a named volume (`model_cache`) so
  it isn't re-downloaded on every container restart.
- Run the one-off pipeline/embedding/tagging scripts against the same
  containerized environment/DB with `docker compose run --rm backend ...`:
  ```bash
  docker compose run --rm backend python pipeline.py --stores stores.json --db cosmetics.db
  docker compose run --rm backend python tag_products.py --db cosmetics.db
  docker compose run --rm backend python embed_images.py --db cosmetics.db
  ```
- Rebuild after changing `requirements.txt` or the frontend's dependencies:
  `docker compose build`.
- Pointing the frontend at a different API host: pass
  `--build-arg VITE_API_URL=...` (it's a Vite *build-time* env var, baked
  into the JS bundle - see `frontend/Dockerfile`).

## Deploying to Render
Repo: https://github.com/Ram-fet/cosm

This deploys two services from `render.yaml` (a Render "Blueprint"):
- **`algeria-cosmetics-api`** - a Docker web service built from
  `Dockerfile.render`, *not* the main `Dockerfile`. It's a leaner image
  (~315MB vs. ~2GB) that skips `torch`/`sentence-transformers` entirely and
  bakes `cosmetics.db` straight into the image at build time, because:
  - Render's free web service tier has ~512MB RAM - not enough headroom for
    the CLIP model reverse image search needs, so `ENABLE_IMAGE_SEARCH=false`
    is set and the frontend hides the photo-upload UI accordingly
    (`GET /api/config`).
  - Render's free tier has no persistent disk, so there's nowhere to
    `docker compose run` the scraper against live storage - the DB is a
    snapshot from whatever `cosmetics.db` was committed at deploy time.
- **`algeria-cosmetics-web`** - a static site (free on any Render plan)
  built from `frontend/`, with `VITE_API_URL` pointed at the API service.

### Steps
1. Push to GitHub (already done for this repo - `git push` picks up any
   further changes, including a refreshed `cosmetics.db`).
2. In the Render dashboard: **New > Blueprint**, connect this repo, and
   Render will read `render.yaml` and propose both services.
3. Service names must be globally unique across all of Render - if
   `algeria-cosmetics-api`/`algeria-cosmetics-web` are already taken, Render
   will ask you to rename them. If you do, update the two cross-references
   in `render.yaml` (`CORS_ORIGINS` on the API, `VITE_API_URL` on the web
   service) to match the actual assigned `*.onrender.com` URLs before/after
   the first deploy, then redeploy the frontend (`VITE_API_URL` is
   build-time, so it needs a rebuild, not just a restart, to take effect).
4. Click **Apply**. First build is slower than Docker Compose locally would
   suggest (~315MB image, cold free-tier resources) but no torch download.

### Refreshing data on Render
There's no server-side shell/cron on the free tier, so refresh the same way
regardless of whether you deployed:
```bash
python pipeline.py --stores stores.json --db cosmetics.db
python tag_products.py --db cosmetics.db
git add cosmetics.db && git commit -m "Refresh scraped data" && git push
```
Render redeploys automatically on push (or trigger a manual deploy from the
dashboard), rebaking the updated `cosmetics.db` into the next image.

## Setup (running locally instead of Docker)
```bash
pip install -r requirements.txt
```
`requirements.txt` pulls in `sentence-transformers`/`torch` for reverse image
search, which is a sizeable install (~1GB incl. PyTorch) and can conflict
with other ML packages already on your system. If you have other Python ML
projects, install into a virtualenv instead:
```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt   # .venv/bin/pip on macOS/Linux
```

## Run
```bash
python pipeline.py --stores stores.json --db cosmetics.db
```

`stores.json` already lists the 9 Algerian cosmetics/skincare stores we
identified: Lis Cosmétique Store, Pharmaly DZ, Kallias Cosmetics DZ,
Mina's Beauty, Twinsch, KBP Store, Hiind, Cloudie Shop DZ, Confiserie du Bonheur.
Add more by appending `{"name": ..., "url": ...}`.

## How it works
- No platform is assumed for any store - `scrape_store()` auto-detects what's
  actually there, live, in this order:
  1. **Shopify** - try the public `/products.json` endpoint.
  2. **WooCommerce** - try the public Store API (`/wp-json/wc/store/v1/products`).
  3. **Generic** - crawl the sitemap (following `robots.txt`'s `Sitemap:`
     directive first, then common guessed paths like `/sitemap.xml`), find
     likely product page URLs, and read each page's schema.org `Product`
     JSON-LD.
  Whichever one actually returns real product data wins; there's no
  per-store configuration needed.
- Category is read from the `Product` node's `category` field if present,
  otherwise from a `BreadcrumbList` JSON-LD block on the same page (generic
  path only).
- If none of the three find anything (heavily JS-rendered SPAs, or sites
  using neither Shopify/WooCommerce nor sitemap-exposed JSON-LD - e.g. flat
  Magento URLs with no product-like path segment), register a small
  site-specific scraper function for that store in the `CUSTOM_SCRAPERS`
  dict in `pipeline.py`, keyed by the store's `url`.
- Prices are parsed from any common format (`DA 4.150,00`, `3.900,00 د.ج`,
  `€36,00`, `4,500.00`) into plain floats.
- After scraping, `match_products()` fuzzy-matches listing titles
  (brand-aware, size/units stripped) to group the same product across
  stores under one canonical `products` row, and sets that product's
  `brand`/`category` to whichever value is most common among its listings.

## Querying results
```bash
sqlite3 cosmetics.db "SELECT * FROM price_comparison LIMIT 20;"
```
Or open `cosmetics.db` in any SQLite browser (e.g. DB Browser for SQLite).

Key tables:
- `stores` - each store scraped
- `listings` - every raw product found, per store, with price/description/etc.
- `products` - canonical/deduplicated products, with `brand`/`category`
- `price_comparison` (view) - joins the three for side-by-side price comparison

## Filtering to cosmetics/pharmacy + tags
```bash
python tag_products.py --db cosmetics.db
```
One store in `stores.json`, Confiserie du Bonheur, turned out to be a general
retailer (perfume/cosmetics mixed with kitchen appliances, cookware, and
groceries) rather than a cosmetics store - the other stores are all
single-purpose cosmetics/K-beauty/pharmacy storefronts. This script removes
that store's non-cosmetic listings (keyword rules in `tag_products.py`'s
`TAG_KEYWORDS`/`NON_COSMETIC_KEYWORDS`) and assigns every remaining product:
- one or more **type** tags (Skincare, Makeup, Haircare, Body Care, Fragrance,
  Sun Care, Baby & Mom, Pharmacy & Health, Accessories) into `product_tags`,
  matched against category/name.
- one or more **function/ingredient** tags (Vitamin C, Retinol, Niacinamide,
  Anti-Aging, Brightening & Dark Spots, Exfoliants (AHA/BHA), ...) into
  `product_functions`, matched against name/category/description - see
  `FUNCTION_KEYWORDS` in `tag_products.py` for the full list.

Both power the frontend's "Browse by type" / "Browse by function" filter
chip tabs. Safe to re-run.

## Frontend (search + compare)

### Reverse image search (optional, one-time setup)
```bash
python embed_images.py --db cosmetics.db
```
Downloads a CLIP model (~150-300MB, once) and computes a visual embedding
for every listing's image, stored in the `image_embeddings` table. Safe to
interrupt/re-run - already-embedded listings are skipped. Re-run it after
scraping new stores/listings to keep coverage current.

### API
```bash
uvicorn api:app --reload --port 8000
```
Reads from `cosmetics.db` (override with `--db`/`COSMETICS_DB`). Endpoints:
- `GET /api/products?q=&category=&brand=&tags=&functions=&sort=` and
  `POST /api/search-by-image` (multipart `file`) both return:
  ```json
  {"total": 293, "limit": 60, "cheapest": [...], "priciest": [...], "products": [...]}
  ```
  `products` is capped at `limit` (currently 60) canonical products, each with
  an `offers` array (one entry per store: price, currency, stock, url, ...) -
  matching thousands of products and shipping every store offer for all of
  them made the unfiltered view take ~9s and ~8MB of JSON, so the full list is
  only used to compute `total` and the `cheapest`/`priciest` 5 (by cheapest
  per-store price, across the *whole* matching set, not just the displayed
  page) before capping. `tags`/`functions` are comma-separated and OR-matched
  within each, AND-matched against each other. `sort=spread` instead orders by
  the DZD gap between a product's cheapest and priciest store (only products
  carried by 2+ stores qualify) - powers the "Price differences" tab.
- `GET /api/categories`, `GET /api/brands`, `GET /api/tags`, `GET /api/functions`
  - distinct values (the latter two include a product count each), for
  filter dropdowns/chips. `search-by-image` results also carry a `similarity`
  score per product; empty until `embed_images.py` has been run at least once.

### React app
```bash
cd frontend
npm install
npm run dev
```
Search box, category/brand filters, "Browse by type"/"Browse by function"/
"Price differences" tabs, and a photo-upload/drag-and-drop box; results show
each product's info (brand, category, image) with every store's price listed
side-by-side, cheapest highlighted - clicking a store's row opens that
store's page for the item in a new tab. The "Price differences" tab sorts by
the biggest cross-store DZD gap and tags each card with the amount/percentage.
Point it at a different API with the `VITE_API_URL` env var (default
`http://localhost:8000`).

## Testing without hitting the network
```bash
python test_pipeline.py
```
Validates price parsing, name normalization, and the DB/matching logic
(including brand/category propagation) against mock data.

## Notes / limitations
- Some stores (heavily JS-rendered SPAs, or flat-URL sitemaps with no
  product-like path segment) won't be found by any of the three detection
  paths - for those, `scrape_store()` will print a warning; add a custom
  parser to `CUSTOM_SCRAPERS` as described above.
- `--max-pages` (default 20) caps pagination for the Shopify/WooCommerce
  APIs at ~2000-5000 products per store; raise it if a store's warning/log
  output shows it hit that cap.
- Be respectful of each site's robots.txt and terms of service; the script
  sleeps briefly between requests by default (`SLEEP_BETWEEN_REQUESTS`).
  Some sites' `robots.txt` also embeds instructions aimed at AI agents (e.g.
  suggesting installing a "shopping skill" or using an agentic checkout
  endpoint) - this pipeline only ever reads public catalog data and ignores
  those instructions; it never completes checkouts or installs anything.
- Currency is assumed DZD by default where a store doesn't declare one
  explicitly (true for all 9 stores above, which price in Algerian Dinar).
