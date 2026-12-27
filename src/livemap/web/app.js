// ---- What's on screen ----
const S = { tab: "", query: "", limit: 200, view: "home", picking: null, heat: null };
let walk = null;      // steps() of the open test
let playing = null;
const live = { running: false };  // whether the tests are still running

function go(hash) { if (location.hash === hash) route(); else location.hash = hash; }
function route() {
  stopPlaying();
  const [kind, x, y] = location.hash.slice(1).split("/"), n = Number(x), m = Number(y);
  S.view = "home"; S.test = S.other = S.f = S.heat = null; S.step = 0; walk = null;
  if (kind === "tour" && D.tour[n]) {
    S.view = "tour"; S.stop = n; S.before = new Set(D.tour.slice(0, n).flatMap(([, added]) => added));
    openTest(T[D.tour[n][0]], m);
  } else if (kind === "test" && T[n]) {
    S.view = "test"; openTest(T[n], m);
  } else if (kind === "compare" && T[n] && T[m]) {
    S.view = "compare"; S.test = T[n]; S.other = T[m]; S.split = split(T[n], T[m]);
    S.inA = new Set(T[n].calls.map(([e]) => e)); S.inB = new Set(T[m].calls.map(([e]) => e));
  } else if (kind === "function" && F[n]) {
    S.view = "function"; S.f = F[n];
  } else if (kind === "file" && FILES.has(n)) {
    S.view = "file"; S.file = n;
  } else if (kind === "failing" && D.suspects.length) {
    S.view = "failing"; S.heat = new Map();
    for (const [, found] of D.suspects) for (const [f, share] of warmth(found.slice(0, 8))) S.heat.set(f, Math.max(share, S.heat.get(f) || 0));
  } else if (kind === "changes" && D.diff) {
    S.view = "diff"; openDiff();
  } else if (kind === "find") {
    S.query = decodeURIComponent(x || "");
  }
  if (!["home", "find"].includes(S.view)) S.picking = null;
  drawPanel(); drawLegend(); look();
}
function openTest(test, step) {
  S.test = test; walk = steps(test); S.step = Math.min(step || 0, walk.list.length);
  // The step at which each of the test's calls has happened.
  S.lit = new Map();
  const seen = new Set();
  for (const [e] of test.calls) { seen.add(e.to); if (!S.lit.has(e)) S.lit.set(e, seen.size); }
}
function openDiff() {
  S.changed = new Set(D.diff.functions.map(([, id]) => id).filter(id => id >= 0));
  S.started = new Set(D.diff.started.map(id => E[id]));
  S.about = new Set([...S.changed, ...D.diff.shifts.map(([, after]) => X[after].f)]);
  for (const e of S.started) { S.about.add(e.to); if (e.from >= 0) S.about.add(e.from); }
}
// Scores as shares of the best one.
const warmth = pairs => new Map(pairs.map(([id, score]) => [id, score / pairs[0][1]]));

function drawLegend() {
  const key = (color, text) => el("span", {}, el("b", { style: `background: var(--${color})` }), text);
  const hollow = el("span", {}, el("b", { class: "hollow" }), "Never ran");
  $("legend").replaceChildren(...(S.view === "test" || S.view === "tour" ? [key("a", "Runs in this test"), S.step ? key("a-soft", "Runs later") : null]
    : S.view === "compare" ? [key("a", "Only A"), key("b", "Only B"), key("both", "Both")]
    : S.view === "function" ? [key("a", "It calls"), key("b", "Calls it"), hollow]
    : S.view === "find" ? [key("a", "Fits what you typed")]
    : S.view === "failing" ? [key("b", "Most suspicious")]
    : S.view === "diff" ? [key("b", "Code changed"), key("a", "Acts differently")]
    : [el("span", {}, "A dot is a function"), el("span", {}, "Bigger = more connections"), el("span", {}, "Color = file"), hollow]).filter(Boolean));
}

