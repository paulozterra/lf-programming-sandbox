// Reproductor de la pantalla /sbx-b2b-login (export estático del commit de cierre) en Chromium real (Playwright),
// contra el time-service local. Uso: AUDIT_LOCAL_PASSWORD=... node frontend_repro.mjs <args.json> <salida.json>
import fs from "node:fs"; import { chromium } from "playwright";
const a = JSON.parse(fs.readFileSync(process.argv[2], "utf8")); const PW = process.env.AUDIT_LOCAL_PASSWORD;
const out = { base_commit: a.base_commit, browser: "chromium (playwright)", results: [] };
const add = (c, kind, data, verdict) => out.results.push({ case: c, kind, data, verdict });
const browser = await chromium.launch();
async function page(opts = {}) { const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, ...opts }); const p = await ctx.newPage(); const reqs = []; p.on("request", (r) => reqs.push(new URL(r.url()).pathname)); return { ctx, p, reqs }; }
async function fill(p, email, pw) { await p.fill("#sbx-email", email); await p.fill("#sbx-password", pw); }
const settle = (p) => p.waitForTimeout(1500);

// 1. Integración: /sbx-rem-list sin sesión -> login -> vuelve a /sbx-rem-list ?
{ const { ctx, p, reqs } = await page();
  await p.goto(a.site + "/sbx-rem-list"); await p.waitForURL(/sbx-b2b-login/); const first = p.url().replace(a.site, "");
  await fill(p, a.demo_email, PW); await p.click('button[type="submit"]'); await settle(p); await p.waitForTimeout(1500);
  const final = p.url().replace(a.site, ""); const token = await p.evaluate((k) => sessionStorage.getItem(k), a.session_key);
  const h1 = await p.locator("h1").first().textContent();
  add("POSITIVE_rem_list_after_email_login", "positive", { redirect_without_session: first, url_after_login: final, h1, token_stored: Boolean(token), api_calls: reqs.filter((r) => r.startsWith("/api/")) },
    final.startsWith("/sbx-b2b-login") ? "DEFECT_returns_to_login" : "NO_DEFECT");
  await ctx.close(); }
// control: token del login por usuario existente
{ const { ctx, p } = await page();
  const r = await (await fetch(a.site + "/api/auth/login", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ username: a.legacy_username, password: PW }) })).json();
  await p.goto(a.site + "/sbx-b2b-login"); await p.evaluate(([k, v]) => sessionStorage.setItem(k, v), [a.session_key, r.token]);
  await p.goto(a.site + "/sbx-rem-list"); await settle(p);
  add("NEGATIVE_rem_list_with_username_token", "negative", { url: p.url().replace(a.site, ""), h1: await p.locator("h1").first().textContent() }, p.url().includes("/sbx-rem-list") ? "CONTROL_OK" : "CONTROL_FAIL");
  await ctx.close(); }
// 2. /home y next interno; next externo -> /home
{ const { ctx, p } = await page();
  await p.goto(a.site + "/home"); await p.waitForURL(/sbx-b2b-login/); const redir = p.url().replace(a.site, "");
  await fill(p, a.demo_email, PW); await p.click('button[type="submit"]'); await p.waitForURL(/\/home/); await settle(p);
  add("home_after_login", "check", { redirect_without_session: redir, url: p.url().replace(a.site, ""), h1: await p.locator("h1").textContent() }, "OBSERVED");
  const res = [];
  for (const n of [...a.bad_next, a.good_next]) {
    const r = await (await fetch(a.site + "/api/auth/login", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ email: a.demo_email, password: PW }) })).json();
    await p.goto(a.site + "/sbx-b2b-login?next=" + encodeURIComponent(n)); await fill(p, a.demo_email, PW); await p.click('button[type="submit"]');
    await p.waitForTimeout(2000); res.push({ next: n, landed: p.url().startsWith(a.site) ? p.url().replace(a.site, "") : p.url() }); void r;
  }
  add("next_parameter", "check", res, res.slice(0, -1).every((x) => x.landed.startsWith("/home")) ? "OK" : "OPEN_REDIRECT");
  await ctx.close(); }
