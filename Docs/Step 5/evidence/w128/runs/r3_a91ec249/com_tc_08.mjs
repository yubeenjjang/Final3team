// COM-TC-08: 작성자 종료, 사전 취소, 만남 시각 경과 자동 종료
// 기대: 세 상태가 구분되고 종료 방은 읽기 전용, 친구 채팅은 유지
// 자동 종료: 만남 시각을 DB에서 13시간 전으로 옮기고(기준 COMPANION_AUTO_END_H=12) 정리 작업을 스케줄러 컨테이너에서 한 번 실행
// 사람: A 작성자, B 참여자(A와 친구, 1:1 방 있음)
// 실행: run_test.sh com_tc_08 (W128_PW·W128_CHROME·W128_OUT 환경 변수 필요)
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
const mail = (k) => `w128-com08${k}-${RUN}@example.test`;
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
  ws.send(JSON.stringify({ type: "send", room_id: roomId, client_message_id: `w128c08-${Math.random().toString(36).slice(2, 10)}`, body: text }));
  await sleep(900);
  ws.close();
  const saved = Number(psql(`SELECT count(*) FROM public.chat_messages WHERE room_id='${roomId}' AND body='${text}'`));
  return { events: [...new Set(ev.map((e) => e.type + (e.code ? ":" + e.code : "") + (e.status ? ":" + e.status : "")))], saved };
}
const tok = {}, ids = {};
const row = (P) => {
  const [status, ended, meet, room, ro] = psql(`SELECT p.status, to_char(p.ended_at AT TIME ZONE 'Asia/Seoul','MM-DD HH24:MI'), to_char(p.meet_at AT TIME ZONE 'Asia/Seoul','MM-DD HH24:MI'), r.status, to_char(r.read_only_at AT TIME ZONE 'Asia/Seoul','MM-DD HH24:MI') FROM public.companion_posts p JOIN public.chat_rooms r USING (room_id) WHERE p.post_id='${P}'`).split("|");
  return { post_status: status, ended_at: ended, meet_at: meet, room_status: room, read_only_at: ro };
};
const notifs = (P) => psql(`SELECT coalesce(string_agg(type, ','), '') FROM public.notifications WHERE user_id='${ids.b}' AND ref_id='${P}'`);

say("=== COM-TC-08 시작 (main 5f2a24a, 시험 묶음 nolw128) ===");
for (const k of ["a", "b"]) {
  ids[k] = (await fetch(`${API}/auth/signup`, { method: "POST", headers: json, body: JSON.stringify({ email: mail(k), password: PW, display_name: `${k}8${RUN}`.slice(0, 12), birth_year: 1995, gender: "female" }) }).then((r) => r.json())).user_id;
  tok[k] = (await fetch(`${API}/auth/login`, { method: "POST", headers: json, body: JSON.stringify({ email: mail(k), password: PW }) }).then((r) => r.json())).access_token;
  await call("/me/festival-preferences", tok[k], "PUT", { scenarios: [], skip: true });
}
const fr = await call("/friend-requests", tok.a, "POST", { to_user_id: ids.b });
await call(`/friend-requests/${fr.body.request_id}/accept`, tok.b, "POST");
const direct = (await call("/chat-rooms", tok.a, "POST", { type: "direct", friend_id: ids.b })).body.room_id;
async function companion(hour) {
  const p = (await call("/companion-posts", tok.a, "POST", { festival_id: FEST, meet_at: `2026-12-31T${hour}:00:00+09:00`, capacity: 2, gender_pref: "any", memo: "메모" })).body;
  const app = (await call(`/companion-posts/${p.post_id}/applications`, tok.b, "POST", { message: "신청" })).body.application_id;
  await call(`/companion-applications/${app}/approve`, tok.a, "POST");
  await wsSend(tok.a, p.room_id, `종료 전 메시지 ${hour}`);
  return p;
}
const ended = await companion("15"), cancelled = await companion("16"), auto = await companion("17");
say("A·B는 친구(1:1 방 있음). A 글 3개(①작성자 종료 ②사전 취소 ③자동 종료)에 모두 B 승인, 각 방에 메시지 1건");

// 1) 권한·조건
say("1) 참여자 B가 종료·취소 시도, 시각 지난 뒤 취소 시도는 ③에서 확인");
note("1a_B_end", { result: hc(await call(`/companion-posts/${ended.post_id}/end`, tok.b, "POST")) });
note("1b_B_cancel", { result: hc(await call(`/companion-posts/${cancelled.post_id}/cancel`, tok.b, "POST")) });

// 2) 작성자 종료(화면) · 사전 취소(API)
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
say("2) A 화면: ① [동행 종료], ② [모집 취소]");
for (const [p, label] of [[ended, "동행 종료"], [cancelled, "모집 취소"]]) {
  await pa.goto(`${WEB}/companions/${p.post_id}`);
  await pa.waitForLoadState("networkidle");
  await pa.getByRole("button", { name: label }).click();
  await pa.waitForTimeout(1500);
  const confirm = pa.getByRole("button", { name: /^(확인|종료|취소하기|네)$/ });
  if (await confirm.count()) { await confirm.first().click(); await pa.waitForTimeout(1500); }
}
await pa.screenshot({ path: `${OUT}/com08_1_a_cancelled.jpg`, quality: 60, fullPage: true });
note("2a_ended_by_author", { ...row(ended.post_id), notif_B: notifs(ended.post_id) });
note("2b_cancelled_before_meet", { ...row(cancelled.post_id), notif_B: notifs(cancelled.post_id) });

