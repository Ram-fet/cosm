#!/usr/bin/env python3
"""
Read-only API over the cosmetics.db produced by pipeline.py, plus reverse
image search over embeddings produced by embed_images.py.

Run:
    uvicorn api:app --reload --port 8000

DB path comes from the COSMETICS_DB env var, defaulting to "cosmetics.db"
in the current directory.
"""

import io
import os
import sqlite3

from fastapi import FastAPI, File, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from rapidfuzz import fuzz

from pipeline import normalize_name

DB_PATH = os.environ.get("COSMETICS_DB", "cosmetics.db")

# Vite dev server (5173) by default, plus the Docker-served frontend (3000) -
# override with a comma-separated CORS_ORIGINS env var for any other setup.
CORS_ORIGINS = os.environ.get(
    "CORS_ORIGINS", "http://localhost:5173,http://localhost:3000"
).split(",")

# CLIP-based reverse image search needs ~500MB-1GB RAM once the model loads,
# which doesn't fit free-tier hosting (e.g. Render's 512MB web services).
# When disabled, torch/sentence-transformers/numpy/PIL are never imported
# (they're only ever imported lazily, inside the functions that need them),
# so the process's runtime memory stays low even if those packages happen
# to be installed in the image.
IMAGE_SEARCH_ENABLED = os.environ.get("ENABLE_IMAGE_SEARCH", "true").lower() == "true"

