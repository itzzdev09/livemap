// ---- Questions, answered by the same rules as paths.py and search.py ----
function steps(test) {
  const seen = new Map(), top = [];
  for (const [e, count] of test.calls) {
    const known = seen.get(e.to);
    if (known) { known.count += count; continue; }
    const step = { f: F[e.to], n: seen.size + 1, count, via: e.via, from: e.from, x: test.examples.get(e), below: [] };
    seen.set(e.to, step);
    const above = e.from !== e.to && seen.get(e.from);
    (above ? above.below : top).push(step);
  }
  return { top, list: [...seen.values()], of: seen };
}
function closestPassing(test) {
  const mine = new Set(test.calls.map(([e]) => e)), folder = testFile(test);
  let best = null, bestScore = 1e-5;
  for (const other of T) {
    if (other.status !== "passed" || other === test || !other.calls.length) continue;
    let both = 0;
    for (const [e] of other.calls) if (mine.has(e)) both++;
    const score = both / (mine.size + other.calls.length - both) + (testFile(other) === folder ? 1e-6 : 0);
    if (score > bestScore) { best = other; bestScore = score; }
  }
  return best;
}
function split(a, b) {
  let n = 0;
  while (n < a.calls.length && n < b.calls.length && a.calls[n][0] === b.calls[n][0]) n++;
  return { n, last: n ? a.calls[n - 1][0] : null, a: a.calls[n]?.[0], b: b.calls[n]?.[0],
    onlyA: [...a.runs].filter(f => !b.runs.has(f)), onlyB: [...b.runs].filter(f => !a.runs.has(f)) };
}

function words(text) {
  const skip = words.skip ??= new Set(D.search.skip);
  return (text.match(/[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+/g) || []).map(w => w.toLowerCase())
    .filter(w => w.length > 1 && !skip.has(w)).map(stem);
}
function stem(word) {
  if (word.length > 3 && word.endsWith("s") && !word.endsWith("ss")) word = word.slice(0, -1);
  for (const ending of ["ing", "ed"]) {
    if (!word.endsWith(ending) || word.length - ending.length < 3) continue;
    word = word.slice(0, -ending.length);
    if (word.at(-1) === word.at(-2) && !"sl".includes(word.at(-1))) word = word.slice(0, -1);
    break;
  }
  return word.length > 3 && word.endsWith("e") ? word.slice(0, -1) : word;
}
function wordIndex(texts) {
  const having = new Map(), counts = texts.map(list => {
    const count = new Map();
    for (const w of list) count.set(w, (count.get(w) || 0) + 1);
    for (const w of count.keys()) having.set(w, (having.get(w) || 0) + 1);
    return count;
  });
  const average = texts.reduce((sum, t) => sum + t.length, 0) / Math.max(1, texts.length) || 1;
  return query => {
    const total = new Float64Array(texts.length);
    for (const word of new Set(query)) {
      const n = having.get(word);
      if (!n) continue;
      const rare = Math.log(1 + (texts.length - n + .5) / (n + .5));
      counts.forEach((count, i) => {
        const times = count.get(word);
        if (times) total[i] += rare * times * 2.2 / (times + .3 + .9 * texts[i].length / average);
      });
    }
    return total;
  };
}
let indexes = null;  // made at the first search, forgotten when the map changes
function search(text) {
  if (indexes?.of !== D) {
    const lines = new Map(), times = (list, n) => Array(n).fill(list).flat();
    const body = f => {
      if (D.code[f.file] == null) return f.doc;
      if (!lines.has(f.file)) lines.set(f.file, D.code[f.file].split("\n"));
      return lines.get(f.file).slice(f.line - 1, f.end).join("\n");
    };
    indexes = { of: D,
      code: wordIndex(REAL.map(f => {
        const full = D.functions[f.id][1], cut = full.lastIndexOf(".");
        return [...times(words(full.slice(cut + 1)), 8), ...times(words(full.slice(0, Math.max(0, cut))), 4),
          ...times(words(D.files[f.file]), 2), ...words(body(f))];
      })),
      tests: wordIndex(T.map(t => words(t.id))) };
  }
  const query = words(text), toOne = list => { const most = list.reduce((a, b) => Math.max(a, b), 0) || 1; return list.map(x => x / most); };
  const code = toOne([...indexes.code(query)]), matching = indexes.tests(query), seen = new Map(), led = new Map();
  T.filter(t => matching[t.index]).sort((a, b) => matching[b.index] - matching[a.index] || a.index - b.index)
    .slice(0, D.search.tests).forEach(t => t.runs.forEach(f => {
      seen.set(f, (seen.get(f) || 0) + matching[t.index] / Math.sqrt(F[f].tests + 3));
      if (!led.has(f)) led.set(f, t);
    }));
  const ran = toOne(REAL.map(f => seen.get(f.id) || 0));
  return REAL.map((f, i) => ({ f, score: code[i] + D.search.ran * ran[i], test: led.get(f.id) }))
    .filter(hit => hit.score).sort((a, b) => b.score - a.score || a.f.id - b.f.id);
}
