// REC-TC-01: 새 계정 첫 로그인 → 카드 5장 넘기기 → 건너뛰기 / 다시 로그인
// 실행: run_test.sh rec_tc_01 (W128_PW·W128_CHROME·W128_OUT 환경 변수 필요)
import { chromium, devices } from "@playwright/test";
import { writeFileSync } from "node:fs";

const WEB = "http://127.0.0.1:13002";
const API = "http://127.0.0.1:18002/api/v1";
const EMAIL = process.env.W128_EMAIL;
const PW = process.env.W128_PW;
const OUT = process.env.W128_OUT;
const log = [];
const note = (k, v) => { log.push({ step: k, ...v }); console.log(k, JSON.stringify(v)); };

async function apiPrefs() {
  const t = await fetch(`${API}/auth/login`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email: EMAIL, password: PW }) }).then((r) => r.json());
  const r = await fetch(`${API}/me/festival-preferences`, { headers: { Authorization: `Bearer ${t.access_token}` } });
  return { http: r.status, body: await r.json() };
}

async function login(page) {
  await page.goto(`${WEB}/auth/login`);
  await page.fill('input[name="email"]', EMAIL);
  await page.fill('input[name="password"]', PW);
  await page.locator('form button[type="submit"]').click();
  await page.waitForURL((u) => !u.pathname.startsWith("/auth/login"), { timeout: 15000 });
  await page.waitForLoadState("networkidle");
}

const browser = await chromium.launch({ executablePath: process.env.W128_CHROME });
const mobile = { ...devices["iPhone 13"], locale: "ko-KR" };

// 1) 첫 로그인 → 온보딩으로 가는가
let ctx = await browser.newContext(mobile);
let page = await ctx.newPage();
await login(page);
note("1_first_login", { path: new URL(page.url()).pathname });
await page.screenshot({ path: `${OUT}/rec01_1_onboarding.png` });

// 2) 카드 5장을 넘기기만 한다(하트는 누르지 않음)
const list = page.locator("ul.no-scrollbar");
const cards = list.locator("li");
const count = await cards.count();
for (let i = 0; i < count; i++) {
  await cards.nth(i).scrollIntoViewIfNeeded();
  await list.evaluate((el, idx) => el.children[idx].scrollIntoView({ inline: "center", block: "nearest" }), i);
  await page.waitForTimeout(250);
}
const pressed = await list.locator('button[aria-pressed="true"]').count();
await page.screenshot({ path: `${OUT}/rec01_2_swiped_last_card.png` });
const afterSwipe = await apiPrefs();
note("2_swipe_only", { cards: count, pressed, api: afterSwipe });

// 3) 건너뛰기 → 축제 목록 1건 이상, 오류 안내 0건
await page.getByRole("button", { name: /건너뛰기/ }).first().click();
await page.waitForURL((u) => !u.pathname.startsWith("/onboarding"), { timeout: 15000 });
await page.waitForLoadState("networkidle");
await page.waitForTimeout(1500);
const festLinks = await page.locator('a[href*="/festivals/fst_"]').count();
const alerts = await page.locator('[role="alert"]').allInnerTexts();
await page.screenshot({ path: `${OUT}/rec01_3_after_skip.png`, fullPage: false });
const afterSkip = await apiPrefs();
note("3_after_skip", { path: new URL(page.url()).pathname, festival_links: festLinks, alerts: alerts.filter((t) => t.trim()), api: afterSkip });
await ctx.close();

// 4) 새 세션으로 다시 로그인 → 온보딩 표시 0회
ctx = await browser.newContext(mobile);
page = await ctx.newPage();
const seen = [];
page.on("framenavigated", (f) => { if (f === page.mainFrame()) seen.push(new URL(f.url()).pathname); });
await login(page);
await page.waitForTimeout(1500);
await page.screenshot({ path: `${OUT}/rec01_4_second_login.png` });
note("4_second_login", { path: new URL(page.url()).pathname, onboarding_visits: seen.filter((p) => p.startsWith("/onboarding")).length, visited: seen });
await ctx.close();
await browser.close();
writeFileSync(`${OUT}/rec01_result.json`, JSON.stringify(log, null, 2));
