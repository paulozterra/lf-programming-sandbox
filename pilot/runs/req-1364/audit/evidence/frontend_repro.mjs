// Reproductor de /saly-login y /saly-inicio (export estático del commit de cierre) en Chromium real (Playwright),
// contra el time-service local. Uso: AUDIT_LOCAL_PASSWORD=... node frontend_repro.mjs <args.json> <salida.json>
import fs from "node:fs"; import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)("playwright");
const a = JSON.parse(fs.readFileSync(process.argv[2], "utf8")); const PW = process.env.AUDIT_LOCAL_PASSWORD;
const out = { base_commit: a.base_commit, browser: "chromium (playwright)", results: [] };
const add = (c, kind, data, verdict) => { out.results.push({ case: c, kind, data, verdict }); console.log(c, verdict); };
const browser = await chromium.launch();
async function page(opts = {}) { const ctx = await browser.newContext({ viewport: { width: 1280, height: 900 }, ...opts }); const p = await ctx.newPage(); const reqs = []; p.on("request", (r) => reqs.push(r.url())); return { ctx, p, reqs }; }
const L = (p) => p.goto(a.site + "/saly-login").then(() => p.waitForSelector("#saly-email"));
const rel = (p) => p.url().replace(a.site, "");
async function apiLogin(email, pw) { return (await fetch(a.site + "/api/saly/auth/login", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ email, password: pw }) })).json(); }

// 1. Validación al salir del campo (blur) frente a la del envío.
{ const { ctx, p } = await page(); await L(p);
  await p.click("#saly-email"); await p.keyboard.type(a.invalid_email); await p.keyboard.press("Tab");
  await p.waitForTimeout(300);
  const afterEmailBlur = { email_error: await p.locator("#saly-email-error").count(), aria_invalid: await p.getAttribute("#saly-email", "aria-invalid") };
  await p.click("#saly-password"); await p.click("h1");
  await p.waitForTimeout(300);
  const afterPasswordBlur = { password_error: await p.locator("#saly-password-error").count() };
  add("POSITIVE_no_validation_on_blur", "positive", { afterEmailBlur, afterPasswordBlur },
    afterEmailBlur.email_error === 0 && afterPasswordBlur.password_error === 0 ? "DEFECT" : "NO_DEFECT");
  let n = 0; p.on("request", (r) => { if (r.url().includes("/api/saly/auth/login")) n++; });
  await p.click('button[type="submit"]'); await p.waitForTimeout(300);
  add("NEGATIVE_validation_on_submit", "negative", { email_error: await p.locator("#saly-email-error").innerText().catch(() => null), password_error: await p.locator("#saly-password-error").innerText().catch(() => null),
    focused: await p.evaluate(() => document.activeElement?.id), login_requests: n }, (await p.locator("#saly-email-error").count()) === 1 && n === 0 ? "CONTROL_OK" : "CONTROL_FAIL");
  await ctx.close(); }

// 2. Tiempo máximo del intento: servicio que no responde.
{ const { ctx, p } = await page(); await L(p);
  let n = 0; await p.route("**/api/saly/auth/login", () => { n++; /* nunca responde */ });
  await p.fill("#saly-email", a.fresh_email); await p.fill("#saly-password", a.wrong_password);
  const t0 = Date.now(); await p.click('button[type="submit"]');
  await p.waitForTimeout(a.timeout_wait_seconds * 1000);
  const btn = p.locator('button[type="submit"]');
  const data = { waited_ms: Date.now() - t0, policy_seconds: a.timeout_policy_seconds, button_text: (await btn.textContent()).trim(), button_disabled: await btn.isDisabled(),
    dialog: await p.locator('[role="alertdialog"]').count(), requests: n };
  add("POSITIVE_no_client_timeout", "positive", data, data.dialog === 0 && data.button_text.startsWith("Ingresando") ? "DEFECT" : "NO_DEFECT");
  await ctx.close(); }
{ const { ctx, p } = await page(); await L(p);
  await p.route("**/api/saly/auth/login", (r) => r.abort("connectionrefused"));
  await p.fill("#saly-email", a.fresh_email); await p.fill("#saly-password", a.wrong_password); await p.click('button[type="submit"]');
  await p.waitForSelector('[role="alertdialog"]', { timeout: 5000 }).catch(() => null);
  const d = p.locator('[role="alertdialog"]');
  add("NEGATIVE_network_failure_shows_network_error", "negative", { dialog_text: (await d.innerText().catch(() => "")).split("\n").filter(Boolean), password_after: await p.inputValue("#saly-password") },
    (await d.count()) === 1 ? "CONTROL_OK" : "CONTROL_FAIL");
  await ctx.close(); }

