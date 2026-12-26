// ---- The web, drawn on a canvas ----
const $ = id => document.getElementById(id);
const canvas = $("map"), ctx = canvas.getContext("2d"), stage = $("stage");
const calm = matchMedia("(prefers-reduced-motion: reduce)");
const cam = { x: 0, y: 0, k: 1, glide: null };
const GLOW = 900;  // how long a call stays lit while tests go by
let W = 0, H = 0, C = {}, hover = null, waiting = 0, pulse = 0, glowing = 0;

function readColors() {
  const css = getComputedStyle(document.documentElement);
  for (const key of ["surface", "ink", "muted", "a", "a-soft", "b", "both"]) C[key] = css.getPropertyValue("--" + key).trim();
  C.hues = [1, 2, 3, 4, 5, 6, 7, 8].map(n => css.getPropertyValue("--h" + n).trim());
}
// Draws the next frame, and keeps going while anything moves.
function wake() { if (!waiting) waiting = requestAnimationFrame(frame); }
function frame(now) {
  waiting = 0;
  if (heat > .01) settle();
  if (cam.glide) {
    const { from, to, began } = cam.glide, t = Math.min(1, Math.max(0, (now - began) / 480)), ease = 1 - (1 - t) ** 3;
    cam.k = from.k * (to.k / from.k) ** ease;
    // Keeps the target steady while the scale changes.
    const share = Math.abs(to.k - from.k) < 1e-6 ? ease : (1 / from.k - 1 / cam.k) / (1 / from.k - 1 / to.k);
    cam.x = from.x + (to.x - from.x) * share; cam.y = from.y + (to.y - from.y) * share;
    if (t === 1) cam.glide = null;
  }
  draw(now);
  if (heat > .01 || cam.glide || now - pulse < 450 || now - glowing < GLOW) wake();
}
// Lights up what one test did, for a moment.
function flash(calls, now = performance.now()) {
  for (const e of calls) {
    if (e.wire) e.wire.lit = now;
    const d = DOTS.get(e.to);
    if (d) d.lit = now;
  }
  glowing = now;
  wake();
}
// What the open view is about.
function subject() {
  const ids = S.test && S.other ? [...S.test.runs, ...S.other.runs] : S.test ? [...S.test.runs]
    : S.view === "function" ? [S.f.id, ...S.f.in.map(e => e.from), ...S.f.out.map(e => e.to)]
    : S.view === "find" || S.view === "failing" ? [...S.heat.keys()].slice(0, 12)
    : S.view === "diff" ? [...S.about] : null;
  const dots = ids ? ids.map(id => DOTS.get(id)).filter(Boolean) : S.view === "file" ? ALL.filter(d => d.f.file === S.file) : ALL;
  return dots.length ? dots : ALL;
}
function look(jump) {
  if (!W) return;
  let [x0, y0, x1, y1] = [Infinity, Infinity, -Infinity, -Infinity];
  const wide = subject();
  for (const { x, y, r } of wide) { x0 = Math.min(x0, x - r); y0 = Math.min(y0, y - r); x1 = Math.max(x1, x + r); y1 = Math.max(y1, y + r); }
  if (S.test && !S.other) y0 -= 40;
  if (wide === ALL) for (const g of GROUPS) {  // names stick out above their circles
    x0 = Math.min(x0, g.x - g.r); x1 = Math.max(x1, g.x + g.r); y0 = Math.min(y0, g.y - g.r - 14); y1 = Math.max(y1, g.y + g.r);
  }
  const most = wide === ALL ? 6 : S.view === "find" ? 1.5 : 2.2;
  const to = { x: (x0 + x1) / 2, y: (y0 + y1) / 2, k: Math.min(most, (W - 60) / (x1 - x0), (H - 60) / (y1 - y0)) };
  if (jump || calm.matches) Object.assign(cam, to, { glide: null });
  else cam.glide = { from: { x: cam.x, y: cam.y, k: cam.k }, to, began: performance.now() };
  wake();
}
function zoom(by, x = W / 2, y = H / 2) {
  const k = Math.max(.02, Math.min(8, cam.k * by)), change = 1 / cam.k - 1 / k;
  cam.x += (x - W / 2) * change; cam.y += (y - H / 2) * change; cam.k = k; cam.glide = null;
  wake();
}