// ---- The panel ----
// Every string from the data goes through textContent, never innerHTML.
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value == null) continue;
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key === "class") node.className = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.flat(Infinity).filter(c => c != null && c !== false));
  return node;
}
// Lets long names wrap after "_", "/", "." or ":" instead of anywhere.
const soft = text => text.split(/(?<=[_/.:])(?=[^_/.:])/).flatMap((part, i) => i ? [el("wbr"), part] : [part]);
const fileOf = f => D.files[f.file].split("/").pop();
const firstLine = text => text.split("\n")[0];
function reachText(f) {
  if (!f.in.length) return "Never ran";
  const calls = `called ${plural(f.count, "time")}`;
  return !D.tested ? calls[0].toUpperCase() + calls.slice(1)
    : f.tests ? `Reached by ${plural(f.tests, "test")}, ${calls}` : `Ran outside the tests, ${calls}`;
}
function ranText(functions) {
  return `${functions.filter(f => f.in.length).length.toLocaleString("en")} of ${plural(functions.length, "function")} ran`;
}
// One real call: what went in, what came out. Arguments that are the default are left out.
function io(x) {
  const names = F[x.f].name.split(" › ").pop().split("."), made = names.at(-1) === "__init__" && names.length > 1;
  const given = x.given.filter(([name]) => name !== "self" && name !== "cls"), out = [];
  out.push((made ? names.slice(0, -1) : names).slice(-2).join("."), "(");
  given.forEach(([name, value], i) => out.push(i ? ", " : null, el("i", {}, `${name}=`), value));
  out.push(")");
  if (made && x.outcome === "returned") return el("code", { class: "io" }, out);
  if (x.outcome === "raised") out.push(el("span", { class: "bad" }, " raised "), x.result);
  else if (x.outcome === "yielded") out.push(el("i", {}, " yielded first "), x.result);
  else if (x.outcome) out.push(el("i", {}, " → "), x.result);
  return el("code", { class: "io" }, out);
}
// The calls of one function that say the most: with different results, and easy to read.
function bestExamples(f, most) {
  if (bestExamples.of !== D) {
    bestExamples.of = D; bestExamples.known = new Map();
    for (const t of T) for (const x of new Set([...t.examples.values(), ...t.own])) {
      if (!bestExamples.known.has(x.f)) bestExamples.known.set(x.f, new Map());
      const uses = bestExamples.known.get(x.f);
      uses.set(x, (uses.get(x) || 0) + 1);
    }
  }
  const uses = bestExamples.known.get(f.id);
  if (!uses) return [];
  const dull = x => (x.given.reduce((sum, [n, v]) => sum + (n === "self" ? 0 : v.length), x.result.length) > 160)
    + (!x.result || x.result === "None") + x.result.includes("…") + !x.given.length;
  const order = [...uses.keys()].sort((a, b) => dull(a) - dull(b) || uses.get(b) - uses.get(a)), results = new Set();
  const fresh = order.filter(x => !results.has(x.result) && results.add(x.result));
  return [...new Set([...fresh, ...order])].slice(0, most);
}
const heading = (text, ...more) => el("h3", {}, text, ...more);
const note = (...text) => el("p", { class: "note" }, ...text);
const link = (f, text) => el("button", { class: "row", onclick: () => go(`#function/${f.id}`), ...near(f) },
  el("span", { class: "grow" }, soft(f.name)), el("small", {}, text));
// Points at a function in the web while its row is under the mouse.
const near = f => ({ onmouseenter: () => { hover = DOTS.has(f.id) ? { dot: DOTS.get(f.id) } : null; wake(); }, onmouseleave: () => { hover = null; wake(); } });
const mark = t => t.failed ? el("span", { class: "bad" }, "✕ failed") : null;
const back = (text = "Home", to = "#") => el("button", { class: "back", onclick: () => { S.query = ""; go(to); } }, `‹ ${text}`);
const testRow = (t, onclick) => el("button", { class: "row", onclick: onclick || (() => go(`#test/${t.index}`)) },
  el("span", { class: "grow" }, soft(testName(t))), mark(t), el("small", {}, plural(t.runs.size, "function")));