app = FastAPI(title="Cosmetics Price Comparison API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

_clip_model = None
_embedding_cache = None  # (listing_ids, matrix[N,512]) - populated on first search


@app.get("/")
def root():
    """Plain status response so the bare URL/health checks get a 200
    instead of a 404 (there's no UI served here, just the JSON API)."""
    return {
        "status": "ok",
        "service": "Cosmetics Price Comparison API",
        "docs": "/docs",
        "image_search_enabled": IMAGE_SEARCH_ENABLED,
    }


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _matches_query(norm_q, norm_target):
    """token_set_ratio catches a query word contained in a longer product
    name (the common case); partial_ratio catches a single-word query with
    a typo. Each needs its own threshold - partial_ratio runs ~65-70 on
    totally unrelated short strings just from incidental character overlap,
    so a single blended threshold either misses typos or floods results
    with noise (e.g. 'Anua' matching 'Andrea Dotti...')."""
    return (
        fuzz.token_set_ratio(norm_q, norm_target) >= 70
        or fuzz.partial_ratio(norm_q, norm_target) >= 80
    )


def _search_score(norm_q, norm_target):
    return max(
        fuzz.token_set_ratio(norm_q, norm_target),
        fuzz.partial_ratio(norm_q, norm_target),
    )


RESULTS_LIMIT = 60


def _assemble_products_batch(cur, product_rows, similarities=None):
    """Builds full product+offers payloads for a page of products in one
    batched query, instead of one query per product (an N+1 that made the
    unfiltered ~4,600-product view take several seconds and ~8MB of JSON)."""
    if not product_rows:
        return []
    ids = [p["id"] for p in product_rows]
    placeholders = ",".join("?" for _ in ids)
    cur.execute(
        f"""SELECT l.product_id, s.name AS store_name, l.price, l.currency,
                   l.compare_at_price, l.in_stock, l.product_url,
                   l.image_url, l.sku
            FROM listings l JOIN stores s ON s.id = l.store_id
            WHERE l.product_id IN ({placeholders})
            ORDER BY l.price""",
        ids,
    )
    offers_by_product = {}
    for row in cur.fetchall():
        d = dict(row)
        pid = d.pop("product_id")
        offers_by_product.setdefault(pid, []).append(d)

    results = []
    for p in product_rows:
        result = {
            "id": p["id"],
            "canonical_name": p["canonical_name"],
            "brand": p["brand"],
            "category": p["category"],
            "offers": offers_by_product.get(p["id"], []),
        }
        if similarities is not None:
            result["similarity"] = similarities.get(p["id"])
        results.append(result)
    return results


def _cheapest_price_per_product(cur, product_ids):
    """price <= 0 marks 'unavailable/no real price' (seen on out-of-stock
    listings), not an actual free product, so it's excluded here too."""
    if not product_ids:
        return {}
    placeholders = ",".join("?" for _ in product_ids)
    cur.execute(
        f"""SELECT product_id, MIN(price) AS min_price FROM listings
            WHERE product_id IN ({placeholders}) AND price > 0
            GROUP BY product_id""",
        product_ids,
    )
    return {row["product_id"]: row["min_price"] for row in cur.fetchall()}


def _price_spread_per_product(cur, product_ids):
    """MIN/MAX price and distinct store count per product, price>0 only.
    Used to find products worth shopping around for - ones where the same
    item costs meaningfully different amounts store to store."""
    if not product_ids:
        return {}
    placeholders = ",".join("?" for _ in product_ids)
    cur.execute(
        f"""SELECT product_id, MIN(price) AS min_price, MAX(price) AS max_price,
                   COUNT(DISTINCT store_id) AS n_stores
            FROM listings
            WHERE product_id IN ({placeholders}) AND price > 0
            GROUP BY product_id""",
        product_ids,
    )
    return {
        row["product_id"]: (row["min_price"], row["max_price"], row["n_stores"])
        for row in cur.fetchall()
    }


def _sort_by_price_spread(cur, products):
    """Keeps only products carried by 2+ stores (a single store can't have
    a 'difference in cost'), sorted by the DZD gap between cheapest and
    priciest store, largest first."""
    spread_map = _price_spread_per_product(cur, [p["id"] for p in products])
    with_spread = [
        (p, spread_map[p["id"]]) for p in products
        if p["id"] in spread_map and spread_map[p["id"]][2] >= 2
    ]
    with_spread.sort(key=lambda t: t[1][1] - t[1][0], reverse=True)
    return [p for p, _ in with_spread]


def _price_extremes(cur, products):
    """Cheapest/priciest 5 across the *whole* matching set, not just the
    page being displayed - computed cheaply from a single grouped query
    rather than shipping every matching product's offers to the client."""
    price_map = _cheapest_price_per_product(cur, [p["id"] for p in products])
    priced = [(p, price_map[p["id"]]) for p in products if p["id"] in price_map]
    priced.sort(key=lambda t: t[1])

    def _brief(p, price):
        return {"id": p["id"], "canonical_name": p["canonical_name"], "price": price}

    cheapest = [_brief(p, price) for p, price in priced[:5]]
    priciest = [_brief(p, price) for p, price in priced[-5:][::-1]]
    return cheapest, priciest


@app.get("/api/products")
def list_products(
    q: str = "", category: str = "", brand: str = "", tags: str = "",
    functions: str = "", sort: str = "",
):
    conn = get_conn()
    try:
        cur = conn.cursor()
        sql = "SELECT DISTINCT p.id, p.canonical_name, p.brand, p.category, p.normalized_name FROM products p"
        clauses, params = [], []
        if tags:
            sql += " JOIN product_tags pt ON pt.product_id = p.id"
            tag_list = [t for t in tags.split(",") if t]
            clauses.append(f"pt.tag IN ({','.join('?' for _ in tag_list)})")
            params.extend(tag_list)
        if functions:
            sql += " JOIN product_functions pf ON pf.product_id = p.id"
            fn_list = [f for f in functions.split(",") if f]
            clauses.append(f"pf.function IN ({','.join('?' for _ in fn_list)})")
            params.extend(fn_list)
        if category:
            clauses.append("p.category = ?")
            params.append(category)
        if brand:
            clauses.append("p.brand = ?")
            params.append(brand)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        cur.execute(sql, params)
        products = cur.fetchall()

        if q:
            norm_q = normalize_name(q)
            matched = [p for p in products if _matches_query(norm_q, p["normalized_name"])]
            matched.sort(
                key=lambda p: _search_score(norm_q, p["normalized_name"]), reverse=True
            )
            products = matched
        else:
            products = sorted(products, key=lambda p: p["canonical_name"])

        if sort == "spread":
            products = _sort_by_price_spread(cur, products)

        cheapest, priciest = _price_extremes(cur, products)
        return {
            "total": len(products),
            "limit": RESULTS_LIMIT,
            "cheapest": cheapest,
            "priciest": priciest,
            "products": _assemble_products_batch(cur, products[:RESULTS_LIMIT]),
        }
    finally:
        conn.close()


@app.get("/api/categories")
def list_categories():
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT DISTINCT category FROM products WHERE category IS NOT NULL "
            "ORDER BY category"
        )
        return [row["category"] for row in cur.fetchall()]
    finally:
        conn.close()