// 3. Single-flight, 401 seguro, contraseña vaciada, alternar visibilidad, autocomplete.
{ const { ctx, p, reqs } = await page(); await L(p);
  await p.fill("#saly-email", a.fresh_email); await p.fill("#saly-password", a.wrong_password);
  const lb0 = await p.getAttribute(".saly-visibility", "aria-label"); await p.click(".saly-visibility");
  const shown = { type: await p.getAttribute("#saly-password", "type"), label: await p.getAttribute(".saly-visibility", "aria-label"), value_same: (await p.inputValue("#saly-password")) === a.wrong_password };
  await p.click(".saly-visibility"); const hidden = { type: await p.getAttribute("#saly-password", "type"), label: await p.getAttribute(".saly-visibility", "aria-label") };
  add("password_toggle", "check", { initial_label: lb0, shown, hidden }, shown.type === "text" && hidden.type === "password" && lb0 === "Mostrar contraseña" && shown.label === "Ocultar contraseña" && shown.value_same ? "OK" : "FAIL");
  add("autocomplete", "check", { email: await p.getAttribute("#saly-email", "autocomplete"), password: await p.getAttribute("#saly-password", "autocomplete") }, "OBSERVED");
  let n = 0; await p.route("**/api/saly/auth/login", async (r) => { n++; await new Promise((x) => setTimeout(x, 1500)); await r.continue(); });
  await p.locator("form").evaluate((f) => { f.requestSubmit(); f.requestSubmit(); f.requestSubmit(); });
  await p.waitForTimeout(300); const btn = p.locator('button[type="submit"]');
  const during = { text: (await btn.textContent()).trim(), disabled: await btn.isDisabled(), aria_busy: await btn.getAttribute("aria-busy") };
  await p.waitForSelector('[role="alertdialog"]', { timeout: 10000 });
  add("single_flight", "check", { requests: n, during }, n === 1 && during.text === "Ingresando…" && during.disabled ? "OK" : "FAIL");
  const d = p.locator('[role="alertdialog"]'); const txt = await d.innerText();
  add("error_401_safe_message", "check", { text: txt.split("\n").filter(Boolean), buttons: await d.locator("button").count(), has_icon: await d.locator("svg").count(), reference: /SBX-\d{8}-[A-Z0-9]{8}/.test(txt), password_after: await p.inputValue("#saly-password"),
    focus_in_dialog: await p.evaluate(() => !!document.activeElement?.closest('[role="alertdialog"]')) }, /SBX-\d{8}-[A-Z0-9]{8}/.test(txt) && (await p.inputValue("#saly-password")) === "" ? "OK" : "FAIL");
  await p.keyboard.press("Escape"); await p.waitForTimeout(200);
  add("dialog_escape_returns_focus", "check", { dialog: await p.locator('[role="alertdialog"]').count(), focused: await p.evaluate(() => document.activeElement?.id) }, "OBSERVED");
  add("third_party_requests", "check", { foreign: reqs.filter((u) => !u.startsWith(a.site)).length, api_paths: [...new Set(reqs.filter((u) => u.includes("/api/")).map((u) => new URL(u).pathname))] }, "OBSERVED");
  await ctx.close(); }

