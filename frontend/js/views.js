// One function per page. Each returns a DOM node (or a promise of one).
import { ApiError, api, artwork, cart, count, h, money, pretty, s, session, toast, when } from "./core.js";

const stars = (score) =>
  h("span", { class: "stars", "aria-label": `${score} out of 5 stars` }, "★".repeat(score) + "☆".repeat(5 - score));
const statusBadge = (status) => {
  const kind = { PAID: "ok", DELIVERED: "ok", SHIPPED: "ok", PENDING: "warn", CANCELLED: "bad" }[status] || "";
  return h("span", { class: `badge ${kind}` }, status);
};
const empty = (message, href, label) =>
  h("div", { class: "card empty" }, h("p", {}, message), href && h("a", { class: "btn", href }, label));
const tile = (value, label) =>
  h("div", { class: "card stat" }, h("b", {}, value), h("span", { class: "muted" }, label));
const headRow = (...titles) => h("thead", {}, h("tr", {}, titles.map((title) => h("th", {}, title))));
const rerender = () => window.dispatchEvent(new Event("rerender"));
const needLogin = (what) => empty(`Sign in to ${what}.`, "#/login", "Sign in");

function productCard(item) {
  return h("article", { class: "card product" },
    h("a", { href: `#/product/${item.id}`, "aria-label": item.name }, artwork(item.category, item.id)),
    h("div", { class: "body" },
      h("span", { class: "tag" }, pretty(item.category)),
      h("a", { href: `#/product/${item.id}` }, h("strong", {}, item.name)),
      h("div", { class: "row" },
        h("span", { class: "price" }, money(item.price)),
        h("button", { onclick: () => cart.add(item), disabled: item.stock < 1 }, item.stock < 1 ? "Sold out" : "Add"))));
}

export async function home() {
  const [products, stats] = await Promise.all([
    api("/products?page_size=8"),
    api("/orders/stats").catch(() => null),
  ]);
  return h("div", {},
    h("section", { class: "hero" },
      h("h1", {}, "Shop a real marketplace, powered by microservices."),
      h("p", {}, "Orders flow through queues to payment and notifications. Ask the assistant what real customers said before you buy."),
      h("a", { class: "btn", href: "#/shop" }, "Browse products"),
      h("a", { class: "btn ghost", href: "#/assistant" }, "Ask the Store")),
    h("div", { class: "stats" },
      tile(count(products.total), "products in the catalog"),
      stats && tile(count(stats.total_orders), "orders processed"),
      stats && tile(money(stats.total_revenue), "total order value")),
    h("div", { class: "row" }, h("h2", {}, "Featured"), h("a", { href: "#/shop" }, "See all")),
    h("div", { class: "grid" }, products.items.map(productCard)));
}

export async function shop(_id, query) {
  const categories = await api("/products/categories");
  const field = (name, attrs) => h("input", { name, value: query.get(name) || "", ...attrs });
  const select = (name, label, options) => {
    const node = h("select", { name, "aria-label": label }, options.map(([value, text]) => h("option", { value }, text)));
    node.value = query.get(name) || options[0][0];
    return node;
  };
  const form = h("form", { class: "toolbar", role: "search" },
    field("search", { type: "search", placeholder: "Search products", "aria-label": "Search products" }),
    select("category", "Category",
      [["", "All categories"], ...categories.map((c) => [c.category, `${pretty(c.category)} (${count(c.count)})`])]),
    field("min_price", { type: "number", min: 0, step: "any", placeholder: "Min price", "aria-label": "Minimum price" }),
    field("max_price", { type: "number", min: 0, step: "any", placeholder: "Max price", "aria-label": "Maximum price" }),
    select("sort", "Sort", [["default", "Featured"], ["price_asc", "Price: low to high"],
      ["price_desc", "Price: high to low"], ["newest", "Newest"]]),
    h("button", { type: "submit" }, "Apply"));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const next = new URLSearchParams([...new FormData(form)].filter(([, v]) => v !== "" && v !== "default"));
    location.hash = `#/shop?${next}`;
  });

  const params = new URLSearchParams(query);
  params.set("page_size", "24");
  const data = await api(`/products?${params}`);
  const pages = Math.max(1, Math.ceil(data.total / data.page_size));
  const go = (page) => {
    const next = new URLSearchParams(query);
    next.set("page", page);
    location.hash = `#/shop?${next}`;
  };
  return h("div", {},
    h("h1", {}, "Shop"),
    h("p", { class: "muted" }, `${count(data.total)} products`),
    form,
    data.items.length
      ? h("div", { class: "grid" }, data.items.map(productCard))
      : empty("No products match these filters.", "#/shop", "Clear filters"),
    data.total > data.page_size && h("div", { class: "pager" },
      h("button", { class: "secondary", disabled: data.page <= 1, onclick: () => go(data.page - 1) }, "Previous"),
      h("span", {}, `Page ${data.page} of ${count(pages)}`),
      h("button", { class: "secondary", disabled: data.page >= pages, onclick: () => go(data.page + 1) }, "Next")));
}