function drawPanel() {
  hover = null;
  $("panel").replaceChildren(...{ home, tour: tourView, test: testView, compare: compareView, function: functionView,
    file: fileView, failing: failingView, diff: diffView }[S.view]().filter(Boolean));
}

// ---- Home: search, and three ways in ----
function home() {
  const list = el("div", { class: "scroll" }), tabs = el("div", { class: "tabs" });
  const failed = T.filter(t => t.failed).length;
  const TABS = { files: "Files", tour: D.tour.length ? "Tour" : null, tests: T.length > 1 ? "Tests" : null };
  if (!TABS[S.tab]) S.tab = Object.keys(TABS).find(id => TABS[id]);
  const fill = () => {
    const finding = !S.picking && S.query.trim();
    tabs.hidden = !!finding || !!S.picking;
    tabs.replaceChildren(...Object.entries(TABS).filter(([, text]) => text).map(([id, text]) =>
      el("button", { "aria-pressed": S.tab === id, onclick: () => { S.tab = id; S.limit = 200; fill(); } }, text)));
    list.replaceChildren(...(S.picking ? testRows(fill) : finding ? results(fill)
      : [notices(failed), { tour: tourRows, tests: () => testRows(fill), files: () => fileRows(fill) }[S.tab]()].flat(Infinity).filter(Boolean)));
  };
  let wait = 0;
  const box = el("input", { type: "search", id: "search", value: S.query, "aria-label": S.picking ? "Search tests" : "Search",
    placeholder: S.picking ? "Search tests" : "What are you looking for?", oninput: event => {
      S.query = event.target.value; S.limit = 200;
      clearTimeout(wait); wait = setTimeout(() => {
        fill();
        if (S.picking) return;
        history.replaceState(null, "", S.query.trim() ? `#find/${encodeURIComponent(S.query)}` : "#");
        drawLegend(); look();
      }, 120);
    } });
  fill();
  return [el("div", { class: "top" }, S.picking ? el("p", { style: "margin: 0 0 8px" }, "Pick a test to compare with ", el("strong", {}, title(S.picking))) : null,
    box, tabs), list];
}
function notices(failed) {
  const row = (to, strong, text) => el("button", { class: "row notice", onclick: () => go(to) }, el("span", { class: "grow" }, el("strong", {}, strong), " ", text));
  return [D.suspects.length ? row("#failing", `${plural(failed, "test")} failed.`, "See the most likely causes") : null,
    D.diff ? row("#changes", `${plural(D.diff.functions.length, "function")} changed`, `since ${D.diff.since}. See what that did`) : null,
    S.tab === "files" && D.tour.length > 2 ? row("#tour/0", "New here?", `See how it works in ${plural(D.tour.length, "test")}`) : null];
}
function results(fill) {
  const text = S.query.trim(), parts = text.toLowerCase().split(/\s+/), has = name => parts.every(p => name.toLowerCase().includes(p));
  const found = search(text), top = found.slice(0, 20);
  S.view = "find"; S.heat = top.length ? warmth(top.map(({ f, score }) => [f.id, score])) : new Map();
  const files = [...FILES.keys()].filter(i => has(D.files[i])).slice(0, 5), tests = T.filter(t => T.length > 1 && has(t.id));
  const rows = [top.map(({ f, test }) => el("button", { class: "row", onclick: () => go(`#function/${f.id}`), ...near(f) },
    el("span", { class: "grow" }, soft(f.name), el("small", {}, f.doc ? firstLine(f.doc) : test ? `runs in “${title(test)}”` : f.in.length ? "" : "never ran")), el("small", {}, fileOf(f))))];
  if (files.length) rows.push(heading("Files"), files.map(file => fileRow(file)));
  if (tests.length) rows.push(heading(`Tests with “${text}” in the name`), tests.slice(0, S.limit === 200 ? 8 : S.limit).map(t => testRow(t)),
    tests.length > 8 && S.limit === 200 ? more(tests.length - 8, () => { S.limit = 500; fill(); }) : null);
  const all = rows.flat(Infinity).filter(Boolean);
  return all.length ? all : [note("Nothing here is about that.")];
}
const more = (left, onclick) => el("button", { class: "row back", onclick }, `Show more (${left.toLocaleString("en")} left)`);
function tourRows() {
  const last = D.tour.at(-1)[2], ran = new Set(T.flatMap(t => [...t.runs])).size;
  return [el("div", { class: "note" }, `${plural(D.tour.length, "test")} that together show ${Math.round(last * 100 / ran)}% of the code that runs.`,
      el("div", { class: "actions" }, el("button", { class: "act main", onclick: () => go("#tour/0") }, "Start the tour"))),
    D.tour.map(([t, added], n) => el("button", { class: "row", onclick: () => go(`#tour/${n}`) },
      el("span", { class: "num" }, String(n + 1)), el("span", { class: "grow" }, title(T[t]), el("small", {}, topics(added))), el("small", {}, `+${added.length}`)))];
}
// The files that a stop is mostly about.
function topics(functions) {
  const count = new Map();
  for (const id of functions) count.set(F[id].file, (count.get(F[id].file) || 0) + 1);
  return [...count].sort((a, b) => b[1] - a[1]).slice(0, 3).map(([file]) => lastPart(D.files[file])).join(", ");
}
function testRows(fill) {
  const parts = S.picking ? S.query.toLowerCase().split(/\s+/).filter(Boolean) : [];
  const found = T.filter(t => t !== S.picking && parts.every(w => t.id.toLowerCase().includes(w)));
  if (!found.length) return [note("No test matches.")];
  found.sort((a, b) => b.failed - a.failed);  // stable, so files stay together
  const rows = [];
  let last = null;
  for (const t of found.slice(0, S.limit)) {
    const group = t.failed ? `Failed in ${testFile(t)}` : testFile(t);
    if (group !== last) rows.push(heading(last = group));
    rows.push(testRow(t, S.picking ? () => go(`#compare/${S.picking.index}/${t.index}`) : null));
  }
  if (found.length > S.limit) rows.push(more(found.length - S.limit, () => { S.limit += 500; fill(); }));
  return rows;
}
// A file with its color in the web. Without the folder that all of them share.
const swatch = file => el("b", { class: "key", style: `background: var(--h${GROUPS.find(g => g.file === file)?.hue})` });
function fileRow(file, ...first) {
  const point = to => () => { hover = to; wake(); };
  return el("div", { class: `file${HIDDEN.has(file) ? " off" : ""}`, onmouseenter: point({ group: { file } }), onmouseleave: point(null) }, first,
    el("button", { title: D.files[file], onclick: () => go(`#file/${file}`) }, swatch(file), el("span", {}, shortPath(file)), el("small", {}, String(FILES.get(file).length))));
}
function shortPath(file) {
  const folders = [...FILES.keys()].map(i => D.files[i].split("/").slice(0, -1));
  let same = 0;
  while (folders.every(f => f.length > same && f[same] === folders[0][same])) same++;
  return D.files[file].split("/").slice(same).join("/");
}
function fileRows(fill) {
  const files = [...FILES.keys()].sort((a, b) => FILES.get(b).length - FILES.get(a).length || a - b);
  const box = (label, on, change) => el("input", { type: "checkbox", "aria-label": label, checked: on ? "" : null, onchange: event => { change(event.target.checked); fill(); wake(); } });
  return [el("label", { class: "file" }, box("Show all", !HIDDEN.size, on => { HIDDEN.clear(); if (!on) files.forEach(f => HIDDEN.add(f)); }), "Show all"),
    files.map(file => fileRow(file, box(`Show ${D.files[file]}`, !HIDDEN.has(file), on => on ? HIDDEN.delete(file) : HIDDEN.add(file))))];
}

