// Servidor local del auditor (copia del de req-1226): sirve el export estático del commit de cierre y reenvía /api al time-service local (mismo origen).
// Uso: node frontend_server.mjs <out_dir> <puerto> <api_base>
import http from "node:http"; import fs from "node:fs"; import path from "node:path";
const [outDir, port, api] = process.argv.slice(2);
const types = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".png": "image/png", ".svg": "image/svg+xml", ".txt": "text/plain", ".woff2": "font/woff2" };
http.createServer((req, res) => {
  const u = new URL(req.url, "http://x");
  if (u.pathname.startsWith("/api/")) {
    const p = http.request(api + req.url, { method: req.method, headers: req.headers }, (r) => { res.writeHead(r.statusCode, r.headers); r.pipe(res); });
    p.on("error", () => { res.writeHead(502); res.end(); }); req.pipe(p); return;
  }
  let f = path.join(outDir, decodeURIComponent(u.pathname));
  if (fs.existsSync(f + ".html")) f += ".html";
  else if (fs.existsSync(f) && fs.statSync(f).isDirectory()) f = path.join(f, "index.html");
  if (!fs.existsSync(f)) { res.writeHead(404); res.end(); return; }
  res.writeHead(200, { "content-type": types[path.extname(f)] || "application/octet-stream" }); fs.createReadStream(f).pipe(res);
}).listen(Number(port), "127.0.0.1");
