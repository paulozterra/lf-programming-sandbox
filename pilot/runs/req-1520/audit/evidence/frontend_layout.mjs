// Casos de req-1520 en Chromium real contra el export estático local de base_commit:
// ancho útil por ventana, área táctil efectiva, clic en la recuperación tras el blur, verificación de sesión sin respuesta y Bloq Mayús.
// Uso: node frontend_layout.mjs <args.json> <salida.json>
import fs from "node:fs"; import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)("playwright");
const a = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const out = { base_commit: a.base_commit, browser: "chromium (playwright)", results: [] };
const add = (c, kind, data, verdict) => { out.results.push({ case: c, kind, data, verdict }); console.log(c, verdict, JSON.stringify(data)); };
const browser = await chromium.launch();
async function open(w, h, prep, extra = {}) { const ctx = await browser.newContext({ viewport: { width: w, height: h }, ...extra }); const p = await ctx.newPage(); if (prep) await prep(p); await p.goto(a.site + a.route); await p.waitForTimeout(500); return { ctx, p }; }
// 1. Ancho: lo que queda fuera de la ventana.
async function measure(w, h) { const { ctx, p } = await open(w, h);
  const d = await p.evaluate(() => { const r = (s) => document.querySelector(s).getBoundingClientRect(); const vw = document.documentElement.clientWidth; const b = r('button[type="submit"]'); const f = r("#saly-password"); const e = r(".saly-visibility"); const c = r("form");
    return { viewport: vw, page_scroll_width: document.documentElement.scrollWidth, form_right: Math.round(c.right), submit_left: Math.round(b.left), submit_right: Math.round(b.right), submit_hidden_px: Math.max(0, Math.round(b.right - vw)), password_right: Math.round(f.right), visibility_button_left: Math.round(e.left), visibility_button_fully_outside: e.left >= vw }; });
  await ctx.close(); return d; }
{ const pos = []; for (const [w, h] of a.overflow_viewports) pos.push(await measure(w, h));
  add("POSITIVE_card_outside_viewport", "positive", pos, pos.some((d) => d.page_scroll_width > d.viewport) ? "DEFECT" : "NO_DEFECT");
  const neg = []; for (const [w, h] of a.control_viewports) neg.push(await measure(w, h));
  add("NEGATIVE_reference_viewports_fit", "negative", neg, neg.every((d) => d.page_scroll_width <= d.viewport) ? "CONTROL_OK" : "CONTROL_FAIL"); }
// 2. Área táctil efectiva: alto en que elementFromPoint devuelve el control (cuenta extensiones con ::after y etiquetas asociadas no contiguas).
{ const { ctx, p } = await open(...a.touch_viewport);
  const hit = await p.evaluate((sels) => Object.fromEntries(sels.map(([k, s]) => { const el = document.querySelector(s); el.scrollIntoView({ block: "center" }); const b = el.getBoundingClientRect(); const x = b.left + b.width / 2; let n = 0;
    for (let y = b.top - 40; y < b.bottom + 40; y += 0.5) { const t = document.elementFromPoint(x, y); if (t && (t === el || el.contains(t))) n += 0.5; } return [k, { box_h: b.height, effective_h: n }]; })), a.touch_selectors);
  const th = hit[a.touch_positive];
  add("POSITIVE_theme_selector_touch_height", "positive", { minimum: a.touch_min, [a.touch_positive]: th }, th.effective_h < a.touch_min ? "DEFECT" : "NO_DEFECT");
  const rest = Object.fromEntries(Object.entries(hit).filter(([k]) => k !== a.touch_positive));
  add("NEGATIVE_other_controls_touch_height", "negative", rest, Object.values(rest).every((x) => x.effective_h >= a.touch_min - a.touch_tolerance) ? "CONTROL_OK" : "CONTROL_FAIL");
  await ctx.close(); }
