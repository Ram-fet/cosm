"""Offline sanity test: exercises parse_price, normalize_name, DB writes,
and fuzzy matching without hitting the network."""
import os
import sqlite3
from pipeline import parse_price, normalize_name, init_db, upsert_store, insert_listing, match_products

def test_parse_price():
    assert parse_price("DA 4.150,00") == 4150.0
    assert parse_price("3.900,00 \u062f.\u062c") == 3900.0
    assert parse_price("\u20ac36,00") == 36.0
    assert parse_price("4,500.00") == 4500.0
    assert parse_price(None) is None
    print("parse_price OK")

def test_normalize_name():
    a = normalize_name("Bioderma SEBIUM HYDRA 40ml", "Bioderma")
    b = normalize_name("Sebium Hydra Bioderma 40 ml", "Bioderma")
    assert a == b, f"{a!r} != {b!r}"
    print("normalize_name OK ->", a)

def test_db_and_matching(tmp_path=os.path.join(os.path.dirname(__file__), "_test.db")):
    if os.path.exists(tmp_path):
        os.remove(tmp_path)
    conn = init_db(tmp_path, "schema.sql")
    s1 = upsert_store(conn, "Store A", "https://a.example")
    s2 = upsert_store(conn, "Store B", "https://b.example")

    insert_listing(conn, s1, {
        "title": "Bioderma Sebium Hydra 40ml", "brand": "Bioderma", "price": 4200,
        "currency": "DZD", "compare_at_price": 4950, "description": "moisturizer",
        "image_url": None, "product_url": "https://a.example/p1", "sku": "sku1",
        "in_stock": True, "category": "skincare",
    })
    insert_listing(conn, s2, {
        "title": "Sebium Hydra 40 ml - Bioderma", "brand": "Bioderma", "price": 4500,
        "currency": "DZD", "compare_at_price": None, "description": "moisturizer",
        "image_url": None, "product_url": "https://b.example/p1", "sku": "sku2",
        "in_stock": True, "category": "skincare",
    })
    insert_listing(conn, s2, {
        "title": "Completely Different Serum", "brand": "OtherBrand", "price": 1000,
        "currency": "DZD", "compare_at_price": None, "description": "serum",
        "image_url": None, "product_url": "https://b.example/p2", "sku": "sku3",
        "in_stock": True, "category": "skincare",
    })

    match_products(conn)

    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM products")
    n_products = cur.fetchone()[0]
    assert n_products == 2, f"expected 2 canonical products, got {n_products}"

    cur.execute("""SELECT canonical_name, store_name, price FROM price_comparison
                   ORDER BY canonical_name, price""")
    rows = cur.fetchall()
    print("price_comparison view:")
    for r in rows:
        print("   ", r)
    assert len(rows) == 3

    cur.execute("SELECT canonical_name, brand, category FROM products ORDER BY canonical_name")
    products = cur.fetchall()
    by_name = {name: (brand, category) for name, brand, category in products}
    assert by_name["Bioderma Sebium Hydra 40ml"] == ("Bioderma", "skincare")
    assert by_name["Completely Different Serum"] == ("OtherBrand", "skincare")

    conn.close()
    os.remove(tmp_path)
    print("db_and_matching OK")

if __name__ == "__main__":
    test_parse_price()
    test_normalize_name()
    test_db_and_matching()
    print("\nALL TESTS PASSED")
