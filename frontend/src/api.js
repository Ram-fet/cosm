const API_URL = import.meta.env.VITE_API_URL || "http://localhost:8000";

async function getJSON(path) {
  const res = await fetch(`${API_URL}${path}`);
  if (!res.ok) throw new Error(`${path} failed: ${res.status}`);
  return res.json();
}

export function fetchProducts({ q, category, brand, tags, functions, sort }) {
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (category) params.set("category", category);
  if (brand) params.set("brand", brand);
  if (tags && tags.length) params.set("tags", tags.join(","));
  if (functions && functions.length) params.set("functions", functions.join(","));
  if (sort) params.set("sort", sort);
  return getJSON(`/api/products?${params.toString()}`);
}

export function fetchCategories() {
  return getJSON("/api/categories");
}

export function fetchBrands() {
  return getJSON("/api/brands");
}

export function fetchTags() {
  return getJSON("/api/tags");
}

export function fetchFunctions() {
  return getJSON("/api/functions");
}

export function fetchConfig() {
  return getJSON("/api/config");
}

export async function searchByImage(file) {
  const formData = new FormData();
  formData.append("file", file);
  const res = await fetch(`${API_URL}/api/search-by-image`, {
    method: "POST",
    body: formData,
  });
  if (!res.ok) throw new Error(`search-by-image failed: ${res.status}`);
  return res.json();
}
