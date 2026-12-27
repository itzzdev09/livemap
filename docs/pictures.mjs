// Draws the README's pictures and its short film, from the pages that build.py made.
//
//   node docs/pictures.mjs BROWSER FOLDER    (build.py runs this, with Edge or Chrome)
//
// Pictures go to docs/. The film's frames go to FOLDER, as numbered files and a list of how
// long each was on screen. Needs Node 22 or later.
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const [browser, folder] = process.argv.slice(2);
const docs = fileURLToPath(new URL(".", import.meta.url));
const wanted = JSON.parse(readFileSync(join(folder, "pictures.json"), "utf8"));
const sleep = ms => new Promise(done => setTimeout(done, ms));

const profile = mkdtempSync(join(tmpdir(), "livemap-pictures-"));
// Without the GPU, because its drawing stops while the computer's display is off.
const process_ = spawn(browser, ["--headless=new", "--disable-gpu", "--remote-debugging-port=0",
  "--no-first-run", "--hide-scrollbars", `--user-data-dir=${profile}`, "about:blank"], { stdio: "ignore" });
const port = join(profile, "DevToolsActivePort");
for (let i = 0; i < 100 && !existsSync(port); i++) await sleep(100);
await sleep(200);
const [number] = readFileSync(port, "utf8").split("\n");
const [page] = (await (await fetch(`http://127.0.0.1:${number}/json/list`)).json())
  .filter(t => t.type === "page");
const socket = new WebSocket(page.webSocketDebuggerUrl);
await new Promise(done => socket.addEventListener("open", done));
const waiting = new Map();
let last = 0;
socket.addEventListener("message", event => {
  const { id, result, error } = JSON.parse(event.data);
  if (!waiting.has(id)) return;
  const [good, bad] = waiting.get(id);
  waiting.delete(id);
  error ? bad(new Error(error.message)) : good(result);
});
const send = (method, params = {}) => new Promise((good, bad) => {
  waiting.set(++last, [good, bad]);
  socket.send(JSON.stringify({ id: last, method, params }));
});
const run = async code => {
  const { exceptionDetails, result } = await send("Runtime.evaluate", { expression: code });
  if (exceptionDetails) throw new Error(exceptionDetails.exception?.description);
  return result.value;
};
const shot = async (options = {}) =>
  Buffer.from((await send("Page.captureScreenshot", options)).data, "base64");
const open = async (file, view, width, height, scale) => {
  const metrics = { width, height, deviceScaleFactor: scale, mobile: false };
  await send("Emulation.setDeviceMetricsOverride", metrics);
  await send("Page.navigate", { url: "about:blank" });
  await send("Page.navigate", { url: pathToFileURL(join(docs, "site", file)).href + view });
  for (let i = 0; i < 100; i++) {
    await sleep(100);
    if (await run("document.readyState === 'complete' && !!document.querySelector('#panel > *')")) break;
  }
};

try {
  for (const { name, file, view } of wanted.pictures) {
    await open(file, view, 1280, 760, 1.5);
    await sleep(2500);
    writeFileSync(join(docs, `${name}.webp`), await shot({ format: "webp", quality: 88 }));
    console.log(`${name}.webp`);
  }

  await open("index.html", "", 1080, 620, 1);
  await sleep(1500);
  const frames = [];
  let from = Date.now();
  // Takes frames as fast as they come, for a while or until something is true.
  const film = async (ms, until) => {
    const end = Date.now() + ms;
    while (Date.now() < end && !(until && await run(until))) {
      const picture = await shot();
      const name = `${String(frames.length).padStart(4, "0")}.png`;
      writeFileSync(join(folder, name), picture);
      const now = Date.now();
      frames.push([name, now - from]);
      from = now;
      await sleep(Math.max(0, 100 - (Date.now() - now)));
    }
  };
  await run("document.getElementById('replay').click()");
  await film(6000, "document.getElementById('caption').hidden");
  await run("document.getElementById('replay').click()");
  await film(1000);
  await run("document.getElementById('search').focus()");
  for (const letter of wanted.question) {
    await send("Input.insertText", { text: letter });
    await film(90);
  }
  await film(2200);
  await run(`location.hash = ${JSON.stringify(wanted.path)}`);
  await film(1400);
  for (let step = 1; step <= wanted.steps; step++) {
    await run(`location.hash = ${JSON.stringify(wanted.path)} + "/${step}"`);
    await film(330);
  }
  await film(1800);
  writeFileSync(join(folder, "frames.json"), JSON.stringify(frames));
  console.log(`${frames.length} frames`);
} finally {
  await Promise.race([send("Browser.close").catch(() => {}), sleep(2000)]);
  await sleep(500);
  process_.kill();
  try { rmSync(profile, { recursive: true, force: true, maxRetries: 5 }); } catch {}
}
