// REC-TC-03: 취향 선택 계정으로 추천 조회
// 기대: 추천 축제가 모두 실존 festival_id, 종료·취소·비공개 0건, 카드마다 추천 이유 표시
// 실행: run_test.sh rec_tc_03 (W128_PW·W128_CHROME·W128_OUT 환경 변수 필요)
import { chromium, devices } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";

const WEB = "http://127.0.0.1:13002";
const API = "http://127.0.0.1:18002/api/v1";
const PW = process.env.W128_PW;
const OUT = process.env.W128_OUT;
const RUN = Date.now().toString(36);
const EMAIL = `w128-rec03-${RUN}@example.test`;
const SCENARIOS = ["family_relaxed", "friends_activity"];
const log = [];
const t0 = Date.now();
const say = (msg) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1).padStart(5)}s] ${msg}`);
const note = (step, v) => { log.push({ step, ...v }); say(`  └ 기록 ${step}: ${JSON.stringify(v).slice(0, 260)}`); };
const psql = (sql) => execFileSync("docker", ["exec", "nolw128-db", "psql", "-U", "postgres", "-d", "noldaga", "-AtF", "\t", "-c", sql]).toString().trim();

say("=== REC-TC-03 시작 (main 5f2a24a, 시험 묶음 nolw128) ===");
await fetch(`${API}/auth/signup`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email: EMAIL, password: PW, display_name: `r3${RUN}`.slice(0, 12), birth_year: 1995, gender: "female" }) });
const tok = (await fetch(`${API}/auth/login`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email: EMAIL, password: PW }) }).then((r) => r.json())).access_token;
const H = { Authorization: `Bearer ${tok}`, "Content-Type": "application/json" };
const put = await fetch(`${API}/me/festival-preferences`, { method: "PUT", headers: H, body: JSON.stringify({ scenarios: SCENARIOS, skip: false }) }).then((r) => r.json());
say(`계정 ${EMAIL} 취향 저장: ${JSON.stringify(put.scenarios)}`);

// 1) API: 추천 전체를 페이지마다 받아 모은다
const items = [];
for (let page = 1; page < 20; page++) {
  const r = await fetch(`${API}/festivals/recommended?page=${page}&page_size=50`, { headers: H }).then((x) => x.json());
  items.push(...r.items);
  if (page === 1) say(`1) 추천 API: 전체 ${r.total}건, fallback=${r.fallback}, score_version=${r.score_version}`);
  if (items.length >= r.total || r.items.length === 0) break;
}
const ids = items.map((i) => i.festival_id);
const noReason = items.filter((i) => !(i.recommendation_reason ?? []).length).map((i) => i.festival_id);
note("1_api", { total: items.length, unique: new Set(ids).size, items_without_reason: noReason.length, sample_reason: items[0]?.recommendation_reason, sample_tags: items[0]?.applied_tags });

// 2) DB 대조: 실존·공개·진행 중(종료·취소 아님)
say("2) DB와 대조 (축제 표의 공개·검수·상태·종료일)");
const today = psql("select (now() at time zone 'Asia/Seoul')::date");
const rows = psql(`select festival_id, review_status, (published_at is not null), event_status, end_date from public.festivals where festival_id = any(array[${ids.map((i) => `'${i}'`).join(",")}]::text[])`).split("\n").filter(Boolean).map((l) => l.split("\t"));
const found = new Map(rows.map((r) => [r[0], { review: r[1], published: r[2] === "t", status: r[3], end: r[4] }]));
const missing = ids.filter((i) => !found.has(i));
const bad = [...found].filter(([, f]) => f.review !== "approved" || !f.published || f.status === "cancelled" || f.end < today).map(([id, f]) => ({ id, ...f }));
note("2_db_check", { today_kst: today, checked: ids.length, missing: missing.length, ended_cancelled_or_hidden: bad.length, bad: bad.slice(0, 5) });
const pool = psql(`select count(*) filter (where end_date < '${today}'), count(*) filter (where event_status='cancelled'), count(*) filter (where review_status<>'approved' or published_at is null) from public.festivals`);
note("2b_db_pool", { note: "전체 축제 중 걸러져야 할 수(종료·취소·비공개). 0이면 거르는지 시험이 안 된 것", ended_cancelled_hidden: pool });

// 3) 화면: 추천 카드마다 이유가 보이는가
const headed = process.env.W128_HEADED === "1";
const browser = await chromium.launch({ executablePath: process.env.W128_CHROME, headless: !headed, slowMo: headed ? 200 : 0 });
const ctx = await browser.newContext({ ...devices["iPhone 13"], locale: "ko-KR" });
const page = await ctx.newPage();
await page.goto(`${WEB}/auth/login`);
await page.fill('input[name="email"]', EMAIL);
await page.fill('input[name="password"]', PW);
await page.locator('form button[type="submit"]').click();
await page.waitForURL((u) => !u.pathname.startsWith("/auth/login"), { timeout: 15000 });
const reasonTexts = [...new Set(items.flatMap((i) => i.recommendation_reason ?? []))];
for (const [key, path] of [["3a_recommendations", "/recommendations"], ["3b_festivals_personal_all", "/festivals/all?section=personal"], ["3c_home", "/"]]) {
  say(`3) 화면 ${path} 열기`);
  await page.goto(`${WEB}${path}`);
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(1500);
  const shownIds = await page.locator('a[href^="/festivals/fst_"]').evaluateAll((as) => [...new Set(as.map((a) => a.getAttribute("href").split("/")[2]))]);
  const recShown = shownIds.filter((i) => ids.includes(i));
  const body = await page.locator("body").innerText();
  const reasonsOnScreen = reasonTexts.filter((t) => body.includes(t)).length;
  const reasonWord = (body.match(/공식 안내에/g) ?? []).length;
  await page.screenshot({ path: `${OUT}/rec03_${key}.png` });
  note(key, { path, cards_from_recommendation: recShown.length, reason_strings_on_screen: reasonsOnScreen, "공식 안내에_count": reasonWord, generic_badge: (body.match(/취향 맞춤 추천/g) ?? []).length });
}
await browser.close();

// 4) 거르기 음성 확인: 시험 DB에서 추천된 3건을 잠깐 취소·숨김·미게시로 바꿔 빠지는지 본 뒤 되돌린다
const [A, B, C] = ids;
const orig = psql(`select festival_id, event_status, review_status, coalesce(published_at::text,'') from public.festivals where festival_id in ('${A}','${B}','${C}') order by festival_id`);
say(`4) 거르기 음성 확인: ${A}=취소, ${B}=숨김, ${C}=미게시로 잠깐 바꿈`);
try {
  psql(`update public.festivals set event_status='cancelled' where festival_id='${A}'; update public.festivals set review_status='hidden' where festival_id='${B}'; update public.festivals set published_at=null where festival_id='${C}'`);
  const after = [];
  for (let p = 1; p < 20; p++) {
    const r = await fetch(`${API}/festivals/recommended?page=${p}&page_size=50`, { headers: H }).then((x) => x.json());
    after.push(...r.items.map((i) => i.festival_id));
    if (after.length >= r.total || r.items.length === 0) break;
  }
  note("4_negative", { before: ids.length, after: after.length, cancelled_still_shown: after.includes(A), hidden_still_shown: after.includes(B), unpublished_still_shown: after.includes(C) });
} finally {
  for (const line of orig.split("\n")) {
    const [id, ev, rv, pub] = line.split("\t");
    psql(`update public.festivals set event_status='${ev}', review_status='${rv}', published_at=${pub ? `'${pub}'` : "null"} where festival_id='${id}'`);
  }
  const restored = psql(`select festival_id, event_status, review_status, coalesce(published_at::text,'') from public.festivals where festival_id in ('${A}','${B}','${C}') order by festival_id`);
  note("4b_restored", { same_as_before: restored === orig });
}
writeFileSync(`${OUT}/rec03_result.json`, JSON.stringify(log, null, 2));
say("=== REC-TC-03 끝. 결과 파일: rec03_result.json ===");
