// REC-TC-07: 다른 사람 토큰으로 취향 조회·변경, 추천 카드 표시 뒤 관심 목록 확인
// 기대: 403/404(남의 취향을 읽거나 바꾸지 못함), 관심 목록에 자동 추가 0건
// 실행: run_test.sh rec_tc_07 (W128_PW·W128_CHROME·W128_OUT 환경 변수 필요)
import { chromium, devices } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";

const WEB = "http://127.0.0.1:13002";
const API = "http://127.0.0.1:18002/api/v1";
const PW = process.env.W128_PW;
const OUT = process.env.W128_OUT;
const RUN = Date.now().toString(36);
const A = `w128-rec07a-${RUN}@example.test`;
const B = `w128-rec07b-${RUN}@example.test`;
const log = [];
const t0 = Date.now();
const say = (msg) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1).padStart(5)}s] ${msg}`);
const note = (step, v) => { log.push({ step, ...v }); say(`  └ 기록 ${step}: ${JSON.stringify(v).slice(0, 300)}`); };
const psql = (sql) => execFileSync("docker", ["exec", "-i", "nolw128-db", "psql", "-U", "postgres", "-d", "noldaga", "-At", "-v", "ON_ERROR_STOP=1"], { input: sql }).toString().trim();
const json = { "Content-Type": "application/json" };
async function signup(email, name) {
  const r = await fetch(`${API}/auth/signup`, { method: "POST", headers: json, body: JSON.stringify({ email, password: PW, display_name: name, birth_year: 1995, gender: "female" }) });
  return (await r.json()).user_id;
}
const login = async (email) => (await fetch(`${API}/auth/login`, { method: "POST", headers: json, body: JSON.stringify({ email, password: PW }) }).then((r) => r.json())).access_token;
async function call(path, token, method = "GET", body) {
  const r = await fetch(`${API}${path}`, { method, headers: { ...json, ...(token ? { Authorization: `Bearer ${token}` } : {}) }, body: body ? JSON.stringify(body) : undefined });
  const b = await r.json().catch(() => null);
  return { http: r.status, scenarios: b?.scenarios, code: b?.error?.code };
}
const b64 = (o) => Buffer.from(JSON.stringify(o)).toString("base64url");

say("=== REC-TC-07 시작 (main 5f2a24a, 시험 묶음 nolw128) ===");
const aId = await signup(A, `a7${RUN}`.slice(0, 12));
const bId = await signup(B, `b7${RUN}`.slice(0, 12));
const ta = await login(A), tb = await login(B);
await call("/me/festival-preferences", tb, "PUT", { scenarios: ["pet"], skip: false });
say(`계정 A(${A})·B(${B}) 가입. B 취향 = ["pet"], A는 저장 전`);
const bBefore = await call("/me/festival-preferences", tb);

// 1) A 토큰으로 B 취향 읽기·바꾸기 시도
say("1) A 토큰으로 B 취향 읽기·바꾸기 시도");
note("1a_get_with_user_id_query", await call(`/me/festival-preferences?user_id=${bId}`, ta));
note("1b_put_with_user_id_in_body", await call("/me/festival-preferences", ta, "PUT", { scenarios: ["solo"], skip: false, user_id: bId }));
note("1c_users_path_guess", await call(`/users/${bId}/festival-preferences`, ta));
const bAfter = await call("/me/festival-preferences", tb);
note("1d_b_unchanged", { before: bBefore.scenarios, after: bAfter.scenarios, unchanged: JSON.stringify(bBefore.scenarios) === JSON.stringify(bAfter.scenarios) });
note("1e_a_own_now", await call("/me/festival-preferences", ta));

// 2) 토큰 없음·변조·위조
say("2) 토큰 없음·서명 변조·B로 바꾼 위조 토큰·서명 없는 토큰");
const [h, p, s] = ta.split(".");
const payload = JSON.parse(Buffer.from(p, "base64url").toString());
const subKey = Object.keys(payload).find((k) => payload[k] === aId) ?? "sub";
note("2a_no_token", await call("/me/festival-preferences", null));
note("2b_signature_tampered", await call("/me/festival-preferences", `${h}.${p}.${s.slice(0, -2)}${s.endsWith("A") ? "B" : "A"}x`));
note("2c_forged_sub_to_b", { claim: subKey, ...(await call("/me/festival-preferences", `${h}.${b64({ ...payload, [subKey]: bId })}.${s}`, "PUT", { scenarios: ["solo"], skip: false })) });
note("2d_alg_none", await call("/me/festival-preferences", `${b64({ alg: "none", typ: "JWT" })}.${b64({ ...payload, [subKey]: bId })}.`));
note("2e_b_still_unchanged", { after: (await call("/me/festival-preferences", tb)).scenarios });

// 3) DB 행 수준 보안(RLS): 앱 계정으로 A인 척 B 행 읽기·고치기
say("3) DB: noldaga_app 역할, app.user_id=A 로 B 행 읽기·고치기");
const rls = psql(`BEGIN; SET LOCAL ROLE noldaga_app; SELECT set_config('app.user_id','${aId}',true);
SELECT 'select_b='||count(*) FROM public.user_festival_preferences WHERE user_id='${bId}';
WITH u AS (UPDATE public.user_festival_preferences SET scenarios=ARRAY['solo'] WHERE user_id='${bId}' RETURNING 1) SELECT 'update_b='||count(*) FROM u;
ROLLBACK;`).split("\n").filter((l) => l.includes("="));
note("3_rls", { result: rls });

// 4) 추천 카드를 본 뒤 관심 목록 자동 추가 0건
say("4) A로 로그인해 추천 화면·홈·축제 탭을 본 뒤 관심 목록 확인");
await call("/me/festival-preferences", ta, "PUT", { scenarios: ["family_relaxed", "friends_activity"], skip: false });
const headed = process.env.W128_HEADED === "1";
const browser = await chromium.launch({ executablePath: process.env.W128_CHROME, headless: !headed, slowMo: headed ? 150 : 0 });
const ctx = await browser.newContext({ ...devices["iPhone 13"], locale: "ko-KR" });
const page = await ctx.newPage();
await page.goto(`${WEB}/auth/login`);
await page.fill('input[name="email"]', A);
await page.fill('input[name="password"]', PW);
await page.locator('form button[type="submit"]').click();
await page.waitForURL((u) => !u.pathname.startsWith("/auth/login"), { timeout: 15000 });
let seen = 0;
for (const path of ["/recommendations", "/", "/festivals", "/festivals/all?section=personal"]) {
  await page.goto(`${WEB}${path}`);
  await page.waitForLoadState("networkidle");
  await page.waitForTimeout(1000);
  seen += await page.locator('a[href^="/festivals/fst_"]').count();
}
const first = await page.locator('a[href^="/festivals/fst_"]').first().getAttribute("href");
await page.goto(`${WEB}${first}`);
await page.waitForLoadState("networkidle");
await page.screenshot({ path: `${OUT}/rec07_detail_viewed.png` });
await browser.close();
const fav = await fetch(`${API}/me/favorites`, { headers: { Authorization: `Bearer ${ta}` } }).then(async (r) => ({ http: r.status, body: await r.json() }));
const favItems = fav.body?.items ?? fav.body ?? [];
const favDb = psql(`SELECT count(*) FROM public.favorites WHERE user_id='${aId}'`);
note("4_favorites_after_viewing", { cards_seen: seen, detail_opened: first, api_http: fav.http, api_count: Array.isArray(favItems) ? favItems.length : favItems, db_count: Number(favDb) });

writeFileSync(`${OUT}/rec07_result.json`, JSON.stringify(log, null, 2));
say("=== REC-TC-07 끝. 결과 파일: rec07_result.json ===");