export async function product(id) {
  const item = await api(`/products/${Number(id)}`);
  return h("div", { class: "split" },
    h("div", { class: "card product" }, artwork(item.category, item.id)),
    h("div", { class: "stack" },
      h("span", { class: "tag" }, pretty(item.category)),
      h("h1", {}, item.name),
      h("div", { class: "price" }, money(item.price)),
      h("p", { class: "muted" }, item.description || "No description."),
      h("p", {}, item.stock > 0 ? `${count(item.stock)} in stock` : "Currently sold out"),
      h("div", { class: "row" },
        h("button", { disabled: item.stock < 1, onclick: () => cart.add(item) }, "Add to cart"),
        h("a", { class: "btn secondary", href: `#/assistant?product_id=${item.id}` }, "Ask what buyers say"))));
}

export function cartPage() {
  const items = cart.items();
  if (!items.length) return empty("Your cart is empty.", "#/shop", "Browse products");
  const checkout = h("button", {}, "Place order");
  checkout.addEventListener("click", async () => {
    checkout.disabled = true;
    try {
      const order = await api("/orders", {
        method: "POST",
        body: { items: items.map((i) => ({ product_id: i.id, quantity: i.quantity })) },
      });
      cart.clear();
      location.hash = `#/order/${order.id}`;
    } catch (error) {
      toast(error.message, "bad");
      checkout.disabled = false;
    }
  });
  return h("div", { class: "stack" },
    h("h1", {}, "Your cart"),
    h("div", { class: "card table-wrap" }, h("table", {},
      headRow("Product", "Price", "Quantity", "Subtotal", ""),
      h("tbody", {}, items.map((item) => h("tr", {},
        h("td", {}, h("a", { href: `#/product/${item.id}` }, item.name)),
        h("td", {}, money(item.price)),
        h("td", {}, h("input", {
          type: "number", min: 1, max: item.stock, value: item.quantity, "aria-label": `Quantity of ${item.name}`,
          onchange: (e) => { cart.setQuantity(item.id, Math.floor(Number(e.target.value)) || 1); rerender(); },
        })),
        h("td", {}, money(item.price * item.quantity)),
        h("td", {}, h("button", { class: "link", onclick: () => { cart.remove(item.id); rerender(); } }, "Remove"))))))),
    h("div", { class: "row" },
      h("strong", { class: "price" }, `Total ${money(cart.total())}`),
      session.token ? checkout : h("a", { class: "btn", href: "#/login" }, "Sign in to order")),
    h("p", { class: "muted" },
      "Demo payment rule: orders above the payment limit (1,000 by default) are declined, so you can watch the cancellation and stock restore."));
}

export async function orders(_id, query) {
  if (!session.token) return needLogin("see your orders");
  const page = Number(query.get("page")) || 1;
  const data = await api(`/orders?page=${page}&page_size=10`);
  if (!data.total) return empty("You have no orders yet.", "#/shop", "Start shopping");
  const pages = Math.ceil(data.total / data.page_size);
  return h("div", { class: "stack" },
    h("h1", {}, "Your orders"),
    h("div", { class: "card table-wrap" }, h("table", {},
      headRow("Order", "Placed", "Items", "Total", "Status"),
      h("tbody", {}, data.items.map((row) => h("tr", {},
        h("td", {}, h("a", { href: `#/order/${row.id}` }, `#${row.id}`)),
        h("td", {}, when(row.created_at)),
        h("td", {}, row.items.reduce((n, i) => n + i.quantity, 0)),
        h("td", {}, money(row.total_amount)),
        h("td", {}, statusBadge(row.status))))))),
    pages > 1 && h("div", { class: "pager" },
      page > 1 && h("a", { href: `#/orders?page=${page - 1}` }, "Previous"),
      h("span", {}, `Page ${page} of ${pages}`),
      page < pages && h("a", { href: `#/orders?page=${page + 1}` }, "Next")));
}

