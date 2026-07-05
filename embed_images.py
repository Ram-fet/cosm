#!/usr/bin/env python3
"""
Computes CLIP visual embeddings for product listing images, powering
reverse image search (see api.py's /api/search-by-image).

Run:
    python embed_images.py --db cosmetics.db

Safe to interrupt and re-run: listings that already have an embedding are
skipped, so progress isn't lost.
"""

import argparse
import io
import sqlite3
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import requests
from PIL import Image
from sentence_transformers import SentenceTransformer

COMMIT_EVERY = 20
DOWNLOAD_WORKERS = 12
IMAGE_TIMEOUT = 15
HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; CosmeticsResearchBot/1.0; "
                  "+https://example.com/bot-info)"
}


def fetch_image_bytes(url):
    """Product images live on CDNs/asset hosts, not the store's own scrape-
    sensitive pages/API, so unlike pipeline.get() this doesn't rate-limit -
    it's fine to fetch these concurrently."""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=IMAGE_TIMEOUT)
        if resp.status_code == 200:
            return resp.content
    except requests.RequestException:
        pass
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="cosmetics.db", help="SQLite database path")
    args = ap.parse_args()

    conn = sqlite3.connect(args.db)
    cur = conn.cursor()
    cur.execute(
        """CREATE TABLE IF NOT EXISTS image_embeddings (
               listing_id INTEGER PRIMARY KEY REFERENCES listings(id),
               embedding  BLOB NOT NULL
           )"""
    )
    cur.execute(
        """SELECT l.id, l.image_url FROM listings l
           LEFT JOIN image_embeddings e ON e.listing_id = l.id
           WHERE l.image_url IS NOT NULL AND e.listing_id IS NULL"""
    )
    pending = cur.fetchall()
    print(f"{len(pending)} listings need embeddings")
    if not pending:
        conn.close()
        return

    print("Loading CLIP model (first run downloads it, ~150-300MB)...")
    model = SentenceTransformer("clip-ViT-B-32")

    done = 0
    with ThreadPoolExecutor(max_workers=DOWNLOAD_WORKERS) as pool:
        futures = {
            pool.submit(fetch_image_bytes, image_url): (listing_id, image_url)
            for listing_id, image_url in pending
        }
        for future in as_completed(futures):
            listing_id, image_url = futures[future]
            image_bytes = future.result()
            if not image_bytes:
                print(f"    [warn] could not download {image_url}")
                continue
            try:
                image = Image.open(io.BytesIO(image_bytes)).convert("RGB")
            except Exception as e:
                print(f"    [warn] could not decode image {image_url}: {e}")
                continue

            embedding = np.asarray(model.encode(image), dtype=np.float32)
            embedding = embedding / np.linalg.norm(embedding)

            cur.execute(
                "INSERT OR REPLACE INTO image_embeddings (listing_id, embedding) VALUES (?, ?)",
                (listing_id, embedding.tobytes()),
            )
            done += 1
            if done % COMMIT_EVERY == 0:
                conn.commit()
                print(f"  embedded {done}/{len(pending)}")

    conn.commit()
    print(f"Done. Embedded {done}/{len(pending)} listings.")
    conn.close()


if __name__ == "__main__":
    main()
