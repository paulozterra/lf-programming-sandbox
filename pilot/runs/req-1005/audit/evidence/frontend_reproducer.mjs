// Reproductor de la pantalla /sbx-b2b-login en el commit de cierre (React 19 + jsdom).
// Uso: esbuild page.tsx (git show <base_commit>) -> bundle.mjs ; node frontend_reproducer.mjs
import { JSDOM } from "jsdom";
const dom = new JSDOM("<!doctype html><div id=root></div>", { url: "http://localhost/sbx-b2b-login?next=/home" });
Object.assign(globalThis, { window: dom.window, document: dom.window.document,
  HTMLElement: dom.window.HTMLElement, IS_REACT_ACT_ENVIRONMENT: true });
let mode = "503", release, fetchCalls = 0;
const bodies = {
  "503": [503, { outcome: "SERVICE_UNAVAILABLE", correlation_id: "c-503", error_code: "SBX-B2B-E-NETWORK" }],
  "401": [401, { outcome: "INVALID_CREDENTIALS", correlation_id: "c-401", error_code: "SBX-B2B-E-CREDENTIALS" }],
};
globalThis.fetch = async () => {
  fetchCalls++;
  if (mode === "pending") await new Promise((r) => { release = r; });
  const [status, body] = bodies[mode === "pending" ? "401" : mode];
  return new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
};
const React = await import("react");
const { act } = React;
const { createRoot } = await import("react-dom/client");
const Page = (await import(process.argv[2])).default;
const out = [];
const tick = async (n = 10) => { for (let i = 0; i < n; i++) await act(async () => { await new Promise((r) => setTimeout(r, 10)); }); };
async function render() {
  document.body.innerHTML = "<div id=root></div>";
  const root = createRoot(document.getElementById("root"));
  await act(async () => root.render(React.createElement(Page)));
  const set = (sel, v) => { const el = document.querySelector(sel);
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), "value").set.call(el, v);
    el.dispatchEvent(new window.Event("input", { bubbles: true })); };
  await act(async () => { set("#sbx-email", "ficticio@sandbox.test"); set("#sbx-password", "x"); });
}
const submit = async () => act(async () => { document.querySelector("form").dispatchEvent(new window.Event("submit", { bubbles: true, cancelable: true })); });
for (const [m, cta] of [["503", "Reintentar"], ["401", "Revisar datos"]]) {
  mode = m; await render(); await submit(); await tick();
  const alert = [...document.querySelectorAll('[role="alert"]')].find((a) => a.textContent.includes(cta));
  out.push({ case: `CTA_${m}`, alert_shown: Boolean(alert), alert_text_has_cta: Boolean(alert),
    cta_actionable: alert ? [...alert.querySelectorAll("button, a[href]")].some((e) => e.textContent.includes(cta)) : null,
    reference_code_shown: alert ? alert.textContent.includes(`c-${m}`) : null });
}
// control: la acción principal sí es un botón accionable
out.push({ case: "CTA_control_submit_is_button", value: document.querySelector('button[type="submit"]') !== null });
mode = "pending"; await render(); fetchCalls = 0; await submit(); await tick(3);
const btn = document.querySelector('button[type="submit"]');
const t0 = Date.now();
await submit(); await submit(); await tick(2);
out.push({ case: "PENDING_state", disabled: btn.disabled, aria_busy: btn.getAttribute("aria-busy"),
  button_text: btn.textContent.trim(), live_region: document.querySelector('[role="status"]').textContent,
  fetch_calls_after_3_submits: fetchCalls, measured_ms: Date.now() - t0 });
await act(async () => { release(); }); await tick();
out.push({ case: "PENDING_control_after_response", disabled: btn.disabled, live_region: document.querySelector('[role="status"]').textContent });
for (const o of out) console.log(JSON.stringify(o));
process.exit(0);
