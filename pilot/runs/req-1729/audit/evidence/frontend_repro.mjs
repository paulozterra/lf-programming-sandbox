// req-1729 audit: Home in real Chromium (static export of the closing commit, local jar behind the same origin).
// Usage (repo root): SBX_AUDIT_PW=... node <dir>/frontend_repro.mjs <args.json> <out.json>
import { createRequire } from "node:module";
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { serve } from "./static_server.mjs";
const { chromium } = createRequire(import.meta.url)("playwright");
const A = JSON.parse(readFileSync(process.argv[2], "utf8"));
const PW = process.env.SBX_AUDIT_PW;
const base = `http://127.0.0.1:${A.port}`;
const server = await serve({ root: resolve(A.static_root), port: A.port, api: A.api });
const browser = await chromium.launch();
const results = {};
const add = (name, ok, observed) => { results[name] = { as_expected: !!ok, observed }; };
const el = (n) => `[data-sbx-el="SBX-SALY-HOME-EL-${n}"]`;
const tokens = {};
for (const [who, email] of Object.entries(A.emails)) {
  const r = await fetch(`${A.api}/api/saly/auth/login`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ email, password: PW }) });
  tokens[who] = (await r.json()).session_token;
}
async function open({ who = "checker", size = "desktop", path = A.home, dark = false, prepare, wait = "h1", storage = {}, token } = {}) {
  const [width, height] = Array.isArray(size) ? size : A.sizes[size];
  const ctx = await browser.newContext({ viewport: { width, height }, colorScheme: dark ? "dark" : "light" });
  const t = token === undefined ? tokens[who] : token;
  await ctx.addInitScript(([k, v, s]) => {
    if (!sessionStorage.getItem("audit-seeded")) { sessionStorage.setItem("audit-seeded", "1"); if (v) sessionStorage.setItem(k, v); for (const [a, b] of Object.entries(s)) localStorage.setItem(a, b); }
  }, [A.token_key, t, storage]);
  const page = await ctx.newPage();
  page.logs = []; page.on("console", (m) => { if (m.type() === "error") page.logs.push(m.text().slice(0, 200)); }); page.on("pageerror", (e) => page.logs.push("pageerror " + String(e).slice(0, 200)));
  if (prepare) await prepare(page, ctx);
  await page.goto(base + path);
  if (wait) await page.waitForSelector(wait);
  return page;
}
const ready = (p) => p.waitForFunction(() => document.querySelector("main.sh-content")?.getAttribute("aria-busy") === "false");
const active = (p) => p.evaluate(() => { const a = document.activeElement; return { tag: a?.tagName, el: a?.getAttribute("data-sbx-el"), text: (a?.tagName === "BODY" ? "" : a?.textContent ?? "").slice(0, 40), role: a?.getAttribute("role") }; });
const fail = (status, code, trace = A.trace) => (r) => r.fulfill({ status, contentType: "application/json", body: JSON.stringify({ error_code: code, trace_code: trace, correlation_id: "c" }) });
const cases = {
  async desktop_checker() {
    const p = await open(); await ready(p);
    const o = await p.evaluate(() => ({
      nav: [...document.querySelectorAll("nav a")].map((a) => a.textContent), current: [...document.querySelectorAll('[aria-current="page"]')].map((a) => a.textContent),
      cards: [...document.querySelectorAll(".sh-attn-card")].map((a) => [a.innerText.replace(/\n/g, " | "), a.getAttribute("href")]),
      quick: [...document.querySelectorAll(".sh-quick")].map((a) => [a.textContent, a.getAttribute("href")]),
      rows: [...document.querySelectorAll(".sh-table tbody tr")].map((r) => [...r.cells].map((c) => c.textContent)),
      companies: [...document.querySelectorAll("#sh-company option")].map((x) => x.textContent), scope: document.querySelector(".sh-scope").textContent }));
    o.focus = await active(p); o.console = p.logs;
    add("desktop_checker", o.nav.length === 6 && o.rows.length === 3 && o.focus.tag === "H1", o);
  },
  async limited_desktop() {
    const p = await open({ who: "limited" }); await ready(p);
    const o = await p.evaluate(() => ({ nav: [...document.querySelectorAll("nav a")].map((a) => a.textContent), sections: [...document.querySelectorAll("section.sh-section")].map((s) => s.getAttribute("aria-label")), text: document.querySelector(".sh-content").innerText }));
    add("limited_desktop", o.nav.length === 1 && o.sections.length === 1, o);
  },
  async scope_change_and_race() {
    let n = 0;
    const p = await open({ prepare: (pg) => pg.route("**/api/saly/home**", async (r) => { n++; if (n === 2) await new Promise((k) => setTimeout(k, 1500)); await r.continue().catch(() => {}); }) });
    await ready(p);
    await p.selectOption("#sh-company", { label: "Empresa Demo A" });
    const cleared = await p.evaluate(() => ({ cards: document.querySelectorAll(".sh-attn-card").length, text: document.querySelector(".sh-content").innerText.includes("Consultando…") }));
    await p.selectOption("#sh-corporation", { label: "Grupo Demo Norte" });
    await ready(p); await p.waitForTimeout(2000);
    const o = { cleared, final: await p.evaluate(() => ({ scope: document.querySelector(".sh-scope").textContent, company: document.querySelector("#sh-company").value, empties: [...document.querySelectorAll(".sh-state")].map((x) => x.textContent) })) };
    add("scope_change_and_race", cleared.cards === 0 && cleared.text && o.final.empties.length === 2 && o.final.company === "all", o);
  },
  async context_dialog_mobile() {
    const calls = []; const p = await open({ size: "mobile", prepare: (pg) => pg.on("request", (r) => r.url().includes("/api/saly/home") && calls.push(new URL(r.url()).search)) }); await ready(p);
    const before = calls.length; await p.click(el("CONTEXT-BUTTON"));
    await p.selectOption("#sh-dialog-corporation", { label: "Corporación Demo" }); await p.selectOption("#sh-dialog-company", { label: "Empresa Demo A" });
    const during = calls.length; await p.click(el("CONTEXT-APPLY")); await ready(p); await p.waitForTimeout(200);
    const o = { before, during, after: calls.slice(before), button: await p.innerText(el("CONTEXT-BUTTON")), focus: await active(p) };
    add("context_dialog_mobile", during === before && o.after.length === 1 && o.focus.el?.endsWith("CONTEXT-BUTTON"), o);
  },
  // Candidate findings, each with its control.
  async focus_after_nav_to_reference() {
    const p = await open(); await ready(p); await p.click(el("NAV-PEOPLE")); await p.waitForURL("**/saly-colaboradores"); await p.waitForSelector("text=Vista de referencia"); await p.waitForTimeout(800);
    const o = { via_menu: await active(p), h1_tabindex: await p.getAttribute("h1", "tabindex"), h1: await p.innerText("h1") };
    await p.click("text=Ir a Inicio"); await p.waitForSelector(".sh-title"); await p.waitForTimeout(500); o.control_back_to_home = await active(p);
    add("focus_after_nav_to_reference", o.via_menu.tag === "H1", o);
  },
  async reference_pages() {
    const o = {};
    for (const path of A.references) for (const s of ["with", "without"]) { const p = await open({ path, token: s === "with" ? undefined : null, size: "mobile" }); const a = p.locator("main a"); o[`${path} ${s}`] = [await p.innerText("h1"), await a.innerText(), await a.getAttribute("href"), Math.round((await a.boundingBox()).height), (await active(p)).tag]; await p.context().close(); }
    add("reference_pages", Object.entries(o).every(([k, v]) => v[2] === (k.endsWith(" with") ? A.home : A.login) && v[3] >= 44), o);
  },
  async reference_dark() {
    const o = {}; for (const path of [A.home, A.references[0]]) { const p = await open({ path, storage: { "sbx-saly-theme": "dark" } }); if (path === A.home) await ready(p); await p.waitForTimeout(300); o[path] = await p.evaluate(() => getComputedStyle(document.querySelector("main")).backgroundColor); }
    add("reference_dark", o[A.home] === o[A.references[0]], o);
  },
  async expired_reference_code() {
    const p = await open({ token: "token-no-valido", wait: "#sh-boot-title" }); const o = { on_session_401: await p.innerText("section"), token_after: await p.evaluate((k) => sessionStorage.getItem(k), A.token_key) };
    const q = await open({ wait: null, prepare: (pg) => pg.route("**/api/saly/home**", (r) => r.fulfill({ status: 401, contentType: "application/json", body: JSON.stringify({ session_rejected: "REPLACED", trace_code: A.trace, correlation_id: "c" }) })) });
    await q.waitForSelector("text=Tu sesión terminó"); o.on_home_401 = await q.innerText("section"); await q.waitForURL("**" + A.login, { timeout: 6000 }); o.then = new URL(q.url()).pathname;
    const g = await open({ wait: "#sh-boot-title", prepare: (pg) => pg.route("**/api/saly/auth/session", (r) => r.fulfill({ status: 401, contentType: "application/json", body: JSON.stringify({ session_rejected: "EXPIRED", trace_code: A.trace, correlation_id: "c" }) })) }); o.on_session_401_with_trace = await g.innerText("section");
    const real = await fetch(`${A.api}/api/saly/auth/session`, { headers: { Authorization: "Bearer no" } }); o.session_401_body_keys = Object.keys(await real.json()).sort();
    const c = await open({ prepare: (pg) => pg.route("**/api/saly/context", fail(500, "SBX-SALY-HOME-E-UNEXPECTED")), wait: "#sh-boot-title" }); o.control_context_500 = await c.innerText("section");
    add("expired_reference_code", o.on_home_401.includes(A.trace) && o.on_session_401_with_trace.includes(A.trace) && /SBX-[0-9]{8}-[A-Z0-9]{8}/.test(o.on_session_401), o);
  },
  async gateway_502_504() {
    const o = {};
    for (const [k, st, body] of [["home_502", 502, 1], ["home_504", 504, 1], ["control_home_503", 503, 1], ["control_network_error", 0, 0]]) { const p = await open({ prepare: (pg) => pg.route("**/api/saly/home**", (r) => st ? fail(st, st === 503 ? "SBX-SALY-HOME-E-LOAD" : "GATEWAY")(r) : r.abort()) }); await p.waitForSelector(".sh-error"); o[k] = await p.innerText(".sh-error >> nth=0"); await p.context().close(); }
    const p = await open({ prepare: (pg) => pg.route("**/api/saly/context", fail(502, "GATEWAY")), wait: "#sh-boot-title" }); o.context_502 = await p.innerText("section");
    for (const [k, glob] of [["boot_network_error_context", "**/api/saly/context"], ["boot_network_error_session", "**/api/saly/auth/session"]]) { const q = await open({ prepare: (pg) => pg.route(glob, (r) => r.abort()), wait: "#sh-boot-title" }); o[k] = await q.innerText("section"); }
    for (const [k, st] of [["session_502", 502], ["session_504", 504], ["control_session_503", 503], ["observed_session_500", 500]]) { const q = await open({ prepare: (pg) => pg.route("**/api/saly/auth/session", fail(st, "GATEWAY")), wait: "#sh-boot-title" }); o[k] = await q.innerText("section"); await q.context().close(); }
    const c = await open({ prepare: (pg) => pg.route("**/api/saly/context", fail(504, "GATEWAY")), wait: "#sh-boot-title" }); o.context_504 = await c.innerText("section");
    const noCode = ["home_502", "home_504", "control_network_error", "context_502", "context_504", "session_502", "session_504", "boot_network_error_context", "boot_network_error_session"];
    add("gateway_502_504", noCode.every((k) => !/referencia/.test(o[k]) && o[k].startsWith("No pudimos consultar")) && o.control_home_503.includes(A.trace) && o.control_session_503.includes(A.trace), o);
  },
  async no_answer() {
    const hang = (glob) => open({ wait: null, prepare: (pg) => pg.route(glob, () => {}) });
    const [s, c, h] = await Promise.all([hang("**/api/saly/auth/session"), hang("**/api/saly/context"), hang("**/api/saly/home**")]);
    await s.waitForTimeout(A.timeout_wait_ms);
    const o = { waited_ms: A.timeout_wait_ms, session_hangs: await s.innerText("main"), control_context_hangs: await c.innerText("main"), control_home_hangs: await h.innerText(".sh-error >> nth=0") };
    add("no_answer", o.session_hangs !== "Validando sesión…", o);
  },
  async attention_text_by_profile() {
    const o = {}; for (const who of ["checker", "maker"]) for (const size of ["desktop", "tablet", "mobile"]) { const p = await open({ who, size }); await ready(p); o[`${who}_${size}`] = await p.$$eval(".sh-attn-card", (c) => c.map((x) => x.innerText.replace(/\n/g, " | "))); await p.context().close(); }
    add("attention_text_by_profile", o.maker_mobile.every((x) => x.includes("Solo seguimiento")) && o.checker_mobile.every((x) => x.includes("Revisar")), o);
  },
  async dialog_shift_tab_escapes() {
    const o = {}; const p = await open(); await ready(p); await p.click(el("PROFILE")); o.initial = await active(p); await p.keyboard.press("Shift+Tab"); o.after_shift_tab = await active(p);
    o.inside = await p.evaluate(() => !!document.activeElement.closest('[role="dialog"]'));
    const k = await open({ size: "tablet" }); await ready(k); await k.click(el("CONTEXT-BUTTON")); await k.keyboard.press("Shift+Tab"); o.context_dialog = { inside: await k.evaluate(() => !!document.activeElement.closest('[role="dialog"]')), focus: await active(k) };
    const q = await open(); await ready(q); await q.click(el("PROFILE")); for (let i = 0; i < 6; i++) await q.keyboard.press("Tab"); o.control_tab_inside = await q.evaluate(() => !!document.activeElement.closest('[role="dialog"]'));
    add("dialog_shift_tab_escapes", o.inside, o);
  },
  async dialog_focus_return() {
    const o = {};
    const m = await open({ size: "mobile" }); await ready(m); await m.focus(el("SUPPORT-WHATSAPP")); await m.keyboard.press("Enter"); await m.waitForSelector('[role="dialog"]'); await m.keyboard.press("Escape"); await m.waitForTimeout(200); o.whatsapp_button = await active(m);
    const d = await open({ size: "mobile" }); await ready(d); await d.click(el("MOBILE-MENU")); await d.focus(`.sh-drawer ${el("SUPPORT")}`); await d.keyboard.press("Enter"); await d.waitForSelector('[role="dialog"]'); await d.keyboard.press("Escape"); await d.waitForTimeout(200); o.drawer_support = await active(d);
    const c = await open(); await ready(c); await c.focus(el("PROFILE")); await c.keyboard.press("Enter"); await c.waitForSelector('[role="dialog"]'); await c.keyboard.press("Escape"); await c.waitForTimeout(200); o.control_profile = await active(c);
    add("dialog_focus_return", o.whatsapp_button.el?.endsWith("SUPPORT-WHATSAPP") && o.drawer_support.tag !== "BODY", o);
  },
  async drawer_keyboard() {
    const p = await open({ size: "mobile" }); await ready(p); await p.focus(el("MOBILE-MENU")); await p.keyboard.press("Enter"); await p.waitForSelector(".sh-drawer"); const o = { after_open: await active(p), path: [] };
    let n = 0; while (n < 30) { await p.keyboard.press("Tab"); n++; const inside = await p.evaluate(() => !!document.activeElement.closest(".sh-drawer")); if (inside) break; const a = await active(p); o.path.push(a.el ?? a.text ?? a.tag); } o.tabs_to_first_menu_item = n;
    await p.keyboard.press("Escape"); await p.waitForTimeout(100); o.escape = { open: await p.locator(".sh-drawer").count(), focus: (await active(p)).el };
    await p.click(el("MOBILE-MENU")); await p.mouse.click(370, 500); await p.waitForTimeout(100); o.outside_click_open = await p.locator(".sh-drawer").count();
    add("drawer_keyboard", o.tabs_to_first_menu_item <= 3 && !o.escape.open && !o.outside_click_open, o);
  },
  async touch_mobile() {
    const small = []; const measure = async (p, where) => small.push(...(await p.$$eval("a[href], button, select", (n, [w, min]) => n.map((x) => { const b = x.getBoundingClientRect(); return { where: w, name: x.getAttribute("data-sbx-el") ?? x.textContent, w: Math.round(b.width), h: Math.round(b.height * 10) / 10 }; }).filter((x) => x.h && (x.h < min || x.w < min)), [where, A.min_touch])));
    const p = await open({ size: "mobile" }); await ready(p); await p.click(el("QUICK-TOGGLE")); await p.click(el("RECENT-TOGGLE")); await measure(p, "home");
    await p.click(el("PROFILE")); await measure(p, "profile"); await p.keyboard.press("Escape"); await p.click(el("CONTEXT-BUTTON")); await measure(p, "context"); await p.keyboard.press("Escape"); await p.click(el("MOBILE-MENU")); await measure(p, "drawer");
    const e = await open({ size: "mobile", prepare: (pg) => pg.route("**/api/saly/home**", fail(503, "SBX-SALY-HOME-E-LOAD")) }); await e.waitForSelector(".sh-error"); await measure(e, "error");
    const x = await open({ size: "mobile", token: "no", wait: "#sh-boot-title" }); await measure(x, "expired");
    add("touch_mobile", small.length === 0, { below_44: small });
  },
  async layout_edges() {
    const o = {}; for (const w of A.edge_widths) { const p = await open({ size: [w, 900] }); await ready(p); o[w] = await p.evaluate(() => { const c = document.querySelector(".sh-content"), t = document.querySelector(".sh-topbar"), r = document.querySelector(".sh-top-row"); const out = [...document.querySelectorAll("a,button,select,h1,h2,td")].filter((x) => { const b = x.getBoundingClientRect(); return b.width && (b.right > innerWidth + 1 || b.left < -1); }).map((x) => x.getAttribute("data-sbx-el") ?? x.textContent); const q = [...document.querySelectorAll(".sh-quick-label,.sh-attn-title,.sh-table td,.sh-ctx-select")].filter((x) => x.scrollWidth > x.clientWidth + 1).map((x) => x.textContent); return { viewport: document.querySelector(".sh-root").dataset.viewport, scroll: c.scrollWidth - c.clientWidth, outside: out, clipped: q, topbar: t.offsetHeight, rows: r.offsetHeight + (document.querySelector(".sh-top-second")?.offsetHeight ?? 0), selectors: !!document.querySelector("#sh-corporation"), drawer_button: !!document.querySelector('[data-sbx-el$="MOBILE-MENU"]'), theme_top: !!document.querySelector("#sh-theme-top"), table: !!document.querySelector("table"), list: !!document.querySelector(".sh-recent-list"), recent_open: document.querySelector(".sh-recent-toggle")?.getAttribute("aria-expanded") ?? null, attention_open: document.querySelector(".sh-attn-toggle")?.getAttribute("aria-expanded") ?? null, pill: document.querySelector(".sh-pill")?.textContent ?? null }; }); await p.context().close(); }
    add("layout_edges", Object.values(o).every((v) => v.scroll <= 0 && !v.outside.length), o);
  },
  async theme_and_sidebar() {
    const o = {}; const p = await open(); await ready(p); await p.selectOption("#sh-theme-top", "dark"); o.attr = await p.getAttribute(".sh-root", "data-theme"); await p.click(el("PROFILE")); o.profile_value = await p.inputValue("#sh-theme-profile"); await p.selectOption("#sh-theme-profile", "system"); o.top_value = await p.inputValue("#sh-theme-top"); o.system_light = await p.getAttribute(".sh-root", "data-theme"); await p.emulateMedia({ colorScheme: "dark" }); await p.waitForTimeout(100); o.system_dark = await p.getAttribute(".sh-root", "data-theme"); o.stored = await p.evaluate(() => localStorage.getItem("sbx-saly-theme")); await p.keyboard.press("Escape"); await p.click(el("SIDEBAR-COLLAPSE")); await p.reload(); await ready(p); await p.waitForTimeout(200); o.collapsed_after_reload = await p.getAttribute(".sh-side", "data-collapsed"); o.expand_label = await p.getAttribute(el("SIDEBAR-COLLAPSE"), "aria-label");
    add("theme_and_sidebar", o.attr === "dark" && o.profile_value === "dark" && o.top_value === "system" && o.system_light === "light" && o.system_dark === "dark" && o.collapsed_after_reload === "true", o);
  },
  async section_error_and_retry() {
    let bad = true; const p = await open({ size: "mobile", prepare: (pg) => pg.route("**/api/saly/home**", (r) => bad ? fail(503, "SBX-SALY-HOME-E-LOAD")(r) : r.continue()) }); await p.waitForSelector(".sh-error"); const o = { error: await p.innerText(".sh-error"), pill: await p.locator(".sh-pill").count(), zero: (await p.innerText(".sh-content")).includes("No hay pendientes") }; bad = false; await p.click(el("SECTION-RETRY")); await p.waitForSelector(".sh-pill"); o.after_retry = await p.innerText(".sh-pill");
    add("section_error_and_retry", o.pill === 0 && !o.zero && o.error.includes(A.trace) && o.after_retry === "7 pendientes", o);
  },
  async forbidden_action() {
    let bad = true; const p = await open({ prepare: (pg) => pg.route("**/api/saly/home**", (r) => bad ? fail(403, "SBX-SALY-HOME-E-FORBIDDEN")(r) : r.continue()) }); await p.waitForSelector(".sh-error"); const o = { error: await p.innerText(".sh-error >> nth=0") }; bad = false; await p.click(el("SECTION-RETRY") + " >> nth=0"); await ready(p); o.after = await p.locator(".sh-attn-card").count();
    add("forbidden_action", o.after === 2, o);
  },
  async no_home_permission() {
    const p = await open({ prepare: (pg) => pg.route("**/api/saly/context", async (r) => { const x = await r.fetch(); const j = await x.json(); j.permissions = ["people"]; await r.fulfill({ response: x, json: j }); }) }); await ready(p);
    add("no_home_permission", true, { text: await p.innerText(".sh-content"), buttons: await p.locator(".sh-content button, .sh-content a").count() });
  },
  async support_and_reference_actions() {
    const posts = []; const p = await open({ prepare: (pg) => pg.on("request", (r) => r.method() !== "GET" && r.url().includes("/api/") && posts.push(r.url())) }); await ready(p); await p.click(el("PROFILE-DIALOG").replace("-DIALOG", "")); await p.click(el("PROFILE-CHANGE-PASSWORD")); await p.click(el("PROFILE-LOGOUT-ALL")); const o = { note: await p.innerText('[role="dialog"] [role="status"]') }; await p.keyboard.press("Escape"); await p.click(el("SUPPORT") + ".sh-nav-item"); o.support = await p.innerText('[role="dialog"]'); o.posts = posts;
    add("support_and_reference_actions", posts.length === 0 && o.support.includes("No se envía ningún dato"), o);
  },
  async no_token() { const seen = []; const p = await open({ token: null, wait: null, prepare: (pg) => pg.on("request", (r) => r.url().includes("/api/") && seen.push(r.url())) }); await p.waitForURL("**" + A.login); add("no_token", seen.filter((u) => /context|home/.test(u)).length === 0, { url: new URL(p.url()).pathname, home_calls: seen }); },
  async xss_values() {
    const evil = '<img src=x onerror="window.__x=1">'; const p = await open({ prepare: (pg) => pg.route("**/api/saly/home**", async (r) => { const x = await r.fetch(); const j = await x.json(); j.tasks[0].label = evil; j.recent_operations[0].label = evil; j.scope.label = evil; await r.fulfill({ response: x, json: j }); }) }); await ready(p); await p.waitForTimeout(300);
    add("xss_values", !(await p.evaluate(() => window.__x)), { executed: !!(await p.evaluate(() => window.__x)), shown_as_text: (await p.innerText(".sh-content")).includes(evil) });
  },
  // The first attempt fails with a reference code; the retry finds a rejected session.
  async stale_reference_code() {
    let rejected = false; const p = await open({ wait: "#sh-boot-title", prepare: async (pg) => { await pg.route("**/api/saly/context", fail(500, "SBX-SALY-HOME-E-UNEXPECTED", A.stale_trace)); await pg.route("**/api/saly/auth/session", (r) => rejected ? r.fulfill({ status: 401, contentType: "application/json", body: JSON.stringify({ session_rejected: "EXPIRED", trace_code: A.trace, correlation_id: "c" }) }) : r.continue()); } });
    const o = { first_error: await p.innerText("section") }; rejected = true; await p.click(".sh-btn"); await p.waitForSelector("text=Tu sesión terminó"); o.after_retry = await p.innerText("section");
    add("stale_reference_code", !o.after_retry.includes(A.stale_trace) && o.after_retry.includes(A.trace), o);
  },
  async attention_card_fit() {
    const o = {}; for (const who of ["maker", "checker"]) for (const w of A.narrow_widths) { const p = await open({ who, size: [w, 844] }); await ready(p); o[`${who}_${w}`] = await p.$$eval(".sh-attn-card", (c) => c.map((x) => { const b = x.getBoundingClientRect(), t = x.querySelector(".sh-attn-text").getBoundingClientRect(); return { card: b.height, text: t.height, out_top: Math.round((b.top - t.top) * 10) / 10, out_bottom: Math.round((t.bottom - b.bottom) * 10) / 10 }; })); await p.context().close(); }
    add("attention_card_fit", Object.values(o).flat().every((x) => x.out_top <= 1 && x.out_bottom <= 1), o);
  },
  async reference_no_answer() {
    const p = await open({ path: A.references[0], wait: null, prepare: (pg) => pg.route("**/api/saly/auth/session", () => {}) }); await p.waitForTimeout(A.timeout_wait_ms);
    add("reference_no_answer", !(await p.innerText("main")).includes("Validando"), { waited_ms: A.timeout_wait_ms, text: await p.innerText("main"), href: await p.getAttribute("main a", "href"), focus: await active(p) });
  },
};
const only = process.argv[4]?.split(",");
await Promise.all(Object.entries(cases).filter(([k]) => !only || only.includes(k)).map(async ([k, f]) => { try { await f(); } catch (e) { results[k] = { as_expected: false, observed: { harness_error: String(e).slice(0, 400) } }; } }));
// Logout goes last: it revokes the server sessions used above.
if (!only || only.includes("logout")) {
  try {
    const o = {}; const p = await open(); await ready(p); await p.click(el("PROFILE")); const [rq] = await Promise.all([p.waitForRequest("**/auth/logout"), p.click(el("PROFILE-LOGOUT"))]); await p.waitForURL("**" + A.login); o.method = rq.method(); o.token_after = await p.evaluate((k) => sessionStorage.getItem(k), A.token_key);
    const s = async (t) => { const r = await fetch(`${A.api}/api/saly/auth/session`, { headers: { Authorization: "Bearer " + t } }); return [r.status, (await r.json()).session_rejected ?? null]; }; o.server = await s(tokens.checker); o.other_account = await s(tokens.limited);
    const q = await open({ who: "maker", prepare: (pg) => pg.route("**/auth/logout", (r) => r.abort()) }); await ready(q); await q.click(el("PROFILE")); await q.click(el("PROFILE-LOGOUT")); await q.waitForURL("**" + A.login); o.network_failure_token_after = await q.evaluate((k) => sessionStorage.getItem(k), A.token_key);
    add("logout", o.token_after === null && o.server[1] === "LOGGED_OUT" && o.other_account[0] === 200 && o.network_failure_token_after === null, o);
  } catch (e) { results.logout = { as_expected: false, observed: { harness_error: String(e).slice(0, 400) } }; }
}
const list = [...Object.keys(cases), "logout"].filter((k) => results[k]).map((name) => ({ name, ...results[name] }));
writeFileSync(process.argv[3], JSON.stringify({ base_commit: A.base_commit, results: list }, null, 2) + "\n");
list.forEach((r, i) => console.log(i, r.as_expected ? "ok  " : "DIFF", r.name, r.as_expected ? "" : JSON.stringify(r.observed).slice(0, 1500)));
await browser.close(); server.close();
