#!/usr/bin/env python3
"""
1. Removes non-cosmetic/non-pharmacy listings from Confiserie du Bonheur,
   the one store in stores.json that turned out to be a general retailer
   (perfume/cosmetics mixed with kitchen appliances, cookware, and
   groceries) rather than a cosmetics store. The other 6 stores are
   single-purpose cosmetics/K-beauty/pharmacy storefronts confirmed by
   inspection - nothing of theirs is touched.
2. Assigns curated filter tags (Skincare, Makeup, Haircare, ...) to every
   remaining product, powering the frontend's "type" tag filter chips.
3. Assigns curated function/ingredient tags (Vitamin C, Retinol, Anti-Aging,
   ...) to every remaining product, powering the frontend's "function" tag
   filter chips. This is a separate dimension from (2) - what the product
   IS vs. what it DOES/contains - matched against title+category+description
   (functions are more often mentioned in the description than the title).

Run:
    python tag_products.py --db cosmetics.db

Safe to re-run: cleanup only ever removes matching Confiserie du Bonheur
listings (a no-op once already cleaned), and tags/functions are fully
recomputed each run.
"""

import argparse
import re
import sqlite3
import unicodedata

NON_COSMETIC_STORE = "Confiserie du Bonheur"

# Keywords are matched as a *prefix* of a word (leading \b, no trailing \b),
# so "creme" also catches "cremes"/"cremeuse", "shampo" catches "shampoing"/
# "shampooing"/"shampoo" in one entry, and "spf" catches "SPF50" where a
# trailing \b would fail (digits count as word characters, so there's no
# boundary between "spf" and "50"). The one exception is FULL_WORD_ONLY:
# short tokens where a suffix creates a false positive ("seb" the appliance
# brand vs. "Sebium" the Bioderma product) get exact whole-word matching.
FULL_WORD_ONLY = {"seb"}

TAG_KEYWORDS = {
    "Skincare": [
        "visage", "creme", "cream", "fluide", "baume", "hydratant", "serum",
        "essence", "micellaire", "anti-age", "epilation", "masque", "cica",
        "toner", "tonique", "nettoyant", "cleanser", "gelnettoyant",
        "cosrx", "somebymi", "boj", "skin1004", "anua", "numbuzin",
        "vt cosmetics", "medicube", "k-beauty",
    ],
    "Makeup": [
        "maquillage", "teint", "yeux", "levres", "mascara", "bb cream",
        "makeup", "fond de teint",
    ],
    "Haircare": [
        "shampo", "apres-shampo", "capillaire", "coloration", "cheveux",
        "conditioner",
    ],
    "Body Care": [
        "douche", "corps", "savon", "soins des mains", "soins des pieds",
        "deodorant", "deo et stick", "body lotion", "gommage",
        "dove", "nivea", "rexona", "gillette", "old spice",
    ],
    "Fragrance": [
        "parfum", "eau de toilette", "eau de parfum", "brume", "cologne",
    ],
    "Sun Care": [
        "protection solaire", "creme solaire", "spf", "solaire",
    ],
    "Baby & Mom": [
        "toilette pour bebe", "soins pour bebe", "bebe",
    ],
    "Pharmacy & Health": [
        "complements alimentaires", "dentifrice", "dentaire",
        "brosse a dents", "bain de bouche", "bains de bouche",
        "mouthwash", "mouth wash", "serviette hygienique",
        "serviettes hygieniques", "toilette intime", "sensodyne",
        "vichy", "avene", "eucerin", "cetaphil", "neutrogena", "garnier",
    ],
    "Accessories": [
        "accessoire",
    ],
}

# Broader signal used only for the keep/remove decision, not for tagging -
# these tell us "this is cosmetics/personal care" without saying which
# specific tag applies (the umbrella "Hygiène et Beauté" category covers
# everything from sunscreen to shampoo to perfume with no finer label).
GENERAL_COSMETIC_SIGNAL = ["hygiene", "beaute", "cosmetique", "parapharmacie", "pharmacie"]

NON_COSMETIC_KEYWORDS = [
    "cuisine", "electromenager", "vaisselle", "chocolat", "biscuit",
    "bonbon", "cafe", "cafetiere", "moulinex", "tefal", "seb", "calor",
    "the vert", "the noir", "nouilles", "conserve", "farine", "cereale",
    "gaufre", "gaufrette", "madame coco", "chope", "friteuse",
    "grille-pain", "bouilloire", "cocotte", "defroisseur", "thermos",
    "poele", "casserole", "ricore", "lipton", "miwy", "air fryer",
]

# Function/ingredient/concern taxonomy - a second, independent dimension
# from TAG_KEYWORDS. Keyword frequency in the real dataset was checked
# before picking these (e.g. "centella"/"cica" together: 181 hits, "spf"/
# "solaire": 418, "collagen": 125) so every tag here has real support.
FUNCTION_KEYWORDS = {
    "Vitamin C": ["vitamin c", "vitamine c"],
    "Retinol": ["retinol", "retinal"],
    "Niacinamide": ["niacinamide"],
    "Hydration (Hyaluronic Acid)": [
        "hyaluronic", "acide hyaluronique", "squalane",
    ],
    "Collagen & Peptides": ["collagen", "collagene", "peptide"],
    "Centella & Soothing (Cica)": ["centella", "cica", "probiotic"],
    "Exfoliants (AHA/BHA)": [
        "aha", "bha", "pha", "glycolic", "salicylic", "exfoliant", "peeling",
    ],
    "Brightening & Dark Spots": [
        "anti-tache", "anti tache", "depigmentant", "brightening",
        "eclaircissant",
    ],
    "Anti-Aging": ["anti-age", "anti age", "anti-rides", "antirides"],
    "Acne & Pore Care": ["acne", "pore"],
    "Sun Protection": ["spf", "solaire"],
    "Ceramide & Barrier Repair": ["ceramide"],
    "Snail Mucin": ["snail", "escargot"],
}


