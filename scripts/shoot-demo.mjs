#!/usr/bin/env node
// Изображения для README (docs/media/): скриншоты интерфейсов на демо-архиве,
// кадры бота Telegram, эмблема и социальная карточка.
//
// Что делает: поднимает веб-интерфейс на свободном порту с демо-коллекцией
// (по умолчанию amorag-demo), наполняет её из demo/amorag-demo.jsonl, снимает
// состояния интерфейса и складывает PNG в каталог назначения, после чего удаляет
// демо-коллекцию. Рабочая коллекция не затрагивается.
//
// Нужны: окружение проекта (пакет amorag установлен; интерпретатор — через AMORAG_PYTHON,
// по умолчанию python3), запущенные Qdrant и Ollama, Node 18+ и Playwright
// (`npm install --no-save playwright && npx playwright install chromium`).
//
//   node scripts/shoot-demo.mjs                   # снять всё в docs/media/
//   node scripts/shoot-demo.mjs --out /tmp/shots  # другой каталог
//   node scripts/shoot-demo.mjs --base http://127.0.0.1:6481   # уже поднятый интерфейс (коллекция не наполняется)
//   node scripts/shoot-demo.mjs --keep            # не удалять демо-коллекцию
//   node scripts/shoot-demo.mjs --only web-map,telegram   # подмножество
//
// Скриншоты снимаются в масштабе 1:1 при рендере 2:1 — текст остаётся чётким,
// файлы не растут. Состояние интерфейса задаётся через localStorage и собственные
// функции страницы, поэтому кадры одинаковы от прогона к прогону. Кадры бота —
// настоящие документы бота на демо-записях (demo/telegram_docs.py), показанные
// в рамке мессенджера (demo/telegram-frame.html).

import { chromium } from "playwright";
import { spawn } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import path from "node:path";
import { fileURLToPath } from "node:url";

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const DEMO_FILE = path.join(REPO, "demo", "amorag-demo.jsonl");
const PY = process.env.AMORAG_PYTHON || "python3";

function parseArgs(argv) {
  const out = { out: path.join(REPO, "docs", "media"), base: "", collection: "amorag-demo", keep: false, only: null };
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === "--out") out.out = path.resolve(argv[++i]);
    else if (a === "--base") out.base = argv[++i].replace(/\/$/, "");
    else if (a === "--collection") out.collection = argv[++i];
    else if (a === "--keep") out.keep = true;
    else if (a === "--only") out.only = new Set(argv[++i].split(",").map(s => s.trim()).filter(Boolean));
    else { console.error(`неизвестный аргумент: ${a}`); process.exit(2); }
  }
  return out;
}

const freePort = () => new Promise((ok, err) => {
  const s = createServer();
  s.once("error", err);
  s.listen(0, "127.0.0.1", () => { const { port } = s.address(); s.close(() => ok(port)); });
});

// Команда Python в окружении проекта с демо-коллекцией: PYTHONPATH чист, чтобы не подхватить чужие пакеты.
function run(args, collection) {
  return new Promise((ok, fail) => {
    const p = spawn(PY, args, {
      cwd: REPO,
      env: { ...process.env, PYTHONPATH: "", AMORAG_COLLECTION: collection },
      stdio: ["ignore", "pipe", "pipe"],
    });
    let out = "";
    p.stdout.on("data", d => { out += d; });
    p.stderr.on("data", d => { out += d; });
    p.on("close", code => (code === 0 ? ok(out) : fail(new Error(`${PY} ${args.join(" ")} завершился с кодом ${code}:\n${out}`))));
  });
}

