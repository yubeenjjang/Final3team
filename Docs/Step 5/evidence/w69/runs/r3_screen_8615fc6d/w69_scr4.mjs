// W69 화면 4차(관리자): 운영 화면·사건·API 상태·시뮬레이션 화면 탐색
import { chromium } from "@playwright/test";
import { writeFileSync } from "node:fs";
const WEB = "http://127.0.0.1:13002", OUT = process.env.W128_OUT, PW = process.env.W128_PW, email = process.argv[2];
const b = await chromium.launch({ executablePath: process.env.W128_CHROME });
const ctx = await b.newContext({ viewport: { width: 1400, height: 950 }, locale: "ko-KR", timezoneId: "Asia/Seoul" });
const pg = await ctx.newPage();
const api = []; pg.on("response", async (r) => { const u = r.url(); if (!/\/api\/v1\/(admin|operations|healing|incidents)/.test(u)) return; let body = null; try { body = await r.json(); } catch {} api.push({ url: u.replace(/^.*\/api\/v1/, ""), status: r.status(), body }); });
await pg.goto(`${WEB}/admin/login`);
await pg.getByLabel("관리자 이메일").fill(email);
await pg.locator('input[name="password"]').fill(PW);
await pg.getByRole("button", { name: "관리자 콘솔 로그인" }).click();
await pg.waitForTimeout(2500);
for (const [k, p] of [["ops", "/admin/operations"], ["incidents", "/admin/operations/incidents"], ["api_status", "/admin/operations/api-status"], ["simulation", "/admin/operations/simulation"]]) {
  await pg.goto(WEB + p, { waitUntil: "networkidle" }).catch(() => {}); await pg.waitForTimeout(2500);
  const t = await pg.locator("body").innerText();
  await pg.screenshot({ path: `${OUT}/W69_ADMIN_${k}.png`, fullPage: true });
  writeFileSync(`${OUT}/W69_ADMIN_${k}.txt`, t);
  const btns = await pg.$$eval("button", (bs) => bs.map((x) => x.innerText.trim()).filter(Boolean));
  console.log(k, pg.url(), t.length, "자 / 버튼:", JSON.stringify(btns.slice(0, 40)));
}
writeFileSync(`${OUT}/W69_ADMIN_api.json`, JSON.stringify(api, null, 1));
await b.close();
