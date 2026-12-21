// Ensayo de las correcciones propuestas: inyecta el CSS del JSON de argumentos en el export local de base_commit y vuelve a medir.
// No modifica el código del pedido. Uso: node correction_probe.mjs <args.json> <salida.json>
import fs from "node:fs"; import { createRequire } from "node:module";
const { chromium } = createRequire(import.meta.url)("playwright");
const a = JSON.parse(fs.readFileSync(process.argv[2], "utf8")); const out = { base_commit: a.base_commit, results: [] };
const browser = await chromium.launch();
for (const patched of [false, true]) { const rows = [];
  for (const [w, h] of a.viewports) { const ctx = await browser.newContext({ viewport: { width: w, height: h } }); const p = await ctx.newPage(); await p.goto(a.site + a.route); await p.waitForSelector("#saly-email");
    if (patched) { await p.addStyleTag({ content: a.css }); await p.evaluate(() => { document.querySelector(".saly-recovery a").addEventListener("mousedown", (e) => e.preventDefault()); }); }
    const m = await p.evaluate(() => { const r = (s) => { const b = document.querySelector(s).getBoundingClientRect(); return [Math.round(b.left), Math.round(b.width), Math.round(b.height)]; }; const s = document.querySelector("#saly-theme"); const b = s.getBoundingClientRect(); let n = 0; for (let y = b.top - 20; y < b.bottom + 20; y += 0.5) if (document.elementFromPoint(b.left + 20, y) === s) n += 0.5;
      return { scroll_width: document.documentElement.scrollWidth, card_left_width_height: r(".saly-card"), copy: r(".saly-brand-copy"), theme_wrap_h: r(".saly-select-wrap")[2], theme_effective_h: n }; });
    await p.click("#saly-password"); const b = await p.locator(".saly-recovery a").boundingBox(); await p.mouse.move(b.x + 20, b.y + b.height * 0.3); await p.mouse.down(); await p.waitForTimeout(80); await p.mouse.up(); await p.waitForTimeout(900);
    rows.push({ width: w, ...m, recovery_landed: p.url().replace(a.site, "") }); await ctx.close(); }
  out.results.push({ case: patched ? "AFTER_proposed_css" : "BEFORE_base_commit", data: rows }); console.log(JSON.stringify(rows)); }
await browser.close(); fs.writeFileSync(process.argv[3], JSON.stringify(out, null, 2));