// ---- One test, step by step ----
function failureNote(test) {
  if (!test.failure) return null;
  const [type, message, at] = test.failure;
  return el("div", { class: "note" }, el("span", { class: "bad" }, `✕ ${type}`), " ", firstLine(message),
    at.slice(-3).map(([file, line]) => {
      const f = REAL.filter(g => g.file === file && g.line <= line && g.end >= line).sort((a, b) => (a.end - a.line) - (b.end - b.line))[0];
      return el("div", {}, f ? el("button", { class: "back", onclick: () => { S.bad = [file, line]; go(`#function/${f.id}`); } }, `${D.files[file]}:${line} in ${f.name}`) : `${D.files[file]}:${line}`);
    }));
}
function controls() {
  const buttons = walk.buttons = {
    play: el("button", { class: "act main", onclick: () => playing ? stopPlaying() : play() }, "Play"),
    prev: el("button", { class: "act", onclick: () => setStep(S.step - 1), "aria-label": "One step back" }, "‹"),
    next: el("button", { class: "act", onclick: () => setStep(S.step + 1), "aria-label": "One step on" }, "›"),
    count: el("span", { class: "note", "aria-live": "polite", style: "margin: 0 4px" }) };
  walk.detail = el("div", { class: "detail" });
  return [el("div", { class: "actions" }, Object.values(buttons)), walk.detail];
}
// Every function the test runs, under whatever called it first.
function stepRows() {
  walk.rows = [];
  const rows = [];
  (function add(items, depth) {
    for (const s of items) {
      const about = [s.count > 1 ? `×${s.count.toLocaleString("en")}` : null, s.via ? `via ${s.via}` : null].filter(Boolean).join(" ");
      rows.push(walk.rows[s.n] = el("button", { class: `row${S.view === "tour" && !S.before.has(s.f.id) ? " new" : ""}`,
        style: `padding-left: ${8 + Math.min(depth, 9) * 14}px`, onclick: () => setStep(s.n), ...near(s.f) },
        el("span", { class: "num" }, String(s.n)), el("span", { class: "grow" }, s.f.name), el("small", {}, about)));
      add(s.below, depth + 1);
    }
  })(walk.top, 0);
  return rows;
}
function testSource(t, open) {
  const text = testCode(t);
  if (!text) return null;
  const lines = text.split("\n"), indent = Math.min(...lines.filter(l => l.trim()).map(l => l.match(/^\s*/)[0].length));
  const names = new Map(walk.list.filter(s => s.from === TESTS).map(s => [s.f.last === "__init__" ? s.f.name.split(".").at(-2) : s.f.last, s.f]));
  return el("details", open ? { open: "" } : {}, el("summary", {}, "The test itself"), codeBlock(lines.map(l => l.slice(indent)), names));
}
function testView() {
  const t = S.test, total = walk.list.length, other = t.calls.length && D.tested ? closestPassing(t) : null;
  const list = el("div", { class: "scroll" }, failureNote(t), testSource(t, t.failed || total < 15),
    t.own.length > 1 && [heading("What it called itself"), t.own.slice(0, 12).map(x => el("div", { class: "seen" }, io(x)))],
    total ? [heading("What it runs, in order"), stepRows()] : note("This test runs none of the mapped functions."));
  const top = el("div", { class: "top" }, back(), el("h2", {}, title(t)), el("p", {}, mark(t), t.failed ? " · " : null, soft(t.id)),
    total ? controls() : null,
    el("div", { class: "actions" }, other && el("button", { class: "act", onclick: () => go(`#compare/${t.index}/${other.index}`) }, t.failed ? "Compare with a passing test" : "Compare with the closest test"),
      t.failed && D.suspects.length ? el("button", { class: "act", onclick: () => go("#failing") }, "Likely causes") : null));
  if (total) showStep();
  return [top, list];
}
function tourView() {
  const [, added, seen] = D.tour[S.stop], t = S.test, ran = new Set(T.flatMap(t => [...t.runs])).size, last = S.stop === D.tour.length - 1;
  const direct = t.own.filter(x => x.given.length || x.result !== "None");
  const top = el("div", { class: "top" }, back("End the tour"), el("h2", {}, title(t)),
    el("p", {}, `Stop ${S.stop + 1} of ${D.tour.length} · ${plural(added.length, "new function")} · ${Math.round(seen * 100 / ran)}% seen`),
    el("div", { class: "bar" }, el("b", { style: `width: ${seen * 100 / ran}%` })), controls(),
    el("div", { class: "actions" }, S.stop ? el("button", { class: "act", onclick: () => go(`#tour/${S.stop - 1}`) }, "Previous stop") : null,
      el("button", { class: "act", onclick: () => go(last ? "#" : `#tour/${S.stop + 1}`) }, last ? "Done" : "Next stop")));
  const list = el("div", { class: "scroll" }, testSource(t, true),
    direct.length ? [heading("What went in and came out"), direct.slice(0, 5).map(x => el("div", { class: "seen" }, io(x)))] : null,
    heading("What it runs, in order"), stepRows());
  showStep();
  return [top, list];
}
function setStep(n) {
  if (!walk) return;
  S.step = Math.max(0, Math.min(n, walk.list.length));
  const here = S.view === "tour" ? `#tour/${S.stop}` : `#test/${S.test.index}`;
  history.replaceState(null, "", here + (S.step ? `/${S.step}` : ""));
  pulse = performance.now();
  showStep(); wake(); drawLegend();
}
function showStep() {
  const { prev, next, play: main, count } = walk.buttons, total = walk.list.length, step = walk.list[S.step - 1];
  prev.disabled = !S.step; next.disabled = S.step === total;
  main.textContent = playing ? "Pause" : "Play";
  count.textContent = step ? `Step ${S.step} of ${total}` : plural(total, "function");
  walk.rows.forEach((row, n) => row.classList.toggle("on", n === S.step));
  const row = walk.rows[S.step], list = row?.closest(".scroll");
  if (list && getComputedStyle(list).overflowY !== "visible") row.scrollIntoView({ block: "nearest" });
  walk.detail.replaceChildren(...(step ? [el("p", {}, `${label(step.from)} ${step.f.lazy ? "starts" : "calls"} `,
    el("button", { class: "back", style: "margin: 0", onclick: () => go(`#function/${step.f.id}`) }, step.f.name)),
    step.x ? io(step.x) : step.f.doc ? el("p", {}, firstLine(step.f.doc)) : ""] : []));
}
function play() {
  const pace = Math.max(110, Math.min(750, 24000 / walk.list.length));  // half a minute at most
  if (S.step >= walk.list.length) setStep(0);
  playing = setInterval(() => { setStep(S.step + 1); if (S.step >= walk.list.length) stopPlaying(); }, pace);
  setStep(S.step + 1);
}
function stopPlaying() { clearInterval(playing); playing = null; if (walk?.buttons) showStep(); }

