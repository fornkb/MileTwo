/* One picture of one page, taken with the Chrome of this machine.
   node e2e/shot.mjs <url> <file.png> [width] [height] [full]
   It fails when the page logs an error or asks another server for something. */

import { chromium } from "@playwright/test";

const [url, file, width = "1440", height = "900", full] = process.argv.slice(2);
if (!url || !file) throw new Error("usage: shot.mjs <url> <file.png> [width] [height] [full]");
const browser = await chromium.launch({ channel: "chrome" });
const page = await browser.newPage({
  viewport: { width: Number(width), height: Number(height) },
  deviceScaleFactor: Number(width) < 600 ? 2 : 1,
});
const problems = [];
page.on("console", (line) => line.type() === "error" && problems.push(line.text()));
page.on("pageerror", (error) => problems.push(String(error)));
page.on("request", (request) => {
  const to = new URL(request.url());
  if (to.protocol.startsWith("http") && to.host !== new URL(url).host) problems.push(to.href);
});
await page.goto(url, { waitUntil: "networkidle" }).catch(() => page.waitForTimeout(500));
await page.evaluate(() => document.fonts.ready);
await page.waitForTimeout(900);
await page.screenshot({ path: file, fullPage: full === "full" });
await browser.close();
for (const problem of problems) console.error("PROBLEM", problem);
process.exitCode = problems.length ? 1 : 0;