@app.get("/api/tags")
def list_tags():
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT tag, COUNT(*) AS n FROM product_tags GROUP BY tag ORDER BY n DESC"
        )
        return [{"tag": row["tag"], "count": row["n"]} for row in cur.fetchall()]
    finally:
        conn.close()


@app.get("/api/functions")
def list_functions():
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT function, COUNT(*) AS n FROM product_functions GROUP BY function ORDER BY n DESC"
        )
        return [{"function": row["function"], "count": row["n"]} for row in cur.fetchall()]
    finally:
        conn.close()


@app.get("/api/brands")
def list_brands():
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT DISTINCT brand FROM products WHERE brand IS NOT NULL ORDER BY brand"
        )
        return [row["brand"] for row in cur.fetchall()]
    finally:
        conn.close()


def _get_clip_model():
    global _clip_model
    if _clip_model is None:
        from sentence_transformers import SentenceTransformer
        _clip_model = SentenceTransformer("clip-ViT-B-32")
    return _clip_model


def _get_embedding_matrix(conn):
    import numpy as np

    global _embedding_cache
    if _embedding_cache is None:
        cur = conn.cursor()
        try:
            cur.execute("SELECT listing_id, embedding FROM image_embeddings")
            rows = cur.fetchall()
        except sqlite3.OperationalError:
            # embed_images.py hasn't been run against this DB yet
            rows = []
        listing_ids = [r["listing_id"] for r in rows]
        matrix = np.array(
            [np.frombuffer(r["embedding"], dtype=np.float32) for r in rows]
        ) if rows else np.empty((0, 512), dtype=np.float32)
        _embedding_cache = (listing_ids, matrix)
    return _embedding_cache


@app.get("/api/config")
def get_config():
    return {"image_search_enabled": IMAGE_SEARCH_ENABLED}


@app.post("/api/search-by-image")
async def search_by_image(file: UploadFile = File(...)):
    empty = {"total": 0, "limit": RESULTS_LIMIT, "cheapest": [], "priciest": [], "products": []}
    if not IMAGE_SEARCH_ENABLED:
        return JSONResponse(status_code=503, content={**empty, "error": "Image search is disabled on this deployment."})

    import numpy as np
    from PIL import Image

    conn = get_conn()
    try:
        listing_ids, matrix = _get_embedding_matrix(conn)
        if not listing_ids:
            return empty

        model = _get_clip_model()
        image_bytes = await file.read()
        image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        query = np.asarray(model.encode(image), dtype=np.float32)
        query = query / np.linalg.norm(query)

        scores = matrix @ query  # both sides are unit-normalized -> cosine similarity
        top_idx = np.argsort(scores)[::-1][:30]

        cur = conn.cursor()
        best_per_product = {}  # product_id -> similarity
        for idx in top_idx:
            similarity = float(scores[idx])
            cur.execute(
                "SELECT product_id FROM listings WHERE id = ?", (listing_ids[idx],)
            )
            row = cur.fetchone()
            if not row or row["product_id"] is None:
                continue
            product_id = row["product_id"]
            if product_id not in best_per_product or similarity > best_per_product[product_id]:
                best_per_product[product_id] = similarity

        if not best_per_product:
            return empty

        ranked_ids = sorted(best_per_product, key=best_per_product.get, reverse=True)
        placeholders = ",".join("?" for _ in ranked_ids)
        cur.execute(
            f"SELECT id, canonical_name, brand, category FROM products WHERE id IN ({placeholders})",
            ranked_ids,
        )
        by_id = {row["id"]: row for row in cur.fetchall()}
        products = [by_id[pid] for pid in ranked_ids if pid in by_id]

        cheapest, priciest = _price_extremes(cur, products)
        return {
            "total": len(products),
            "limit": RESULTS_LIMIT,
            "cheapest": cheapest,
            "priciest": priciest,
            "products": _assemble_products_batch(
                cur, products[:RESULTS_LIMIT], similarities=best_per_product
            ),
        }
    finally:
        conn.close()
