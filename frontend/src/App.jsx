import { useEffect, useRef, useState } from "react";
import {
  fetchProducts, fetchCategories, fetchBrands, fetchTags, fetchFunctions, fetchConfig, searchByImage,
} from "./api";
import "./App.css";

function BloomIcon() {
  return (
    <svg className="bloom" width="28" height="28" viewBox="0 0 28 28" fill="none" aria-hidden="true">
      <g stroke="currentColor" strokeWidth="1.3" strokeLinecap="round">
        <ellipse cx="14" cy="8.5" rx="3.4" ry="4.6" />
        <ellipse cx="14" cy="8.5" rx="3.4" ry="4.6" transform="rotate(72 14 8.5)" />
        <ellipse cx="14" cy="8.5" rx="3.4" ry="4.6" transform="rotate(144 14 8.5)" />
        <ellipse cx="14" cy="8.5" rx="3.4" ry="4.6" transform="rotate(216 14 8.5)" />
        <ellipse cx="14" cy="8.5" rx="3.4" ry="4.6" transform="rotate(288 14 8.5)" />
        <circle cx="14" cy="8.5" r="1.6" fill="currentColor" stroke="none" />
        <path d="M14 12 C 12 17, 12 21, 10.5 25" />
        <path d="M12 18 C 10 18.5, 8.5 20, 8 22" />
      </g>
    </svg>
  );
}

