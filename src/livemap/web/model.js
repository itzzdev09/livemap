"use strict";
// ---- The map, joined up. A page can load a newer one while it is open. ----
const OUTSIDE = -1, TESTS = -2;
const plural = (n, word) => `${n.toLocaleString("en")} ${word}${n === 1 ? "" : "s"}`;
const shown = name => name.replaceAll(".<locals>.", " › ");
const lastPart = path => { const parts = path.split("/"); return parts.slice(parts.at(-1) === "__init__.py" ? -2 : -1).join("/"); };

let D;       // the data as it came
let F, E;    // functions and the calls between them
let X, T;    // examples of what went in and out, and tests
let REAL;    // functions, without the entries for a file's top-level code
let FILES;   // file number -> its functions
let GROUPS, DOTS, ALL, WIRES;  // the same as things to draw

function load(data) {
  const old = GROUPS && new Map(GROUPS.map(g => [g.path, g]));
  const oldDots = old && new Map(ALL.map(d => [`${d.g.path} ${d.f.name}`, d]));
  D = data;
  F = D.functions.map(([file, name, line, end, kind, doc, lazy], id) =>
    ({ id, file, name: shown(name), last: name.split(".").pop(), line, end, kind, doc, lazy, tests: 0, count: 0, out: [], in: [] }));
  E = [];
  for (const [from, to, count, via] of D.edges) addCall(from, to, count, via);
  // Texts are saved once each, and everything else refers to them by number.
  X = D.examples.map(([f, flat, outcome, result]) => {
    const given = [];
    for (let i = 0; i < flat.length; i += 2) given.push([D.texts[flat[i]], D.texts[flat[i + 1]]]);
    return { f, given, outcome: D.texts[outcome], result: D.texts[result] };
  });
  T = D.tests.map(([id, status, flat, failure], index) => {
    const calls = [], examples = new Map();
    for (let i = 0; i < flat.length; i += 3) {
      calls.push([E[flat[i]], flat[i + 1]]);
      if (flat[i + 2] >= 0) examples.set(E[flat[i]], X[flat[i + 2]]);
    }
    const runs = new Set(calls.map(([e]) => e.to));
    for (const f of runs) F[f].tests++;
    const own = [...examples].filter(([e]) => e.from === TESTS).map(([, x]) => x).concat((D.again[index] || []).map(n => X[n]));
    return { own, index, id, status, calls, runs, examples, failure, failed: status === "failed" || status === "error" };
  });
  REAL = F.filter(f => f.kind !== "module");
  FILES = new Map();
  for (const f of REAL) FILES.has(f.file) ? FILES.get(f.file).push(f) : FILES.set(f.file, [f]);

  GROUPS = [...FILES].map(([file, functions]) =>
    ({ file, path: D.files[file], name: lastPart(D.files[file]), r: 16 + 13 * Math.sqrt(functions.length), x: 0, y: 0, dots: [] }));
  DOTS = new Map(); ALL = []; WIRES = [];
  for (const g of GROUPS) for (const f of FILES.get(g.file)) {
    const dot = { f, g, x: 0, y: 0, vx: 0, vy: 0, links: 0, lit: 0 };
    g.dots.push(dot); DOTS.set(f.id, dot); ALL.push(dot);
  }
  for (const e of E) addWire(e);
  for (const d of ALL) size(d);
  arrange(old, oldDots);
}
function addCall(from, to, count, via) {
  const e = { id: E.length, from, to, count, via };
  E.push(e); F[to].in.push(e); F[to].count += count;
  if (from >= 0) F[from].out.push(e);
  return e;
}
function addWire(e) {
  if (e.from === e.to || !DOTS.has(e.from) || !DOTS.has(e.to)) return null;
  const w = { e, a: DOTS.get(e.from), b: DOTS.get(e.to), lit: 0 };
  w.a.links++; w.b.links++; e.wire = w; WIRES.push(w);
  return w;
}
const size = d => { d.r = d.f.in.length ? Math.min(14, 3.5 + 1.5 * Math.sqrt(d.links)) : 2.5; };
const place = f => `${D.files[f.file]}:${f.line}`;
const label = id => id === OUTSIDE ? "outside the project" : id === TESTS ? (D.tested ? "test code" : "the script")
  : F[id].kind === "module" ? `${D.files[F[id].file]} (top level)` : F[id].name;
