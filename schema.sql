-- One row per store
CREATE TABLE IF NOT EXISTS stores (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    url         TEXT NOT NULL UNIQUE,
    scraped_at  TEXT
);

-- Canonical product (deduplicated across stores)
CREATE TABLE IF NOT EXISTS products (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical_name    TEXT NOT NULL,
    brand             TEXT,
    category          TEXT,           -- most common category among matched listings
    normalized_name   TEXT NOT NULL   -- lowercased, size/noise stripped, used for fuzzy matching
);

-- Raw listing as scraped from a given store; many listings can map to one product
CREATE TABLE IF NOT EXISTS listings (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id        INTEGER NOT NULL REFERENCES stores(id),
    product_id      INTEGER REFERENCES products(id),
    title_raw       TEXT NOT NULL,
    brand           TEXT,
    price           REAL,
    currency        TEXT DEFAULT 'DZD',
    compare_at_price REAL,           -- original price if on sale
    description     TEXT,
    image_url       TEXT,
    product_url     TEXT,
    sku             TEXT,
    in_stock        INTEGER,          -- 1/0/NULL unknown
    category        TEXT,
    scraped_at      TEXT
);

-- One CLIP image embedding per listing (its main product photo), used for
-- reverse image search. Populated separately by embed_images.py since it
-- needs a much heavier ML dependency than the rest of the pipeline.
CREATE TABLE IF NOT EXISTS image_embeddings (
    listing_id INTEGER PRIMARY KEY REFERENCES listings(id),
    embedding  BLOB NOT NULL   -- float32[512], numpy .tobytes()
);

-- Curated filter tags per product (Skincare, Makeup, Fragrance, ...),
-- many-to-many since a product can reasonably carry more than one.
-- Populated by tag_products.py.
CREATE TABLE IF NOT EXISTS product_tags (
    product_id INTEGER NOT NULL REFERENCES products(id),
    tag        TEXT NOT NULL,
    PRIMARY KEY (product_id, tag)
);
CREATE INDEX IF NOT EXISTS idx_product_tags_tag ON product_tags(tag);

-- Curated function/ingredient tags per product (Vitamin C, Retinol,
-- Anti-Aging, ...) - a separate dimension from product_tags (which is
-- "what kind of product"), this is "what does it do/contain". Populated
-- by tag_products.py.
CREATE TABLE IF NOT EXISTS product_functions (
    product_id INTEGER NOT NULL REFERENCES products(id),
    function   TEXT NOT NULL,
    PRIMARY KEY (product_id, function)
);
CREATE INDEX IF NOT EXISTS idx_product_functions_function ON product_functions(function);

CREATE INDEX IF NOT EXISTS idx_listings_store ON listings(store_id);
CREATE INDEX IF NOT EXISTS idx_listings_product ON listings(product_id);
CREATE INDEX IF NOT EXISTS idx_products_norm ON products(normalized_name);
CREATE INDEX IF NOT EXISTS idx_products_brand ON products(brand);
CREATE INDEX IF NOT EXISTS idx_products_category ON products(category);

-- Convenience view: compare the same product's price/details across stores
CREATE VIEW IF NOT EXISTS price_comparison AS
SELECT
    p.id            AS product_id,
    p.canonical_name,
    p.brand,
    p.category,
    s.name          AS store_name,
    l.price,
    l.currency,
    l.compare_at_price,
    l.in_stock,
    l.product_url,
    l.image_url,
    l.description,
    l.sku
FROM listings l
JOIN products p ON p.id = l.product_id
JOIN stores s   ON s.id = l.store_id
ORDER BY p.canonical_name, l.price;