// ---- Two tests, failing tests, changes ----
function compareView() {
  const { test: a, other: b, split: s } = S;
  const name = (letter, color, t) => el("button", { class: "row", onclick: () => go(`#test/${t.index}`) },
    el("span", { class: "grow" }, el("span", { class: "key", style: `background: var(--${color})` }), ` ${letter}: `, soft(t.id)), mark(t));
  const call = (title, e, ...from) => [heading(title), e ? el("button", { class: "row", onclick: () => go(`#function/${e.to}`), ...near(F[e.to]) },
    el("span", { class: "grow" }, `${label(e.from)} calls ${label(e.to)}`, el("small", {}, place(F[e.to])), from.map(t => t.examples.has(e) ? io(t.examples.get(e)) : null))) : note("Makes no new calls.")];
  const only = (title, ids) => ids.length ? [heading(`${title} (${ids.length})`), ids.slice(0, 100).map(id => link(F[id], fileOf(F[id])))] : null;
  const same = (x, y) => JSON.stringify([x.given, x.result]) === JSON.stringify([y.given, y.result]);
  const differ = !s.a && !s.b ? a.calls.map(([e]) => [a.examples.get(e), b.examples.get(e)]).filter(([x, y]) => x && y && !same(x, y)).slice(0, 6) : [];
  return [el("div", { class: "top" }, back(), el("h2", {}, a.failed && b.status === "passed" ? "Where it leaves a passing test" : "Where two tests split"),
      name("A", "a", a), name("B", "b", b),
      el("div", { class: "actions" }, el("button", { class: "act", onclick: () => { S.picking = a; S.query = ""; go("#"); } }, "Compare with another test"))),
    el("div", { class: "scroll" }, failureNote(a),
      !s.a && !s.b ? [note("Both make the same calls. The difference is in the values."), differ.map(([x, y]) =>
        el("div", { class: "seen" }, el("div", {}, "A ", io(x)), el("div", {}, "B ", io(y))))] : [
        s.last ? call(`Same for the first ${plural(s.n, "new call")}, up to`, s.last, a) : note("They differ from the first call."),
        call("Then A", s.a, a), call("Then B", s.b, b)],
      only("Only A runs", s.onlyA), only("Only B runs", s.onlyB))];
}
function failingView() {
  const failed = T.filter(t => t.failed), many = D.suspects.length > 1, known = new Set(D.suspects.flatMap(([tests]) => tests));
  const rows = tests => [tests.slice(0, 10).map(t => testRow(t)), tests.length > 10 ? note(`and ${tests.length - 10} more`) : null];
  const rest = failed.filter(t => !known.has(t.index));
  return [el("div", { class: "top" }, back(), el("h2", {}, `${plural(failed.length, "test")} failed`),
      el("p", {}, "The brighter a function, the more it runs in failing tests and the less in passing ones.", many ? " Each type of error is looked at by itself." : "")),
    el("div", { class: "scroll" }, D.suspects.map(([numbers, found]) => {
      const tests = numbers.map(n => T[n]), error = tests[0].failure;
      const says = [...new Set(tests.map(t => t.failure ? firstLine(t.failure[1]).slice(0, 160) : ""))].filter(Boolean);
      return el("div", { class: "kind" }, el("h3", { class: "bad" }, `${plural(tests.length, "test")}: ${error ? error[0] : "failed"}`),
        says.slice(0, 2).map(text => note(text)), says.length > 2 ? note(`and ${plural(says.length - 2, "other message")}`) : null,
        found.length ? heading("Most likely to hold the bug") : null,
        found.slice(0, many ? 5 : 8).map(([id, , bad, good, blamed], i) =>
          el("button", { class: "row", onclick: () => go(`#function/${id}`), ...near(F[id]) }, el("span", { class: "num" }, String(i + 1)),
            el("span", { class: "grow" }, soft(F[id].name), el("small", {}, `in ${bad} of ${tests.length} failing, ${plural(good, "passing test")}${blamed ? ", and in the traceback" : ""}`)), el("small", {}, fileOf(F[id])))),
        heading("The tests"), rows(tests));
    }), rest.length ? [heading("With other errors"), rows(rest)] : null)];
}
function diffView() {
  const d = D.diff, some = (title, list, row, most = 20) => list.length ? [heading(title), list.slice(0, most).map(row), list.length > most ? note(`and ${list.length - most} more`) : null] : null;
  const byId = new Map(T.map(t => [t.id, t]));
  return [el("div", { class: "top" }, back(), el("h2", {}, `Since ${d.since}`), el("p", {}, `${plural(d.functions.length, "function")} changed.`,
      d.started.length || d.stopped.length || d.shifts.length || d.results.length ? "" : " No test can tell the difference.")),
    el("div", { class: "scroll" },
      some("No test runs these changes", d.untested, id => link(F[id], fileOf(F[id]))),
      some("Tests with another result", d.results, ([id, was, now]) => el("button", { class: "row", onclick: () => byId.has(id) && go(`#test/${byId.get(id).index}`) }, el("span", { class: "grow" }, soft(id)), el("small", {}, `${was} → ${now}`))),
      some("The same call, going differently", d.shifts, ([was, now, tests]) => el("button", { class: "row", onclick: () => go(`#function/${X[now].f}`), ...near(F[X[now].f]) },
        el("span", { class: "grow" }, el("div", {}, "Before ", io(X[was])), el("div", {}, "After ", io(X[now])), el("small", {}, `in ${tests[0]}${tests.length > 1 ? ` and ${tests.length - 1} more` : ""}`)))),
      some("Calls that now happen", d.started, id => link(F[E[id].to], `from ${label(E[id].from)}`)),
      some("Calls that no longer happen", d.stopped, ([from, to]) => el("div", { class: "row" }, el("span", { class: "grow" }, `${from} called ${to}`))),
      some("Changed code", d.functions, ([how, id, name, where]) => id >= 0 ? link(F[id], how) : el("div", { class: "row" }, el("span", { class: "grow" }, name, el("small", {}, where)), el("small", {}, how)), 40))];
}