// "a.py::T::test_x[b::c]" is the file, the names, and the parameters.
function idParts(t) {
  const at = t.id.indexOf("::");
  if (at < 0) return [t.id, [t.id], ""];
  const rest = t.id.slice(at + 2), cut = rest.indexOf("[");
  return [t.id.slice(0, at), (cut < 0 ? rest : rest.slice(0, cut)).split("::"), cut < 0 ? "" : rest.slice(cut)];
}
const testFile = t => idParts(t)[0];
const testName = t => idParts(t)[1].join(" › ") + idParts(t)[2];
// "test_wrap_long_words[3]" reads better as "Wrap long words".
function title(t) {
  const name = idParts(t)[1].at(-1).replace(/^test_*/i, "").replaceAll("_", " ").trim();
  return name && t.status ? name[0].toUpperCase() + name.slice(1) : testName(t);
}
const testCode = t => D.testCode[testFile(t)]?.[idParts(t)[1].join(".")];

// ---- Where everything goes: a dot per function, near the other dots of its file ----
// Files first: those that call each other sit close, and none overlap. Nothing is random,
// so the same recording always gives the same picture.
function arrange(old, oldDots) {
  const order = [...GROUPS].sort((a, b) => b.r - a.r);
  let area = 0;
  order.forEach((g, i) => {
    const far = i ? Math.sqrt(area) * 1.1 : 0, was = old?.get(g.path);
    g.x = was ? was.x : far * 1.3 * Math.cos(i * 2.4); g.y = was ? was.y : far * Math.sin(i * 2.4);
    area += g.r * g.r;
  });
  pullTogether(old ? 60 : Math.max(40, Math.min(400, Math.floor(4e7 / order.length ** 2))), !!old);
  // Eight colors, handed out so that files close to each other differ.
  const used = [];
  for (const g of order) {
    const was = old?.get(g.path);
    if (was) g.hue = was.hue;
    else {
      let best = -1;
      for (let hue = 0; hue < 8; hue++) {
        const near = Math.min(...used.filter(o => o.hue === hue).map(o => Math.hypot(o.x - g.x, o.y - g.y) - o.r), 1e9);
        if (near > best) { best = near; g.hue = hue; }
      }
    }
    used.push(g);
    // What ran starts in the middle, what never ran goes around it.
    g.dots.sort((a, b) => !a.f.in.length - !b.f.in.length || b.links - a.links).forEach((d, i) => {
      const far = g.r * Math.sqrt((i + .5) / g.dots.length), before = oldDots?.get(`${g.path} ${d.f.name}`);
      d.x = before ? before.x : g.x + far * Math.cos(i * 2.4); d.y = before ? before.y : g.y + far * Math.sin(i * 2.4);
    });
  }
  heat = 1;
}
// With `later`, files glide to their new places instead of jumping there.
function pullTogether(rounds, later) {
  const pulls = new Map(), order = [...GROUPS].sort((a, b) => b.r - a.r);
  for (const { a, b } of WIRES) {
    if (a.g === b.g) continue;
    const key = a.g.file < b.g.file ? `${a.g.file} ${b.g.file}` : `${b.g.file} ${a.g.file}`, pull = pulls.get(key);
    if (pull) pull.n++; else pulls.set(key, { a: a.g, b: b.g, n: 1 });
  }
  const from = later && order.map(g => [g.x, g.y]);
  for (let n = 0; n < rounds; n++) {
    const cool = Math.max(0, 1 - n / (rounds * .8));  // the last rounds only undo overlaps
    for (const { a, b, n } of pulls.values()) {
      const dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1, spare = d - a.r - b.r - 26;
      if (spare <= 0) continue;
      const move = spare * .08 * cool * Math.min(1, n / 3) / d, share = b.r / (a.r + b.r);
      a.x += dx * move * share; a.y += dy * move * share;
      b.x -= dx * move * (1 - share); b.y -= dy * move * (1 - share);
    }
    for (const g of order) { g.x -= g.x * .012 * cool; g.y -= g.y * .02 * cool; }
    for (let i = 0; i < order.length; i++) for (let j = i + 1; j < order.length; j++) {
      const a = order[i], b = order[j], dx = b.x - a.x, dy = b.y - a.y, gap = a.r + b.r + 26;
      if (Math.abs(dx) >= gap || Math.abs(dy) >= gap) continue;
      const d = Math.hypot(dx, dy) || 1;
      if (d >= gap) continue;
      const move = (gap - d) / d * .6, share = b.r / (a.r + b.r);
      a.x -= dx * move * share; a.y -= dy * move * share;
      b.x += dx * move * (1 - share); b.y += dy * move * (1 - share);
    }
  }
  if (from) order.forEach((g, i) => { g.tx = g.x; g.ty = g.y; [g.x, g.y] = from[i]; });
}
let heat = 1, held = null;
function settle() {
  for (const g of GROUPS) {
    if (g.tx == null) continue;
    const dx = (g.tx - g.x) * .07, dy = (g.ty - g.y) * .07;
    g.x += dx; g.y += dy;
    for (const d of g.dots) if (d !== held) { d.x += dx; d.y += dy; }
    if (Math.hypot(dx, dy) < .02) g.tx = null; else heat = Math.max(heat, .05);
  }
  const CELL = 64, cells = new Map(), key = (x, y) => (Math.floor(x / CELL) + 5e5) * 1e6 + Math.floor(y / CELL) + 5e5;
  for (const d of ALL) { const k = key(d.x, d.y), cell = cells.get(k); if (cell) cell.push(d); else cells.set(k, [d]); }
  for (const { a, b } of WIRES) {
    const dx = b.x - a.x, dy = b.y - a.y, long = Math.hypot(dx, dy) || 1, same = a.g === b.g;
    const spare = long - a.r - b.r - (same ? 22 : 50);
    if (!same && spare < 0) continue;
    const force = spare * heat * (same ? .45 : .03) / Math.min(a.links, b.links) / long, share = b.links / (a.links + b.links);
    a.vx += dx * force * share; a.vy += dy * force * share;
    b.vx -= dx * force * (1 - share); b.vy -= dy * force * (1 - share);
  }
  for (const [k, cell] of cells) for (const step of [0, 1, 999999, 1e6, 1000001]) {
    const other = step ? cells.get(k + step) : cell;
    if (!other) continue;
    for (let i = 0; i < cell.length; i++) for (let j = step ? 0 : i + 1; j < other.length; j++) {
      const a = cell[i], b = other[j], dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || .1;
      // Whatever never ran needs little room, so that what did run can spread out.
      const reach = a.f.in.length && b.f.in.length ? Math.min(CELL, 34 + a.r + b.r) : 18;
      if (d >= reach) continue;
      const force = (1 - d / reach) * 2.4 * heat / d;
      a.vx -= dx * force; a.vy -= dy * force; b.vx += dx * force; b.vy += dy * force;
    }
  }
  for (const d of ALL) {
    const dx = d.g.x - d.x, dy = d.g.y - d.y, far = Math.hypot(dx, dy) || 1;
    // What ran stays inside its file's circle, however hard other files pull.
    const force = d.f.in.length ? (.02 + .5 * Math.max(0, far - d.g.r * .84) / far) * heat : .08 * heat * (far - d.g.r) / far;
    d.vx = (d.vx + dx * force) * .6; d.vy = (d.vy + dy * force) * .6;
    if (d !== held) { d.x += d.vx; d.y += d.vy; }
  }
  heat *= .985;
}
