// Casos adicionales de req-1426 (Chromium, export estático de base_commit, solo local):
// momento en que se corta la espera (política 15 s) y respuestas de gateway 502/504 frente a un 503 del backend.
// Uso: node frontend_extra.mjs <args.json> <salida.json>
import fs from "node:fs"; import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)("playwright");
const a = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));
const out = { base_commit: a.base_commit, browser: "chromium (playwright)", results: [] };
const add = (c, kind, data, verdict) => { out.results.push({ case: c, kind, data, verdict }); console.log(c, verdict, JSON.stringify(data)); };
const browser = await chromium.launch();
async function open(handler) {
  const ctx = await browser.newContext(); const p = await ctx.newPage(); let n = 0;
  await p.route("**/api/saly/auth/login", (r) => { n++; return handler(r); });
  await p.goto(a.site + "/saly-login"); await p.waitForSelector("#saly-email");
  await p.fill("#saly-email", a.fresh_email); await p.fill("#saly-password", a.wrong_password);
  return { ctx, p, count: () => n };
}
{ const { ctx, p, count } = await open(() => {});
  const t0 = Date.now(); await p.click('button[type="submit"]');
  await p.waitForSelector('[role="alertdialog"]', { timeout: (a.timeout_wait_seconds + 5) * 1000 });
  const ms = Date.now() - t0; const txt = await p.locator('[role="alertdialog"]').innerText();
  add("timeout_cut_time", "measure", { dialog_after_ms: ms, policy_seconds: a.timeout_policy_seconds, text: txt.split("\n").filter(Boolean), requests: count(),
    button_disabled: await p.locator('button[type="submit"]').isDisabled() },
    ms >= a.timeout_policy_seconds * 1000 - 500 && ms <= a.timeout_policy_seconds * 1000 + 2500 && count() === 1 ? "OK" : "FAIL");
  await ctx.close(); }
for (const st of a.gateway_statuses) {
  const { ctx, p, count } = await open((r) => r.fulfill({ status: st, contentType: "application/json", body: JSON.stringify({ error_code: "SBX-SALY-LOGIN-E-CREDENTIALS", trace_code: "SBX-20261219-GATEWAY1" }) }));
  await p.click('button[type="submit"]'); await p.waitForSelector('[role="alertdialog"]', { timeout: 5000 });
  const txt = await p.locator('[role="alertdialog"]').innerText();
  add(`gateway_${st}`, "check", { text: txt.split("\n").filter(Boolean), has_reference: /SBX-\d{8}-/.test(txt), requests: count() },
    txt.includes("Sin conexión") && !/SBX-\d{8}-/.test(txt) && count() === 1 ? "OK" : "FAIL");
  await ctx.close(); }
await browser.close();
fs.writeFileSync(process.argv[3], JSON.stringify(out, null, 2));
