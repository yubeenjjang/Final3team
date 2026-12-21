// COM-TC-04: 승인 전 사용자로 메시지 조회·만남 장소 조회·실시간 구독
// 기대: API·실시간 채널 모두 거절, 장소 좌표 노출 0건
// 사람: A 작성자, B 대기(승인 전), C 승인(대조군), D 신청 안 함, E 거절됨, F 신청 취소
// 실행: run_test.sh com_tc_04 (W128_PW·W128_CHROME·W128_OUT 환경 변수 필요)
import { chromium, devices } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";

const WEB = "http://127.0.0.1:13002";
const API = "http://127.0.0.1:18002/api/v1";
const WS = "ws://127.0.0.1:18002/api/v1/ws/chat";
const PW = process.env.W128_PW;
const OUT = process.env.W128_OUT;
const RUN = Date.now().toString(36);
const FEST = "fst_01M835B7EV224XPNKDJ9C2MMKS"; // 수성빛예술제 12/24~1/3
const PLACE = { name: "수성못 분수 앞", address: "대구 수성구 두산동", lat: 35.8277123, lng: 128.6185456, guide: "분수 오른쪽 벤치" };
const LAT = "35.8277", LNG = "128.6185";
const mail = (k) => `w128-com04${k}-${RUN}@example.test`;
const log = [];
const t0 = Date.now();
const say = (msg) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1).padStart(5)}s] ${msg}`);
const note = (step, v) => { log.push({ step, ...v }); say(`  └ 기록 ${step}: ${JSON.stringify(v).slice(0, 330)}`); };
const psql = (sql) => execFileSync("docker", ["exec", "-i", "nolw128-db", "psql", "-U", "postgres", "-d", "noldaga", "-At", "-F", "|", "-v", "ON_ERROR_STOP=1"], { input: sql }).toString().trim();
const json = { "Content-Type": "application/json" };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function call(path, tok, method = "GET", body) {
  const r = await fetch(`${API}${path}`, { method, headers: { ...json, ...(tok ? { Authorization: `Bearer ${tok}` } : {}) }, body: body ? JSON.stringify(body) : undefined });
  const text = await r.text();
  let b = null; try { b = JSON.parse(text); } catch {}
  return { http: r.status, code: b?.error?.code, body: b, leaks: text.includes(LAT) || text.includes(LNG) || text.includes(PLACE.name) };
}
// 실시간: 표 받기 → 연결 → 구독(그리고 전송 시도) → 받은 이벤트 모으기
async function realtime(tok, roomId, trySend = false) {
  const t = await call("/ws-tickets", tok, "POST", {});
  if (t.http !== 201) return { ticket_http: t.http };
  const ws = new WebSocket(`${WS}?ticket=${encodeURIComponent(t.body.ticket)}`);
  const events = [];
  let closed = null;
  ws.addEventListener("message", (e) => { try { events.push(JSON.parse(String(e.data))); } catch {} });
  ws.addEventListener("close", (e) => { closed = e.code; });
  await new Promise((res) => { ws.addEventListener("open", res); ws.addEventListener("close", res); });
  if (ws.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify({ type: "subscribe", room_id: roomId, after_seq: 0 }));
    await sleep(1200);
    if (trySend && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ type: "send", room_id: roomId, client_message_id: `w128c04-${RUN}-${Math.random().toString(36).slice(2, 8)}`, body: "승인 전에 보내 봄" }));
      await sleep(1200);
    }
    ws.close();
    await sleep(200);
  }
  const text = JSON.stringify(events);
  return {
    ticket_http: t.http, close_code: closed,
    events: events.map((e) => e.type + (e.code ? `:${e.code}` : "") + (e.reason ? `:${e.reason}` : "")),
    message_events: events.filter((e) => e.type === "message").length,
    leaks: text.includes(LAT) || text.includes(PLACE.name),
  };
}

say("=== COM-TC-04 시작 (main 5f2a24a, 시험 묶음 nolw128) ===");
const tok = {}, ids = {};
for (const k of ["a", "b", "c", "d", "e", "f"]) {
  await fetch(`${API}/auth/signup`, { method: "POST", headers: json, body: JSON.stringify({ email: mail(k), password: PW, display_name: `${k}4${RUN}`.slice(0, 12), birth_year: 1995, gender: "female" }) }).then((r) => r.json()).then((b) => { ids[k] = b.user_id; });
  tok[k] = (await fetch(`${API}/auth/login`, { method: "POST", headers: json, body: JSON.stringify({ email: mail(k), password: PW }) }).then((r) => r.json())).access_token;
  await call("/me/festival-preferences", tok[k], "PUT", { scenarios: [], skip: true });
}
say("계정 6개: A 작성자, B 대기, C 승인, D 신청 안 함, E 거절, F 취소");
const post = (await call("/companion-posts", tok.a, "POST", { festival_id: FEST, meet_at: "2026-12-28T18:00:00+09:00", capacity: 3, gender_pref: "any" })).body;
const P = post.post_id, R = post.room_id;
const app = async (k) => (await call(`/companion-posts/${P}/applications`, tok[k], "POST", {})).body.application_id;
const appB = await app("b"), appC = await app("c"), appE = await app("e"), appF = await app("f");
await call(`/companion-applications/${appC}/approve`, tok.a, "POST");
await call(`/companion-applications/${appE}/reject`, tok.a, "POST");
await call(`/companion-applications/${appF}/cancel`, tok.f, "POST");
note("0_setup", { post_id: P, room_id: R, set_place: (await call(`/companion-posts/${P}/meeting-place`, tok.a, "PUT", PLACE)).http });
const aRt = await realtime(tok.a, R, true);
note("0_author_message", { send_events: aRt.events });
note("0_db", { members: psql(`SELECT string_agg(CASE m.user_id ${["a", "b", "c", "d", "e", "f"].map((k) => `WHEN '${ids[k]}' THEN '${k.toUpperCase()}'`).join(" ")} END || ':' || m.status, ',' ORDER BY m.created_at) FROM public.chat_members m WHERE m.room_id='${R}'`), messages: Number(psql(`SELECT count(*) FROM public.chat_messages WHERE room_id='${R}'`)) });

// 1) API 거절
say("1) API: 장소(A64·방 장소)·메시지 이력·내 방 목록·글 상세를 6명으로 조회");
for (const k of ["b", "d", "e", "f", "c", "a"]) {
  const who = { b: "B대기", d: "D미신청", e: "E거절", f: "F취소", c: "C승인(대조)", a: "A작성자(대조)" }[k];
  const place = await call(`/companion-posts/${P}/meeting-place`, tok[k]);
  const roomPlace = await call(`/chat-rooms/${R}/meeting-place`, tok[k]);
  const msgs = await call(`/chat-rooms/${R}/messages`, tok[k]);
  const rooms = await call("/me/chat-rooms", tok[k]);
  const detail = await call(`/companion-posts/${P}`, tok[k]);
  note(`1_${who}`, {
    post_place: `${place.http}${place.code ? ":" + place.code : ""}`, room_place: `${roomPlace.http}${roomPlace.code ? ":" + roomPlace.code : ""}`,
    messages: `${msgs.http}${msgs.code ? ":" + msgs.code : ""}${msgs.body?.items ? " n=" + msgs.body.items.length : ""}`,
    room_in_my_list: JSON.stringify(rooms.body ?? {}).includes(R), detail_http: detail.http,
    leaks_place: place.leaks || roomPlace.leaks || msgs.leaks || detail.leaks || rooms.leaks,
  });
}
const anon = await call(`/companion-posts/${P}/meeting-place`, null);
note("1_비로그인", { post_place: anon.http, messages: (await call(`/chat-rooms/${R}/messages`, null)).http, ticket: (await call("/ws-tickets", null, "POST", {})).http, leaks_place: anon.leaks });

// 2) 실시간 거절
say("2) 실시간: 표 받기 → 구독 → (전송 시도) — B·D·E·F, 대조로 C");
for (const k of ["b", "d", "e", "f", "c"]) note(`2_realtime_${k.toUpperCase()}`, await realtime(tok[k], R, k !== "c"));
note("2_messages_after", { count: Number(psql(`SELECT count(*) FROM public.chat_messages WHERE room_id='${R}'`)), from_outsiders: Number(psql(`SELECT count(*) FROM public.chat_messages WHERE room_id='${R}' AND sender_id IN ('${ids.b}','${ids.d}','${ids.e}','${ids.f}')`)) });
const forged = await (async () => {
  const ws = new WebSocket(`${WS}?ticket=forged-${RUN}`);
  let code = null;
  await new Promise((res) => ws.addEventListener("close", (e) => { code = e.code; res(); }));
  return code;
})();
note("2_forged_ticket", { close_code: forged });

// 3) 화면: B가 동행 상세와 채팅방 주소를 직접 열기
say("3) 화면: 대기 중인 B가 동행 상세·채팅방 주소를 직접 열기");
const headed = process.env.W128_HEADED === "1";
const browser = await chromium.launch({ executablePath: process.env.W128_CHROME, headless: !headed, slowMo: headed ? 250 : 0 });
const ctx = await browser.newContext({ ...devices["iPhone 13"], locale: "ko-KR", timezoneId: "Asia/Seoul" });
const page = await ctx.newPage();
const seen = [];
page.on("response", async (r) => { if (r.url().includes("/api/v1/")) { const t = await r.text().catch(() => ""); if (t.includes(LAT) || t.includes(PLACE.name)) seen.push(r.url()); } });
await page.goto(`${WEB}/auth/login`);
await page.fill('input[name="email"]', mail("b"));
await page.fill('input[name="password"]', PW);
await page.locator('form button[type="submit"]').click();
await page.waitForURL((u) => !u.pathname.startsWith("/auth/login"), { timeout: 15000 });
await page.goto(`${WEB}/companions/${P}`);
await page.waitForLoadState("networkidle");
await page.waitForTimeout(800);
const lockText = await page.getByText("승인된 참여자만 만남 장소를 볼 수 있어요.").count();
await page.screenshot({ path: `${OUT}/com04_1_b_detail.jpg`, quality: 60, fullPage: true });
await page.goto(`${WEB}/chats/${R}`);
await page.waitForLoadState("networkidle");
await page.waitForTimeout(2500);
const chatBody = await page.locator("main").innerText().catch(() => "");
await page.screenshot({ path: `${OUT}/com04_2_b_chatroom.jpg`, quality: 60, fullPage: true });
note("3_screen_B", { lock_text: lockText, chat_page_shows_author_message: chatBody.includes("승인 전에 보내 봄"), chat_page_text: chatBody.replace(/\s+/g, " ").slice(0, 160), place_in_any_response: seen });

// 4) 승인 뒤에는 열리는지(거절이 상태 때문인지 확인)
say("4) A가 B를 승인한 뒤 같은 요청 다시");
await call(`/companion-applications/${appB}/approve`, tok.a, "POST");
const after = await call(`/companion-posts/${P}/meeting-place`, tok.b);
const afterMsgs = await call(`/chat-rooms/${R}/messages`, tok.b);
note("4_B_after_approve", { post_place: after.http, has_coords: after.body?.lat != null, messages: `${afterMsgs.http} n=${afterMsgs.body?.items?.length}`, realtime: (await realtime(tok.b, R)).events.slice(0, 4) });
await browser.close();

writeFileSync(`${OUT}/com04_result.json`, JSON.stringify(log, null, 2));
say("=== COM-TC-04 끝. 결과 파일: com04_result.json ===");