export default function App() {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("");
  const [brand, setBrand] = useState("");
  const [activeTags, setActiveTags] = useState([]);
  const [activeFunctions, setActiveFunctions] = useState([]);
  const [chipTab, setChipTab] = useState("type"); // "type" | "function" | "diff"
  const [categories, setCategories] = useState([]);
  const [brands, setBrands] = useState([]);
  const [tags, setTags] = useState([]);
  const [functions, setFunctions] = useState([]);
  const [results, setResults] = useState({ total: 0, limit: 60, cheapest: [], priciest: [], products: [] });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(null);

  const [imagePreview, setImagePreview] = useState(null);
  const [imageSearchActive, setImageSearchActive] = useState(false);
  const [imageSearchEnabled, setImageSearchEnabled] = useState(true);
  const [dragging, setDragging] = useState(false);
  const fileInputRef = useRef(null);

  useEffect(() => {
    fetchCategories().then(setCategories).catch(() => {});
    fetchBrands().then(setBrands).catch(() => {});
    fetchTags().then(setTags).catch(() => {});
    fetchFunctions().then(setFunctions).catch(() => {});
    fetchConfig().then((c) => setImageSearchEnabled(c.image_search_enabled)).catch(() => {});
  }, []);

  useEffect(() => {
    if (imageSearchActive) return;
    const timer = setTimeout(() => {
      setLoading(true);
      setError(null);
      fetchProducts({
        q: query, category, brand, tags: activeTags, functions: activeFunctions,
        sort: chipTab === "diff" ? "spread" : "",
      })
        .then(setResults)
        .catch((e) => setError(e.message))
        .finally(() => setLoading(false));
    }, 300);
    return () => clearTimeout(timer);
  }, [query, category, brand, activeTags, activeFunctions, chipTab, imageSearchActive]);

  function toggleTag(tag) {
    setActiveTags((prev) =>
      prev.includes(tag) ? prev.filter((t) => t !== tag) : [...prev, tag]
    );
  }

  function toggleFunction(fn) {
    setActiveFunctions((prev) =>
      prev.includes(fn) ? prev.filter((f) => f !== fn) : [...prev, fn]
    );
  }

  function runImageSearch(file) {
    if (!file) return;
    setImagePreview(URL.createObjectURL(file));
    setImageSearchActive(true);
    setLoading(true);
    setError(null);
    searchByImage(file)
      .then(setResults)
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  }

  function clearImageSearch() {
    setImageSearchActive(false);
    setImagePreview(null);
    if (fileInputRef.current) fileInputRef.current.value = "";
  }

  return (
    <div className="app">
      <div className="page-header">
        <BloomIcon />
        <h1>Cosmetics Price Comparison</h1>
      </div>

      <div className="chip-tabs">
        <button
          className={`chip-tab${chipTab === "type" ? " active" : ""}`}
          onClick={() => setChipTab("type")}
        >
          Browse by type
        </button>
        <button
          className={`chip-tab${chipTab === "function" ? " active" : ""}`}
          onClick={() => setChipTab("function")}
        >
          Browse by function{activeFunctions.length > 0 ? ` (${activeFunctions.length})` : ""}
        </button>
        <button
          className={`chip-tab${chipTab === "diff" ? " active" : ""}`}
          onClick={() => setChipTab("diff")}
        >
          Price differences
        </button>
      </div>

      {chipTab === "type" && (
        <div className="tag-chips">
          {tags.map(({ tag, count }) => (
            <button
              key={tag}
              className={`chip${activeTags.includes(tag) ? " active" : ""}`}
              onClick={() => toggleTag(tag)}
            >
              {tag} <span className="chip-count">{count}</span>
            </button>
          ))}
        </div>
      )}
      {chipTab === "function" && (
        <div className="tag-chips">
          {functions.map(({ function: fn, count }) => (
            <button
              key={fn}
              className={`chip${activeFunctions.includes(fn) ? " active" : ""}`}
              onClick={() => toggleFunction(fn)}
            >
              {fn} <span className="chip-count">{count}</span>
            </button>
          ))}
        </div>
      )}
      {chipTab === "diff" && (
        <p className="status diff-hint">
          Products carried by 2+ stores, sorted by the biggest DZD gap between the cheapest and priciest store.
        </p>
      )}

      <div className="filters">
        <input
          type="text"
          placeholder="Search a product..."
          value={query}
          onChange={(e) => {
            setQuery(e.target.value);
            if (imageSearchActive) clearImageSearch();
          }}
        />
        <select value={category} onChange={(e) => setCategory(e.target.value)}>
          <option value="">All categories</option>
          {categories.map((c) => (
            <option key={c} value={c}>{c}</option>
          ))}
        </select>
        <select value={brand} onChange={(e) => setBrand(e.target.value)}>
          <option value="">All brands</option>
          {brands.map((b) => (
            <option key={b} value={b}>{b}</option>
          ))}
        </select>
      </div>

      {imageSearchEnabled && (
        <div
          className={`image-search${dragging ? " dragging" : ""}`}
          onDragOver={(e) => { e.preventDefault(); setDragging(true); }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            const file = e.dataTransfer.files?.[0];
            if (file) runImageSearch(file);
          }}
        >
          <svg className="icon" width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path d="M4 6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6Z" stroke="currentColor" strokeWidth="1.5" />
            <circle cx="9" cy="10" r="1.6" stroke="currentColor" strokeWidth="1.5" />
            <path d="M5 17l5-5 3 3 3-4 4 6" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
          </svg>
          {imagePreview ? (
            <img className="preview-thumb" src={imagePreview} alt="Search photo" />
          ) : null}
          <label className="upload-btn">
            {imageSearchActive ? "Try another photo" : "Search by photo instead"}
            <input
              ref={fileInputRef}
              type="file"
              accept="image/*"
              onChange={(e) => runImageSearch(e.target.files?.[0])}
            />
          </label>
          <span>or drop an image here</span>
          {imageSearchActive && (
            <button className="clear-btn" onClick={clearImageSearch}>clear</button>
          )}
        </div>
      )}

      {loading && <p className="status">{imageSearchActive ? "Looking for visual matches..." : "Loading..."}</p>}
      {error && <p className="status error">{error}</p>}
      {!loading && !error && results.products.length === 0 && (
        <p className="status">No products found.</p>
      )}

      {!loading && !error && results.products.length > 0 && <StatsPanel results={results} />}

      <div className="products">
        {results.products.map((p) => (
          <ProductCard key={p.id} product={p} showSpread={chipTab === "diff"} />
        ))}
      </div>
    </div>
  );
}

