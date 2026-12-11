/* Recapture survey controls missing a target-specific history. Requires Playwright and Chrome.
   SURVEY_PYTHON selects a Python interpreter with evaluation/requirements.txt installed.
   To reproduce survey question 4, start the version recorded in the source dataset:
   docker run -d --rm --name survey-dpaste-recapture -p 127.0.0.1:18749:8000 darrenofficial/dpaste@sha256:c25efa543b0759ad261164a399589a454d65ca9f5972e6a25ad0c2fe7fee0486
   node experiments/judge-selection/recapture.cjs 4
   docker stop survey-dpaste-recapture */
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require("playwright");
const { spawnSync } = require("node:child_process");

const cases = [
  [4, "dpaste", "Slim", "http://127.0.0.1:18749/"],
  [31, "Vega Editor", "Run", "https://vega.github.io/editor/#/examples/vega-lite/bar"],
  [32, "miniPaint", "Borders", "https://viliusle.github.io/miniPaint/"],
  [33, "TableConvert", "Capitalize", "https://tableconvert.com/csv-to-markdown"],
  [34, "PvPoke", "Train", "https://pvpoke.com/battle/"],
  [35, "LunaPic", "Flag Maker", "https://www2.lunapic.com/editor/"],
  [36, "Musicca", "Strings", "https://www.musicca.com/drum-machine"],
];

async function prepare(page, id) {
  if (id === 4) {
    await page.getByRole("textbox", { name: "Content", exact: true }).fill("Example");
    await page.locator("select[name=lexer]").selectOption({label: "Python"});
    await page.getByRole("button", {name: "Paste Snippet"}).click();
  } else if (id === 31) {
    await page.locator(".view-lines .view-line").first().waitFor();
    const modes = page.locator(".auto-run-wrapper input");
    await modes.focus();
    await modes.press("ArrowDown");
    const manual = page.getByRole("option", {name: /manual|disable|off/i});
    if (!(await manual.isVisible())) {
      await modes.press("Escape");
      await page.locator(".auto-run__dropdown-indicator").click();
    }
    await manual.click();
    await page.getByText("Manual", {exact: true}).waitFor();
    await page.locator(".view-lines .view-line").first().waitFor();
    // Leave a pending, valid specification for Run, with a visible chart title.
    const editor = page.locator(".monaco-editor").first();
    await editor.click();
    await page.keyboard.press("Control+Home");
    await page.keyboard.press("ArrowRight");
    await page.keyboard.insertText('"title":"Monthly sales",');
  } else if (id === 32) {
    const canvas = page.locator("#canvas_minipaint");
    const box = await canvas.boundingBox();
    await page.mouse.move(box.x + 40, box.y + 45);
    await page.mouse.down();
    await page.mouse.move(box.x + 110, box.y + 95, {steps: 10});
    await page.mouse.up();
    await page.getByText("Effects", {exact: true}).click();
  } else if (id === 33) {
    await page.getByRole("link", {name: "DataGridXL"}).waitFor();
    await page.getByPlaceholder(/Paste your CSV data/).fill("item,color\napple,green\npeach,red");
    await page.waitForFunction(() => [...document.querySelectorAll("textarea")].some(t => t.value.includes("|") && t.value.includes("apple")));
  } else if (id === 35) {
    await page.getByText("Draw", {exact: true}).first().hover();
  }
}

function difference(after, before) {
  const counts = new Map();
  for (const value of after) counts.set(value, (counts.get(value) || 0) + 1);
  for (const value of before) counts.set(value, (counts.get(value) || 0) - 1);
  return Object.fromEntries([...counts].filter(([, count]) => count > 0));
}

