// ---- Start ----
load(JSON.parse($("data").textContent));
function drawHeader() {
  document.title = `${D.project} · livemap`;
  $("name").textContent = D.project;
  $("summary").textContent = live.running ? "" : `${ranText(REAL)}${D.tested ? ` in ${plural(T.length, "test")}` : ""}. Recorded from “${D.command.length > 70 ? D.command.slice(0, 69) + "…" : D.command}”.`;
  $("summary").title = D.command;
  $("notes").replaceChildren(...D.notes.map(text => el("p", {}, text)));
  $("replay").hidden = live.running || !D.tested || T.length < 2;
}
drawHeader();
readColors();
matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { readColors(); wake(); });
// Mostly settled before the first picture, unless the project is huge. The rest happens live.
for (const began = performance.now(); heat > (calm.matches ? .01 : .15) && performance.now() - began < 600;) settle();
$("fit").onclick = () => look();
$("closer").onclick = () => zoom(1.4);
$("further").onclick = () => zoom(1 / 1.4);
$("replay").onclick = replay;
new ResizeObserver(() => {
  const turned = W !== stage.clientWidth;  // a phone hiding its address bar only changes the height
  W = stage.clientWidth; H = stage.clientHeight;
  canvas.width = W * devicePixelRatio; canvas.height = H * devicePixelRatio;
  if (turned) look(true); else wake();
}).observe(stage);
addEventListener("keydown", event => {
  if (event.ctrlKey || event.metaKey || event.altKey) return;
  const typing = event.target.matches("input");
  if (event.key === "/" && !typing) {
    if (!$("search")) go("#");
    requestAnimationFrame(() => $("search")?.focus());
  } else if (event.key === "Escape" && (S.view !== "home" || S.picking)) {
    S.query = ""; S.picking = null; go("#");
  } else if (walk && !typing && (event.key === "ArrowRight" || event.key === "ArrowLeft")) {
    stopPlaying(); setStep(S.step + (event.key === "ArrowRight" ? 1 : -1));
  } else return;
  event.preventDefault();
});
addEventListener("hashchange", () => { if (replaying && location.hash.length > 1) stopReplay(); route(); });
route();
if (live.running) follow();
