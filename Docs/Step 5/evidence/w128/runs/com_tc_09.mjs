// COM-TC-09: 단체방 방장 퇴장, 친구 삭제 후 기존 대화
// 기대: 방장 승계 1명, 보존 정책대로 열람, 무단 재입장 거절
// 사람: A(방장, B·C·D와 친구), 단체방 입장 순서 C → B → D. 친구 삭제는 A–B 1:1 방으로 본다
// 실행: run_test.sh com_tc_09 (W128_PW·W128_CHROME·W128_OUT 환경 변수 필요)
import { chromium, devices } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";

const WEB = "http://127.0.0.1:13002";
const API = "http://127.0.0.1:18002/api/v1";
const WS = "ws://127.0.0.1:18002/api/v1/ws/chat";
const PW = process.env.W128_PW;
const OUT = process.env.W128_OUT;
const RUN = Date.now().toString(36);
const mail = (k) => `w128-com09${k}-${RUN}@example.test`;
const log = [];
const t0 = Date.now();
const say = (msg) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1).padStart(5)}s] ${msg}`);
const note = (step, v) => { log.push({ step, ...v }); say(`  └ 기록 ${step}: ${JSON.stringify(v).slice(0, 360)}`); };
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
  ws.send(JSON.stringify({ type: "send", room_id: roomId, client_message_id: `w128c09-${Math.random().toString(36).slice(2, 10)}`, body: text }));
  await sleep(900);
  ws.close();
  return { events: [...new Set(ev.map((e) => e.type + (e.code ? ":" + e.code : "")))], saved: Number(psql(`SELECT count(*) FROM public.chat_messages WHERE room_id='${roomId}' AND body='${text}'`)) };
}
const tok = {}, ids = {};
const L = (k) => k.toUpperCase();
const who = (room) => psql(`SELECT string_agg(CASE user_id ${["a", "b", "c", "d"].map((k) => `WHEN '${ids[k]}' THEN '${L(k)}'`).join(" ")} END || ':' || role || ':' || status, ',' ORDER BY joined_at NULLS LAST, user_id) FROM public.chat_members WHERE room_id='${room}'`);
const owner = (room) => psql(`SELECT CASE owner_id ${["a", "b", "c", "d"].map((k) => `WHEN '${ids[k]}' THEN '${L(k)}'`).join(" ")} END || ' / owner 역할 ' || (SELECT count(*) FROM public.chat_members WHERE room_id='${room}' AND role='owner' AND status='joined') || '명' FROM public.chat_rooms WHERE room_id='${room}'`);

say("=== COM-TC-09 시작 (main 5f2a24a, 시험 묶음 nolw128) ===");
for (const k of ["a", "b", "c", "d"]) {
  ids[k] = (await fetch(`${API}/auth/signup`, { method: "POST", headers: json, body: JSON.stringify({ email: mail(k), password: PW, display_name: `${k}9${RUN}`.slice(0, 12), birth_year: 1992, gender: "male" }) }).then((r) => r.json())).user_id;
  tok[k] = (await fetch(`${API}/auth/login`, { method: "POST", headers: json, body: JSON.stringify({ email: mail(k), password: PW }) }).then((r) => r.json())).access_token;
  await call("/me/festival-preferences", tok[k], "PUT", { scenarios: [], skip: true });
}
for (const k of ["b", "c", "d"]) { const r = await call("/friend-requests", tok.a, "POST", { to_user_id: ids[k] }); await call(`/friend-requests/${r.body.request_id}/accept`, tok[k], "POST"); }
const G = (await call("/chat-rooms", tok.a, "POST", { type: "friend_group", name: "승계 시험방", invitee_ids: [ids.b, ids.c, ids.d] })).body.room_id;
for (const k of ["c", "b", "d"]) { await call(`/chat-rooms/${G}/accept`, tok[k], "POST"); await sleep(300); }
await wsSend(tok.a, G, "방장 A의 메시지");
say("A는 B·C·D와 친구. 단체방 입장 순서 C → B → D, A가 메시지 1건");
note("0_group", { members: who(G), owner: owner(G) });

// 1) 방장 A가 화면에서 나가기
say("1) A 화면: 단체방 [채팅방 나가기]");
const headed = process.env.W128_HEADED === "1";
const browser = await chromium.launch({ executablePath: process.env.W128_CHROME, headless: !headed, slowMo: headed ? 250 : 0 });
const mobile = { ...devices["iPhone 13"], locale: "ko-KR", timezoneId: "Asia/Seoul" };
const login = async (page, email) => {
  await page.goto(`${WEB}/auth/login`);
  await page.fill('input[name="email"]', email);
  await page.fill('input[name="password"]', PW);
  await page.locator('form button[type="submit"]').click();
  await page.waitForURL((u) => !u.pathname.startsWith("/auth/login"), { timeout: 15000 });
  await page.waitForLoadState("networkidle");
};
const pa = await (await browser.newContext(mobile)).newPage();
await login(pa, mail("a"));
await pa.goto(`${WEB}/chats/${G}`);
await pa.waitForLoadState("networkidle");
await pa.waitForTimeout(1000);
await pa.getByRole("button", { name: "채팅방 나가기" }).click();
await pa.waitForTimeout(1800);
note("1_after_owner_leave", { a_page: new URL(pa.url()).pathname, members: who(G), owner: owner(G), system_msgs: psql(`SELECT string_agg(body, ' / ' ORDER BY seq) FROM public.chat_messages WHERE room_id='${G}' AND msg_type='system'`) });

// 2) 나간 A의 무단 재입장·권한
say("2) 나간 A: 다시 수락·이력·전송·초대·이름 변경");
note("2_left_A", {
  accept_again: hc(await call(`/chat-rooms/${G}/accept`, tok.a, "POST")),
  history: hc(await call(`/chat-rooms/${G}/messages`, tok.a)),
  send: await wsSend(tok.a, G, "나간 뒤 A 메시지"),
  invite: hc(await call(`/chat-rooms/${G}/invitations`, tok.a, "POST", { invitee_ids: [ids.b] })),
  rename: hc(await call(`/chat-rooms/${G}`, tok.a, "PATCH", { name: "A가 바꿈" })),
  in_list: JSON.stringify((await call("/me/chat-rooms", tok.a)).body ?? {}).includes(G),
});

// 3) 새 방장 C의 권한, 다른 멤버 권한
say("3) 새 방장 C: 이름 변경 가능, B는 불가. C가 A를 다시 초대하려면 친구여야 함");
note("3a_rename", { c: hc(await call(`/chat-rooms/${G}`, tok.c, "PATCH", { name: "C가 바꿈" })), b: hc(await call(`/chat-rooms/${G}`, tok.b, "PATCH", { name: "B가 바꿈" })) });
note("3b_c_invites_a_not_friend", { result: hc(await call(`/chat-rooms/${G}/invitations`, tok.c, "POST", { invitee_ids: [ids.a] })) });
const fr = await call("/friend-requests", tok.c, "POST", { to_user_id: ids.a }); await call(`/friend-requests/${fr.body.request_id}/accept`, tok.a, "POST");
await wsSend(tok.b, G, "A 없는 동안 B 메시지");
const re = await call(`/chat-rooms/${G}/invitations`, tok.c, "POST", { invitee_ids: [ids.a] });
const acc = await call(`/chat-rooms/${G}/accept`, tok.a, "POST");
await wsSend(tok.c, G, "A 재입장 뒤 C 메시지");
note("3c_reinvite_by_owner", { invite: hc(re), accept: hc(acc), a_history: ((await call(`/chat-rooms/${G}/messages`, tok.a)).body?.items ?? []).map((m) => `${m.msg_type}:${m.body}`), members: who(G), owner: owner(G) });

// 4) 새 방장 C도 나가면 다음 사람
say("4) C도 나감 → 남은 사람 중 먼저 들어온 B가 방장");
note("4_c_leaves", { leave: hc(await call(`/chat-rooms/${G}/leave`, tok.c, "POST")), members: who(G), owner: owner(G) });

// 5) 친구 삭제 뒤 기존 1:1 대화
say("5) A–B 1:1 방 대화 뒤 A 화면에서 B 친구 삭제 → 기존 대화 열람·새 메시지·새 방");
const D = (await call("/chat-rooms", tok.a, "POST", { type: "direct", friend_id: ids.b })).body.room_id;
await wsSend(tok.a, D, "삭제 전 A");
await wsSend(tok.b, D, "삭제 전 B");
await pa.goto(`${WEB}/friends`);
await pa.waitForLoadState("networkidle");
await pa.getByRole("button", { name: `b9${RUN}`.slice(0, 12) + " 삭제" }).click();
await pa.waitForTimeout(1500);
const hA = await call(`/chat-rooms/${D}/messages`, tok.a), hB = await call(`/chat-rooms/${D}/messages`, tok.b);
note("5_after_unfriend", {
  friendship_rows: Number(psql(`SELECT count(*) FROM public.friendships WHERE '${ids.a}' IN (user_a,user_b) AND '${ids.b}' IN (user_a,user_b)`)),
  room_status: psql(`SELECT status FROM public.chat_rooms WHERE room_id='${D}'`),
  a_history: `${hc(hA)} ${JSON.stringify((hA.body?.items ?? []).map((m) => m.body))}`, b_history: `${hc(hB)} n=${hB.body?.items?.length}`,
  b_send: await wsSend(tok.b, D, "삭제 뒤 B"), a_send: await wsSend(tok.a, D, "삭제 뒤 A"),
  new_direct: hc(await call("/chat-rooms", tok.b, "POST", { type: "direct", friend_id: ids.a })),
  c_outsider_history: hc(await call(`/chat-rooms/${D}/messages`, tok.c)),
  shared_group_still: psql(`SELECT status FROM public.chat_members WHERE room_id='${G}' AND user_id='${ids.b}'`),
});
await pa.goto(`${WEB}/chats/${D}`);
await pa.waitForLoadState("networkidle");
await pa.waitForTimeout(1500);
note("5_ui_direct_after_unfriend", { input_enabled: (await pa.getByLabel("메시지 입력").count()) ? await pa.getByLabel("메시지 입력").isEnabled() : null, text: (await pa.locator("main").innerText()).replace(/\s+/g, " ").slice(0, 200) });
await pa.screenshot({ path: `${OUT}/com09_1_a_direct_after_unfriend.jpg`, quality: 60, fullPage: true });

await browser.close();
writeFileSync(`${OUT}/com09_result.json`, JSON.stringify(log, null, 2));
say("=== COM-TC-09 끝. 결과 파일: com09_result.json ===");