async function capture(browser, screen, [id, site, source, url]) {
  const page = await browser.newPage({locale: "en-US", viewport: {width: 1440, height: 960}});
  page.setDefaultTimeout(14000);
  try {
    const res = await page.goto(url, {waitUntil: "domcontentloaded", timeout: 60000});
    if (!res.ok()) throw new Error("HTTP " + res.status());
    await prepare(page, id);
    const target = page.getByText(source, {exact: true});
    await target.waitFor({state: "visible"});
    await page.waitForTimeout(900);
    async function snapshot() {
      const shot = await page.evaluate(screen, source);
      if (id === 31) {
        const labels = await page.locator(".vega-embed svg text, .chart svg text, svg.marks text").allTextContents();
        shot.facts.push(...labels.filter(Boolean).map(t => "chart | svg text | " + t));
      }
      return shot;
    }
    const before = await snapshot();
    if (before.matches.length !== 1) throw new Error("Ambiguous or absent visible target");
    const match = before.matches[0];
    const marked = await target.evaluate((el, source) => {
      const root = document.documentElement.cloneNode(true);
      const indices = [];
      for (let n = el; n !== document.documentElement; n = n.parentElement)
        indices.unshift([...n.parentElement.children].indexOf(n));
      const copy = indices.reduce((n, i) => n.children[i], root);
      const walker = document.createTreeWalker(copy, NodeFilter.SHOW_TEXT);
      const hits = [];
      while (walker.nextNode()) if (walker.currentNode.textContent.trim() === source) hits.push(walker.currentNode);
      if (hits.length !== 1) throw new Error("Cannot bind source text node");
      hits[0].textContent = "SURVEY_TARGET_LITERAL";
      return root.outerHTML;
    }, source);
    const converted = spawnSync(process.env.SURVEY_PYTHON || "python", [
      path.join(__dirname, "capture_fragment.py"), source
    ], {input: marked, encoding: "utf8", env: {...process.env, PYTHONIOENCODING: "utf-8"}});
    if (converted.status !== 0) throw new Error(converted.stderr || "Set SURVEY_PYTHON to a Python with beautifulsoup4");
    await target.click();
    await page.waitForTimeout(1300);
    await page.waitForLoadState("networkidle", {timeout: 3000}).catch(() => {});
    const after = await snapshot();
    if (id === 31 && (before.facts.includes("chart | svg text | Monthly sales") ||
        !after.facts.includes("chart | svg text | Monthly sales"))) throw new Error("Run did not apply pending chart title");
    if (id === 32 && (after.html.includes("Layer is empty") || !after.html.includes("Borders"))) throw new Error("Expected Borders settings on a populated layer");
    if (id === 33 && !after.html.includes("Apple")) throw new Error("Capitalize did not update the loaded grid");
    const added = difference(after.facts, before.facts);
    const removed = difference(before.facts, after.facts);
    const scoped = facts => Object.fromEntries(Object.entries(facts).filter(([key]) => key.startsWith(match.scope + " | ")));
    const changes = {added, removed, within_scope: {added: scoped(added), removed: scoped(removed)},
      url_before: before.url, url_after: after.url};
    const changed = before.url !== after.url || Object.keys(added).length > 0 || Object.keys(removed).length > 0;
    const meta = s => ({url: s.url, title: s.title});
    const history = {target: {site, source, url}, captured_at: new Date().toISOString(), browser: browser.version(),
      status: changed ? "observed_change" : "no_visible_change", location: {...match, snapshot: "s0"},
      snapshots: {s0: meta(before), s1: meta(after)},
      steps: [{before: "s0", action: {type: "click", element_id: match.element_id}, after: "s1", changes}]};
    const dir = path.join(__dirname, "captures", String(id));
    await fs.mkdir(path.join(dir, "snapshots"), {recursive: true});
    await fs.writeFile(path.join(dir, "snapshots", "s0.fragment.html"), converted.stdout);
    for (const [name, view] of [["s0", before.html], ["s1", after.html]])
      await fs.writeFile(path.join(dir, "snapshots", name + ".view.html"), view);
    await fs.writeFile(path.join(dir, "history.json"), JSON.stringify(history, null, 2) + "\n");
    console.log(id, source, history.status, before.url, after.url);
  } finally { await page.close(); }
}

(async () => {
  const script = await fs.readFile(path.join(__dirname, "../../graph_agent/screen.js"), "utf8");
  const screen = Function("return (\n" + script + "\n)")();
  const browser = await chromium.launch({channel: "chrome"});
  try {
    const ids = process.argv.slice(2).map(Number);
    for (const job of cases.filter(([id]) => !ids.length || ids.includes(id))) {
      try { await capture(browser, screen, job); }
      catch (err) { console.error(job[0], err.message); process.exitCode = 1; }
    }
  } finally { await browser.close(); }
})().catch(err => { console.error(err.message); process.exitCode = 1; });

