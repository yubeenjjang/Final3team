// COM-TC-05: 작성자가 장소 확정 → 변경, 참여자가 변경 시도, 지도 SDK 실패
// 기대: 작성자만 변경 성공, 시스템 메시지·알림 1건씩(변경마다), 지도 실패 시 텍스트 주소 표시
// 알림함 화면이 아직 없어(W122 화면 미구현) 알림은 API(/me/notifications)와 DB로 확인한다
// 시험 묶음은 카카오 지도 키가 비어 있어 카카오 SDK가 실패한 상태와 같다(대체 지도 OSM으로 넘어감). OSM 타일까지 막은 경우도 본다
// 실행: run_test.sh com_tc_05 (W128_PW·W128_CHROME·W128_OUT 환경 변수 필요)
import { chromium, devices } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";

const WEB = "http://127.0.0.1:13002";
const API = "http://127.0.0.1:18002/api/v1";
const PW = process.env.W128_PW;
const OUT = process.env.W128_OUT;
const RUN = Date.now().toString(36);
const FEST = "fst_01M835B7EV224XPNKDJ9C2MMKS"; // 수성빛예술제 12/24~1/3
const mail = (k) => `w128-com05${k}-${RUN}@example.test`;
const log = [];
const t0 = Date.now();
const say = (msg) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1).padStart(5)}s] ${msg}`);
const note = (step, v) => { log.push({ step, ...v }); say(`  └ 기록 ${step}: ${JSON.stringify(v).slice(0, 330)}`); };
const psql = (sql) => execFileSync("docker", ["exec", "-i", "nolw128-db", "psql", "-U", "postgres", "-d", "noldaga", "-At", "-F", "|", "-v", "ON_ERROR_STOP=1"], { input: sql }).toString().trim();
const json = { "Content-Type": "application/json" };
async function call(path, tok, method = "GET", body) {
  const r = await fetch(`${API}${path}`, { method, headers: { ...json, ...(tok ? { Authorization: `Bearer ${tok}` } : {}) }, body: body ? JSON.stringify(body) : undefined });
  const b = await r.json().catch(() => null);
  return { http: r.status, code: b?.error?.code, body: b };
}
async function login(page, email) {
  await page.goto(`${WEB}/auth/login`);
  await page.fill('input[name="email"]', email);
  await page.fill('input[name="password"]', PW);
  await page.locator('form button[type="submit"]').click();
  await page.waitForURL((u) => !u.pathname.startsWith("/auth/login"), { timeout: 15000 });
  await page.waitForLoadState("networkidle");
}

say("=== COM-TC-05 시작 (main 5f2a24a, 시험 묶음 nolw128) ===");
const tok = {}, ids = {};
for (const k of ["a", "b", "c", "d"]) {
  ids[k] = (await fetch(`${API}/auth/signup`, { method: "POST", headers: json, body: JSON.stringify({ email: mail(k), password: PW, display_name: `${k}5${RUN}`.slice(0, 12), birth_year: 1994, gender: "male" }) }).then((r) => r.json())).user_id;
  tok[k] = (await fetch(`${API}/auth/login`, { method: "POST", headers: json, body: JSON.stringify({ email: mail(k), password: PW }) }).then((r) => r.json())).access_token;
  await call("/me/festival-preferences", tok[k], "PUT", { scenarios: [], skip: true });
}
const post = (await call("/companion-posts", tok.a, "POST", { festival_id: FEST, meet_at: "2026-12-29T18:00:00+09:00", capacity: 3, gender_pref: "any" })).body;
const P = post.post_id, R = post.room_id;
for (const k of ["b", "c", "d"]) {
  const id = (await call(`/companion-posts/${P}/applications`, tok[k], "POST", {})).body.application_id;
  if (k !== "d") await call(`/companion-applications/${id}/approve`, tok.a, "POST");
}
say("A 작성자, B·C 승인 참여자, D 대기. 정원 3명 글");
const state = () => {
  const [sys, nb, nc, nd, na] = psql(`SELECT
    (SELECT count(*) FROM public.chat_messages WHERE room_id='${R}' AND msg_type='system' AND body NOT LIKE '%합류%'),
    ${["b", "c", "d", "a"].map((k) => `(SELECT count(*) FROM public.notifications WHERE user_id='${ids[k]}' AND type='meeting_place_changed')`).join(",")}`).split("|").map(Number);
  return { system_msgs: sys, notif_B: nb, notif_C: nc, notif_D: nd, notif_A: na };
};
note("0_before", { ...state(), place: (await call(`/companion-posts/${P}/meeting-place`, tok.b)).body });

const headed = process.env.W128_HEADED === "1";
const browser = await chromium.launch({ executablePath: process.env.W128_CHROME, headless: !headed, slowMo: headed ? 250 : 0 });
const mobile = { ...devices["iPhone 13"], locale: "ko-KR", timezoneId: "Asia/Seoul" };

// 1) A 화면: 장소 확정 → 변경 → 같은 값으로 다시 저장
const pa = await (await browser.newContext(mobile)).newPage();
await login(pa, mail("a"));
await pa.goto(`${WEB}/companions/${P}`);
await pa.waitForLoadState("networkidle");
async function savePlace(name, address, guide) {
  if (!(await pa.getByLabel("만남 장소 이름").isVisible().catch(() => false))) await pa.getByRole("button", { name: "장소 설정" }).click();
  await pa.getByLabel("만남 장소 이름").fill(name);
  await pa.getByLabel("만남 장소 주소").fill(address);
  await pa.getByLabel("만남 안내").fill(guide);
  await pa.getByRole("button", { name: "만남 장소 저장" }).click();
  await pa.waitForTimeout(1800);
  return await pa.getByText("만남 장소를 저장했어요.").count();
}
say("1) A 화면: 장소 확정");
note("1a_confirm", { saved_notice: await savePlace("수성못 분수 앞", "대구 수성구 두산동 512", "분수 오른쪽 벤치"), ...state() });
say("   장소 변경");
note("1b_change", { saved_notice: await savePlace("수성못 상화동산 입구", "대구 수성구 무학로 42", "입구 안내판 앞"), ...state() });
say("   바뀐 것 없이 같은 값으로 다시 저장");
note("1c_same_again", { saved_notice: await savePlace("수성못 상화동산 입구", "대구 수성구 무학로 42", "입구 안내판 앞"), ...state() });
await pa.screenshot({ path: `${OUT}/com05_1_a_saved.jpg`, quality: 60, fullPage: true });

// 2) 권한
say("2) 참여자 B·대기자 D·비로그인이 장소 변경 시도");
const evil = { name: "엉뚱한 장소", address: "서울", guide: "바꿔 봄" };
note("2a_B_participant", { ...(({ http, code }) => ({ http, code }))(await call(`/companion-posts/${P}/meeting-place`, tok.b, "PUT", evil)) });
note("2b_D_pending", { ...(({ http, code }) => ({ http, code }))(await call(`/companion-posts/${P}/meeting-place`, tok.d, "PUT", evil)) });
note("2c_anonymous", { http: (await call(`/companion-posts/${P}/meeting-place`, null, "PUT", evil)).http });
note("2d_after_attempts", { place_name: (await call(`/companion-posts/${P}/meeting-place`, tok.c)).body?.name, ...state() });

// 3) 알림 API·시스템 메시지 본문
say("3) 알림(API)·시스템 메시지 본문");
const nb = await call("/me/notifications", tok.b);
note("3a_B_notifications_api", { http: nb.http, items: (nb.body?.items ?? []).map((i) => `${i.type}${i.ref_id ? ":" + String(i.ref_id).slice(0, 8) : ""}`) });
note("3b_system_messages", { bodies: psql(`SELECT string_agg(body, ' / ' ORDER BY seq) FROM public.chat_messages WHERE room_id='${R}' AND msg_type='system'`) });
const pb = await (await browser.newContext(mobile)).newPage();
await login(pb, mail("b"));
await pb.goto(`${WEB}/notifications`);
await pb.waitForLoadState("networkidle");
note("3c_notifications_page", { status: (await pb.title()), text: (await pb.locator("body").innerText()).replace(/\s+/g, " ").slice(0, 120) });

// 4) 지도 실패: 좌표를 넣고(API) B 화면에서 확인
say("4) 좌표 있는 장소로 바꾼 뒤 B 화면: 카카오 키 없음(SDK 실패) → 대체 지도, 대체 지도 타일까지 막기");
note("4a_set_coords_api", { http: (await call(`/companion-posts/${P}/meeting-place`, tok.a, "PUT", { name: "수성못 상화동산 입구", address: "대구 수성구 무학로 42", guide: "입구 안내판 앞", lat: 35.8268, lng: 128.6177 })).http, ...state() });
const kakaoReq = [];
pb.on("request", (r) => { if (/kakao/.test(r.url())) kakaoReq.push(r.url().slice(0, 60)); });
await pb.goto(`${WEB}/companions/${P}`);
await pb.waitForLoadState("networkidle");
await pb.waitForTimeout(1500);
const view = async () => ({
  name: await pb.getByText("수성못 상화동산 입구").count(),
  address: await pb.getByText("대구 수성구 무학로 42").count(),
  guide: await pb.getByText("입구 안내판 앞").count(),
  leaflet_map: await pb.locator(".leaflet-container").count(),
  tiles_loaded: await pb.locator(".leaflet-tile-loaded").count(),
});
note("4b_B_view_sdk_failed", { ...(await view()), kakao_requests: kakaoReq.length });
await pb.screenshot({ path: `${OUT}/com05_2_b_map_fallback.jpg`, quality: 60, fullPage: true });
await pb.route(/tile\.openstreetmap\.org|kakao/, (route) => route.abort());
await pb.reload();
await pb.waitForLoadState("networkidle");
await pb.waitForTimeout(1500);
note("4c_B_view_all_maps_blocked", await view());
await pb.screenshot({ path: `${OUT}/com05_3_b_map_blocked.jpg`, quality: 60, fullPage: true });

await browser.close();
writeFileSync(`${OUT}/com05_result.json`, JSON.stringify(log, null, 2));
say("=== COM-TC-05 끝. 결과 파일: com05_result.json ===");
