// COM-TC-07: 친구 1:1 방, 친구 2명 단체방 초대 → 1명 수락
// 기대: 수락 전 사람에게 메시지 노출 0건, 입장 이후 메시지만 보임
// 사람: A(방장), B(수락), C(수락 안 함 → 나중에 거절). A는 B·C와 친구
// 실행: run_test.sh com_tc_07 (W128_PW·W128_CHROME·W128_OUT 환경 변수 필요)
import { chromium, devices } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";

const WEB = "http://127.0.0.1:13002";
const API = "http://127.0.0.1:18002/api/v1";
const WS = "ws://127.0.0.1:18002/api/v1/ws/chat";
const PW = process.env.W128_PW;
const OUT = process.env.W128_OUT;
const RUN = Date.now().toString(36);
const mail = (k) => `w128-com07${k}-${RUN}@example.test`;
const nick = (k) => `${k}7${RUN}`.slice(0, 12);
const log = [];
const t0 = Date.now();
const say = (msg) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1).padStart(5)}s] ${msg}`);
const note = (step, v) => { log.push({ step, ...v }); say(`  └ 기록 ${step}: ${JSON.stringify(v).slice(0, 340)}`); };
const psql = (sql) => execFileSync("docker", ["exec", "-i", "nolw128-db", "psql", "-U", "postgres", "-d", "noldaga", "-At", "-F", "|", "-v", "ON_ERROR_STOP=1"], { input: sql }).toString().trim();
const json = { "Content-Type": "application/json" };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function call(path, tok, method = "GET", body) {
  const r = await fetch(`${API}${path}`, { method, headers: { ...json, ...(tok ? { Authorization: `Bearer ${tok}` } : {}) }, body: body ? JSON.stringify(body) : undefined });
  const text = await r.text();
  let b = null; try { b = JSON.parse(text); } catch {}
  return { http: r.status, code: b?.error?.code, body: b, text };
}
const hc = (r) => `${r.http}${r.code ? ":" + r.code : ""}`;
// 실시간 구독해서 받은 메시지 본문 목록
async function rtBodies(tok, roomId) {
  const t = await call("/ws-tickets", tok, "POST", {});
  const ws = new WebSocket(`${WS}?ticket=${encodeURIComponent(t.body.ticket)}`);
  const ev = [];
  ws.addEventListener("message", (e) => { try { ev.push(JSON.parse(String(e.data))); } catch {} });
  await new Promise((res) => { ws.addEventListener("open", res); ws.addEventListener("close", res); });
  ws.send(JSON.stringify({ type: "subscribe", room_id: roomId, after_seq: 0 }));
  await sleep(1200);
  ws.close();
  return { events: [...new Set(ev.map((e) => e.type + (e.code ? ":" + e.code : "")))], bodies: ev.filter((e) => e.type === "message").map((e) => e.body) };
}
async function login(page, email) {
  await page.goto(`${WEB}/auth/login`);
  await page.fill('input[name="email"]', email);
  await page.fill('input[name="password"]', PW);
  await page.locator('form button[type="submit"]').click();
  await page.waitForURL((u) => !u.pathname.startsWith("/auth/login"), { timeout: 15000 });
  await page.waitForLoadState("networkidle");
}
async function sendUi(page, text) {
  await page.getByLabel("메시지 입력").fill(text);
  await page.getByRole("button", { name: "메시지 보내기" }).click();
  await page.waitForTimeout(1200);
}
const SECRET = ["수락 전 비밀1", "수락 전 비밀2"];

say("=== COM-TC-07 시작 (main 5f2a24a, 시험 묶음 nolw128) ===");
const tok = {}, ids = {};
for (const k of ["a", "b", "c"]) {
  ids[k] = (await fetch(`${API}/auth/signup`, { method: "POST", headers: json, body: JSON.stringify({ email: mail(k), password: PW, display_name: nick(k), birth_year: 1996, gender: "male" }) }).then((r) => r.json())).user_id;
  tok[k] = (await fetch(`${API}/auth/login`, { method: "POST", headers: json, body: JSON.stringify({ email: mail(k), password: PW }) }).then((r) => r.json())).access_token;
  await call("/me/festival-preferences", tok[k], "PUT", { scenarios: [], skip: true });
}
for (const k of ["b", "c"]) { const r = await call("/friend-requests", tok.a, "POST", { to_user_id: ids[k] }); await call(`/friend-requests/${r.body.request_id}/accept`, tok[k], "POST"); }
say(`A(${nick("a")})는 B·C와 친구. B·C는 서로 친구 아님`);

const headed = process.env.W128_HEADED === "1";
const browser = await chromium.launch({ executablePath: process.env.W128_CHROME, headless: !headed, slowMo: headed ? 250 : 0 });
const mobile = { ...devices["iPhone 13"], locale: "ko-KR", timezoneId: "Asia/Seoul" };
const pa = await (await browser.newContext(mobile)).newPage();
await login(pa, mail("a"));

// 1) 친구 1:1 방(화면)
say("1) A 화면: 친구 목록 [채팅] → 1:1 방에서 메시지 보내기");
await pa.goto(`${WEB}/friends`);
await pa.waitForLoadState("networkidle");
await pa.locator("li, article, div").filter({ hasText: nick("b") }).filter({ has: pa.getByRole("button", { name: `${nick("b")} 삭제` }) }).last().getByRole("button", { name: "채팅", exact: true }).click();
await pa.waitForURL(/\/chats\/crm_/, { timeout: 10000 });
await pa.waitForLoadState("networkidle");
const direct = new URL(pa.url()).pathname.split("/").pop();
await sendUi(pa, "1:1 안녕 B");
await pa.screenshot({ path: `${OUT}/com07_1_a_direct.jpg`, quality: 60, fullPage: true });
const bDirect = await call(`/chat-rooms/${direct}/messages`, tok.b);
note("1_direct", {
  who: psql(`SELECT string_agg(CASE user_id WHEN '${ids.a}' THEN 'A' WHEN '${ids.b}' THEN 'B' WHEN '${ids.c}' THEN 'C' END, ',' ORDER BY user_id) FROM public.chat_members WHERE room_id='${direct}'`), room_type: psql(`SELECT room_type FROM public.chat_rooms WHERE room_id='${direct}'`), members: psql(`SELECT string_agg(status, ',') FROM public.chat_members WHERE room_id='${direct}'`),
  b_history: `${hc(bDirect)} ${JSON.stringify((bDirect.body?.items ?? []).map((m) => m.body))}`,
  c_history: hc(await call(`/chat-rooms/${direct}/messages`, tok.c)),
  same_room_again: (await call("/chat-rooms", tok.b, "POST", { type: "direct", friend_id: ids.a })).body?.room_id === direct,
});

// 2) 단체방 만들기(화면) → 수락 전 메시지
say("2) A 화면: 새 채팅 → 단체방(B·C 초대) 만들기 → 수락 전 메시지 2건");
await pa.goto(`${WEB}/chats`);
await pa.waitForLoadState("networkidle");
await pa.getByRole("button", { name: "새 채팅" }).click();
await pa.getByRole("button", { name: "단체방 (2명 이상)" }).click();
await pa.fill("#group-room-name", "W128 초대 시험방");
for (const k of ["b", "c"]) await pa.locator("label", { hasText: nick(k) }).locator("input").check();
await pa.getByRole("button", { name: "채팅방 만들기" }).click();
await pa.waitForURL(/\/chats\/crm_/, { timeout: 10000 });
await pa.waitForLoadState("networkidle");
const group = new URL(pa.url()).pathname.split("/").pop();
for (const m of SECRET) await sendUi(pa, m);
note("2_group_created", { members: psql(`SELECT string_agg(CASE user_id WHEN '${ids.a}' THEN 'A' WHEN '${ids.b}' THEN 'B' WHEN '${ids.c}' THEN 'C' END || ':' || role || ':' || status, ',' ORDER BY created_at) FROM public.chat_members WHERE room_id='${group}'`), msgs_in_db: Number(psql(`SELECT count(*) FROM public.chat_messages WHERE room_id='${group}' AND msg_type<>'system'`)) });

// 3) 수락 전 B·C에게 노출되는지
say("3) 수락 전 B·C: 이력 API, 실시간 구독, 채팅 목록 미리보기");
for (const k of ["b", "c"]) {
  const h = await call(`/chat-rooms/${group}/messages`, tok[k]);
  const list = await call("/me/chat-rooms", tok[k]);
  const rt = await rtBodies(tok[k], group);
  note(`3_before_accept_${k.toUpperCase()}`, {
    history: hc(h), realtime: rt.events, realtime_bodies: rt.bodies.length,
    list_has_room: list.text.includes(group), list_shows_secret: SECRET.some((s) => list.text.includes(s)),
    my_status: (list.body?.items ?? []).find((r) => r.room_id === group)?.my_status,
    any_secret_exposed: SECRET.some((s) => h.text.includes(s) || list.text.includes(s)) || rt.bodies.some((b) => SECRET.includes(b)),
  });
}

// 4) B 화면에서 수락 → 수락 뒤 메시지만
say("4) B 화면: 채팅 목록에서 초대 [수락] → 방 열기");
const pb = await (await browser.newContext(mobile)).newPage();
await login(pb, mail("b"));
await pb.goto(`${WEB}/chats`);
await pb.waitForLoadState("networkidle");
await pb.waitForTimeout(800);
await pb.screenshot({ path: `${OUT}/com07_2_b_invited.jpg`, quality: 60, fullPage: true });
await pb.getByRole("button", { name: "수락" }).first().click();
await pb.waitForTimeout(1500);
await pa.reload(); await pa.waitForLoadState("networkidle");
await sendUi(pa, "수락 뒤 메시지");
await pb.goto(`${WEB}/chats/${group}`);
await pb.waitForLoadState("networkidle");
await pb.waitForTimeout(1500);
const bPage = await pb.locator("main").innerText();
await pb.screenshot({ path: `${OUT}/com07_3_b_room.jpg`, quality: 60, fullPage: true });
const bH = await call(`/chat-rooms/${group}/messages`, tok.b);
const bOld = await call(`/chat-rooms/${group}/messages?before_seq=1000`, tok.b);
note("4_after_accept_B", {
  my_status: psql(`SELECT status FROM public.chat_members WHERE room_id='${group}' AND user_id='${ids.b}'`),
  history: (bH.body?.items ?? []).map((m) => `${m.msg_type}:${m.body}`), before_seq_probe: (bOld.body?.items ?? []).map((m) => m.body),
  realtime: (await rtBodies(tok.b, group)).bodies,
  page_shows_secret: SECRET.some((s) => bPage.includes(s)), page_shows_after: bPage.includes("수락 뒤 메시지"),
  any_secret_exposed: SECRET.some((s) => bH.text.includes(s) || bOld.text.includes(s)),
});

// 5) C는 여전히 막힘 → 거절 뒤에도 막힘
say("5) C: 아직 수락 안 함 → 막힘, 거절 뒤에도 막힘");
const cH1 = await call(`/chat-rooms/${group}/messages`, tok.c);
note("5a_C_still_invited", { history: hc(cH1), exposed: cH1.text.includes("수락 뒤 메시지") || SECRET.some((s) => cH1.text.includes(s)), send: hc(await call(`/chat-rooms/${group}/read`, tok.c, "POST", { seq: 1 })) });
note("5b_C_decline", { decline: hc(await call(`/chat-rooms/${group}/decline`, tok.c, "POST")), history: hc(await call(`/chat-rooms/${group}/messages`, tok.c)), accept_after_decline: hc(await call(`/chat-rooms/${group}/accept`, tok.c, "POST")) });

await browser.close();
writeFileSync(`${OUT}/com07_result.json`, JSON.stringify(log, null, 2));
say("=== COM-TC-07 끝. 결과 파일: com07_result.json ===");