export async function order(id, _query, isCurrent) {
  if (!session.token) return needLogin("track your order");
  const orderId = Number(id);
  const box = h("div", { class: "stack" });

  async function draw() {
    const data = await api(`/orders/${orderId}`);
    const [payment, notes] = await Promise.all([
      api(`/payments/by-order/${orderId}`).catch(() => null),
      api(`/notifications?order_id=${orderId}`).catch(() => []),
    ]);
    const pending = data.status === "PENDING";
    const failed = data.status === "CANCELLED";
    const step = (label, state) => h("li", { class: state }, label);
    const table = h("table", {},
      headRow("Product", "Quantity", "Unit price"),
      h("tbody", {}, data.items.map((item) => h("tr", {},
        h("td", {}, h("a", { href: `#/product/${item.product_id}` }, `Product ${item.product_id}`)),
        h("td", {}, item.quantity),
        h("td", {}, money(item.unit_price))))));
    box.replaceChildren(...[
      h("div", { class: "row" }, h("h1", {}, `Order #${data.id}`), statusBadge(data.status)),
      h("ol", { class: "steps card" },
        step("Order placed", "done"),
        step(failed ? "Payment declined" : "Payment", pending ? "active" : failed ? "failed" : "done"),
        step(failed ? "Cancelled" : "Confirmed", pending ? "" : failed ? "failed" : "done")),
      failed && payment?.reason && h("div", { class: "notice bad" }, payment.reason),
      h("div", { class: "card table-wrap" }, table),
      h("strong", { class: "price" }, `Total ${money(data.total_amount)}`),
      notes.length > 0 && h("div", { class: "card stack" }, h("h2", {}, "Messages sent to you"),
        notes.map((n) => h("div", { class: "review" }, h("strong", {}, n.subject), h("div", {}, n.body)))),
    ].filter(Boolean));
    return { pending, awaitingNote: !pending && data.user_id !== null && notes.length === 0 };
  }

  let state = await draw();
  // Payment and notification run asynchronously, so keep polling for a short while.
  (async () => {
    for (let i = 0; i < 30 && (state.pending || state.awaitingNote); i += 1) {
      await new Promise((resolve) => setTimeout(resolve, 1500));
      if (!isCurrent()) return;
      try { state = await draw(); } catch { return; }
    }
  })();
  return box;
}

const SUGGESTIONS = [
  "Is delivery usually on time?",
  "What do buyers complain about most?",
  "Is the product quality good?",
  "Does it match the description?",
];

export async function assistant(_id, query) {
  if (!session.token) return needLogin("ask the assistant");
  const productId = Number(query.get("product_id")) || null;
  const categories = productId ? [] : await api("/ai/categories").catch(() => []);
  const question = h("textarea", { rows: 3, maxlength: 500, required: true, minlength: 3,
    placeholder: "Ask about products, delivery or quality" });
  const category = h("select", {}, h("option", { value: "" }, "All categories"),
    categories.map((c) => h("option", { value: c.category }, `${pretty(c.category)} (${c.avg_score} of 5)`)));
  const submit = h("button", { type: "submit" }, "Ask");
  const output = h("div", { class: "stack", "aria-live": "polite" });
  const form = h("form", { class: "card" },
    h("div", { class: "chips" }, SUGGESTIONS.map((text) =>
      h("button", { type: "button", onclick: () => { question.value = text; form.requestSubmit(); } }, text))),
    h("label", {}, "Your question", question),
    !productId && h("label", {}, "Limit to category", category),
    submit);

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    submit.disabled = true;
    output.replaceChildren(h("div", { class: "loading" }, "Reading customer reviews..."));
    try {
      const body = { question: question.value.trim() };
      if (productId) body.product_id = productId;
      else if (category.value) body.category = category.value;
      const reply = await api("/ai/ask", { method: "POST", body });
      const sources = reply.sources.length > 0 && h("div", { class: "card stack" },
        h("h2", {}, "Reviews used (original Portuguese)"),
        reply.sources.map((src) => h("div", { class: "review" },
          stars(src.score),
          h("div", { lang: "pt" }, src.text),
          h("small", { class: "muted" }, `[${src.review_id}] `,
            h("a", { href: `#/product/${src.product_id}` }, `product ${src.product_id}`)))));
      output.replaceChildren(...[
        reply.degraded && h("div", { class: "notice" },
          "The AI summary is unavailable right now, so here are the most relevant reviews."),
        h("div", { class: "card stack" },
          h("p", { class: "answer" }, reply.answer),
          h("div", { class: "row muted" },
            h("span", {}, `Sentiment: ${reply.sentiment}`),
            h("span", {}, `Confidence: ${reply.confidence}`),
            h("span", {}, `${count(reply.stats.review_count)} reviews in scope, average ${reply.stats.avg_score.toFixed(1)} of 5`),
            h("span", {}, reply.cached ? "From cache" : `${(reply.latency_ms / 1000).toFixed(1)} s`))),
        sources,
      ].filter(Boolean));
    } catch (error) {
      output.replaceChildren(h("div", { class: "notice bad" }, error.message));
    } finally {
      submit.disabled = false;
    }
  });

  return h("div", { class: "stack" },
    h("div", {}, h("h1", {}, "Ask the Store"),
      h("p", { class: "muted" }, productId
        ? `Answers use only reviews of product ${productId}.`
        : "Answers are grounded in real customer reviews and cite their sources.")),
    form, output);
}