async function startServer(collection) {
  const port = await freePort();
  const env = { PYTHONPATH: "", AMORAG_COLLECTION: collection, AMORAG_AGENT: "demo",
    AMORAG_WEB_PORT: String(port), AMORAG_WEB_HOST: "127.0.0.1", AMORAG_WEB_WRITABLE: "1" };
  const proc = spawn(PY, ["-m", "amorag.web.app"], { cwd: REPO, env: { ...process.env, ...env }, stdio: ["ignore", "pipe", "pipe"] });
  let log = "";
  proc.stdout.on("data", d => { log += d; });
  proc.stderr.on("data", d => { log += d; });
  const base = `http://127.0.0.1:${port}`;
  for (let i = 0; i < 60; i++) {
    if (proc.exitCode !== null) throw new Error(`веб-интерфейс не стартовал:\n${log}`);
    try { await fetch(`${base}/api/meta`); return { proc, base }; } catch { /* ждём */ }
    await new Promise(r => setTimeout(r, 500));
  }
  proc.kill();
  throw new Error(`веб-интерфейс не ответил за 30 секунд:\n${log}`);
}

const dropCollection = collection => run(
  ["-c", "import sys; from amorag.store import QdrantStore; QdrantStore(collection=sys.argv[1]).delete_collection()",
    collection], collection);

// ── приёмы съёмки ──────────────────────────────────────────────────────────
const DESKTOP = { width: 1600, height: 1000 };
const SET_PREFS = theme => {
  localStorage.setItem("amorag.theme", theme);
  localStorage.setItem("amorag.lang", "ru");
  localStorage.setItem("amorag.ui", "galaxy");
};

// страница главного интерфейса с заданной темой; окно 2:1, снимок 1:1
async function galaxyPage(browser, url, viewport, theme = "dark",
                          ready = () => document.querySelectorAll("#tagList .tag").length > 0) {
  const page = await browser.newPage({ viewport, deviceScaleFactor: 2 });
  await page.addInitScript(SET_PREFS, theme);
  await page.goto(url);
  await page.waitForFunction(ready, null, { timeout: 30000 });
  await page.waitForTimeout(1200);   // доигрывают анимации появления
  return page;
}

async function shoot(page, file) {
  await page.mouse.move(2, 2);       // курсор вне содержимого: без всплывающих подсказок
  await page.waitForTimeout(400);
  await page.screenshot({ path: file, scale: "css" });
  console.log("  ", path.relative(REPO, file));
}

// звезда правее и ниже остальных: линия-указатель от неё к свитку остаётся короткой
const OPEN_STAR = k => `(() => { setMode("orbit");
  const n = NODES.filter(n => !n.superseded).sort((a, b) => (b.ux + .3 * b.uy) - (a.ux + .3 * a.uy))[${k}];
  openById(n.id); return n.preview; })()`;
const OPEN_TEXT = starts => `(() => { setMode("catalog");
  openById(NODES.find(n => !n.superseded && n.preview.startsWith(${JSON.stringify(starts)})).id); })()`;

