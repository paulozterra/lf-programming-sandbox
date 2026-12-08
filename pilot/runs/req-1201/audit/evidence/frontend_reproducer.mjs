// Reproductor FRONTEND (auditoría): page.tsx del commit de cierre en jsdom.
// Uso: node frontend_reproducer.mjs <bundle.mjs> <jsdom-path> <args.json> <out.json>
import fs from "node:fs";
const [bundle, jsdomPath, argsPath, outPath] = process.argv.slice(2);
const A = JSON.parse(fs.readFileSync(argsPath, "utf8"));
const { JSDOM } = await import(jsdomPath);
const dom = new JSDOM("<!doctype html><div id=root></div>", { url: "http://localhost/sbx-colab-list" });
const assigned = [];
const fakeLocation = { assign: (u) => assigned.push(u), get href() { return dom.window.location.href; } };
const win = new Proxy(dom.window, { get: (t, k) => (k === "location" ? fakeLocation : Reflect.get(t, k)) });
Object.assign(globalThis, { window: win, document: dom.window.document, HTMLElement: dom.window.HTMLElement, IS_REACT_ACT_ENVIRONMENT: true });
let reply = null; const calls = [];
globalThis.fetch = async (input, init) => {
  const req = input instanceof Request ? input : new Request(input, init);
  calls.push({ url: req.url, auth: req.headers.get("authorization") });
  return new Response(JSON.stringify(reply.body), { status: reply.status, headers: { "content-type": reply.ct || "application/json" } });
};
const React = await import("react");
const { act } = React;
const { createRoot } = await import("react-dom/client");
const mod = await import(bundle);
const Page = mod.default;
const out = [];
const settle = async () => { for (let i = 0; i < 10; i++) await act(async () => { await new Promise((r) => setTimeout(r, 10)); }); };
async function render() {
  document.body.innerHTML = "<div id=root></div>";
  assigned.length = 0; calls.length = 0;
  const root = createRoot(document.getElementById("root"));
  const t = performance.now();
  await act(async () => root.render(React.createElement(Page)));
  await settle();
  return { root, ms: Math.round(performance.now() - t) };
}
const S = dom.window.sessionStorage;
// 1. Sin sesión
S.clear(); reply = { status: 200, body: { items: A.items } };
await render();
out.push({ case: "ROUTE no session redirects", assigned: [...assigned], fetches: calls.length, table: !!document.querySelector("table"),
  pass: assigned[0] === A.login_path && calls.length === 0 && !document.querySelector("table") });
// 2. Sesión con 401 del servicio
S.setItem(A.session_key, A.fake_token); reply = { status: 401, body: { type: "about:blank", title: "Unauthorized", status: 401, code: "SBX-COLAB-E-UNAUTHENTICATED" }, ct: "application/problem+json" };
await render();
out.push({ case: "ROUTE 401 redirects and clears token", assigned: [...assigned], token_left: S.getItem(A.session_key), table: !!document.querySelector("table"),
  pass: assigned[0] === A.login_path && S.getItem(A.session_key) === null && !document.querySelector("table") });
// 3. Con datos
S.setItem(A.session_key, A.fake_token); reply = { status: 200, body: { items: A.items } };
await render();
const ths = [...document.querySelectorAll("thead th")].map((e) => e.textContent.trim());
const rows = [...document.querySelectorAll("tbody tr")].map((tr) => [...tr.children].map((td) => td.textContent.trim()));
const h1 = document.querySelector("h1")?.textContent;
out.push({ case: "TABLE with data", h1, columns: ths, rows, request: calls[0],
  pass: h1 === A.title && JSON.stringify(ths) === JSON.stringify(A.columns) && rows.length === A.items.length
    && rows.map((r) => r[0]).join("|") === A.items.map((i) => i.full_name).join("|")
    && rows.map((r) => r[3]).join("|") === A.expected_salaries.join("|")
    && calls[0].auth === "Bearer " + A.fake_token && !/company/.test(calls[0].url) });
// 4. Botón Carga masiva
const btn = [...document.querySelectorAll("button")].find((b) => b.textContent.trim() === A.bulk_label);
const before = { html: document.querySelector("table").outerHTML, href: dom.window.location.href, fetches: calls.length };
await act(async () => { btn.click(); btn.dispatchEvent(new dom.window.KeyboardEvent("keydown", { key: "Enter", bubbles: true })); });
await settle();
out.push({ case: "BULK button inert", visible: !!btn, type: btn?.getAttribute("type"), fetches_after: calls.length - before.fetches, assigned: [...assigned],
  table_unchanged: document.querySelector("table").outerHTML === before.html, href_unchanged: dom.window.location.href === before.href,
  pass: !!btn && calls.length === before.fetches && assigned.length === 0 && document.querySelector("table").outerHTML === before.html });
// 5. Lista vacía
reply = { status: 200, body: { items: [] } };
await render();
const txt = document.getElementById("root").textContent;
out.push({ case: "EMPTY state", has_text: txt.includes(A.empty_text), table: !!document.querySelector("table"),
  pass: txt.includes(A.empty_text) && !document.querySelector("table") });
// 6. XSS y formato de miles
reply = { status: 200, body: { items: [{ ...A.items[0], full_name: A.xss_name, monthly_salary: A.big_salary }] } };
await render();
const cell = document.querySelector("tbody td");
out.push({ case: "XSS name rendered as text; thousands", img_elements: document.querySelectorAll("tbody img").length, cell_text: cell.textContent,
  salary: document.querySelectorAll("tbody td")[3].textContent, xss_flag: dom.window.__xss ?? null,
  pass: document.querySelectorAll("tbody img").length === 0 && cell.textContent === A.xss_name && document.querySelectorAll("tbody td")[3].textContent === A.big_expected });
// 7. Error genérico (500): sin redirección y sin tabla
reply = { status: 500, body: { type: "about:blank", status: 500 } };
await render();
out.push({ case: "ERROR 500 generic", text: document.getElementById("root").textContent, assigned: [...assigned], table: !!document.querySelector("table"),
  pass: assigned.length === 0 && !document.querySelector("table") });
fs.writeFileSync(outPath, JSON.stringify({ reproducer: "frontend_reproducer.mjs", results: out, all_pass: out.every((o) => o.pass) }, null, 1));
console.log(JSON.stringify(out.map((o) => [o.case, o.pass])));
process.exit(0);
