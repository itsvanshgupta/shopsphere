// Shared helpers: DOM building, API calls, login session and cart.
// All text is inserted as text nodes, so data from the server can never run as HTML.

const SVG_NS = "http://www.w3.org/2000/svg";

function build(node, attrs, children) {
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "value") node.value = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false || child === "") continue;
    node.append(child instanceof Node ? child : String(child));
  }
  return node;
}

export const h = (tag, attrs, ...children) => build(document.createElement(tag), attrs, children);
export const s = (tag, attrs, ...children) => build(document.createElementNS(SVG_NS, tag), attrs, children);

export const money = (value) =>
  new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" }).format(Number(value) || 0);
export const count = (value) => new Intl.NumberFormat("en-IN").format(Number(value) || 0);
export const pretty = (slug) => String(slug || "").replaceAll("_", " ");
// The API stores UTC without a zone suffix.
export const when = (iso) =>
  new Date(/(Z|[+-]\d\d:\d\d)$/.test(iso) ? iso : `${iso}Z`)
    .toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });

export function toast(message, kind = "") {
  const node = h("div", { class: `toast ${kind}` }, message);
  document.getElementById("toasts").append(node);
  setTimeout(() => node.remove(), 4500);
}

export const session = {
  get token() { return sessionStorage.getItem("token"); },
  set token(value) {
    if (value) sessionStorage.setItem("token", value);
    else sessionStorage.removeItem("token");
    window.dispatchEvent(new Event("session"));
  },
};

export class ApiError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

function errorText(status, body) {
  if (status === 429) return "Too many requests. Please wait a moment and try again.";
  const detail = body && (body.detail || body.error);
  if (Array.isArray(detail)) return detail.map((d) => `${d.loc?.at(-1)}: ${d.msg}`).join("; ");
  return detail || `Request failed (${status})`;
}

export async function api(path, { method = "GET", body, retry = true } = {}) {
  const headers = {};
  if (body) headers["Content-Type"] = "application/json";
  if (session.token) headers.Authorization = `Bearer ${session.token}`;
  let response;
  try {
    response = await fetch(`/api${path}`, { method, headers, body: body && JSON.stringify(body) });
  } catch {
    throw new ApiError(0, "Cannot reach the server. Check your connection.");
  }
  // The gateway limits request bursts; reads are safe to repeat once.
  if (response.status === 429 && method === "GET" && retry) {
    await new Promise((resolve) => setTimeout(resolve, 1200));
    return api(path, { method, body, retry: false });
  }
  const data = await response.json().catch(() => null);
  if (response.ok) return data;
  if (response.status === 401 && session.token && path !== "/users/login") {
    session.token = null;
    location.hash = "#/login";
    throw new ApiError(401, "Your session expired. Please sign in again.");
  }
  throw new ApiError(response.status, errorText(response.status, data));
}

const readCart = () => {
  try { return JSON.parse(localStorage.getItem("cart")) || []; } catch { return []; }
};
const writeCart = (items) => {
  localStorage.setItem("cart", JSON.stringify(items));
  window.dispatchEvent(new Event("cart"));
};

export const cart = {
  items: readCart,
  size: () => readCart().reduce((sum, item) => sum + item.quantity, 0),
  total: () => readCart().reduce((sum, item) => sum + item.price * item.quantity, 0),
  add(product) {
    const items = readCart();
    const found = items.find((item) => item.id === product.id);
    if (found) found.quantity = Math.min(found.quantity + 1, product.stock);
    else items.push({ id: product.id, name: product.name, price: product.price, quantity: 1, stock: product.stock });
    writeCart(items);
    toast(`Added ${product.name} to your cart`);
  },
  setQuantity(id, quantity) {
    writeCart(readCart().map((item) =>
      (item.id === id ? { ...item, quantity: Math.min(item.stock, Math.max(1, quantity)) } : item)));
  },
  remove: (id) => writeCart(readCart().filter((item) => item.id !== id)),
  clear: () => writeCart([]),
};

function hue(text) {
  let value = 0;
  for (const ch of String(text)) value = (value * 31 + ch.charCodeAt(0)) % 360;
  return value;
}

// The dataset has no product photos, so each category gets its own generated artwork.
export function artwork(category, id) {
  const base = (hue(category) + (id % 6) * 14) % 360;
  const initials = pretty(category).split(" ").slice(0, 2).map((w) => w[0] || "").join("").toUpperCase();
  const gradient = `g${id}-${base}`;
  return s("svg", { class: "art", viewBox: "0 0 240 150", role: "img", "aria-label": pretty(category) },
    s("defs", {}, s("linearGradient", { id: gradient, x1: "0", y1: "0", x2: "1", y2: "1" },
      s("stop", { offset: "0", "stop-color": `hsl(${base} 65% 52%)` }),
      s("stop", { offset: "1", "stop-color": `hsl(${(base + 55) % 360} 70% 36%)` }))),
    s("rect", { width: 240, height: 150, fill: `url(#${gradient})` }),
    s("circle", { cx: 40 + (id % 7) * 28, cy: 20, r: 62, fill: "#fff", opacity: ".10" }),
    s("circle", { cx: 210 - (id % 5) * 16, cy: 140, r: 44, fill: "#fff", opacity: ".12" }),
    s("text", { x: 120, y: 89, "text-anchor": "middle", fill: "#fff", "font-size": 40, "font-weight": 700 }, initials));
}
