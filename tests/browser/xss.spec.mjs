// Browser regression tests (C-01 + copy-ID).
// Запуск: node tests/browser/xss.spec.mjs <base-url>
// Поднимается снаружи (pytest-обёртка): реальный amorag-web на тестовой
// коллекции с вредоносным фактом. Проверяем: payload НЕ исполняется (нет
// диалогов/ошибок выполнения), данные видны как текст, копирование ID работает.
import { chromium } from "playwright";

const base = process.argv[2] || "http://127.0.0.1:8999";
const failures = [];
const dialogs = [];

const browser = await chromium.launch();
const context = await browser.newContext();
await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin: base });

// любой alert/confirm/prompt при рендере = исполнившийся payload
context.on("page", (page) => {
  page.on("dialog", async (d) => {
    dialogs.push(`${page.url()} :: ${d.type()} :: ${d.message()}`);
    await d.dismiss();
  });
});

const page = await context.newPage();
const pageErrors = [];
page.on("pageerror", (e) => pageErrors.push(String(e)));

// ── index ──
await page.goto(base + "/", { waitUntil: "networkidle" });
await page.waitForTimeout(400);

// 1. payload не исполнился
if (dialogs.length) failures.push(`dialogs (исполнившийся payload): ${dialogs}`);
if (pageErrors.length) failures.push(`pageerror на index: ${pageErrors[0]}`);

// 2. вредоносный текст виден как ТЕКСТ (нет вставленных img/script узлов)
const injected = await page.evaluate(() => {
  const nodes = document.querySelectorAll("#list img, #list script, .detail img, .detail script");
  return nodes.length;
});
if (injected > 0) failures.push(`payload создал DOM-узлы (img/script): ${injected}`);

// 3. копирование ID из панели: UI стартует в режиме КАРТА — переключить в АРХИВ,
//    где список фактов кликабелен (режимы: КАРТА/АРХИВ/ДРЕВО)
await page.locator("#mCatalog").click();
await page.waitForTimeout(300);
const card = page.locator(".fact").first();
if (await card.count()) {
  await card.click();
  await page.waitForTimeout(300);
  const copyBtn = page.locator(".detail-copy[data-copy]").first();
  if (await copyBtn.count()) {
    // data-copy должен совпадать с полным UUID (36 символов с дефисами)
    const dataCopy = await copyBtn.getAttribute("data-copy");
    const uuidRe = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
    if (!uuidRe.test(dataCopy || "")) failures.push(`data-copy не UUID: ${dataCopy}`);
    await copyBtn.click();
    await page.waitForTimeout(200);
    const clip = await page.evaluate(() => navigator.clipboard.readText().catch(() => null));
    if (clip !== dataCopy) failures.push(`буфер=${clip}, ожидался ${dataCopy}`);
  } else {
    failures.push(".detail-copy[data-copy] не найден в панели (регрессия копирования ID)");
  }
} else {
  failures.push("список фактов пуст — тестовая выдача не отрендерилась");
}

// 4. делегированный чип удаления тега в форме: dataset, а не inline
const chip = await page.evaluate(() => document.querySelector(".draft-tag-x") === null);
// чипа может не быть без открытой формы — это не ошибка; проверяем отсутствие inline onclick c данными
const inlineData = await page.evaluate(() =>
  [...document.querySelectorAll("[onclick]")].filter((el) =>
    /\$\{/.test(el.getAttribute("onclick"))).length);
if (inlineData > 0) failures.push(`inline onclick с интерполяцией: ${inlineData}`);

// ── graph ──
await page.goto(base + "/graph", { waitUntil: "networkidle" });
await page.waitForTimeout(600);
if (pageErrors.length) failures.push(`pageerror на graph: ${pageErrors[pageErrors.length - 1]}`);
if (dialogs.length) failures.push(`dialogs после graph: ${dialogs.length}`);

await browser.close();

if (failures.length) {
  console.error("BROWSER TEST FAIL:");
  for (const f of failures) console.error(" -", f);
  process.exit(1);
}
console.log("BROWSER TEST PASS: payload не исполняется, копирование ID работает");