def _fold(s):
    if not s:
        return ""
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return s.lower()


def _matches(folded_text, keyword):
    boundary = r"\b" if keyword in FULL_WORD_ONLY else ""
    return re.search(rf"\b{re.escape(keyword)}{boundary}", folded_text) is not None


def _contains_any(text, keywords):
    folded = _fold(text)
    return any(_matches(folded, kw) for kw in keywords)


def is_cosmetic_or_pharmacy(category, title):
    text = f"{category or ''} {title or ''}"
    if _contains_any(text, NON_COSMETIC_KEYWORDS):
        return False
    if _contains_any(text, GENERAL_COSMETIC_SIGNAL):
        return True
    return any(_contains_any(text, kws) for kws in TAG_KEYWORDS.values())


def matching_tags(category, canonical_name):
    text = f"{category or ''} {canonical_name or ''}"
    return [tag for tag, kws in TAG_KEYWORDS.items() if _contains_any(text, kws)]


def matching_functions(canonical_name, category, description):
    text = f"{canonical_name or ''} {category or ''} {description or ''}"
    return [fn for fn, kws in FUNCTION_KEYWORDS.items() if _contains_any(text, kws)]


def clean_confiserie_du_bonheur(conn):
    cur = conn.cursor()
    cur.execute("SELECT id FROM stores WHERE name = ?", (NON_COSMETIC_STORE,))
    row = cur.fetchone()
    if not row:
        print(f"  '{NON_COSMETIC_STORE}' not found in stores table, skipping cleanup")
        return
    store_id = row[0]

    cur.execute(
        "SELECT id, title_raw, category FROM listings WHERE store_id = ?", (store_id,)
    )
    listings = cur.fetchall()
    to_remove = [
        lid for lid, title, category in listings
        if not is_cosmetic_or_pharmacy(category, title)
    ]
    print(f"  {NON_COSMETIC_STORE}: {len(to_remove)}/{len(listings)} listings are "
          f"non-cosmetic (kitchen/food/appliances) - removing")
    if not to_remove:
        return

    cur.executemany(
        "DELETE FROM image_embeddings WHERE listing_id = ?",
        [(lid,) for lid in to_remove],
    )
    cur.executemany("DELETE FROM listings WHERE id = ?", [(lid,) for lid in to_remove])
    conn.commit()

    cur.execute(
        "DELETE FROM products WHERE id NOT IN (SELECT DISTINCT product_id FROM listings "
        "WHERE product_id IS NOT NULL)"
    )
    orphaned = cur.rowcount
    conn.commit()
    print(f"  removed {orphaned} products left with no listings after cleanup")


def tag_all_products(conn):
    cur = conn.cursor()
    cur.execute("DELETE FROM product_tags")
    cur.execute("SELECT id, category, canonical_name FROM products")
    products = cur.fetchall()

    counts = {tag: 0 for tag in TAG_KEYWORDS}
    rows = []
    for product_id, category, canonical_name in products:
        for tag in matching_tags(category, canonical_name):
            rows.append((product_id, tag))
            counts[tag] += 1

    cur.executemany(
        "INSERT OR IGNORE INTO product_tags (product_id, tag) VALUES (?, ?)", rows
    )
    conn.commit()

    untagged = sum(1 for p in products if not matching_tags(p[1], p[2]))
    print(f"  tagged {len(products)} products ({untagged} matched no tag):")
    for tag, n in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"    {n:5d}  {tag}")


def tag_functions_all_products(conn):
    cur = conn.cursor()
    cur.execute("DELETE FROM product_functions")
    cur.execute(
        """SELECT p.id, p.canonical_name, p.category,
                  GROUP_CONCAT(DISTINCT l.description)
           FROM products p LEFT JOIN listings l ON l.product_id = p.id
           GROUP BY p.id"""
    )
    products = cur.fetchall()

    counts = {fn: 0 for fn in FUNCTION_KEYWORDS}
    rows = []
    untagged = 0
    for product_id, canonical_name, category, description in products:
        fns = matching_functions(canonical_name, category, description)
        if not fns:
            untagged += 1
        for fn in fns:
            rows.append((product_id, fn))
            counts[fn] += 1

    cur.executemany(
        "INSERT OR IGNORE INTO product_functions (product_id, function) VALUES (?, ?)",
        rows,
    )
    conn.commit()

    print(f"  classified {len(products)} products by function ({untagged} matched none):")
    for fn, n in sorted(counts.items(), key=lambda kv: -kv[1]):
        print(f"    {n:5d}  {fn}")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", default="cosmetics.db", help="SQLite database path")
    args = ap.parse_args()

    conn = sqlite3.connect(args.db)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS product_tags (
               product_id INTEGER NOT NULL REFERENCES products(id),
               tag        TEXT NOT NULL,
               PRIMARY KEY (product_id, tag)
           )"""
    )
    conn.execute(
        """CREATE TABLE IF NOT EXISTS product_functions (
               product_id INTEGER NOT NULL REFERENCES products(id),
               function   TEXT NOT NULL,
               PRIMARY KEY (product_id, function)
           )"""
    )

    print("Cleaning non-cosmetic listings...")
    clean_confiserie_du_bonheur(conn)

    print("Tagging remaining products by type...")
    tag_all_products(conn)

    print("Tagging remaining products by function...")
    tag_functions_all_products(conn)

    conn.close()
    print("Done.")


if __name__ == "__main__":
    main()
