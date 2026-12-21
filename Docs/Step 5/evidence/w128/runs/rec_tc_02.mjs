// REC-TC-02: "가족+반려견" 선택 저장 → 로그아웃·재로그인 → 마이페이지에서 "친구"로 수정
// 기대: 저장값이 그 계정에만 있고, 반려견은 값 1개. 수정 뒤 추천 목록이 다시 계산됨.
// 실행: cd ~/tmp/w128/wt/frontend && W128_PW=... W128_CHROME=... W128_OUT=... node <이 파일 복사본>
//       W128_HEADED=1 이면 브라우저 창을 띄우고 천천히 움직인다.
import { chromium, devices } from "@playwright/test";
import { writeFileSync } from "node:fs";

const WEB = "http://127.0.0.1:13002";
const API = "http://127.0.0.1:18002/api/v1";
const PW = process.env.W128_PW;
const OUT = process.env.W128_OUT;
const RUN = Date.now().toString(36);
const MAIN = `w128-rec02-${RUN}@example.test`;
const DUP = `w128-rec02dup-${RUN}@example.test`;
const OTHER = "w128-rec01b@example.test"; // REC-TC-01 때 가입만 하고 취향을 건드리지 않은 계정
const log = [];
const t0 = Date.now();
const say = (msg) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1).padStart(5)}s] ${msg}`);
const note = (step, v) => { log.push({ step, ...v }); say(`  └ 기록 ${step}: ${JSON.stringify(v).slice(0, 220)}`); };

async function api(path, { email, method = "GET", body } = {}) {
  const tok = await fetch(`${API}/auth/login`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email, password: PW }) }).then((r) => r.json());
  const r = await fetch(`${API}${path}`, { method, headers: { Authorization: `Bearer ${tok.access_token}`, "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined });
  return { http: r.status, body: await r.json().catch(() => null) };
}
async function signup(email, name) {
  const r = await fetch(`${API}/auth/signup`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email, password: PW, display_name: name, birth_year: 1995, gender: "male" }) });
  return r.status;
}
const recIds = (res) => (res.body?.items ?? []).map((f) => f.festival_id);
async function login(page, email) {
  await page.goto(`${WEB}/auth/login`);
  await page.fill('input[name="email"]', email);
  await page.fill('input[name="password"]', PW);
  await page.locator('form button[type="submit"]').click();
  await page.waitForURL((u) => !u.pathname.startsWith("/auth/login"), { timeout: 15000 });
  await page.waitForLoadState("networkidle");
}
const card = (page, tag) => page.locator("button[aria-pressed]", { hasText: tag }).first();

const headed = process.env.W128_HEADED === "1";
const browser = await chromium.launch({ executablePath: process.env.W128_CHROME, headless: !headed, slowMo: headed ? 350 : 0 });
const mobile = { ...devices["iPhone 13"], locale: "ko-KR" };

say("=== REC-TC-02 시작 (main 5f2a24a, 시험 묶음 nolw128) ===");
say(`새 계정 가입: ${MAIN} → HTTP ${await signup(MAIN, `r2${RUN}`.slice(0, 12))}`);
const otherBefore = await api("/me/festival-preferences", { email: OTHER });
note("0_other_account_before", { email: OTHER, scenarios: otherBefore.body?.scenarios, status: otherBefore.body?.onboarding_status });

// 1) 첫 로그인 → 온보딩에서 가족 + 반려견 선택 → 저장
let ctx = await browser.newContext(mobile);
let page = await ctx.newPage();
say("1) 첫 로그인 → 온보딩 화면");
await login(page, MAIN);
say(`   현재 화면: ${new URL(page.url()).pathname}`);
for (const tag of ["가족과 함께", "반려견 동반"]) {
  say(`   카드 "${tag}" 하트 누르기`);
  await card(page, tag).scrollIntoViewIfNeeded();
  await card(page, tag).click();
}
const pressedOnboarding = await page.locator('button[aria-pressed="true"]').count();
say(`   선택된 카드 수: ${pressedOnboarding} → "선택 완료" 누르기`);
await page.getByRole("button", { name: /취향 선택 완료/ }).click();
await page.waitForURL((u) => !u.pathname.startsWith("/onboarding") || u.pathname.startsWith("/onboarding/complete"), { timeout: 15000 });
await page.waitForLoadState("networkidle");
await page.screenshot({ path: `${OUT}/rec02_1_saved.png` });
const saved = await api("/me/festival-preferences", { email: MAIN });
const recA = await api("/festivals/recommended?page_size=50", { email: MAIN });
note("1_saved_family_pet", { path: new URL(page.url()).pathname, pressed: pressedOnboarding, scenarios: saved.body?.scenarios, pet_count: (saved.body?.scenarios ?? []).filter((s) => s === "pet").length, status: saved.body?.onboarding_status, rec_total: recA.body?.total, rec_first5: recIds(recA).slice(0, 5) });
await ctx.close();

// 2) 로그아웃(새 세션) → 다시 로그인 → 마이페이지 취향 탭에서 확인 → "친구"로 수정
ctx = await browser.newContext(mobile);
page = await ctx.newPage();
say("2) 새 세션으로 다시 로그인 → 마이페이지 → 취향 탭");
await login(page, MAIN);
say(`   로그인 뒤 화면: ${new URL(page.url()).pathname}`);
await page.goto(`${WEB}/me`);
await page.waitForLoadState("networkidle");
await page.getByRole("button", { name: "취향" }).first().click();
await page.waitForTimeout(800);
const before = {};
for (const tag of ["가족과 함께", "친구와 액티비티", "연인과 포토존", "반려견 동반", "혼자 즐기기"]) before[tag] = await card(page, tag).getAttribute("aria-pressed");
note("2_mypage_loaded", { pressed: before });
await page.screenshot({ path: `${OUT}/rec02_2_mypage_before.png` });
for (const tag of ["가족과 함께", "반려견 동반", "친구와 액티비티"]) {
  say(`   "${tag}" 누르기 (선택 ↔ 해제)`);
  await card(page, tag).scrollIntoViewIfNeeded();
  await card(page, tag).click();
}
say('   "취향 저장" 누르기');
await page.getByRole("button", { name: "취향 저장" }).click();
await page.waitForTimeout(1500);
const notice = await page.locator('[role="status"]').allInnerTexts();
await page.screenshot({ path: `${OUT}/rec02_3_mypage_after.png` });
const changed = await api("/me/festival-preferences", { email: MAIN });
const recB = await api("/festivals/recommended?page_size=50", { email: MAIN });
const a = recIds(recA), b = recIds(recB);
note("3_changed_to_friends", { notice: notice.filter((t) => t.trim()), scenarios: changed.body?.scenarios, rec_total_before: recA.body?.total, rec_total_after: recB.body?.total, same_list: JSON.stringify(a) === JSON.stringify(b), overlap: a.filter((x) => b.includes(x)).length, rec_first5_after: b.slice(0, 5), reasons_sample: (recB.body?.items ?? []).slice(0, 2).map((f) => f.reasons ?? f.reason ?? f.match_reasons) });
await ctx.close();

// 3) 다른 계정 취향은 그대로인가
const otherAfter = await api("/me/festival-preferences", { email: OTHER });
note("4_other_account_after", { scenarios: otherAfter.body?.scenarios, status: otherAfter.body?.onboarding_status, unchanged: JSON.stringify(otherAfter.body?.scenarios) === JSON.stringify(otherBefore.body?.scenarios) });

// 4) 반려견을 두 번 보내도 값은 1개인가 (API 직접, 별도 계정)
say(`4) 중복 값 확인용 계정 가입: ${DUP} → HTTP ${await signup(DUP, `d2${RUN}`.slice(0, 12))}`);
const dup = await api("/me/festival-preferences", { email: DUP, method: "PUT", body: { scenarios: ["pet", "pet", "family_relaxed"], skip: false } });
note("5_duplicate_pet_put", { http: dup.http, scenarios: dup.body?.scenarios, pet_count: (dup.body?.scenarios ?? []).filter((s) => s === "pet").length });

await browser.close();
writeFileSync(`${OUT}/rec02_result.json`, JSON.stringify(log, null, 2));
say("=== REC-TC-02 끝. 결과 파일: rec02_result.json ===");