const SHOTS = {
  async "web-map"(c, out) {
    const page = await galaxyPage(c.browser, c.base, DESKTOP);
    await page.evaluate(OPEN_STAR(0));
    await page.waitForTimeout(900);
    await shoot(page, out("web-map"));
    await page.close();
  },
  async "web-archive"(c, out) {
    const page = await galaxyPage(c.browser, c.base, DESKTOP);
    await page.evaluate(`(() => { setMode("catalog"); page = 0;
      const first = document.querySelector("#list .fact"); if (first) first.click(); })()`);
    await page.waitForTimeout(900);
    await shoot(page, out("web-archive"));
    await page.close();
  },
  async "web-tree"(c, out) {
    const page = await galaxyPage(c.browser, c.base, DESKTOP);
    await page.evaluate(`(() => { setMode("tree");   // режим «ДРЕВО», открыта та же запись, что в архиве
      openById(NODES.find(n => !n.superseded && n.preview.startsWith("Сборка 0.7")).id); })()`);
    await page.waitForTimeout(900);
    await shoot(page, out("web-tree"));
    await page.close();
  },
  async "web-graph"(c, out) {
    const page = await galaxyPage(c.browser, `${c.base}/graph`, DESKTOP, "dark",
      () => document.querySelector("#segView [data-v='tags']") && document.querySelectorAll("canvas").length > 0);
    await page.evaluate(() => document.querySelector("#segView [data-v='tags']").click());   // роды записей пузырями
    await page.waitForTimeout(1200);
    await shoot(page, out("web-graph"));
    await page.close();
  },
  async "web-map-paper"(c, out) {
    const page = await galaxyPage(c.browser, c.base, DESKTOP, "paper");
    await page.evaluate(OPEN_STAR(1));
    await page.waitForTimeout(900);
    await shoot(page, out("web-map-paper"));
    await page.close();
  },
  async "web-mobile"(c, out) {
    const page = await galaxyPage(c.browser, c.base, { width: 390, height: 844 }, "dark");
    await page.evaluate(OPEN_TEXT("Сборка 0.7"));
    await page.waitForTimeout(900);
    await shoot(page, out("web-mobile"));
    await page.close();
  },
  async "telegram"(c, out) {
    const screens = JSON.parse(await run([path.join(REPO, "demo", "telegram_docs.py")], c.collection));
    const page = await c.browser.newPage({ viewport: { width: 900, height: 900 }, deviceScaleFactor: 2 });
    for (const [name, ids] of [["telegram-main", ["menu", "facts"]], ["telegram-search", ["search", "detail"]]]) {
      await page.goto("file://" + path.join(REPO, "demo", "telegram-frame.html"));
      await page.evaluate(list => window.showScreens(list), screens.filter(s => ids.includes(s.id)));
      await page.waitForFunction(() => [...document.images].every(i => i.complete));
      await page.waitForTimeout(300);
      await page.locator("#stage").screenshot({ path: out(name), scale: "css", omitBackground: true });
      console.log("  ", path.relative(REPO, out(name)));
    }
    await page.close();
  },
  async "brand"(c, out) {
    const page = await c.browser.newPage({ viewport: { width: 1280, height: 640 }, deviceScaleFactor: 2 });
    await page.goto("file://" + path.join(REPO, "demo", "social-card.html"));
    await page.waitForFunction(() => [...document.images].every(i => i.complete));
    await page.waitForTimeout(300);
    await page.screenshot({ path: out("social-preview"), scale: "css" });
    const emblem = readFileSync(path.join(REPO, "src", "amorag", "web", "static", "logo.png")).toString("base64");
    writeFileSync(out("logo"), Buffer.from(await page.evaluate(src => window.emblemPng(src), `data:image/png;base64,${emblem}`), "base64"));
    console.log("  ", path.relative(REPO, out("social-preview")), "|", path.relative(REPO, out("logo")));
    await page.close();
  },
};

async function main() {
  const args = parseArgs(process.argv.slice(2));
  let server = null;
  let base = args.base;
  if (!base) {
    const seeded = await run(["-m", "amorag", "import", DEMO_FILE, "--collection", args.collection], args.collection);
    console.log(seeded.trim().split("\n").at(-1));
    server = await startServer(args.collection);
    base = server.base;
  }
  const meta = await (await fetch(`${base}/api/meta`)).json();
  console.log("интерфейс:", base, "| демо-фактов:", meta.counts.all, "| коллекция:", meta.collection);
  mkdirSync(args.out, { recursive: true });
  const out = name => path.join(args.out, `${name}.png`);
  const browser = await chromium.launch();
  try {
    for (const [name, fn] of Object.entries(SHOTS)) {
      if (args.only && !args.only.has(name)) continue;
      await fn({ browser, base, collection: args.collection }, out);
    }
  } finally {
    await browser.close();
    if (server) server.proc.kill();
    if (server && !args.keep) await dropCollection(args.collection).catch(e => console.error("демо-коллекция не удалена:", e.message));
  }
}

main().catch(e => { console.error(e.message); process.exit(1); });
