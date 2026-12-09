// Browser regression (защитные заголовки ответа).
// Запуск: node tests/browser/csp.spec.mjs <base-url>
// Поднимается снаружи (pytest-обёртка): настоящий amorag-web на тестовой
// коллекции. В настоящем Chromium проверяем: CSP приходит с ответом страницы;
// обычная работа страниц её не нарушает; внешние ресурсы блокируются;
// встроенные /docs, /redoc, /openapi.json закрыты.
import { chromium } from "playwright";

const base = process.argv[2] || "http://127.0.0.1:8999";
const failures = [];

const browser = await chromium.launch();
const context = await browser.newContext();

// Счётчик нарушений ставится до скриптов страницы.
await context.addInitScript(() => {
  window.__csp = [];
  document.addEventListener("securitypolicyviolation", (e) => {
    window.__csp.push(`${e.effectiveDirective} ${e.blockedURI}`);
  });
});

const page = await context.newPage();
const pageErrors = [];
page.on("pageerror", (e) => pageErrors.push(String(e)));

async function open(path) {
  const response = await page.goto(base + path, { waitUntil: "networkidle" });
  await page.waitForTimeout(500);
  const headers = await response.headers();
  const csp = headers["content-security-policy"] || "";
  if (!/default-src 'self'/.test(csp)) failures.push(`${path}: ответ без CSP (${csp || "нет заголовка"})`);
  if (headers["x-content-type-options"] !== "nosniff") failures.push(`${path}: нет X-Content-Type-Options`);
  if (headers["x-frame-options"] !== "SAMEORIGIN") failures.push(`${path}: X-Frame-Options=${headers["x-frame-options"]}`);
}

async function violationsEmpty(label) {
  const got = await page.evaluate(() => window.__csp.slice());
  if (got.length) failures.push(`${label}: CSP блокирует ресурс страницы — ${got.slice(0, 5).join(" | ")}`);
}

// ── index: режим АРХИВ, выбор факта ──
await open("/");
const catalog = page.locator("#mCatalog");
if (await catalog.count()) await catalog.click();
await page.waitForTimeout(400);
const cards = await page.locator(".fact").count();
if (!cards) failures.push("index: список фактов пуст");
if (cards) {
  await page.locator(".fact").first().click();
  await page.waitForTimeout(300);
  if (!(await page.locator(".detail-copy[data-copy]").count())) {
    failures.push("index: панель факта не открылась (.detail-copy нет)");
  }
}
await violationsEmpty("index");

// ── classic: список и выбор факта ──
await open("/classic");
const classicCards = await page.locator(".fact").count();
if (!classicCards) failures.push("classic: список фактов пуст");
if (classicCards) {
  await page.locator(".fact").first().click();
  await page.waitForTimeout(300);
  if (!(await page.locator(".detail").count())) failures.push("classic: панель факта не открылась");
}
await violationsEmpty("classic");

// ── graph: данные графа загружены ──
const graphResponses = [];
page.on("response", (r) => {
  if (r.url().includes("/api/graph")) graphResponses.push(r.status());
});
await open("/graph");
await page.waitForTimeout(600);
if (!graphResponses.includes(200)) failures.push(`graph: /api/graph — ${graphResponses.join(",") || "нет запроса"}`);
await violationsEmpty("graph");

if (pageErrors.length) failures.push(`ошибки выполнения на страницах: ${pageErrors[0]}`);

// ── внешние ресурсы блокируются политикой ──
const probe = await page.evaluate(async () => {
  const image = new Promise((resolve) => {
    const img = new Image();
    img.onload = img.onerror = () => resolve();
    setTimeout(resolve, 3000);
    img.src = "https://csp-probe.invalid/pixel.png";
  });
  let fetchResult = "выполнен";
  try {
    await fetch("https://csp-probe.invalid/data", { mode: "no-cors" });
  } catch {
    fetchResult = "отклонён";
  }
  await image;
  await new Promise((resolve) => setTimeout(resolve, 300));
  return { fetchResult, violations: window.__csp.slice() };
});
// Нарушение задаётся директивой и полным адресом заблокированного ресурса.
const blocked = probe.violations.join("\n");
if (!/^img-src https:\/\/csp-probe\.invalid\//m.test(blocked)) failures.push(`внешнее изображение не заблокировано: ${blocked || "нарушений нет"}`);
if (!/^connect-src https:\/\/csp-probe\.invalid\//m.test(blocked)) failures.push(`внешний запрос не заблокирован: ${blocked || "нарушений нет"}`);
const allowed = /^(img|connect)-src https:\/\/csp-probe\.invalid\//;
const extra = probe.violations.filter((v) => !allowed.test(v));
if (extra.length) failures.push(`посторонние нарушения: ${extra.join(" | ")}`);

// ── встроенные страницы документации закрыты ──
for (const path of ["/docs", "/redoc", "/openapi.json"]) {
  const status = (await context.request.get(base + path)).status();
  if (status !== 404) failures.push(`${path}: ожидался 404, получен ${status}`);
}

await browser.close();

if (failures.length) {
  console.error("CSP TEST FAIL:");
  for (const f of failures) console.error(" -", f);
  process.exit(1);
}
console.log("CSP TEST PASS: заголовки на месте, страницы работают, внешние ресурсы блокируются");