// How a wire looks now: [color, opacity, width, on top], or a faint line if it isn't the point.
function wireLook(w) {
  const { e, a, b } = w, own = C.hues[a.g.hue];
  if (S.view === "tour" || S.view === "test") {
    const at = S.lit.get(e);
    if (at == null) return [own, S.view === "tour" && S.before.has(a.f.id) && S.before.has(b.f.id) ? .3 : .06, 1];
    return !S.step || at <= S.step ? [C.a, .95, 2, true] : [C["a-soft"], .9, 1.25];
  }
  if (S.view === "compare") {
    const inA = S.inA.has(e), inB = S.inB.has(e);
    return inA && inB ? [C.both, .9, 1.75, true] : inA ? [C.a, .95, 2.25, true] : inB ? [C.b, .95, 2.25, true] : [own, .06, 1];
  }
  if (S.view === "diff") return S.started.has(e) ? [C.a, .95, 2.25, true] : [own, .07, 1];
  const near = hover?.dot?.f || S.f;
  if (near && (a.f === near || b.f === near)) return [a.f === near ? C.a : C.b, .95, 1.75, true];
  if (S.heat) return [own, S.heat.has(a.f.id) && S.heat.has(b.f.id) ? .55 : .07, 1];
  const faint = near || S.view === "file" && a.f.file !== S.file && b.f.file !== S.file;
  return [own, faint ? .1 : glowing ? .22 : a.g === b.g ? .75 : .42, 1.1];
}
// How a dot looks: [color, opacity, on top, how much bigger].
function dotLook(d) {
  const own = C.hues[d.g.hue], id = d.f.id;
  if (S.view === "tour" || S.view === "test") {
    const step = walk.of.get(id);
    if (!step) return [own, S.view === "tour" && S.before.has(id) ? .75 : .14];
    return !S.step || step.n <= S.step ? [C.a, 1, true] : [C["a-soft"], 1, true];
  }
  if (S.view === "compare") {
    const a = S.test.runs.has(id), b = S.other.runs.has(id);
    return a && b ? [C.both, 1, true] : a ? [C.a, 1, true] : b ? [C.b, 1, true] : [own, .14];
  }
  if (S.heat) {
    const hot = S.heat.get(id);
    return hot == null ? [own, .13] : [S.view === "failing" ? C.b : C.a, .35 + .65 * hot, hot > .34, 1 + hot * .7];
  }
  if (S.view === "diff") return S.about.has(id) ? [S.changed.has(id) ? C.b : C.a, 1, true, S.changed.has(id) ? 1.4 : 1] : [own, .16];
  if (S.view === "file") return [own, d.f.file === S.file ? 1 : .2, d.f.file === S.file];
  if (S.view === "function") {
    if (d.f === S.f) return [own, 1, true];
    return S.f.out.some(e => e.to === id) ? [C.a, 1, true] : S.f.in.some(e => e.from === id) ? [C.b, 1, true] : [own, .2];
  }
  return [own, 1];
}
const screenX = x => (x - cam.x) * cam.k + W / 2, screenY = y => (y - cam.y) * cam.k + H / 2;
// The curve of a wire. Calls between two files run side by side in between, like a cable.
function curve(a, b) {
  const dx = b.sx - a.sx, dy = b.sy - a.sy;
  if (!a.g || !b.g || a.g === b.g) {  // slightly curved, so calls in both directions show as two
    const qx = (a.sx + b.sx) / 2 - dy * .12, qy = (a.sy + b.sy) / 2 + dx * .12;
    return [a.sx, a.sy, a.sx + (qx - a.sx) * 2 / 3, a.sy + (qy - a.sy) * 2 / 3, b.sx + (qx - b.sx) * 2 / 3, b.sy + (qy - b.sy) * 2 / 3, b.sx, b.sy];
  }
  const A = a.g, B = b.g, gx = B.sx - A.sx, gy = B.sy - A.sy, long = Math.hypot(gx, gy) || 1, side = Math.min(9 * cam.k, 10);
  const ox = -gy / long * side, oy = gx / long * side, tie = .78;
  const near = [a.sx + dx / 3, a.sy + dy / 3], far = [b.sx - dx / 3, b.sy - dy / 3];
  return [a.sx, a.sy, near[0] + (A.sx + gx * .36 + ox - near[0]) * tie, near[1] + (A.sy + gy * .36 + oy - near[1]) * tie,
    far[0] + (B.sx - gx * .36 + ox - far[0]) * tie, far[1] + (B.sy - gy * .36 + oy - far[1]) * tie, b.sx, b.sy];
}
// The first part of a curve, up to `t`.
function cut([x0, y0, x1, y1, x2, y2, x3, y3], t) {
  const mix = (a, b) => a + (b - a) * t;
  const ax = mix(x0, x1), ay = mix(y0, y1), bx = mix(x1, x2), by = mix(y1, y2), cx = mix(x2, x3), cy = mix(y2, y3);
  const dx = mix(ax, bx), dy = mix(ay, by), ex = mix(bx, cx), ey = mix(by, cy);
  return [x0, y0, ax, ay, dx, dy, mix(dx, ex), mix(dy, ey)];
}