// 4. Ingreso real, almacenamiento del token y ?next=.
{ const res = [];
  for (const n of [...a.bad_next, a.good_next, null]) {
    const { ctx, p } = await page(); await p.goto(a.site + "/saly-login" + (n === null ? "" : "?next=" + encodeURIComponent(n))); await p.waitForSelector("#saly-email");
    await p.fill("#saly-email", a.active_email); await p.fill("#saly-password", PW); await p.click('button[type="submit"]');
    await p.waitForTimeout(2500);
    const store = await p.evaluate((k) => ({ session: !!sessionStorage.getItem(k), local_keys: Object.keys(localStorage), cookie: document.cookie }), a.session_key).catch(() => null);
    res.push({ next: n, landed: p.url().startsWith(a.site) ? rel(p) : p.url(), store, cookies: (await ctx.cookies()).length, url_has_token: /token/i.test(p.url()) });
    if (n === null) {
      await p.goto(a.site + "/saly-login"); await p.waitForTimeout(2500);
      res.push({ case: "already_authenticated_visits_login", landed: rel(p) });
      await p.evaluate((k) => sessionStorage.setItem(k, "token-falso-revocado"), a.session_key);
      await p.goto(a.site + "/saly-inicio"); await p.waitForTimeout(2500);
      res.push({ case: "rejected_token_on_inicio", landed: rel(p), token_left: await p.evaluate((k) => sessionStorage.getItem(k), a.session_key) });
    }
    await ctx.close();
  }
  const bad = res.slice(0, a.bad_next.length);
  add("post_login_route_and_storage", "check", res, bad.every((x) => x.landed.startsWith("/saly-inicio")) && res[a.bad_next.length].landed.startsWith(a.good_next) ? "OK" : "FAIL"); }

// 5. Tema, ventanas, tamaños táctiles, soporte y legales, Bloq Mayús.
{ const r = {};
  for (const [scheme, stored] of [["dark", null], ["light", null], ["dark", "light"]]) {
    const { ctx, p } = await page({ colorScheme: scheme }); await p.goto(a.site + "/saly-login");
    if (stored) { await p.evaluate(([k, v]) => localStorage.setItem(k, v), [a.theme_key, stored]); await p.reload(); }
    await p.waitForSelector("#saly-email"); await p.waitForTimeout(200);
    r[`${scheme}_${stored}`] = await p.getAttribute("main", "data-theme"); await ctx.close();
  }
  add("theme_resolution", "check", r, r.dark_null === "dark" && r.light_null === "light" && r.dark_light === "light" ? "OK" : "FAIL"); }
{ const r = [];
  for (const [w, h] of a.viewports) {
    const { ctx, p } = await page({ viewport: { width: w, height: h } }); await L(p);
    const panel = await p.locator(".saly-brand-panel").isVisible(); const mobile = await p.locator(".saly-mobile-brand").isVisible();
    const small = await p.evaluate(() => [...document.querySelectorAll("button, a, input, select")].filter((e) => e.offsetParent).map((e) => { const b = e.getBoundingClientRect(); return { el: e.tagName + (e.id ? "#" + e.id : "") + ":" + (e.textContent || e.getAttribute("aria-label") || "").trim().slice(0, 30), w: Math.round(b.width), h: Math.round(b.height) }; }).filter((x) => x.w < 44 || x.h < 44));
    r.push({ width: w, brand_panel_visible: panel, mobile_brand_visible: mobile, controls_under_44px: small }); await ctx.close();
  }
  add("viewports_and_touch_targets", "check", r, r[0].brand_panel_visible === false && r[2].brand_panel_visible === true && r.every((x) => x.controls_under_44px.length === 0) ? "OK" : "FAIL"); }
{ const { ctx, p } = await page(); await L(p);
  await p.click("text=Contactar a soporte"); const sup = await p.locator('[role="alertdialog"]').innerText().catch(() => ""); await p.keyboard.press("Escape");
  const before = rel(p); await p.click("text=Términos y condiciones"); await p.click("text=Política de privacidad"); await p.waitForTimeout(300);
  await p.click("#saly-password"); await p.keyboard.press("CapsLock"); await p.keyboard.type("a"); await p.waitForTimeout(100);
  const capsOn = await p.locator("#saly-caps-note").count(); await p.click("h1"); await p.waitForTimeout(100); const capsAfterBlur = await p.locator("#saly-caps-note").count();
  add("support_legal_capslock", "check", { support_dialog: sup.split("\n").filter(Boolean), legal_url_before: before, legal_url_after: rel(p), caps_note_while_typing: capsOn, caps_note_after_blur: capsAfterBlur,
    recovery_href: await p.getAttribute('a[href*="saly-recuperar"]', "href") }, before === rel(p) && sup.includes("Necesitas ayuda") ? "OK" : "FAIL");
  await ctx.close(); }
await browser.close();
fs.writeFileSync(process.argv[3], JSON.stringify(out, null, 2));
