// REC-TC-04: 추천 전체보기에서 지역·날짜·상태 필터 각각
// 기대: 필터 결과가 A02 목록과 같은 조건 결과와 일치, 취향 미선택 지역이 자동 제외되지 않음
// 실행: run_test.sh rec_tc_04 (W128_PW·W128_CHROME·W128_OUT 환경 변수 필요)
import { chromium, devices } from "@playwright/test";
import { writeFileSync } from "node:fs";

const WEB = "http://127.0.0.1:13002";
const API = "http://127.0.0.1:18002/api/v1";
const PW = process.env.W128_PW;
const OUT = process.env.W128_OUT;
const RUN = Date.now().toString(36);
const EMAIL = `w128-rec04-${RUN}@example.test`;
const log = [];
const t0 = Date.now();
const say = (msg) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1).padStart(5)}s] ${msg}`);
const note = (step, v) => { log.push({ step, ...v }); say(`  └ 기록 ${step}: ${JSON.stringify(v).slice(0, 260)}`); };

say("=== REC-TC-04 시작 (main 0c195a30, 시험 묶음 nolw128) ===");
await fetch(`${API}/auth/signup`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email: EMAIL, password: PW, display_name: `r4${RUN}`.slice(0, 12), birth_year: 1995, gender: "female" }) });
const tok = (await fetch(`${API}/auth/login`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email: EMAIL, password: PW }) }).then((r) => r.json())).access_token;
const H = { Authorization: `Bearer ${tok}`, "Content-Type": "application/json" };
await fetch(`${API}/me/festival-preferences`, { method: "PUT", headers: H, body: JSON.stringify({ scenarios: ["family_relaxed", "friends_activity"], skip: false }) });

async function all(path) {
  const out = [];
  for (let p = 1; p < 30; p++) {
    const sep = path.includes("?") ? "&" : "?";
    const r = await fetch(`${API}${path}${sep}page=${p}&page_size=50`, { headers: H }).then((x) => x.json());
    out.push(...r.items);
    if (out.length >= r.total || r.items.length === 0) break;
  }
  return out;
}
const rec = await all("/festivals/recommended");
const recIds = rec.map((i) => i.festival_id);
const regions = {};
for (const i of rec) regions[i.region_code] = (regions[i.region_code] ?? 0) + 1;
note("1_recommended", { total: rec.length, regions, statuses: [...new Set(rec.map((i) => i.event_status))] });

// 기대값: 추천 ∩ A02(같은 조건)
const topRegion = Object.entries(regions).sort((a, b) => b[1] - a[1])[0][0];
const expectRegion = (await all(`/festivals?region=${topRegion}`)).map((i) => i.festival_id).filter((id) => recIds.includes(id));
const expectOngoing = (await all(`/festivals?status=ongoing`)).map((i) => i.festival_id).filter((id) => recIds.includes(id));
const same = (a, b) => a.length === b.length && a.every((id) => b.includes(id));
const DF = "2026-12-24", DT = "2026-12-31";
const expectDate = (await all(`/festivals?date_from=${DF}&date_to=${DT}`)).map((i) => i.festival_id).filter((id) => recIds.includes(id));
const expectBoth = (await all(`/festivals?region=${topRegion}&date_from=${DF}&date_to=${DT}`)).map((i) => i.festival_id).filter((id) => recIds.includes(id));
const apiRegion = (await all(`/festivals/recommended?region=${topRegion}`)).map((i) => i.festival_id);
const apiDate = (await all(`/festivals/recommended?date_from=${DF}&date_to=${DT}`)).map((i) => i.festival_id);
const apiBoth = (await all(`/festivals/recommended?region=${topRegion}&date_from=${DF}&date_to=${DT}`)).map((i) => i.festival_id);
const bad = await fetch(`${API}/festivals/recommended?date_from=${DT}&date_to=${DF}`, { headers: H });
const badRegion = await fetch(`${API}/festivals/recommended?region=XX`, { headers: H });
note("2_api_filters_vs_A02", { region: topRegion, region: `${apiRegion.length}/${expectRegion.length} 일치=${same(apiRegion, expectRegion)}`,
  date: `${DF}~${DT} ${apiDate.length}/${expectDate.length} 일치=${same(apiDate, expectDate)}`, both: `${apiBoth.length}/${expectBoth.length} 일치=${same(apiBoth, expectBoth)}`,
  reversed_period: bad.status, bad_region: badRegion.status, ongoing_expected: expectOngoing.length });

const headed = process.env.W128_HEADED === "1";
const browser = await chromium.launch({ executablePath: process.env.W128_CHROME, headless: !headed, slowMo: headed ? 250 : 0 });
const ctx = await browser.newContext({ ...devices["iPhone 13"], locale: "ko-KR" });
const page = await ctx.newPage();
await page.goto(`${WEB}/auth/login`);
await page.fill('input[name="email"]', EMAIL);
await page.fill('input[name="password"]', PW);
await page.locator('form button[type="submit"]').click();
await page.waitForURL((u) => !u.pathname.startsWith("/auth/login"), { timeout: 15000 });

const shown = async () => {
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(1200);
  return page.locator('a[href^="/festivals/fst_"]').evaluateAll((as) => [...new Set(as.map((a) => a.getAttribute("href").split("/")[2]))]);
};
say("3) 축제 탭 맞춤 전체보기 열기 (/festivals/all?section=personal)");
await page.goto(`${WEB}/festivals/all?section=personal`);
const base = await shown();
const hasRegion = await page.getByLabel("지역 선택").count();
const dateInputs = await page.locator('input[type="date"], [aria-label*="날짜"], [aria-label*="기간"]').count();
note("3_personal_all", { cards: base.length, region_select: hasRegion, date_filter_controls: dateInputs });
await page.screenshot({ path: `${OUT}/rec04_1_personal_all.png` });

say(`4) 지역 필터 "${topRegion}" 고르기`);
await page.getByLabel("지역 선택").selectOption(topRegion);
const byRegion = await shown();
const regionOk = byRegion.length === expectRegion.length && byRegion.every((id) => expectRegion.includes(id));
note("4_region_filter", { region: topRegion, cards: byRegion.length, expected: expectRegion.length, match: regionOk, unchanged_from_unfiltered: JSON.stringify(byRegion) === JSON.stringify(base) });
await page.screenshot({ path: `${OUT}/rec04_2_region.png` });

// 12/22 판(main 0c195a30): 맞춤 전체보기는 상태 버튼을 숨기고 날짜 양식을 둠(FestivalExploreView personalized). 추천 화면 "추천 필터" 버튼은 없어짐
say("5) 상태 버튼·날짜 양식 있는지");
await page.getByLabel("지역 선택").selectOption("ALL");
await shown();
const statusButtons = await page.getByRole("button", { name: "진행 중", exact: true }).count();
const dateForm = await page.getByRole("form", { name: "추천 날짜 필터" }).count();
note("5_controls", { status_button: statusButtons, date_form: dateForm });

const reqs = []; page.on("request", (r) => { if (r.url().includes("/festivals/recommended")) reqs.push(r.url().replace(/^.*\/api\/v1/, "")); });
const lastRec = async () => { const u = reqs.at(-1); if (!u) return null; const j = await fetch(`${API}${u}`, { headers: H }).then((r) => r.json()); return { url: u, total: j.total ?? j.pagination?.total ?? null, ids: (j.items || []).map((i) => i.festival_id) }; };
const applyDates = async (from, to) => {
  await page.fill('input[name="date_from"]', from); await page.fill('input[name="date_to"]', to);
  await page.getByRole("button", { name: "날짜 적용" }).click();
};
say(`6) 날짜 ${DF}~${DT} 적용`);
await applyDates(DF, DT);
const byDate = await shown(); const recD = await lastRec();
note("6_date_filter", { cards: byDate.length, expected_total: expectDate.length, request: recD?.url, api_total: recD?.total,
  screen_subset_of_expected: byDate.every((id) => expectDate.includes(id)), first_page_full: byDate.length === Math.min(20, expectDate.length) });
await page.screenshot({ path: `${OUT}/rec04_3_date.png` });

say(`7) 지역 ${topRegion} + 같은 날짜`);
await page.getByLabel("지역 선택").selectOption(topRegion);
const byBoth = await shown(); const recB = await lastRec();
note("7_region_and_date", { cards: byBoth.length, expected: expectBoth.length, request: recB?.url, match: same(byBoth, expectBoth) });
await page.screenshot({ path: `${OUT}/rec04_4_both.png` });

say("8) 거꾸로 된 기간");
await page.getByLabel("지역 선택").selectOption("ALL"); await shown();
await applyDates(DT, DF); await page.waitForTimeout(800);
const alertText = await page.getByRole("alert").allInnerTexts();
note("8_reversed", { alerts: alertText, cards: (await shown()).length });
await page.screenshot({ path: `${OUT}/rec04_5_reversed.png` });

say("9) 초기화");
await page.getByRole("button", { name: "초기화" }).click();
const afterReset = await shown(); const recR = await lastRec();
note("9_reset", { cards: afterReset.length, request: recR?.url, back_to_base: same(afterReset, base) });

say('10) 추천 화면 "추천 필터" 버튼 있는지');
await page.goto(`${WEB}/recommendations`); await page.waitForLoadState("networkidle");
note("10_recommend_filter_button", { count: await page.getByRole("button", { name: "추천 필터" }).count() });
await page.screenshot({ path: `${OUT}/rec04_6_recommendations.png` });

await browser.close();
writeFileSync(`${OUT}/rec04_result.json`, JSON.stringify(log, null, 2));
say("=== REC-TC-04 끝. 결과 파일: rec04_result.json ===");
