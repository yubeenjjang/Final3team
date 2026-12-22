import { chromium } from "@playwright/test";
import { writeFileSync } from "node:fs";
const OUT = process.env.W128_OUT, F1 = "fst_01M835B57450M888RBNEFVRWWA";
const b = await chromium.launch({ executablePath: process.env.W128_CHROME });
const pg = await (await b.newContext({ viewport: { width: 1280, height: 900 }, locale: "ko-KR", timezoneId: "Asia/Seoul" })).newPage();
await pg.goto(`http://127.0.0.1:13002/festivals/${F1}`, { waitUntil: "networkidle", timeout: 60000 }).catch(() => {});
await pg.waitForTimeout(3000);
for (const id of ["live-info-notices", "live-info-crowd"]) {
  const box = pg.locator(`[data-testid="${id}"]`).first();
  await box.scrollIntoViewIfNeeded().catch(() => {});
  await box.screenshot({ path: `${OUT}/${id}.png` }).catch(() => {});
  const t = await box.innerText().catch(() => ""); writeFileSync(`${OUT}/${id}.txt`, t);
  const links = await box.locator("a").evaluateAll((as) => as.map((a) => [a.textContent.trim(), a.getAttribute("href"), a.getAttribute("target"), a.getAttribute("rel")])).catch(() => []);
  console.log(`== ${id}\n${t}\n링크: ${JSON.stringify(links)}`);
}
await b.close();