// 3. Clic real (mousedown/mouseup separados por un tiempo humano) en «¿Olvidaste tu contraseña?».
async function recovery(focusPassword, point, [w, h]) { const { ctx, p } = await open(w, h);
  if (focusPassword) await p.click("#saly-password");
  const l = p.locator("form a[href=\"" + a.recovery_route + "\"]"); const b0 = await l.boundingBox(); const y = b0.y + b0.height * point;
  await p.mouse.move(b0.x + b0.width / 2, y); await p.mouse.down(); await p.waitForTimeout(80); const b1 = await l.boundingBox(); await p.mouse.up(); await p.waitForTimeout(1200);
  const d = { width: w, password_focused_empty: focusPassword, click_point: point, link_moved_px: Math.round((b1?.y ?? b0.y) - b0.y), landed: p.url().replace(a.site, ""), password_error: await p.locator("#saly-password-error").count() };
  await ctx.close(); return d; }
{ const pos = []; for (const vp of a.click_viewports) for (const q of a.click_points) pos.push(await recovery(true, q, vp));
  add("POSITIVE_recovery_click_lost_after_blur", "positive", pos, pos.some((d) => !d.landed.startsWith(a.recovery_route)) ? "DEFECT" : "NO_DEFECT");
  const neg = []; for (const vp of a.click_viewports) for (const q of a.click_points) neg.push(await recovery(false, q, vp));
  add("NEGATIVE_recovery_click_without_focus", "negative", neg, neg.every((d) => d.landed.startsWith(a.recovery_route)) ? "CONTROL_OK" : "CONTROL_FAIL"); }
// 3b. Lo mismo con toque (contexto táctil).
{ const res = [];
  for (const focus of [true, false]) { const { ctx, p } = await open(...a.touch_viewport, null, { hasTouch: true, isMobile: true });
    if (focus) await p.tap("#saly-password"); const b = await p.locator("form a[href=\"" + a.recovery_route + "\"]").boundingBox(); await p.touchscreen.tap(b.x + b.width / 2, b.y + b.height / 2); await p.waitForTimeout(1200);
    res.push({ password_focused_empty: focus, landed: p.url().replace(a.site, "") }); await ctx.close(); }
  add("recovery_tap_touch", "observed", res, "OBSERVED"); }
// 4. Token guardado y verificación de sesión que no responde.
async function sessionCheck(handler, wait) { let n = 0; const { ctx, p } = await open(1440, 900, async (p) => { await p.addInitScript(([k]) => sessionStorage.setItem(k, "token-ficticio"), [a.session_key]); await p.route("**/api/saly/auth/session", (r) => { n++; return handler(r); }); });
  await p.waitForTimeout(wait); const d = { waited_ms: wait, session_requests: n, form_visible: await p.locator("#saly-email").count(), dialog: await p.locator('[role="alertdialog"]').count() }; await ctx.close(); return d; }
{ const d = await sessionCheck(() => {}, a.session_wait_ms); add("POSITIVE_session_check_never_answers", "positive", d, d.form_visible === 0 && d.dialog === 0 ? "DEFECT" : "NO_DEFECT");
  const c = await sessionCheck((r) => r.abort("connectionrefused"), 1500); add("NEGATIVE_session_check_refused", "negative", c, c.form_visible === 1 ? "CONTROL_OK" : "CONTROL_FAIL"); }
// 5. Bloq Mayús con el modificador en el evento de teclado (Chromium sin cabeza no lo reporta por sí solo).
{ const { ctx, p } = await open(1440, 900); await p.click("#saly-password"); const cnt = () => p.locator("#saly-caps-note").count();
  const key = (on) => p.locator("#saly-password").evaluate((e, m) => e.dispatchEvent(new KeyboardEvent("keydown", { key: "A", bubbles: true, modifierCapsLock: m })), on);
  await key(false); const off = await cnt(); await key(true); const on = await cnt(); const text = await p.locator("#saly-caps-note").innerText().catch(() => null); const icon = await p.locator("#saly-caps-note svg").count(); await p.click("h1"); const blur = await cnt();
  add("caps_lock_note", "check", { off, on, text, icon, after_blur: blur }, off === 0 && on === 1 && blur === 0 ? "OK" : "FAIL"); await ctx.close(); }
await browser.close(); fs.writeFileSync(process.argv[3], JSON.stringify(out, null, 2));
