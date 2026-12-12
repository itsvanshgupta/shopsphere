// Tiny hash router: #/page/id?query
import { api, cart, h, session } from "./core.js";
import * as views from "./views.js";

const routes = {
  "": views.home, shop: views.shop, product: views.product, cart: views.cartPage, orders: views.orders,
  order: views.order, assistant: views.assistant, insights: views.insights, status: views.status, login: views.login,
};

const main = document.getElementById("main");
let generation = 0;

async function render() {
  const current = ++generation;
  const isCurrent = () => current === generation;
  const [path, search = ""] = location.hash.replace(/^#\/?/, "").split("?");
  const [name, id] = path.split("/");
  if (name === "main") return; // the skip link, not a page
  const view = Object.hasOwn(routes, name) ? routes[name] : null;
  for (const link of document.querySelectorAll("#nav a")) {
    if (link.dataset.route === name) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  main.replaceChildren(h("div", { class: "loading" }, "Loading..."));
  try {
    const node = view
      ? await view(id, new URLSearchParams(search), isCurrent)
      : h("div", { class: "card empty" }, h("p", {}, "Page not found."), h("a", { class: "btn", href: "#/" }, "Go home"));
    if (isCurrent()) main.replaceChildren(node);
  } catch (error) {
    if (isCurrent()) {
      main.replaceChildren(h("div", { class: "card empty" },
        h("p", { class: "notice bad" }, error.message),
        h("button", { onclick: render }, "Try again")));
    }
  }
}

async function drawAccount() {
  const box = document.getElementById("account");
  if (!session.token) {
    box.replaceChildren(h("a", { class: "btn", href: "#/login" }, "Sign in"));
    return;
  }
  const signOut = h("button", { class: "secondary", onclick: () => { session.token = null; location.hash = "#/"; } },
    "Sign out");
  box.replaceChildren(signOut);
  try {
    const me = await api("/users/me");
    box.replaceChildren(h("span", { class: "muted" }, `${me.full_name.split(" ")[0]} `), signOut);
  } catch { /* an expired token is handled inside api() */ }
}

const drawCartCount = () => { document.getElementById("cart-count").textContent = cart.size(); };

window.addEventListener("hashchange", render);
window.addEventListener("rerender", render);
window.addEventListener("cart", drawCartCount);
window.addEventListener("storage", drawCartCount);
window.addEventListener("session", drawAccount);

drawAccount();
drawCartCount();
render();