function barChart(rows, label) {
  const max = Math.max(1, ...rows.map((r) => r.value));
  const width = 720;
  const height = 240;
  const slot = width / Math.max(1, rows.length);
  const every = Math.max(1, Math.ceil(rows.length / 8));
  return s("svg", { class: "chart", viewBox: `0 0 ${width} ${height}`, role: "img", "aria-label": label },
    rows.map((row, i) => {
      const bar = (row.value / max) * (height - 40);
      return s("g", {},
        s("rect", { class: "bar-fill", x: i * slot + 3, y: height - 22 - bar, width: Math.max(2, slot - 6), height: bar, rx: 3 },
          s("title", {}, `${row.label}: ${count(row.value)}`)),
        i % every === 0 && s("text", { x: i * slot + 3, y: height - 6 }, row.label));
    }),
    s("text", { x: 0, y: 12 }, `peak ${count(max)}`));
}

export async function insights() {
  const [stats, payments] = await Promise.all([api("/orders/stats"), api("/payments/stats")]);
  const statuses = Object.entries(stats.orders_by_status).sort((a, b) => b[1] - a[1]);
  return h("div", {},
    h("h1", {}, "Insights"),
    h("p", { class: "muted" }, "Live numbers from the order and payment services."),
    h("div", { class: "stats" },
      tile(count(stats.total_orders), "orders"),
      tile(money(stats.total_revenue), "order value"),
      tile(count(payments.success_count), "successful payments"),
      tile(count(payments.failed_count), "declined payments")),
    h("div", { class: "stack" },
      h("div", { class: "card" }, h("h2", {}, "Orders per month"),
        barChart(stats.orders_per_month.map((m) => ({ label: m.month, value: m.orders })), "Orders per month")),
      h("div", { class: "card table-wrap" }, h("h2", {}, "Orders by status"),
        h("table", {}, h("tbody", {}, statuses.map(([name, value]) => h("tr", {},
          h("td", {}, statusBadge(name)),
          h("td", {}, count(value)),
          h("td", {}, `${((value / Math.max(1, stats.total_orders)) * 100).toFixed(1)}%`))))))));
}

const SERVICES = ["user", "product", "order", "payment", "notification", "ai"];

export async function status() {
  const results = await Promise.all(SERVICES.map(async (name) => {
    try {
      return { name, data: await api(`/health/${name}`) };
    } catch (error) {
      return { name, error: error instanceof ApiError ? error.message : "unreachable" };
    }
  }));
  const details = (data) => Object.entries(data)
    .filter(([key]) => !["service", "status"].includes(key))
    .map(([key, value]) => `${pretty(key)}: ${typeof value === "object" ? Object.values(value).join(", ") : value}`);
  return h("div", { class: "stack" },
    h("div", { class: "row" }, h("h1", {}, "System status"),
      h("button", { class: "secondary", onclick: rerender }, "Refresh")),
    h("div", { class: "grid" }, results.map((r) => h("div", { class: "card stack" },
      h("div", { class: "row" }, h("strong", {}, `${r.name}-service`),
        h("span", { class: `badge ${r.data ? "ok" : "bad"}` }, r.data ? "UP" : "DOWN")),
      h("div", { class: "muted" }, r.data ? details(r.data).map((line) => h("div", {}, line)) : r.error)))));
}

export function login() {
  let registering = false;
  const holder = h("div", {});
  function draw() {
    const name = h("input", { name: "full_name", required: true, autocomplete: "name", maxlength: 255 });
    const email = h("input", { name: "email", type: "email", required: true, autocomplete: "email" });
    const password = h("input", { name: "password", type: "password", required: true,
      minlength: registering ? 8 : null, autocomplete: registering ? "new-password" : "current-password" });
    const submit = h("button", { type: "submit" }, registering ? "Create account" : "Sign in");
    const form = h("form", { class: "card form-card" },
      h("h1", {}, registering ? "Create your account" : "Welcome back"),
      registering && h("label", {}, "Full name", name),
      h("label", {}, "Email", email),
      h("label", {}, "Password", password),
      h("div", { class: "row" }, submit,
        h("button", { type: "button", class: "link", onclick: () => { registering = !registering; draw(); } },
          registering ? "I already have an account" : "Create an account")));
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      submit.disabled = true;
      try {
        const credentials = { email: email.value.trim(), password: password.value };
        if (registering) {
          await api("/users/register", { method: "POST", body: { ...credentials, full_name: name.value.trim() } });
        }
        const reply = await api("/users/login", { method: "POST", body: credentials });
        session.token = reply.access_token;
        location.hash = cart.size() ? "#/cart" : "#/shop";
      } catch (error) {
        toast(error.message, "bad");
        submit.disabled = false;
      }
    });
    holder.replaceChildren(form);
  }
  draw();
  return holder;
}