function draw(now) {
  ctx.setTransform(devicePixelRatio, 0, 0, devicePixelRatio, 0, 0);
  ctx.clearRect(0, 0, W, H);
  if (glowing && now - glowing > GLOW && !replaying && !live.running) glowing = 0;
  const { k } = cam, plain = S.view === "home" || S.view === "file", labels = [];
  for (const d of ALL) { d.sx = screenX(d.x); d.sy = screenY(d.y); d.sr = Math.max(1.6, d.r * Math.min(k, 1.6 + k * .2)); }

  for (const g of GROUPS) {
    g.sx = screenX(g.x); g.sy = screenY(g.y); g.sr = (g.r + 9) * k;
    ctx.globalAlpha = plain ? .07 : .04; ctx.fillStyle = C.hues[g.hue];
    ctx.beginPath(); ctx.arc(g.sx, g.sy, g.sr, 0, 7); ctx.fill();
    if (g.sr > 13) labels.push({ text: g.name, x: g.sx, y: g.sy - g.sr - 8, rank: 1e6 + g.r, bold: true, group: g,
      color: hover?.group === g ? C.ink : C.muted });
  }

  // Quiet wires share one stroke per look, which keeps thousands of them fast.
  const quiet = new Map(), loud = [];
  const add = (w, look) => {
    const name = look.join();
    if (!quiet.has(name)) quiet.set(name, [look, new Path2D()]);
    const path = quiet.get(name)[1], c = curve(w.a, w.b);
    path.moveTo(c[0], c[1]); path.bezierCurveTo(c[2], c[3], c[4], c[5], c[6], c[7]);
  };
  for (const w of WIRES) {
    const look = wireLook(w);
    if (look[3]) loud.push([w, look]); else add(w, look);
  }
  const stroke = () => { for (const [[color, alpha, width], path] of quiet.values()) {
    ctx.globalAlpha = alpha; ctx.strokeStyle = color; ctx.lineWidth = width; ctx.stroke(path);
  } };
  stroke();
  if (glowing) {  // in steps, so that wires lit at about the same time still share a stroke
    quiet.clear();
    for (const w of WIRES) {
      const left = Math.ceil((1 - (now - w.lit) / GLOW) * 6) / 6;
      if (w.lit && left > 0) add(w, [C.hues[w.a.g.hue], left, 1 + 1.4 * left]);
    }
    stroke();
  }
  const current = walk && S.step ? walk.list[S.step - 1] : null;
  const start = walk ? startDot() : null;
  const t = calm.matches ? 1 : Math.min(1, Math.max(0, (now - pulse) / 420));
  const isNow = (from, to) => current && current.f === to.f && current.from === from;
  // Whatever the view is about goes on top, so nothing covers its wires.
  const looks = ALL.map(d => [d, dotLook(d)]), whole = f => f.name.length < 27 ? f.name : f.last;
  for (const [d, look] of looks) if (!look[2]) dot(d, look, now);
  if (start) for (const to of start.to) {
    const lit = !S.step || walk.of.get(to.f.id).n <= S.step;
    wire(start, to, [lit ? C.a : C["a-soft"], .95, lit ? 2 : 1.25], isNow(TESTS, to) ? t : 1);
  }
  for (const [w, look] of loud) wire(w.a, w.b, look, isNow(w.a.f.id, w.b) ? t : 1);

  for (const [d, look] of looks) {
    if (look[2]) dot(d, look, now);
    if (!look[2] && !(d.sr > 5.5 && plain)) continue;
    const n = walk?.of.get(d.f.id)?.n, text = look[2] ? whole(d.f) : d.f.last;
    labels.push({ text: n ? `${n} ${text}` : text, x: d.sx, y: d.sy + d.sr + 9,
      rank: (look[2] ? 1e7 - (n || 0) + (S.heat?.get(d.f.id) || 0) * 1e5 : 0) + d.links, color: look[2] ? C.ink : C.muted });
  }
  if (start) {
    ctx.globalAlpha = 1; ctx.fillStyle = C.ink;
    ctx.beginPath(); ctx.roundRect(start.sx - 5, start.sy - 5, 10, 10, 2); ctx.fill();
    labels.push({ text: D.tested ? "test" : "start", x: start.sx, y: start.sy - 15, rank: 1e9, color: C.ink, bold: true });
  }
  const rings = S.view === "function" ? [S.f.id] : S.view === "compare" ? [S.split.a, S.split.b].filter(Boolean).map(e => e.to)
    : S.view === "diff" ? [...S.changed] : current ? [current.f.id] : [];
  if (hover?.dot) rings.push(hover.dot.f.id);
  for (const id of rings) {
    const d = DOTS.get(id);
    if (!d) continue;
    ctx.globalAlpha = 1; ctx.strokeStyle = C.ink; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.arc(d.sx, d.sy, d.sr + 4, 0, 7); ctx.stroke();
    labels.push({ text: walk?.of.has(id) ? `${walk.of.get(id).n} ${d.f.name}` : d.f.name, x: d.sx, y: d.sy + d.sr + 13, rank: 1e8, color: C.ink, bold: true });
  }
  writeLabels(labels);
}
function dot(d, [color, alpha, , bigger = 1], now) {
  if (d.sx < -20 || d.sy < -20 || d.sx > W + 20 || d.sy > H + 20) return;
  const left = d.lit && glowing ? Math.max(0, 1 - (now - d.lit) / GLOW) : 0, r = d.sr * bigger * (1 + left * .5);
  ctx.beginPath(); ctx.arc(d.sx, d.sy, r, 0, 7);
  if (!d.f.in.length) { ctx.globalAlpha = alpha * .75; ctx.strokeStyle = C.muted; ctx.lineWidth = 1; ctx.stroke(); return; }
  ctx.globalAlpha = 1; ctx.fillStyle = C.surface; ctx.fill();
  ctx.globalAlpha = Math.max(alpha, left); ctx.fillStyle = color; ctx.fill();
  if (left > .05) { ctx.globalAlpha = left * .9; ctx.fillStyle = C.ink; ctx.beginPath(); ctx.arc(d.sx, d.sy, r * .5, 0, 7); ctx.fill(); }
}
function wire(a, b, [color, alpha, width], t) {
  const long = Math.hypot(b.sx - a.sx, b.sy - a.sy);
  // Stops at the edge of the dot. While playing, the call travels along the wire.
  const end = Math.max(.05, 1 - (b.sr + 2) / Math.max(long, 1)) * t, c = cut(curve(a, b), end), x = c[6], y = c[7];
  ctx.strokeStyle = ctx.fillStyle = color; ctx.lineCap = "round";
  for (const [glow, wide] of [[.16, width + 6], [alpha, width]]) {
    ctx.globalAlpha = glow; ctx.lineWidth = wide;
    ctx.beginPath(); ctx.moveTo(c[0], c[1]); ctx.bezierCurveTo(c[2], c[3], c[4], c[5], x, y); ctx.stroke();
  }
  if (t < 1) { ctx.globalAlpha = 1; ctx.beginPath(); ctx.arc(x, y, 5, 0, 7); ctx.fill(); return; }
  if (long < 26) return;
  const back = cut(c, .94), angle = Math.atan2(y - back[7], x - back[6]), head = 4 + width * 1.6;
  ctx.globalAlpha = alpha; ctx.beginPath(); ctx.moveTo(x, y);
  for (const side of [-.45, .45]) ctx.lineTo(x - head * Math.cos(angle + side), y - head * Math.sin(angle + side));
  ctx.fill();
}
// Where the test itself sits: just above the functions it calls first.
function startDot() {
  const to = walk.top.filter(s => s.from === TESTS).map(s => DOTS.get(s.f.id)).filter(Boolean);
  if (!to.length) return null;
  const x = to.reduce((sum, d) => sum + d.x, 0) / to.length, top = Math.min(...subject().map(d => d.y));
  return { to, sx: screenX(x), sy: screenY(top) - 34 };
}
const widths = new Map();
function writeLabels(labels) {
  const taken = [];
  ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.lineJoin = "round"; ctx.lineWidth = 4;
  for (const g of GROUPS) g.tag = null;
  for (const l of labels.sort((a, b) => b.rank - a.rank).slice(0, 500)) {
    ctx.font = `${l.bold ? 600 : 400} 12px system-ui, sans-serif`;
    const name = l.text + (l.bold ? "*" : "");
    if (!widths.has(name)) widths.set(name, ctx.measureText(l.text).width);
    const half = widths.get(name) / 2 + 2, box = [l.x - half, l.y - 7, l.x + half, l.y + 7];
    if (box[2] < 0 || box[0] > W || box[3] < 0 || box[1] > H) continue;
    if (taken.some(o => box[0] < o[2] && box[2] > o[0] && box[1] < o[3] && box[3] > o[1])) continue;
    taken.push(box);
    if (l.group) l.group.tag = box;
    ctx.globalAlpha = .85; ctx.strokeStyle = C.surface; ctx.strokeText(l.text, l.x, l.y);
    ctx.globalAlpha = 1; ctx.fillStyle = l.color; ctx.fillText(l.text, l.x, l.y);
  }
}

