// COM-TC-08 보충: 참여자 B의 '내 동행 → 보낸 신청' 화면에서 세 글이 어떻게 보이는지(본 시험 6b는 '내가 쓴 글' 탭만 찍힘)
// 본 시험 결과(com08_result.json)의 계정 B를 그대로 쓴다
import { chromium, devices } from "@playwright/test";
import { readFileSync, writeFileSync } from "node:fs";
const WEB = "http://127.0.0.1:13002", PW = process.env.W128_PW, OUT = process.env.W128_OUT;
const email = process.argv[2];
const browser = await chromium.launch({ executablePath: process.env.W128_CHROME, headless: process.env.W128_HEADED !== "1", slowMo: 250 });
const page = await (await browser.newContext({ ...devices["iPhone 13"], locale: "ko-KR", timezoneId: "Asia/Seoul" })).newPage();
await page.goto(`${WEB}/auth/login`);
await page.fill('input[name="email"]', email);
await page.fill('input[name="password"]', PW);
await page.locator('form button[type="submit"]').click();
await page.waitForURL((u) => !u.pathname.startsWith("/auth/login"), { timeout: 15000 });
await page.goto(`${WEB}/companions?tab=mine`);
await page.waitForLoadState("networkidle");
await page.getByRole("button", { name: "보낸 신청" }).click();
await page.waitForTimeout(1500);
const text = (await page.locator("main").innerText()).replace(/\s+/g, " ");
console.log(`[보충] 보낸 신청 탭: ${text.slice(0, 400)}`);
await page.screenshot({ path: `${OUT}/com08_5_b_sent_tab.jpg`, quality: 60, fullPage: true });
writeFileSync(`${OUT}/com08b_result.json`, JSON.stringify({ step: "sent_tab_text", text: text.slice(0, 600) }, null, 2));
await browser.close();
