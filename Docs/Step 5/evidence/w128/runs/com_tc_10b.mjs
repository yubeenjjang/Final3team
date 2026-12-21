// COM-TC-10 보충: 운영자(operator)는 관리자 화면에서 막혀(com10_3) 신고 화면을 같은 계정에 admin 역할을 주고 다시 확인
// 인자: 본 시험의 운영자 O 이메일
import { chromium } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";
const WEB = "http://127.0.0.1:13002", PW = process.env.W128_PW, OUT = process.env.W128_OUT, email = process.argv[2];
execFileSync("docker", ["exec", "-i", "nolw128-db", "psql", "-U", "postgres", "-d", "noldaga", "-v", "ON_ERROR_STOP=1"], { input: `UPDATE public.profiles p SET role='admin' FROM public.users u WHERE u.user_id=p.user_id AND u.email='${email}'` });
const browser = await chromium.launch({ executablePath: process.env.W128_CHROME, headless: process.env.W128_HEADED !== "1", slowMo: 200 });
const po = await (await browser.newContext({ viewport: { width: 1280, height: 900 }, locale: "ko-KR", timezoneId: "Asia/Seoul" })).newPage();
await po.goto(`${WEB}/admin/login`);
await po.getByLabel("관리자 이메일").fill(email);
await po.locator('input[name="password"]').fill(PW);
await po.getByRole("button", { name: "관리자 콘솔 로그인" }).click();
await po.waitForTimeout(2500);
await po.goto(`${WEB}/admin/reports`);
await po.waitForLoadState("networkidle");
await po.waitForTimeout(1500);
const list = (await po.locator("body").innerText()).replace(/\s+/g, " ");
await po.getByRole("button", { name: "상세 보기" }).first().click();
await po.waitForTimeout(1500);
const detail = (await po.locator("#report-details").innerText().catch(() => "")).replace(/\s+/g, " ");
await po.screenshot({ path: `${OUT}/com10_4_admin_reports_detail.jpg`, quality: 60, fullPage: true });
console.log(`[보충] 목록: ${list.slice(0, 300)}`);
console.log(`[보충] 상세: ${detail.slice(0, 400)}`);
writeFileSync(`${OUT}/com10b_result.json`, JSON.stringify({ list: list.slice(0, 800), detail: detail.slice(0, 800) }, null, 2));
await browser.close();
