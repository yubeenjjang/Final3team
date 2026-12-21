// COM-TC-01: 진행 예정 축제에 모집 글 작성(정상), 축제 기간 밖·과거 시각(오류)
// 기대: 정상 글은 방 1개 생성·멤버는 작성자 1명·장소 "미정". 오류 입력은 거절(설계서 422, API 계약 400 MEET_AT_INVALID)과 생성 0건
// 실행: run_test.sh com_tc_01 (W128_PW·W128_CHROME·W128_OUT 환경 변수 필요)
import { chromium, devices } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";

const WEB = "http://127.0.0.1:13002";
const API = "http://127.0.0.1:18002/api/v1";
const PW = process.env.W128_PW;
const OUT = process.env.W128_OUT;
const RUN = Date.now().toString(36);
const A = `w128-com01-${RUN}@example.test`;
const UPCOMING = { id: "fst_01M835B7EV224XPNKDJ9C2MMKS", name: "수성빛예술제", start: "2026-12-24", end: "2027-01-03" };
const ONGOING = { id: "fst_01M835B0YX97K2YDP3DFZATPY5", name: "부산국제매직페스티벌", end: "2026-12-26" };
const ENDED = { id: "fst_01M835AY4K1F6TH06ACR8VRDQW", name: "문구전 2026 겨울" };
const log = [];
const t0 = Date.now();
const say = (msg) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1).padStart(5)}s] ${msg}`);
const note = (step, v) => { log.push({ step, ...v }); say(`  └ 기록 ${step}: ${JSON.stringify(v).slice(0, 300)}`); };
const psql = (sql) => execFileSync("docker", ["exec", "-i", "nolw128-db", "psql", "-U", "postgres", "-d", "noldaga", "-At", "-F", "|", "-v", "ON_ERROR_STOP=1"], { input: sql }).toString().trim();
const json = { "Content-Type": "application/json" };
const signup = async (email, name) => (await fetch(`${API}/auth/signup`, { method: "POST", headers: json, body: JSON.stringify({ email, password: PW, display_name: name, birth_year: 1995, gender: "female" }) }).then((r) => r.json())).user_id;
const token = async (email) => (await fetch(`${API}/auth/login`, { method: "POST", headers: json, body: JSON.stringify({ email, password: PW }) }).then((r) => r.json())).access_token;
async function call(path, tok, method = "GET", body) {
  const r = await fetch(`${API}${path}`, { method, headers: { ...json, ...(tok ? { Authorization: `Bearer ${tok}` } : {}) }, body: body ? JSON.stringify(body) : undefined });
  return { http: r.status, body: await r.json().catch(() => null) };
}
const counts = (uid) => {
  const [posts, rooms, members] = psql(`SELECT (SELECT count(*) FROM public.companion_posts WHERE author_id='${uid}'),
    (SELECT count(*) FROM public.chat_rooms WHERE owner_id='${uid}' AND room_type='companion'),
    (SELECT count(*) FROM public.chat_members m JOIN public.chat_rooms r USING (room_id) WHERE r.owner_id='${uid}' AND r.room_type='companion')`).split("|").map(Number);
  return { posts, rooms, members };
};
async function login(page, email) {
  await page.goto(`${WEB}/auth/login`);
  await page.fill('input[name="email"]', email);
  await page.fill('input[name="password"]', PW);
  await page.locator('form button[type="submit"]').click();
  await page.waitForURL((u) => !u.pathname.startsWith("/auth/login"), { timeout: 15000 });
  await page.waitForLoadState("networkidle");
}

say("=== COM-TC-01 시작 (main 5f2a24a, 시험 묶음 nolw128) ===");
const aId = await signup(A, `c1${RUN}`.slice(0, 12));
const ta = await token(A);
await call("/me/festival-preferences", ta, "PUT", { scenarios: [], skip: true });
say(`작성자 계정 ${A} 가입(온보딩 건너뜀)`);
note("0_before", counts(aId));

const headed = process.env.W128_HEADED === "1";
const browser = await chromium.launch({ executablePath: process.env.W128_CHROME, headless: !headed, slowMo: headed ? 300 : 0 });
const ctx = await browser.newContext({ ...devices["iPhone 13"], locale: "ko-KR", timezoneId: "Asia/Seoul" });
const page = await ctx.newPage();
const created = [];
page.on("response", async (r) => {
  if (r.url().endsWith("/api/v1/companion-posts") && r.request().method() === "POST") created.push({ http: r.status(), body: await r.json().catch(() => null) });
});
await login(page, A);

// 1) 화면: 동행 탭 → 모집 글쓰기 → 축제 검색
say(`1) 동행 탭 → 모집 글쓰기 → "${UPCOMING.name}" 검색`);
await page.goto(`${WEB}/companions`);
await page.waitForLoadState("networkidle");
await page.getByRole("button", { name: /모집 글쓰기/ }).first().click();
await page.fill("#write-festival-search", "수성빛");
await page.waitForTimeout(800);
const found = await page.locator("#write-festival-results [role=option]").count();
note("1_search_in_write_form", { query: "수성빛", results: found });
await page.screenshot({ path: `${OUT}/com01_1_search.jpg`, quality: 60 });

// 2) 화면: 축제 상세의 "동행 모집 글쓰기" 진입(festivalId 미리 선택)으로 작성
say("2) 축제 상세 진입 주소(?festivalId=…&write=1)로 글쓰기 열기");
await page.goto(`${WEB}/companions?festivalId=${UPCOMING.id}&write=1`);
await page.waitForLoadState("networkidle");
await page.waitForTimeout(800);
const preset = { search: await page.inputValue("#write-festival-search").catch(() => null), meet_at: await page.inputValue("#write-meet-at").catch(() => null) };
note("2a_prefilled", preset);
if (!preset.meet_at) {
  say("   축제가 미리 선택되지 않음 → 검색으로 다시 시도");
  await page.fill("#write-festival-search", UPCOMING.name);
  await page.waitForTimeout(800);
  const opt = page.locator("#write-festival-results [role=option]").first();
  if (await opt.count()) await opt.click();
}
await page.fill("#write-capacity", "3");
await page.screenshot({ path: `${OUT}/com01_2_form.jpg`, quality: 60 });
say("   [등록] 누르기");
await page.locator('form button[type="submit"]').last().click();
await page.waitForTimeout(2500);
await page.waitForLoadState("networkidle");
note("2b_ui_submit", { url: new URL(page.url()).pathname, responses: created.map((c) => ({ http: c.http, code: c.body?.error?.code, post_id: c.body?.post_id })) });
let postId = created.find((c) => c.http === 201)?.body?.post_id;
let viaUi = Boolean(postId);
if (!postId) {
  const formErr = await page.locator('form [role="alert"]').allInnerTexts();
  note("2c_ui_form_error", { messages: formErr });
  say("   화면으로 만들지 못함 → 같은 값으로 API(A58) 직접 작성해 나머지 기준 확인");
  const r = await call("/companion-posts", ta, "POST", { festival_id: UPCOMING.id, meet_at: `${UPCOMING.start}T18:00:00+09:00`, capacity: 3, gender_pref: "any" });
  note("2d_api_create", { http: r.http, body: r.body });
  postId = r.body?.post_id;
  await page.goto(`${WEB}/companions/${postId}`);
  await page.waitForLoadState("networkidle");
}
await page.waitForTimeout(1000);
const placeText = await page.getByText("아직 만남 장소가 정해지지 않았어요.").count();
await page.screenshot({ path: `${OUT}/com01_3_detail.jpg`, quality: 60, fullPage: true });

// 3) DB·API로 방·멤버·장소 확인
say("3) DB·API로 방 1개·멤버 1명·장소 미정 확인");
const row = psql(`SELECT p.status, p.capacity, p.approved_count, r.room_type, r.status, r.owner_id='${aId}',
  (SELECT count(*) FROM public.chat_members m WHERE m.room_id=p.room_id),
  (SELECT string_agg((m.user_id='${aId}')::text || ':' || m.role || ':' || m.status, ',') FROM public.chat_members m WHERE m.room_id=p.room_id),
  (SELECT count(*) FROM public.chat_rooms r2 WHERE r2.room_id=p.room_id)
  FROM public.companion_posts p JOIN public.chat_rooms r USING (room_id) WHERE p.post_id='${postId}'`).split("|");
note("3a_db", { via_ui: viaUi, post_id: postId, post_status: row[0], capacity: Number(row[1]), approved_count: Number(row[2]), room_type: row[3], room_status: row[4], room_owner_is_author: row[5] === "t", rooms_for_post: Number(row[8]), members: Number(row[6]), member_detail: row[7] });
note("3b_meeting_place_api", await call(`/companion-posts/${postId}/meeting-place`, ta));
note("3c_detail_shows_undecided", { text_count: placeText });
note("3d_after_normal", counts(aId));

// 4) 오류 입력: 기간 밖·과거·끝난 축제 (API)
say("4) 오류 입력을 API로 보내고 생성 건수 비교");
const before = counts(aId);
const bad = {
  "4a_before_start": { festival_id: UPCOMING.id, meet_at: "2026-12-23T18:00:00+09:00" },
  "4b_after_end": { festival_id: UPCOMING.id, meet_at: "2027-01-04T18:00:00+09:00" },
  "4c_past_in_period": { festival_id: ONGOING.id, meet_at: new Date(Date.now() - 3600e3).toISOString() },
  "4d_ended_festival": { festival_id: ENDED.id, meet_at: "2026-12-20T18:00:00+09:00" },
  "4e_end_day_2359": { festival_id: UPCOMING.id, meet_at: "2027-01-03T23:59:00+09:00", expect_ok: true },
  "4f_start_day_0000": { festival_id: UPCOMING.id, meet_at: "2026-12-24T00:00:00+09:00", expect_ok: true },
  "4g_no_timezone": { festival_id: UPCOMING.id, meet_at: "2026-12-25T18:00:00" },
  "4h_capacity_0": { festival_id: UPCOMING.id, meet_at: "2026-12-25T18:00:00+09:00", capacity: 0 },
  "4i_capacity_11": { festival_id: UPCOMING.id, meet_at: "2026-12-25T18:00:00+09:00", capacity: 11 },
  "4j_unknown_festival": { festival_id: "fst_01M835ZZZZZZZZZZZZZZZZZZZZ", meet_at: "2026-12-25T18:00:00+09:00" },
};
let okMade = 0;
for (const [k, v] of Object.entries(bad)) {
  const { expect_ok, ...body } = v;
  const r = await call("/companion-posts", ta, "POST", { capacity: 3, gender_pref: "any", ...body });
  if (r.http === 201) okMade += 1;
  note(k, { meet_at: body.meet_at, capacity: body.capacity ?? 3, http: r.http, code: r.body?.error?.code ?? (r.body?.detail ? "VALIDATION" : undefined), expect: expect_ok ? "201(경계 허용)" : "거절" });
}
const after = counts(aId);
note("4z_counts", { before, after, boundary_created: okMade, error_created: after.posts - before.posts - okMade });

// 5) 화면 오류: 진행 중 축제에서 과거 시각으로 제출
say(`5) 화면에서 "${ONGOING.name}" 오늘 이미 지난 시각으로 제출`);
const pastLocal = new Date(Date.now() + 9 * 3600e3 - 2 * 3600e3).toISOString().slice(0, 16);
created.length = 0;
await page.goto(`${WEB}/companions?festivalId=${ONGOING.id}&write=1`);
await page.waitForLoadState("networkidle");
await page.waitForTimeout(800);
const ongoingPreset = await page.inputValue("#write-meet-at").catch(() => "");
note("5a_prefilled", { meet_at: ongoingPreset });
if (ongoingPreset) {
  await page.fill("#write-meet-at", pastLocal);
  const b5 = counts(aId);
  await page.locator('form button[type="submit"]').last().click();
  await page.waitForTimeout(2500);
  note("5b_ui_past", { meet_at_local: pastLocal, responses: created.map((c) => ({ http: c.http, code: c.body?.error?.code })), form_error: await page.locator('form [role="alert"]').allInnerTexts(), created: counts(aId).posts - b5.posts });
  await page.screenshot({ path: `${OUT}/com01_4_past_error.jpg`, quality: 60 });
}

await browser.close();
writeFileSync(`${OUT}/com01_result.json`, JSON.stringify(log, null, 2));
say("=== COM-TC-01 끝. 결과 파일: com01_result.json ===");
