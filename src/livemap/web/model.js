"use strict";
// ---- The map, joined up. A page can load a newer one while it is open. ----
const OUTSIDE = -1, TESTS = -2, HUES = 10;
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
  const old = GROUPS && new Map(ALL.map(d => [`${d.g.path} ${d.f.name}`, d]));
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

  GROUPS = [...FILES.keys()].map(file =>
    ({ file, path: D.files[file], name: lastPart(D.files[file]), x: 0, y: 0, dots: [] }));
  DOTS = new Map(); ALL = []; WIRES = [];
  for (const g of GROUPS) for (const f of FILES.get(g.file)) {
    const dot = { f, g, x: 0, y: 0, vx: 0, vy: 0, links: 0, seat: 0, lit: 0 };
    g.dots.push(dot); DOTS.set(f.id, dot); ALL.push(dot);
  }
  for (const e of E) addWire(e);
  for (const d of ALL) size(d);
  arrange(old);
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
const size = d => { d.r = d.f.in.length ? Math.min(22, 4 + 1.7 * Math.sqrt(d.links)) : 3; };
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

// ---- Where everything goes ----
// Calls pull like springs, dots push each other away, and the functions of a file keep
// together a little. What never ran floats around the web. Nothing is random, so the same
// recording always gives the same picture.
const TURN = Math.PI * (3 - Math.sqrt(5));  // spreads any number of points evenly
const LONG = 40;  // how long a call likes to be
const WIDE = 1.2;  // screens are wider than tall
let heat = 1, held = null, rim = 0;
let goal = null;  // where dots glide to, once a newer map is laid out
function arrange(old) {
  let placed = 0;
  goal = null; heat = 1; rim = 0;
  // The biggest files get the ten colors first, so those always differ.
  [...GROUPS].sort((a, b) => b.dots.length - a.dots.length || a.file - b.file).forEach((g, i) => {
    g.hue = i % HUES;
    const far = 26 * Math.sqrt(placed + g.dots.length / 2);
    g.x = far * Math.cos(i * TURN); g.y = far * Math.sin(i * TURN);
    g.dots.forEach(enter);
    placed += g.dots.length;
  });
  ALL.filter(d => !ran(d)).forEach((d, i) => { d.seat = i; });
  seat(1);
  if (!old) return;
  calmDown(900);
  goal = new Map(ALL.map(d => [d, [d.x, d.y]]));
  for (const d of ALL) { const was = old.get(`${d.g.path} ${d.f.name}`); if (was) { d.x = was.x; d.y = was.y; } }
  heat = Math.max(heat, .02);
}
// Puts a dot next to the others of its file.
function enter(d) {
  const n = d.g.dots.indexOf(d), far = 16 * Math.sqrt(n);
  d.x = d.g.x + far * Math.cos(n * TURN); d.y = d.g.y + far * Math.sin(n * TURN);
}
function calmDown(ms, until = .01) {
  for (const began = performance.now(); heat > until && performance.now() - began < ms;) settle();
}
const ran = d => d.f.in.length > 0;
// Moves everything that never ran towards its place around the web.
function seat(share) {
  let edge = 0;
  for (const d of ALL) if (ran(d)) edge = Math.max(edge, Math.hypot(d.x / WIDE, d.y));
  rim += ((edge && edge + 26) - rim) * share;
  for (const d of ALL) {
    if (ran(d) || d === held) continue;
    const far = Math.sqrt(rim * rim + d.seat * 420 + 200), at = d.seat * TURN;
    d.x += (far * WIDE * Math.cos(at) - d.x) * share; d.y += (far * Math.sin(at) - d.y) * share;
  }
}
function settle() {
  if (goal) {
    let most = 0;
    for (const [d, [x, y]] of goal) {
      most = Math.max(most, Math.hypot(x - d.x, y - d.y));
      d.x += (x - d.x) * .09; d.y += (y - d.y) * .09;
    }
    if (most < .5 || held) goal = null;
    return;
  }
  const web = ALL.filter(ran);
  for (const g of GROUPS) {
    const own = g.dots.filter(ran), n = own.length;
    if (!n) continue;
    g.x = own.reduce((sum, d) => sum + d.x, 0) / n; g.y = own.reduce((sum, d) => sum + d.y, 0) / n;
  }
  for (const { a, b } of WIRES) {
    const dx = b.x + b.vx - a.x - a.vx, dy = b.y + b.vy - a.y - a.vy, long = Math.hypot(dx, dy) || 1;
    // A dot with many calls is held by none of them in particular, or it would drag in everything.
    const force = (long - LONG - a.r - b.r) / long * heat / Math.min(a.links, b.links) * (a.g === b.g ? .7 : .3), share = b.links / (a.links + b.links);
    a.vx += dx * force * share; a.vy += dy * force * share;
    b.vx -= dx * force * (1 - share); b.vy -= dy * force * (1 - share);
  }
  pushApart(web);
  for (const d of web) {
    const home = d.links ? .05 : .09;  // nothing else holds a dot without calls
    d.vx += ((d.g.x - d.x) * .1 - d.x * home / WIDE) * heat; d.vy += ((d.g.y - d.y) * .1 - d.y * home * WIDE) * heat;
    d.vx *= .6; d.vy *= .6;
    if (d !== held) { d.x += d.vx; d.y += d.vy; }
  }
  seat(.12);
  heat *= .984;
}
// Every dot pushes every other. Those far away count as one per square, which keeps
// thousands of them fast.
function pushApart(dots) {
  let [x0, y0, x1, y1] = [Infinity, Infinity, -Infinity, -Infinity];
  for (const { x, y } of dots) { x0 = Math.min(x0, x); y0 = Math.min(y0, y); x1 = Math.max(x1, x); y1 = Math.max(y1, y); }
  const wide = Math.max(2, Math.min(24, Math.ceil(Math.sqrt(dots.length) / 2))), size = Math.max(60, (x1 - x0) / wide, (y1 - y0) / wide) + 1e-6;
  const cells = new Map();
  for (const d of dots) {
    const col = Math.floor((d.x - x0) / size), row = Math.floor((d.y - y0) / size), key = row * 99 + col;
    let c = cells.get(key);
    if (!c) cells.set(key, c = { col, row, x: 0, y: 0, push: 0, dots: [] });
    d.push = 34 + d.r * 7; c.dots.push(d); c.push += d.push; c.x += d.x * d.push; c.y += d.y * d.push;
  }
  for (const c of cells.values()) { c.x /= c.push; c.y /= c.push; }
  for (const c of cells.values()) for (const o of cells.values()) {
    const close = Math.abs(c.col - o.col) < 2 && Math.abs(c.row - o.row) < 2;
    for (const d of c.dots) for (const from of close ? o.dots : [o]) {
      if (from === d) continue;
      const dx = d.x - from.x, dy = d.y - from.y, far = Math.max(30, dx * dx + dy * dy);
      let force = from.push * heat / far;
      if (close) {  // and dots never touch
        const gap = d.r + from.r + 7, long = Math.sqrt(far);
        if (long < gap) force += (gap - long) / long * .5;
      }
      d.vx += dx * force; d.vy += dy * force;
    }
  }
}
