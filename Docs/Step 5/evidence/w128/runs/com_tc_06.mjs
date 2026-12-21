// COM-TC-06: 동행 승인 후 친구 목록 확인, 친구 신청·수락·삭제·차단
// 기대: 동행만으로 친구 0명. 차단 뒤 신청·메시지·초대 거절
// 사람: A, B(동행 승인 → 친구 → 차단 대상), C(A·B 공통 친구, 단체방 초대 확인용)
// 실행: run_test.sh com_tc_06 (W128_PW·W128_CHROME·W128_OUT 환경 변수 필요)
import { chromium, devices } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";

const WEB = "http://127.0.0.1:13002";
const API = "http://127.0.0.1:18002/api/v1";
const WS = "ws://127.0.0.1:18002/api/v1/ws/chat";
const PW = process.env.W128_PW;
const OUT = process.env.W128_OUT;
const RUN = Date.now().toString(36);
const FEST = "fst_01M835B7EV224XPNKDJ9C2MMKS";
const mail = (k) => `w128-com06${k}-${RUN}@example.test`;
const nick = (k) => `${k}6${RUN}`.slice(0, 12);
const log = [];
const t0 = Date.now();
const say = (msg) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1).padStart(5)}s] ${msg}`);
const note = (step, v) => { log.push({ step, ...v }); say(`  └ 기록 ${step}: ${JSON.stringify(v).slice(0, 330)}`); };
const psql = (sql) => execFileSync("docker", ["exec", "-i", "nolw128-db", "psql", "-U", "postgres", "-d", "noldaga", "-At", "-F", "|", "-v", "ON_ERROR_STOP=1"], { input: sql }).toString().trim();
const json = { "Content-Type": "application/json" };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function call(path, tok, method = "GET", body) {
  const r = await fetch(`${API}${path}`, { method, headers: { ...json, ...(tok ? { Authorization: `Bearer ${tok}` } : {}) }, body: body ? JSON.stringify(body) : undefined });
  const b = await r.json().catch(() => null);
  return { http: r.status, code: b?.error?.code, body: b };
}
const hc = (r) => `${r.http}${r.code ? ":" + r.code : ""}`;
async function wsSend(tok, roomId, text) {
  const t = await call("/ws-tickets", tok, "POST", {});
  const ws = new WebSocket(`${WS}?ticket=${encodeURIComponent(t.body.ticket)}`);
  const ev = [];
  ws.addEventListener("message", (e) => { try { ev.push(JSON.parse(String(e.data))); } catch {} });
  await new Promise((res) => { ws.addEventListener("open", res); ws.addEventListener("close", res); });
  ws.send(JSON.stringify({ type: "subscribe", room_id: roomId, after_seq: 0 }));
  await sleep(700);
  ws.send(JSON.stringify({ type: "send", room_id: roomId, client_message_id: `w128c06-${Math.random().toString(36).slice(2, 10)}`, body: text }));
  await sleep(900);
  ws.close();
  return ev.map((e) => e.type + (e.code ? ":" + e.code : "") + (e.reason ? ":" + e.reason : "") + (e.status ? ":" + e.status : ""));
}
const tok = {}, ids = {};
const friendsOf = async (k) => (await call("/me/friends", tok[k])).body?.items?.length;
const friendRows = (a, b) => Number(psql(`SELECT count(*) FROM public.friendships WHERE (user_a='${ids[a]}' AND user_b='${ids[b]}') OR (user_a='${ids[b]}' AND user_b='${ids[a]}')`));
async function login(page, email) {
  await page.goto(`${WEB}/auth/login`);
  await page.fill('input[name="email"]', email);
  await page.fill('input[name="password"]', PW);
  await page.locator('form button[type="submit"]').click();
  await page.waitForURL((u) => !u.pathname.startsWith("/auth/login"), { timeout: 15000 });
  await page.waitForLoadState("networkidle");
}

say("=== COM-TC-06 시작 (main 5f2a24a, 시험 묶음 nolw128) ===");
for (const k of ["a", "b", "c"]) {
  ids[k] = (await fetch(`${API}/auth/signup`, { method: "POST", headers: json, body: JSON.stringify({ email: mail(k), password: PW, display_name: nick(k), birth_year: 1993, gender: "female" }) }).then((r) => r.json())).user_id;
  tok[k] = (await fetch(`${API}/auth/login`, { method: "POST", headers: json, body: JSON.stringify({ email: mail(k), password: PW }) }).then((r) => r.json())).access_token;
  await call("/me/festival-preferences", tok[k], "PUT", { scenarios: [], skip: true });
}
say(`계정 A(${nick("a")})·B(${nick("b")})·C(${nick("c")})`);

// 1) 동행 승인만으로는 친구가 아님
say("1) A 글에 B 신청 → 승인. 같은 동행방 멤버가 돼도 친구는 0명이어야 함");
const post = (await call("/companion-posts", tok.a, "POST", { festival_id: FEST, meet_at: "2026-12-30T18:00:00+09:00", capacity: 2, gender_pref: "any" })).body;
const appB = (await call(`/companion-posts/${post.post_id}/applications`, tok.b, "POST", {})).body.application_id;
await call(`/companion-applications/${appB}/approve`, tok.a, "POST");
note("1_after_companion", { a_friends: await friendsOf("a"), b_friends: await friendsOf("b"), friendship_rows: friendRows("a", "b"), friend_requests: Number(psql(`SELECT count(*) FROM public.friend_requests WHERE '${ids.b}' IN (from_user, to_user)`).split("\n")[0] || 0) });

const headed = process.env.W128_HEADED === "1";
const browser = await chromium.launch({ executablePath: process.env.W128_CHROME, headless: !headed, slowMo: headed ? 250 : 0 });
const mobile = { ...devices["iPhone 13"], locale: "ko-KR", timezoneId: "Asia/Seoul" };
const pa = await (await browser.newContext(mobile)).newPage();
await login(pa, mail("a"));

// 2) 검색·신청(화면)
say("2) A 화면: 닉네임 일부로 검색(0건이어야) → 정확한 닉네임 검색 → 친구 신청");
await pa.goto(`${WEB}/friends`);
await pa.waitForLoadState("networkidle");
const search = async (q) => {
  await pa.getByLabel("닉네임 검색").fill(q);
  await pa.getByLabel("닉네임 검색").press("Enter");
  await pa.waitForTimeout(1200);
  return await pa.getByRole("button", { name: "친구 신청" }).count();
};
note("2a_partial_search", { query: nick("b").slice(0, 6), request_buttons: await search(nick("b").slice(0, 6)), api: (await call(`/users/search?nickname=${nick("b").slice(0, 6)}`, tok.a)).body?.items?.length });
note("2b_exact_search", { request_buttons: await search(nick("b")) });
await pa.getByRole("button", { name: "친구 신청" }).first().click();
await pa.waitForTimeout(1200);
note("2c_requested", { notice: await pa.getByText("친구 신청을 보냈어요.").count(), dup_request: hc(await call("/friend-requests", tok.a, "POST", { to_user_id: ids.b })), self_request: hc(await call("/friend-requests", tok.a, "POST", { to_user_id: ids.a })) });
await pa.screenshot({ path: `${OUT}/com06_1_a_requested.jpg`, quality: 60, fullPage: true });

// 3) 수락(화면)
say("3) B 화면: 받은 신청 탭 → 수락");
const pb = await (await browser.newContext(mobile)).newPage();
await login(pb, mail("b"));
await pb.goto(`${WEB}/friends`);
await pb.waitForLoadState("networkidle");
await pb.getByRole("tab").nth(1).click();
await pb.waitForTimeout(1000);
await pb.getByRole("button", { name: "수락" }).first().click();
await pb.waitForTimeout(1500);
note("3_accepted", { notice: await pb.getByText("친구 신청을 수락했어요.").count(), a_friends: await friendsOf("a"), b_friends: await friendsOf("b"), friendship_rows: friendRows("a", "b"), again_after_friends: hc(await call("/friend-requests", tok.b, "POST", { to_user_id: ids.a })) });

// 4) 삭제(화면)
say("4) A 화면: 친구 목록에서 B 삭제 → 양쪽 0명, 다시 삭제해도 204");
await pa.goto(`${WEB}/friends`);
await pa.waitForLoadState("networkidle");
await pa.getByRole("button", { name: `${nick("b")} 삭제` }).click();
await pa.waitForTimeout(1500);
note("4_deleted", { notice: await pa.getByText("친구를 삭제했어요.").count(), a_friends: await friendsOf("a"), b_friends: await friendsOf("b"), friendship_rows: friendRows("a", "b"), delete_again: (await call(`/me/friends/${ids.b}`, tok.a, "DELETE")).http, direct_room_after_delete: hc(await call("/chat-rooms", tok.a, "POST", { type: "direct", friend_id: ids.b })) });

// 5) 다시 친구 + 1:1 방 + C와 공통 친구 → A가 B 차단(화면)
say("5) 다시 친구가 되고 1:1 방 대화, C는 A·B와 친구. 그다음 A 화면에서 B 차단");
const fr = async (x, y) => { const r = await call("/friend-requests", tok[x], "POST", { to_user_id: ids[y] }); await call(`/friend-requests/${r.body.request_id}/accept`, tok[y], "POST"); };
await fr("a", "b"); await fr("c", "a"); await fr("c", "b");
const direct = (await call("/chat-rooms", tok.a, "POST", { type: "direct", friend_id: ids.b })).body.room_id;
note("5a_before_block", { a_friends: await friendsOf("a"), direct_room: direct, b_send: await wsSend(tok.b, direct, "차단 전 메시지") });
await pa.goto(`${WEB}/friends`);
await pa.waitForLoadState("networkidle");
await pa.getByRole("button", { name: `${nick("b")} 차단` }).click();
await pa.waitForTimeout(1500);
await pa.screenshot({ path: `${OUT}/com06_2_a_blocked.jpg`, quality: 60, fullPage: true });
note("5b_blocked", {
  notice: await pa.getByText("사용자를 차단했어요.", { exact: false }).count(),
  friendship_rows: friendRows("a", "b"), a_friends: await friendsOf("a"), b_friends: await friendsOf("b"),
  direct_room_status: psql(`SELECT status FROM public.chat_rooms WHERE room_id='${direct}'`),
  companion_room_status: psql(`SELECT r.status || ' / B ' || m.status FROM public.chat_rooms r JOIN public.chat_members m ON m.room_id=r.room_id AND m.user_id='${ids.b}' WHERE r.room_id='${post.room_id}'`),
});

// 6) 차단 뒤 거절 확인
say("6) 차단 뒤: 검색·친구 신청·1:1 메시지·새 1:1 방·단체방 초대·동행 신청");
note("6a_b_search_a", { items: (await call(`/users/search?nickname=${nick("a")}`, tok.b)).body?.items?.length });
note("6b_b_request_a", { result: hc(await call("/friend-requests", tok.b, "POST", { to_user_id: ids.a })) });
note("6c_a_request_b", { result: hc(await call("/friend-requests", tok.a, "POST", { to_user_id: ids.b })) });
note("6d_b_send_direct", { events: await wsSend(tok.b, direct, "차단 뒤 메시지"), saved: Number(psql(`SELECT count(*) FROM public.chat_messages WHERE room_id='${direct}' AND body='차단 뒤 메시지'`)) });
note("6e_b_history_direct", { result: hc(await call(`/chat-rooms/${direct}/messages`, tok.b)) });
note("6f_new_direct_room", { a_to_b: hc(await call("/chat-rooms", tok.a, "POST", { type: "direct", friend_id: ids.b })), b_to_a: hc(await call("/chat-rooms", tok.b, "POST", { type: "direct", friend_id: ids.a })) });
const groupC = await call("/chat-rooms", tok.c, "POST", { type: "friend_group", name: "공통 친구방", invitee_ids: [ids.a, ids.b] });
note("6g_c_group_with_a_and_b", { result: hc(groupC), members: groupC.body?.room_id ? psql(`SELECT string_agg(CASE user_id WHEN '${ids.a}' THEN 'A' WHEN '${ids.b}' THEN 'B' WHEN '${ids.c}' THEN 'C' END || ':' || status, ',') FROM public.chat_members WHERE room_id='${groupC.body.room_id}'`) : null });
const groupA = await call("/chat-rooms", tok.c, "POST", { type: "friend_group", name: "A만 초대", invitee_ids: [ids.a, ids.c] });
note("6h_a_invites_b_to_group", { create: hc(groupA), invite: groupA.body?.room_id ? hc(await call(`/chat-rooms/${groupA.body.room_id}/invitations`, tok.a, "POST", { invitee_ids: [ids.b] })) : "방 없음" });
const post2 = (await call("/companion-posts", tok.a, "POST", { festival_id: FEST, meet_at: "2026-12-30T19:00:00+09:00", capacity: 2, gender_pref: "any" })).body;
note("6i_b_apply_a_post", { result: hc(await call(`/companion-posts/${post2.post_id}/applications`, tok.b, "POST", {})) });
note("6j_b_sees_block", { b_blocks_list: hc(await call("/me/blocks", tok.b)), b_view: JSON.stringify((await call("/me/blocks", tok.b)).body ?? {}).includes(ids.a) });

// 7) 차단 해제
say("7) A가 차단 해제: 친구 자동 복원 없음, 1:1 방은 닫힌 채");
note("7_unblock", { http: (await call(`/me/blocks/${ids.b}`, tok.a, "DELETE")).http, friendship_rows: friendRows("a", "b"), direct_room_status: psql(`SELECT status FROM public.chat_rooms WHERE room_id='${direct}'`), b_request_now: hc(await call("/friend-requests", tok.b, "POST", { to_user_id: ids.a })) });

await browser.close();
writeFileSync(`${OUT}/com06_result.json`, JSON.stringify(log, null, 2));
say("=== COM-TC-06 끝. 결과 파일: com06_result.json ===");