// ---- Pointing, dragging, zooming ----
const fingers = new Map();
let grab = null;
const spot = event => { const b = canvas.getBoundingClientRect(); return [event.clientX - b.left, event.clientY - b.top]; };
function hit([x, y], reach) {
  let best = null, near = reach;
  for (const d of ALL) {
    const far = Math.hypot(d.sx - x, d.sy - y) - d.sr;
    if (far < near) { near = far; best = d; }
  }
  if (best) return { dot: best };
  const group = GROUPS.find(({ tag }) => tag && x > tag[0] && x < tag[2] && y > tag[1] - 3 && y < tag[3] + 3);
  return group ? { group } : null;
}
canvas.addEventListener("pointerdown", event => {
  if (event.button) return;
  const at = spot(event), touch = event.pointerType === "touch";
  fingers.set(event.pointerId, at);
  grab = fingers.size === 1 ? { at, touch, ...hit(at, touch ? 14 : 5) } : null;
  if (!touch) canvas.setPointerCapture(event.pointerId);
});
canvas.addEventListener("pointermove", event => {
  const at = spot(event), before = fingers.get(event.pointerId);
  if (before && fingers.size === 2) {  // two fingers move and zoom
    const other = [...fingers].find(([id]) => id !== event.pointerId)[1];
    const long = p => Math.hypot(p[0] - other[0], p[1] - other[1]);
    cam.x -= (at[0] - before[0]) / 2 / cam.k; cam.y -= (at[1] - before[1]) / 2 / cam.k;
    zoom(long(at) / Math.max(1, long(before)), (at[0] + other[0]) / 2, (at[1] + other[1]) / 2);
    fingers.set(event.pointerId, at);
    return;
  }
  if (grab && before) {
    if (!grab.moved && Math.hypot(at[0] - grab.at[0], at[1] - grab.at[1]) < 4) return;
    grab.moved = true;
    if (grab.touch) return;  // one finger scrolls the page
    $("tip").hidden = true;
    if (grab.dot) {
      held = grab.dot; held.x = (at[0] - W / 2) / cam.k + cam.x; held.y = (at[1] - H / 2) / cam.k + cam.y;
      heat = Math.max(heat, .3);
    } else { cam.x -= (at[0] - before[0]) / cam.k; cam.y -= (at[1] - before[1]) / cam.k; cam.glide = null; }
    canvas.style.cursor = "grabbing";
    fingers.set(event.pointerId, at);
    wake();
    return;
  }
  if (event.pointerType === "touch") return;
  const found = hit(at, 5);
  if (found?.dot !== hover?.dot || found?.group !== hover?.group) { hover = found; wake(); }
  canvas.style.cursor = found ? "pointer" : "grab";
  showTip(event, found);
});
function letGo(event) {
  fingers.delete(event.pointerId);
  const done = grab;
  grab = held = null;
  canvas.style.cursor = "";
  if (event.type !== "pointerup" || !done || done.moved) return;
  $("tip").hidden = true;
  if (done.dot) go(`#function/${done.dot.f.id}`); else if (done.group) go(`#file/${done.group.file}`);
}
canvas.addEventListener("pointerup", letGo);
canvas.addEventListener("pointercancel", letGo);
canvas.addEventListener("pointerleave", () => { if (hover) { hover = null; wake(); } $("tip").hidden = true; });
canvas.addEventListener("wheel", event => {
  if (innerWidth <= 860 && !event.ctrlKey) return;  // there the page itself scrolls
  event.preventDefault();
  zoom(Math.exp(-Math.max(-60, Math.min(60, event.deltaY * (event.deltaMode ? 20 : 1))) * .004), ...spot(event));
}, { passive: false });
function showTip(event, found) {
  const tip = $("tip");
  tip.hidden = !found;
  if (!found) return;
  const { dot, group } = found, x = dot && bestExamples(dot.f, 1)[0];
  tip.replaceChildren(...(dot ? [el("strong", {}, dot.f.name), el("span", {}, reachText(dot.f)), x ? io(x) : null, el("span", {}, place(dot.f))].filter(Boolean)
    : [el("strong", {}, D.files[group.file]), el("span", {}, ranText(FILES.get(group.file)))]));
  const { width, height } = tip.getBoundingClientRect();
  tip.style.left = Math.min(event.clientX + 14, innerWidth - width - 8) + "px";
  tip.style.top = (event.clientY + 18 + height > innerHeight ? event.clientY - height - 12 : event.clientY + 18) + "px";
}

// ---- Every test, one after another ----
let replaying = null;
function replay() {
  if (replaying) return stopReplay();
  if (S.view !== "home") { S.query = ""; go("#"); }
  const list = T.filter(t => t.calls.length), long = Math.min(24000, 1500 + list.length * 90), began = performance.now();
  let next = 0;
  replaying = setInterval(() => {
    const now = performance.now(), until = Math.min(list.length, Math.ceil((now - began) / long * list.length));
    for (; next < until; next++) flash(list[next].calls.map(([e]) => e), now);
    const t = list[Math.min(next, list.length) - 1];
    if (t) $("caption").textContent = `${Math.min(next, list.length).toLocaleString("en")} of ${plural(list.length, "test")} · ${title(t)}`;
    if (next >= list.length) stopReplay();
  }, 50);
  glowing = began;
  $("caption").hidden = false; $("replay").textContent = "Stop";
}
function stopReplay() {
  clearInterval(replaying); replaying = null;
  $("caption").hidden = true; $("replay").textContent = "Run all";
  wake();
}
