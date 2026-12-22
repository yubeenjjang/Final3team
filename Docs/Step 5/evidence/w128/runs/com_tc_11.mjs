// COM-TC-11: 실시간 연결 끊김 중 전송, 같은 client_message_id 재전송
// 기대: 전송 실패 안내 1건, 같은 message_id의 DB 행·화면 표시 각 1건. 끊긴 동안 축제 목록·귀가 요청은 정상
// 사람: A·B 친구, 1:1 방. B 화면은 Playwright routeWebSocket으로 채팅 소켓을 중계하다가 끊는다
// 실행: run_test.sh com_tc_11 (W128_PW·W128_CHROME·W128_OUT 환경 변수 필요)
import { chromium, devices } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";

const WEB = "http://127.0.0.1:13002";
const API = "http://127.0.0.1:18002/api/v1";
const WS = "ws://127.0.0.1:18002/api/v1/ws/chat";
const PW = process.env.W128_PW;
const OUT = process.env.W128_OUT;
const RUN = Date.now().toString(36);
const FEST = "fst_01M835B0YX97K2YDP3DFZATPY5";
const mail = (k) => `w128-com11${k}-${RUN}@example.test`;
const log = [];
const t0 = Date.now();
const say = (msg) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1).padStart(5)}s] ${msg}`);
const note = (step, v) => { log.push({ step, ...v }); say(`  └ 기록 ${step}: ${JSON.stringify(v).slice(0, 420)}`); };
const psql = (sql) => execFileSync("docker", ["exec", "-i", "nolw128-db", "psql", "-U", "postgres", "-d", "noldaga", "-At", "-F", "|", "-v", "ON_ERROR_STOP=1"], { input: sql }).toString().trim();
const json = { "Content-Type": "application/json" };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function call(path, tok, method = "GET", body) {
  const r = await fetch(`${API}${path}`, { method, headers: { ...json, ...(tok ? { Authorization: `Bearer ${tok}` } : {}) }, body: body ? JSON.stringify(body) : undefined });
  const b = await r.json().catch(() => null);
  return { http: r.status, code: b?.error?.code, body: b };
}
const hc = (r) => `${r.http}${r.code ? ":" + r.code : ""}`;
async function socket(tok, roomId) {
  const t = await call("/ws-tickets", tok, "POST", {});
  const ws = new WebSocket(`${WS}?ticket=${encodeURIComponent(t.body.ticket)}`);
  const ev = [];
  ws.addEventListener("message", (e) => { try { ev.push(JSON.parse(String(e.data))); } catch {} });
  await new Promise((res) => { ws.addEventListener("open", res); ws.addEventListener("close", res); });
  ws.send(JSON.stringify({ type: "subscribe", room_id: roomId, after_seq: 0 }));
  await sleep(600);
  return { ws, ev };
}
const rows = (room, text) => Number(psql(`SELECT count(*) FROM public.chat_messages WHERE room_id='${room}' AND body='${text}'`));
const tok = {}, ids = {};

say("=== COM-TC-11 시작 (main 5f2a24a, 시험 묶음 nolw128) ===");
for (const k of ["a", "b"]) {
  ids[k] = (await fetch(`${API}/auth/signup`, { method: "POST", headers: json, body: JSON.stringify({ email: mail(k), password: PW, display_name: `${k}11${RUN}`.slice(0, 12), birth_year: 1993, gender: "male" }) }).then((r) => r.json())).user_id;
  tok[k] = (await fetch(`${API}/auth/login`, { method: "POST", headers: json, body: JSON.stringify({ email: mail(k), password: PW }) }).then((r) => r.json())).access_token;
  await call("/me/festival-preferences", tok[k], "PUT", { scenarios: [], skip: true });
}
const fr = await call("/friend-requests", tok.a, "POST", { to_user_id: ids.b });
await call(`/friend-requests/${fr.body.request_id}/accept`, tok.b, "POST");
const room = (await call("/chat-rooms", tok.a, "POST", { type: "direct", friend_id: ids.b })).body.room_id;
say("A·B 친구, 1:1 방 준비");

// B 화면: 채팅 소켓을 중계(끊기 가능)
const headed = process.env.W128_HEADED === "1";
const browser = await chromium.launch({ executablePath: process.env.W128_CHROME, headless: !headed, slowMo: headed ? 200 : 0 });
const pb = await (await browser.newContext({ ...devices["iPhone 13"], locale: "ko-KR", timezoneId: "Asia/Seoul" })).newPage();
let blocked = false; const live = []; let wsAttempts = 0;
await pb.routeWebSocket(/\/ws\/chat/, (ws) => {
  wsAttempts += 1;
  if (blocked) { ws.close({ code: 4000, reason: "w128 차단" }); return; }
  const server = ws.connectToServer();
  live.push({ ws, server });
});
await pb.goto(`${WEB}/auth/login`);
await pb.fill('input[name="email"]', mail("b"));
await pb.fill('input[name="password"]', PW);
await pb.locator('form button[type="submit"]').click();
await pb.waitForURL((u) => !u.pathname.startsWith("/auth/login"), { timeout: 15000 });
await pb.goto(`${WEB}/chats/${room}`);
await pb.waitForLoadState("networkidle");
await pb.waitForTimeout(2000);
const count = async (text) => pb.getByText(text, { exact: true }).count();

// 1) 같은 client_message_id 재전송(서버 계약)
say("1) A가 같은 client_message_id로 3번 전송(같은 소켓 2번 + 새 소켓 1번)");
const cid = `w128c11-dup-${RUN}`.slice(0, 40);
const s1 = await socket(tok.a, room);
s1.ws.send(JSON.stringify({ type: "send", room_id: room, client_message_id: cid, body: "중복 시험 메시지" }));
await sleep(500);
s1.ws.send(JSON.stringify({ type: "send", room_id: room, client_message_id: cid, body: "중복 시험 메시지" }));
await sleep(800);
s1.ws.close();
const s2 = await socket(tok.a, room);
s2.ws.send(JSON.stringify({ type: "send", room_id: room, client_message_id: cid, body: "중복 시험 메시지" }));
await sleep(800);
s2.ws.close();
const acks = [...s1.ev, ...s2.ev].filter((e) => e.type === "ack").map((e) => `${e.message_id}/${e.seq}`);
const sameIdOtherBody = await socket(tok.a, room);
sameIdOtherBody.ws.send(JSON.stringify({ type: "send", room_id: room, client_message_id: cid, body: "본문이 다른 재전송" }));
await sleep(800); sameIdOtherBody.ws.close();
await pb.waitForTimeout(1000);
note("1_duplicate_client_id", {
  acks, same_message_id: new Set(acks.map((a) => a.split("/")[0])).size === 1,
  db_rows: rows(room, "중복 시험 메시지"), db_rows_cid: psql(`SELECT count(*) FROM public.chat_messages WHERE room_id='${room}' AND client_message_id='${cid}'`),
  other_body_events: sameIdOtherBody.ev.filter((e) => e.type !== "subscribed").map((e) => e.type + (e.code ? ":" + e.code : "") + (e.message_id ? ":" + e.message_id : "")),
  other_body_rows: rows(room, "본문이 다른 재전송"),
  b_screen_count: await count("중복 시험 메시지"),
  b_history: ((await call(`/chat-rooms/${room}/messages`, tok.b)).body?.items ?? []).filter((m) => m.body === "중복 시험 메시지").length,
});

// 2) 끊김 중 화면 전송
say("2) B 화면의 채팅 소켓을 끊고(재연결도 막음) 메시지 전송");
blocked = true;
for (const l of live) l.ws.close({ code: 4000, reason: "w128 끊김" });
await pb.waitForTimeout(2500);
const input = pb.getByLabel("메시지 입력");
await input.fill("끊김 중 메시지");
await input.press("Enter");
await pb.waitForTimeout(1200);
const notice = "실시간 연결을 복구하는 중이에요. 잠시 후 다시 보내 주세요.";
note("2a_send_while_disconnected", {
  ws_attempts_so_far: wsAttempts, notice_count: await count(notice), input_kept: await input.inputValue(),
  db_rows: rows(room, "끊김 중 메시지"), header: (await pb.locator("main").innerText()).replace(/\s+/g, " ").slice(0, 80),
});
await pb.screenshot({ path: `${OUT}/com11_1_b_disconnected_send.jpg`, quality: 60, fullPage: true });
await input.press("Enter");
await pb.waitForTimeout(800);
note("2b_send_again_while_disconnected", { notice_count: await count(notice), db_rows: rows(room, "끊김 중 메시지") });

// 3) 끊긴 동안 다른 기능
say("3) 끊긴 동안 축제 목록·귀가 요청(모의 경로)과 축제 화면");
const fl = await call("/festivals", tok.b);
const rt = await call("/routes/return", tok.b, "POST", { request_id: `w128c11-${RUN}`, festival_id: FEST, destination: { type: "place", lat: 35.1796, lng: 129.0756 }, travel_mode: "transit" });
const p2 = await pb.context().newPage();
await p2.goto(`${WEB}/festivals`);
await p2.waitForLoadState("networkidle");
await p2.waitForTimeout(1200);
note("3_other_features", {
  festival_api: `${hc(fl)} n=${fl.body?.items?.length}`, return_route: `${hc(rt)} ${rt.body?.status ?? ""}`,
  festival_screen_cards: await p2.locator('a[href^="/festivals/fst_"]').count(),
});
await p2.screenshot({ path: `${OUT}/com11_2_b_festivals_while_disconnected.jpg`, quality: 60 });
await p2.close();

// 4) 복구 뒤 전송
say("4) 소켓 막힘을 풀고 재연결 기다린 뒤 같은 내용 전송");
blocked = false;
for (let i = 0; i < 30 && !(await pb.getByText("실시간 연결됨").count()); i++) await pb.waitForTimeout(1000);
const reconnected = await pb.getByText("실시간 연결됨").count();
await input.fill("끊김 중 메시지");
await input.press("Enter");
await pb.waitForTimeout(1500);
note("4_after_reconnect", {
  reconnected: reconnected > 0, ws_attempts: wsAttempts, db_rows: rows(room, "끊김 중 메시지"),
  b_screen_count: await count("끊김 중 메시지"), notice_count: await count(notice),
  a_history: ((await call(`/chat-rooms/${room}/messages`, tok.a)).body?.items ?? []).map((m) => m.body),
});
await pb.screenshot({ path: `${OUT}/com11_3_b_after_reconnect.jpg`, quality: 60, fullPage: true });

await browser.close();
writeFileSync(`${OUT}/com11_result.json`, JSON.stringify(log, null, 2));
say("=== COM-TC-11 끝. 결과 파일: com11_result.json ===");