// ---- One file, one function ----
function fileView() {
  const functions = [...FILES.get(S.file)].sort((a, b) => a.line - b.line);
  return [el("div", { class: "top" }, back(), el("h2", {}, soft(D.files[S.file])), el("p", {}, ranText(functions))),
    el("div", { class: "scroll" }, functions.map(f => link(f, !f.in.length ? "never ran" : !D.tested ? plural(f.count, "call") : f.tests ? plural(f.tests, "test") : "outside tests")))];
}
function functionView() {
  const f = S.f, file = D.files[f.file];
  const where = D.url ? el("a", { href: `${D.url}${file.split("/").map(encodeURIComponent).join("/")}#L${f.line}`, target: "_blank", rel: "noopener" }, place(f)) : place(f);
  const row = (id, e) => el(id >= 0 ? "button" : "div", { class: "row", onclick: id >= 0 ? () => go(`#function/${id}`) : null, ...(id >= 0 ? near(F[id]) : {}) },
    el("span", { class: "grow" }, label(id), e.via ? el("small", {}, `via ${e.via}`) : null), el("small", {}, plural(e.count, "time")));
  const some = (title, edges, end) => edges.length ? [heading(title), edges.sort((x, y) => y.count - x.count).slice(0, 40).map(e => row(e[end], e)),
    edges.length > 40 ? note(`and ${edges.length - 40} more`) : null] : null;
  // The shortest tests say the most about one function.
  const tests = D.tested ? T.filter(t => t.runs.has(f.id)).sort((a, b) => a.runs.size - b.runs.size) : [];
  const calls = bestExamples(f, 5);
  return [el("div", { class: "top" }, back(), el("h2", {}, soft(f.name)), el("p", {}, where), el("p", {}, reachText(f)), f.doc ? el("p", {}, f.doc) : null),
    el("div", { class: "scroll" }, calls.length ? [heading("What went in and came out"), calls.map(x => el("div", { class: "seen" }, io(x)))] : null,
      codeOf(f), some(f.lazy ? "Started by" : "Called by", f.in, "from"), some("Calls", f.out, "to"),
      tests.length ? [heading(`Tests that reach it (${tests.length.toLocaleString("en")})`), tests.slice(0, 40).map(t => testRow(t)), tests.length > 40 ? note(`and ${tests.length - 40} more`) : null] : null)];
}
// The source, with each name that was really called linking to what it called.
function codeOf(f) {
  const text = D.code[f.file];
  if (text == null || f.kind === "module") return null;
  const lines = text.split("\n").slice(f.line - 1, f.end), indent = lines[0].match(/^\s*/)[0].length;
  return codeBlock(lines.slice(0, 400).map(line => line.slice(Math.min(indent, line.match(/^\s*/)[0].length))),
    new Map(f.out.filter(e => e.to !== f.id).map(e => [F[e.to].last, F[e.to]])), f.line, f.file);
}
function codeBlock(lines, names, first = null, file = null) {
  return el("pre", { tabindex: 0, "aria-label": "Source code", class: first == null ? "plain" : null }, lines.map((line, i) =>
    el("div", { "data-n": first == null ? null : first + i, class: S.bad && S.bad[0] === file && S.bad[1] === first + i ? "hit" : null }, line.split(/([A-Za-z_]\w*)/).map((part, n, all) =>
      names.has(part) && (/^\(/.test(all[n + 1]) || /[.@]$/.test(all[n - 1])) ? el("button", { onclick: () => go(`#function/${names.get(part).id}`), ...near(names.get(part)) }, part) : part))));
}