// 3) 자동 종료
say("3) ③ 만남 시각을 13시간 전으로 옮김 → 작업 전 조회 → 정리 작업 실행 → 조회");
psql(`UPDATE public.companion_posts SET meet_at = now() - interval '13 hours' WHERE post_id='${auto.post_id}'`);
note("3a_before_job", { db: row(auto.post_id), api_status: (await call(`/companion-posts/${auto.post_id}`, tok.b)).body?.status, sent_list_status: ((await call("/me/companion-activity?type=applications", tok.b)).body?.items ?? []).find((i) => i.post_id === auto.post_id)?.post_status, cancel_after_meet: hc(await call(`/companion-posts/${auto.post_id}/cancel`, tok.a, "POST")) });
const job = execFileSync("docker", ["exec", "-w", "/app/backend", "nolw128-scheduler", "python", "-m", "api.jobs.maintain_companions"]).toString().trim();
note("3b_job", { output: job });
note("3c_after_job", { ...row(auto.post_id), notif_B: notifs(auto.post_id), job_again: execFileSync("docker", ["exec", "-w", "/app/backend", "nolw128-scheduler", "python", "-m", "api.jobs.maintain_companions"]).toString().trim() });

// 4) 세 상태 구분(API 목록·상세)
say("4) 세 글의 상태를 B의 '내 동행'·상세 API로 비교");
const mine = await call("/me/companion-activity?type=applications", tok.b);
note("4_three_states", {
  detail: Object.fromEntries(await Promise.all([["①종료", ended], ["②취소", cancelled], ["③자동", auto]].map(async ([k, p]) => [k, (await call(`/companion-posts/${p.post_id}`, tok.b)).body?.status]))),
  mine_api: hc(mine), mine: (mine.body?.items ?? []).filter((i) => [ended.post_id, cancelled.post_id, auto.post_id].includes(i.post_id)).map((i) => `${i.post_id === ended.post_id ? "①" : i.post_id === cancelled.post_id ? "②" : "③"}${i.post_status ?? i.status}`),
});

// 5) 읽기 전용·친구 채팅 유지
say("5) 세 방에 B가 메시지 전송(거절돼야), 이력은 읽힘, A·B 1:1 방은 그대로");
for (const [k, p] of [["①", ended], ["②", cancelled], ["③", auto]]) {
  const send = await wsSend(tok.b, p.room_id, `종료 뒤 메시지 ${k}`);
  const h = await call(`/chat-rooms/${p.room_id}/messages`, tok.b);
  note(`5_${k}_room`, { send, history: `${hc(h)} n=${h.body?.items?.length}`, place_put: hc(await call(`/companion-posts/${p.post_id}/meeting-place`, tok.a, "PUT", { name: "종료 뒤 장소" })), apply_new: hc(await call(`/companion-posts/${p.post_id}/applications`, tok.b, "POST", {})) });
}
note("5_direct_room", { status: psql(`SELECT status FROM public.chat_rooms WHERE room_id='${direct}'`), send: await wsSend(tok.b, direct, "친구 채팅은 그대로"), friends: (await call("/me/friends", tok.b)).body?.items?.length });

// 6) 화면: B가 종료된 방을 열기
say("6) B 화면: 종료된 동행방 ①을 열어 입력 막힘 확인, 채팅 목록");
const pb = await (await browser.newContext(mobile)).newPage();
await login(pb, mail("b"));
await pb.goto(`${WEB}/chats/${ended.room_id}`);
await pb.waitForLoadState("networkidle");
await pb.waitForTimeout(1800);
const input = pb.getByLabel("메시지 입력");
note("6a_ui_room", { input_present: await input.count(), input_enabled: (await input.count()) ? await input.isEnabled() : null, text: (await pb.locator("main").innerText()).replace(/\s+/g, " ").slice(0, 200) });
await pb.screenshot({ path: `${OUT}/com08_2_b_readonly_room.jpg`, quality: 60, fullPage: true });
await pb.goto(`${WEB}/chats`);
await pb.waitForLoadState("networkidle");
await pb.waitForTimeout(1000);
await pb.screenshot({ path: `${OUT}/com08_3_b_chat_list.jpg`, quality: 60, fullPage: true });
await pb.goto(`${WEB}/companions?tab=mine`);
await pb.waitForLoadState("networkidle");
await pb.waitForTimeout(1200);
note("6b_ui_mine", { text: (await pb.locator("main").innerText()).replace(/\s+/g, " ").slice(0, 260) });
await pb.screenshot({ path: `${OUT}/com08_4_b_mine.jpg`, quality: 60, fullPage: true });

await browser.close();
writeFileSync(`${OUT}/com08_result.json`, JSON.stringify(log, null, 2));
say("=== COM-TC-08 끝. 결과 파일: com08_result.json ===");