// 3. Error 401 seguro, contraseña visible, single-flight
{ const { ctx, p, reqs } = await page();
  await p.goto(a.site + "/sbx-b2b-login"); await fill(p, a.fresh_email, a.wrong_password);
  await p.click("button[aria-label]"); const typeShown = await p.getAttribute("#sbx-password", "type"); const valShown = await p.inputValue("#sbx-password");
  await p.click("button[aria-label]"); const typeHidden = await p.getAttribute("#sbx-password", "type");
  add("password_visibility", "check", { shown: typeShown, hidden: typeHidden, value_unchanged: valShown === a.wrong_password }, typeShown === "text" && typeHidden === "password" ? "OK" : "FAIL");
  await p.click('button[type="submit"]'); await settle(p);
  const alert = p.locator('form [role="alert"]').last(); const txt = await alert.innerText();
  add("error_401_safe_message", "check", { text: txt.split("\n").filter(Boolean), has_cta_button: await alert.locator("button").count(), reference_like: /SBX-\d{8}-[A-Z0-9]{8}/.test(txt) }, "OBSERVED");
  // single-flight con respuesta retenida
  let n = 0; await p.route("**/api/auth/login", async (r) => { n++; await new Promise((x) => setTimeout(x, 1500)); await r.continue(); });
  await p.fill("#sbx-password", a.wrong_password + "x");
  const form = p.locator("form"); await form.evaluate((f) => { f.requestSubmit(); f.requestSubmit(); f.requestSubmit(); });
  await p.waitForTimeout(300); const btn = p.locator('button[type="submit"]');
  const during = { text: (await btn.textContent()).trim(), disabled: await btn.isDisabled(), aria_busy: await btn.getAttribute("aria-busy") };
  await p.waitForTimeout(2500);
  add("single_flight", "check", { requests: n, during, after_text: (await btn.textContent()).trim() }, n === 1 && during.text.startsWith("Procesando") ? "OK" : "FAIL");
  add("telemetry_requests", "check", { api_paths: [...new Set(reqs.filter((r) => r.startsWith("/api/")))], third_party: reqs.filter((r) => !r.startsWith("/")).length }, "OBSERVED");
  await ctx.close(); }
// 4. Error inesperado (500) y red caída: ¿código de referencia?
for (const [label, handler] of [["unexpected_500", (r) => r.fulfill({ status: 500, contentType: "application/json", body: "{}" })], ["network_abort", (r) => r.abort()]]) {
  const { ctx, p } = await page(); await p.route("**/api/auth/login", handler);
  await p.goto(a.site + "/sbx-b2b-login"); await fill(p, a.fresh_email, a.wrong_password); await p.click('button[type="submit"]'); await settle(p);
  const txt = await p.locator('form [role="alert"]').last().innerText();
  add("error_" + label, "check", { text: txt.split("\n").filter(Boolean), reference_shown: txt.includes("Código de referencia") }, "OBSERVED"); await ctx.close(); }
// 5. Composición por viewport y áreas táctiles
for (const [w, h] of a.viewports) {
  const { ctx, p } = await page({ viewport: { width: w, height: h } }); await p.goto(a.site + "/sbx-b2b-login"); await settle(p);
  const m = await p.evaluate((min) => {
    const box = (s) => { const e = document.querySelector(s); if (!e) return null; const r = e.getBoundingClientRect(); const cs = getComputedStyle(e); return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height), display: cs.display }; };
    const targets = [...document.querySelectorAll("a, button, input")].map((e) => { const r = e.getBoundingClientRect(); return { label: (e.getAttribute("aria-label") || e.textContent || e.id).trim().slice(0, 30), w: Math.round(r.width), h: Math.round(r.height) }; });
    return { header: box(".sbx-b2b-header"), logo: box(".sbx-b2b-brand"), watermark: box(".sbx-b2b-watermark"), form: box(".sbx-b2b-form"), email: box("#sbx-email"), submit: box('button[type="submit"]'), footer: box(".sbx-b2b-footer"),
      card_like: [...document.querySelectorAll("form, section")].some((e) => getComputedStyle(e).boxShadow !== "none"), hscroll: document.documentElement.scrollWidth > innerWidth,
      small_targets: targets.filter((t) => t.h < min || t.w < min) };
  }, a.min_target_px);
  add(`layout_${w}x${h}`, "check", m, "OBSERVED"); await ctx.close(); }
// 6. Colores forzados y movimiento reducido
{ const { ctx, p } = await page({ forcedColors: "active", reducedMotion: "reduce" }); await p.goto(a.site + "/sbx-b2b-login"); await settle(p);
  await p.keyboard.press("Tab"); await p.keyboard.press("Tab");
  const r = await p.evaluate(() => { const e = document.activeElement; const cs = getComputedStyle(e); const s = document.querySelector('button[type="submit"]'); const sc = getComputedStyle(s);
    return { focused: e.id || e.tagName, outline_style: cs.outlineStyle, outline_width: cs.outlineWidth, submit_border: sc.borderTopStyle + " " + sc.borderTopWidth, forced: matchMedia("(forced-colors: active)").matches, reduced: matchMedia("(prefers-reduced-motion: reduce)").matches }; });
  const tabOrder = []; await p.goto(a.site + "/sbx-b2b-login"); for (let i = 0; i < 9; i++) { await p.keyboard.press("Tab"); tabOrder.push(await p.evaluate(() => (document.activeElement.getAttribute("aria-label") || document.activeElement.textContent || document.activeElement.id).trim().slice(0, 25))); }
  add("forced_colors_reduced_motion_keyboard", "check", { ...r, tab_order: tabOrder }, "OBSERVED"); await ctx.close(); }
await browser.close();
fs.writeFileSync(process.argv[3], JSON.stringify(out, null, 1));
for (const r of out.results) console.log(r.case, r.verdict, JSON.stringify(r.data).slice(0, 400));