function cheapestPriceOf(product) {
  // price === 0 means "unavailable/no real price set" (seen on out-of-stock
  // listings), not an actual free product - exclude it or the "cheapest"
  // row highlight gets swamped with bogus 0 DZD items.
  const prices = (product.offers || [])
    .map((o) => o.price)
    .filter((price) => price != null && price > 0);
  return prices.length ? Math.min(...prices) : null;
}

function priceSpreadOf(product) {
  const prices = (product.offers || [])
    .map((o) => o.price)
    .filter((price) => price != null && price > 0);
  if (prices.length < 2) return null;
  const min = Math.min(...prices);
  const max = Math.max(...prices);
  if (min === max) return null;
  return { amount: max - min, pct: Math.round(((max - min) / min) * 100) };
}

function StatsPanel({ results }) {
  const { total, limit, cheapest, priciest } = results;

  return (
    <div className="stats-panel">
      <div className="stats-count">
        {total} product{total === 1 ? "" : "s"} found
        {total > limit ? ` — showing the first ${limit}, refine your search to narrow further` : ""}
      </div>
      {cheapest.length > 0 && (
        <div className="stats-columns">
          <div className="stats-col">
            <h3>Cheapest</h3>
            <ol>
              {cheapest.map((p) => (
                <li key={p.id}>
                  <span className="stats-name">{p.canonical_name}</span>
                  <span className="stats-price cheap">{p.price.toLocaleString()} DZD</span>
                </li>
              ))}
            </ol>
          </div>
          <div className="stats-col">
            <h3>Most expensive</h3>
            <ol>
              {priciest.map((p) => (
                <li key={p.id}>
                  <span className="stats-name">{p.canonical_name}</span>
                  <span className="stats-price steep">{p.price.toLocaleString()} DZD</span>
                </li>
              ))}
            </ol>
          </div>
        </div>
      )}
    </div>
  );
}

function ProductCard({ product, showSpread }) {
  const offers = product.offers || [];
  const cheapestPrice = cheapestPriceOf(product);
  const image = offers.find((o) => o.image_url)?.image_url;
  const spread = showSpread ? priceSpreadOf(product) : null;

  function goToStore(url) {
    if (url) window.open(url, "_blank", "noopener,noreferrer");
  }

  return (
    <div className="product-card">
      <div className="product-header">
        {image && <img src={image} alt={product.canonical_name} />}
        <div>
          <h2>{product.canonical_name}</h2>
          <div className="meta">
            {product.brand && <span className="tag">{product.brand}</span>}
            {product.category && <span className="tag category">{product.category}</span>}
            {product.similarity != null && (
              <span className="tag match">{Math.round(product.similarity * 100)}% visual match</span>
            )}
            {spread && (
              <span className="tag spread">
                Δ {spread.amount.toLocaleString()} DZD ({spread.pct}%)
              </span>
            )}
          </div>
        </div>
      </div>

      <table className="offers">
        <thead>
          <tr>
            <th>Store</th>
            <th>Price</th>
            <th>Stock</th>
          </tr>
        </thead>
        <tbody>
          {offers.map((o, i) => (
            <tr
              key={i}
              className={o.price === cheapestPrice ? "cheapest" : ""}
              role="link"
              tabIndex={o.product_url ? 0 : undefined}
              onClick={() => goToStore(o.product_url)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  goToStore(o.product_url);
                }
              }}
            >
              <td>{o.store_name} {o.product_url && <span className="row-link-hint">↗</span>}</td>
              <td>
                {o.price != null ? `${o.price.toLocaleString()} ${o.currency}` : "-"}
                {o.compare_at_price && o.compare_at_price > o.price && (
                  <span className="strike"> {o.compare_at_price.toLocaleString()}</span>
                )}
              </td>
              <td>
                {o.in_stock == null ? "-" : o.in_stock ? "In stock" : "Out of stock"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
