// CHG-0936: ranges of visible JSX text (JsxText nodes) for glossary.py.
// stdin:  {"texts": ["<source>", ...]}
// stdout: {"version": "<typescript>", "files": [{"ranges": [[start, end], ...], "parse_errors": n}, ...]}
// Offsets are Unicode code points (Python str indices), not UTF-16 units.
// The parser is this folder's pinned TypeScript (package-lock.json), never
// the one of the code under review.
"use strict";
const fs = require("fs");
const path = require("path");
let ts;
try {
  // Only this folder's install: never a global or a parent's TypeScript.
  ts = require(path.join(__dirname, "node_modules", "typescript"));
} catch (error) {
  process.stdout.write(JSON.stringify({ error: "TYPESCRIPT_MISSING" }));
  process.exit(3);
}

function codePoints(text) {
  const map = new Int32Array(text.length + 1);
  let point = 0;
  for (let unit = 0; unit < text.length; unit++) {
    map[unit] = point;
    const code = text.charCodeAt(unit);
    if (code >= 0xd800 && code <= 0xdbff && unit + 1 < text.length) {
      map[unit + 1] = point;
      unit++;
    }
    point++;
  }
  map[text.length] = point;
  return map;
}

function jsxText(text) {
  const source = ts.createSourceFile("input.tsx", text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const ranges = [];
  const visit = (node) => {
    if (node.kind === ts.SyntaxKind.JsxText) ranges.push([node.pos, node.end]);
    ts.forEachChild(node, visit);
  };
  visit(source);
  const map = codePoints(text);
  return {
    ranges: ranges.map(([start, end]) => [map[start], map[end]]),
    parse_errors: source.parseDiagnostics.length,
  };
}

const input = JSON.parse(fs.readFileSync(0, "utf8"));
process.stdout.write(JSON.stringify({ version: ts.version, files: input.texts.map(jsxText) }));
