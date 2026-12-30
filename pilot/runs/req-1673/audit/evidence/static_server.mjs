// Local static server for the Next export (frontend/out) with /api proxied to the local jar. Same origin, no CORS.
import http from "node:http";
import { existsSync, readFileSync, statSync } from "node:fs";
import { extname, join, normalize } from "node:path";
const TYPES = { ".html": "text/html; charset=utf-8", ".js": "text/javascript", ".css": "text/css", ".png": "image/png", ".woff2": "font/woff2", ".txt": "text/plain", ".jpg": "image/jpeg", ".svg": "image/svg+xml", ".json": "application/json" };
export function serve({ root, port, api }) {
  const backend = new URL(api);
  const server = http.createServer((req, res) => {
    if (req.url.startsWith("/api/")) {
      const up = http.request({ host: backend.hostname, port: backend.port, path: req.url, method: req.method, headers: req.headers }, (r) => { res.writeHead(r.statusCode, r.headers); r.pipe(res); });
      up.on("error", () => { res.writeHead(502); res.end(); });
      req.pipe(up);
      return;
    }
    const path = normalize(decodeURIComponent(new URL(req.url, "http://x").pathname));
    for (const c of [path, path + ".html", join(path, "index.html")]) {
      const f = join(root, c);
      if (f.startsWith(root) && existsSync(f) && statSync(f).isFile()) { res.writeHead(200, { "content-type": TYPES[extname(f)] ?? "application/octet-stream" }); res.end(readFileSync(f)); return; }
    }
    res.writeHead(404); res.end("not found");
  });
  return new Promise((ok) => server.listen(port, "127.0.0.1", () => ok(server)));
}
