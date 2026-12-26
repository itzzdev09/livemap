// ---- The web growing while the tests run (only in the page that `livemap run --live` opens) ----
live.running = true;
async function follow() {
  const edges = [], counts = { passed: 0, failed: 0, other: 0 };
  let next = 0, crossing = 0, arranged = 0;
  $("caption").hidden = false; $("caption").textContent = "Waiting for the first test";
  for (;;) {
    let news;
    try {
      const answer = await fetch(`events?from=${next}`);
      if (!answer.ok) throw answer;
      news = await answer.json();
    } catch {
      $("caption").textContent = "livemap has stopped.";
      live.running = false;
      return;
    }
    next = news.next;
    const lit = [];
    for (const { edges: added, test, status, calls } of news.events) {
      for (const [from, to, via] of added) {
        const known = to < 0 ? null : F[to].in.find(e => e.from === from), e = to < 0 ? null : known || addCall(from, to, 0, via);
        edges.push(e);
        if (!e || known) continue;
        const w = addWire(e);
        if (w) { size(w.a); if (w.a.g !== w.b.g) crossing++; }
        if (DOTS.has(to)) size(DOTS.get(to));
        heat = Math.max(heat, .12);
      }
      for (const n of calls) if (edges[n]) { edges[n].count++; F[edges[n].to].count++; lit.push(edges[n]); }
      if (test == null) continue;
      counts[status === "passed" ? "passed" : status === "failed" || status === "error" ? "failed" : "other"]++;
      const total = counts.passed + counts.failed + counts.other;
      $("caption").textContent = `${plural(total, "test")}${counts.failed ? `, ${counts.failed} failed` : ""} · ${title({ id: test, status })}`;
    }
    if (lit.length) flash(lit);
    // Files that turn out to belong together move closer, now and then.
    if (crossing > arranged * 1.3 + 4) { arranged = crossing; pullTogether(60, true); heat = Math.max(heat, .3); if (S.view === "home") look(); }
    $("summary").textContent = `${ranText(REAL)} so far.`;
    if (news.done) break;
  }
  const answer = await fetch("map");
  live.running = false;
  $("caption").hidden = true;
  if (answer.ok) { load(await answer.json()); heat = .6; }
  else $("notes").replaceChildren(el("p", {}, await answer.text()));
  drawHeader(); route();
}
