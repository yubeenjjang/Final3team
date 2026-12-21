// COM-TC-10: 신고·차단·탈퇴, 보존 기간(72시간·30일) 경계 정리
// 기대: 신고·처리 이력은 운영자·관리자만 보고 조치가 반영됨. 탈퇴 반영. 보존 기간 안 본문 유지, 만료 건은 본문 NULL + deleted_at, 순서 유지, API 만료 본문 노출 0
// 사람: A 신고자, B 신고 대상, O 운영자(profiles.role=operator), U 일반 사용자, W 탈퇴자. 보존 시험은 A·U
// 시험 DB(nolw128)에서 시각을 옮기고 정리 작업(api.jobs.purge_chat)을 스케줄러 컨테이너에서 실행
// 실행: run_test.sh com_tc_10 (W128_PW·W128_CHROME·W128_OUT 환경 변수 필요)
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
const mail = (k) => `w128-com10${k}-${RUN}@example.test`;
const log = [];
const t0 = Date.now();
const say = (msg) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1).padStart(5)}s] ${msg}`);
const note = (step, v) => { log.push({ step, ...v }); say(`  └ 기록 ${step}: ${JSON.stringify(v).slice(0, 420)}`); };
const psql = (sql) => execFileSync("docker", ["exec", "-i", "nolw128-db", "psql", "-U", "postgres", "-d", "noldaga", "-At", "-F", "|", "-v", "ON_ERROR_STOP=1"], { input: sql }).toString().trim();
const job = (name) => execFileSync("docker", ["exec", "-w", "/app/backend", "nolw128-scheduler", "python", "-m", `api.jobs.${name}`]).toString().trim();
const json = { "Content-Type": "application/json" };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
async function call(path, tok, method = "GET", body) {
  const r = await fetch(`${API}${path}`, { method, headers: { ...json, ...(tok ? { Authorization: `Bearer ${tok}` } : {}) }, body: body ? JSON.stringify(body) : undefined });
  const b = await r.json().catch(() => null);
  return { http: r.status, code: b?.error?.code, body: b };
}
const hc = (r) => `${r.http}${r.code ? ":" + r.code : ""}`;
async function loginApi(email) {
  for (;;) {
    const r = await fetch(`${API}/auth/login`, { method: "POST", headers: json, body: JSON.stringify({ email, password: PW }) });
    const b = await r.json().catch(() => null);
    if (r.status !== 429) return { http: r.status, code: b?.error?.code, token: b?.access_token };
    say(`  (로그인 제한 429, ${b?.error?.retry_after ?? 30}초 대기)`);
    await sleep(((b?.error?.retry_after ?? 30) + 1) * 1000);
  }
}
async function wsSend(tok, roomId, text) {
  const t = await call("/ws-tickets", tok, "POST", {});
  const ws = new WebSocket(`${WS}?ticket=${encodeURIComponent(t.body.ticket)}`);
  await new Promise((res) => { ws.addEventListener("open", res); ws.addEventListener("close", res); });
  ws.send(JSON.stringify({ type: "subscribe", room_id: roomId, after_seq: 0 }));
  await sleep(600);
  ws.send(JSON.stringify({ type: "send", room_id: roomId, client_message_id: `w128c10-${Math.random().toString(36).slice(2, 10)}`, body: text }));
  await sleep(800);
  ws.close();
  return psql(`SELECT message_id FROM public.chat_messages WHERE room_id='${roomId}' AND body='${text}'`);
}
const tok = {}, ids = {};
async function friends(x, y) { const r = await call("/friend-requests", tok[x], "POST", { to_user_id: ids[y] }); await call(`/friend-requests/${r.body.request_id}/accept`, tok[y], "POST"); }

say("=== COM-TC-10 시작 (main 5f2a24a, 시험 묶음 nolw128) ===");
for (const k of ["a", "b", "o", "u", "w"]) {
  ids[k] = (await fetch(`${API}/auth/signup`, { method: "POST", headers: json, body: JSON.stringify({ email: mail(k), password: PW, display_name: `${k}10${RUN}`.slice(0, 12), birth_year: 1990, gender: "female" }) }).then((r) => r.json())).user_id;
}
psql(`UPDATE public.profiles SET role='operator' WHERE user_id='${ids.o}'`);
for (const k of ["a", "b", "o", "u", "w"]) {
  tok[k] = (await loginApi(mail(k))).token;
  if (k !== "o") await call("/me/festival-preferences", tok[k], "PUT", { scenarios: [], skip: true });
}
await friends("a", "b"); await friends("w", "a"); await friends("w", "u"); await friends("a", "u");
const direct = (await call("/chat-rooms", tok.a, "POST", { type: "direct", friend_id: ids.b })).body.room_id;
const badMsg = await wsSend(tok.b, direct, "신고될 메시지");
const okMsg = await wsSend(tok.b, direct, "평범한 메시지");
const badPost = (await call("/companion-posts", tok.b, "POST", { festival_id: FEST, meet_at: "2026-12-30T14:00:00+09:00", capacity: 3, gender_pref: "any", memo: "신고될 모집 글" })).body.post_id;
say("준비: A·B 1:1 방에 B 메시지 2건, B의 동행 글 1건, O는 운영자 역할");

// 1) 신고 접수
say("1) A가 메시지·모집 글·회원 B 신고, 중복·본인·안 보이는 대상·비로그인");
const r1 = await call("/reports", tok.a, "POST", { target_type: "chat_message", target_id: badMsg, reason: "abuse", detail: "욕설" });
const r2 = await call("/reports", tok.a, "POST", { target_type: "companion_post", target_id: badPost, reason: "spam" });
const r3 = await call("/reports", tok.a, "POST", { target_type: "user", target_id: ids.b, reason: "harassment" });
note("1_submit", {
  message: hc(r1), post: hc(r2), user: hc(r3),
  duplicate_same_day: hc(await call("/reports", tok.a, "POST", { target_type: "chat_message", target_id: badMsg, reason: "spam" })),
  self: hc(await call("/reports", tok.a, "POST", { target_type: "user", target_id: ids.a, reason: "other" })),
  outsider_U_message: hc(await call("/reports", tok.u, "POST", { target_type: "chat_message", target_id: badMsg, reason: "abuse" })),
  anon: hc(await call("/reports", null, "POST", { target_type: "user", target_id: ids.b, reason: "abuse" })),
  rows: psql(`SELECT count(*) FROM public.reports WHERE reporter_id='${ids.a}'`),
});
const [R1, R2, R3] = [r1, r2, r3].map((r) => r.body.report_id);

// 2) 열람 권한
say("2) 신고 목록·상세: 일반 사용자 A·U, 신고 대상 B, 비로그인, 운영자 O");
note("2a_forbidden", {
  reporter_A: hc(await call("/admin/reports", tok.a)), user_U: hc(await call("/admin/reports", tok.u)),
  target_B: hc(await call(`/admin/reports?report_id=${R1}`, tok.b)), anon: hc(await call("/admin/reports")),
});
const list = await call("/admin/reports?status=received", tok.o);
const access0 = Number(psql(`SELECT count(*) FROM public.chat_admin_access WHERE report_id='${R1}'`));
const det = await call(`/admin/reports?report_id=${R1}`, tok.o);
note("2b_operator", {
  list: `${hc(list)} 세 건 포함=${[R1, R2, R3].every((id) => list.body?.items?.some((i) => i.report_id === id))}`,
  detail: hc(det), status_after_open: det.body?.report?.status, message_body: det.body?.message?.body, access_id: det.body?.access_id != null,
  access_log_rows: `${access0}→${psql(`SELECT count(*) FROM public.chat_admin_access WHERE report_id='${R1}'`)}`,
  access_log_delete: (() => { try { psql(`DELETE FROM public.chat_admin_access WHERE report_id='${R1}'`); return "삭제됨"; } catch (e) { return "거부: " + String(e.stderr || e).split("\n").find((l) => l.includes("ERROR"))?.slice(0, 90); } })(),
});

// 3) 처리
say("3) O가 처리: 메시지 숨기기, 모집 글 숨기기, 회원 정지. 다시 처리·대상 다른 조치·일반 사용자 처리");
const d1 = await call("/admin/reports", tok.o, "POST", { report_id: R1, action: "hide_message", note: "욕설 확인" });
const hist = await call(`/chat-rooms/${direct}/messages`, tok.a);
note("3a_hide_message", {
  decide: `${hc(d1)} ${d1.body?.status}`, again: hc(await call("/admin/reports", tok.o, "POST", { report_id: R1, action: "dismiss", note: "재처리" })),
  user_decide: hc(await call("/admin/reports", tok.u, "POST", { report_id: R2, action: "hide_post", note: "x" })),
  wrong_action: hc(await call("/admin/reports", tok.o, "POST", { report_id: R2, action: "block_user", note: "x" })),
  a_history: (hist.body?.items ?? []).map((m) => m.body), db_deleted_at: psql(`SELECT deleted_at IS NOT NULL FROM public.chat_messages WHERE message_id=${badMsg}`),
});
const d2 = await call("/admin/reports", tok.o, "POST", { report_id: R2, action: "hide_post", note: "광고 글" });
const festList = await call(`/festivals/${FEST}/companion-posts`, tok.u);
note("3b_hide_post", { decide: `${hc(d2)} ${d2.body?.status}`, in_festival_list: JSON.stringify(festList.body ?? {}).includes(badPost), detail_U: hc(await call(`/companion-posts/${badPost}`, tok.u)), apply_U: hc(await call(`/companion-posts/${badPost}/applications`, tok.u, "POST", {})) });
const d3 = await call("/admin/reports", tok.o, "POST", { report_id: R3, action: "block_user", note: "반복 괴롭힘" });
note("3c_block_user", {
  decide: `${hc(d3)} ${d3.body?.status}`, b_status: psql(`SELECT status FROM public.users WHERE user_id='${ids.b}'`),
  b_login: hc(await loginApi(mail("b"))), b_old_token: hc(await call("/me/friends", tok.b)),
  b_ws_send: (await call("/ws-tickets", tok.b, "POST", {})).http,
  block_operator: hc(await call("/reports", tok.a, "POST", { target_type: "user", target_id: ids.o, reason: "other" })),
});
const done = await call(`/admin/reports?report_id=${R1}`, tok.o);
note("3d_handled_record", { status: done.body?.report?.status, moderation: done.body?.moderation, db: psql(`SELECT r.status, m.action, m.note, r.handled_by='${ids.o}' FROM public.reports r JOIN public.report_moderation m USING (report_id) WHERE report_id='${R1}'`) });

// 4) 탈퇴(화면)
say("4) W가 만든 단체방(A·U 초대, A 먼저 수락)과 W의 동행 글 준비 → W 화면에서 탈퇴");
const group = (await call("/chat-rooms", tok.w, "POST", { type: "friend_group", name: "탈퇴 시험방", invitee_ids: [ids.a, ids.u] })).body.room_id;
await call(`/chat-rooms/${group}/accept`, tok.a, "POST");
await call(`/chat-rooms/${group}/accept`, tok.u, "POST");
await wsSend(tok.w, group, "탈퇴 전 W 메시지");
const wPost = (await call("/companion-posts", tok.w, "POST", { festival_id: FEST, meet_at: "2026-12-30T15:00:00+09:00", capacity: 2, gender_pref: "any", memo: "W 글" })).body.post_id;
const headed = process.env.W128_HEADED === "1";
const browser = await chromium.launch({ executablePath: process.env.W128_CHROME, headless: !headed, slowMo: headed ? 200 : 0 });
const mobile = { ...devices["iPhone 13"], locale: "ko-KR", timezoneId: "Asia/Seoul" };
const pw = await (await browser.newContext(mobile)).newPage();
await pw.goto(`${WEB}/auth/login`);
await pw.fill('input[name="email"]', mail("w"));
await pw.fill('input[name="password"]', PW);
await pw.locator('form button[type="submit"]').click();
await pw.waitForURL((u) => !u.pathname.startsWith("/auth/login"), { timeout: 20000 });
await pw.goto(`${WEB}/me`);
await pw.waitForLoadState("networkidle");
await pw.getByRole("button", { name: "탈퇴하기" }).click();
await pw.getByLabel("탈퇴 확인 비밀번호").fill(PW);
await pw.getByText("모든 개인 데이터 삭제 및 탈퇴에 동의합니다").click();
await pw.screenshot({ path: `${OUT}/com10_1_w_withdraw_form.jpg`, quality: 60, fullPage: true });
await pw.getByRole("button", { name: "회원 탈퇴 확인" }).click();
await pw.waitForTimeout(2500);
const gh = await call(`/chat-rooms/${group}/messages`, tok.a);
note("4_withdraw", {
  after_page: new URL(pw.url()).pathname,
  user: psql(`SELECT status, email='${mail("w")}' AS same_email, password_hash IS NULL OR length(password_hash)>0 FROM public.users WHERE user_id='${ids.w}'`),
  profile: psql(`SELECT coalesce(display_name,'NULL'), coalesce(birth_year::text,'NULL'), coalesce(gender,'NULL') FROM public.profiles WHERE user_id='${ids.w}'`),
  friends_rows: psql(`SELECT count(*) FROM public.friendships WHERE '${ids.w}' IN (user_a,user_b)`),
  group_members: psql(`SELECT string_agg(CASE user_id WHEN '${ids.w}' THEN 'W' WHEN '${ids.a}' THEN 'A' WHEN '${ids.u}' THEN 'U' END || ':' || role || ':' || status, ',' ORDER BY joined_at) FROM public.chat_members WHERE room_id='${group}'`),
  w_post: psql(`SELECT status FROM public.companion_posts WHERE post_id='${wPost}'`),
  login_again: hc(await loginApi(mail("w"))), old_token: hc(await call("/me/friends", tok.w)),
  a_sees_w_message: (gh.body?.items ?? []).filter((m) => m.sender_id === ids.w).map((m) => `${m.sender_display_name ?? "(이름 없음)"}:${m.body}`),
  a_friends_list_has_w: JSON.stringify((await call("/me/friends", tok.a)).body ?? {}).includes(ids.w),
});
await pw.screenshot({ path: `${OUT}/com10_2_w_after_withdraw.jpg`, quality: 60, fullPage: true });

// 5) 보존 경계
say("5) 보존 경계: 동행방 3개(read_only_at 72시간-1분/72시간/72시간+1분), 친구 1:1 방 메시지 3건(30일-1분/30일/30일+1분)+새 메시지");
const comp = [];
for (const [i, hour] of [["keep", "10"], ["edge", "11"], ["old", "12"]]) {
  const p = (await call("/companion-posts", tok.a, "POST", { festival_id: FEST, meet_at: `2026-12-30T${hour}:00:00+09:00`, capacity: 2, gender_pref: "any" })).body;
  const app = (await call(`/companion-posts/${p.post_id}/applications`, tok.u, "POST", {})).body.application_id;
  await call(`/companion-applications/${app}/approve`, tok.a, "POST");
  const mid = await wsSend(tok.a, p.room_id, `동행 ${i} 메시지`);
  await call(`/companion-posts/${p.post_id}/end`, tok.a, "POST");
  comp.push({ i, room: p.room_id, mid });
}
const dm = (await call("/chat-rooms", tok.a, "POST", { type: "direct", friend_id: ids.u })).body.room_id;
const dmsg = [];
for (const i of ["old", "edge", "keep", "new"]) dmsg.push({ i, mid: await wsSend(tok.a, dm, `친구 ${i} 메시지`) });
const shift = { keep: "-1 minute", edge: "", old: "+1 minute" };
psql(comp.map((c) => `UPDATE public.chat_members SET joined_at = now() - interval '5 days' WHERE room_id='${c.room}';
UPDATE public.chat_messages SET created_at = now() - interval '4 days' WHERE room_id='${c.room}';
UPDATE public.chat_rooms SET read_only_at = now() - interval '72 hours' ${shift[c.i] ? `- interval '${shift[c.i]}'` : ""} WHERE room_id='${c.room}';`).join("\n")
  + `\nUPDATE public.chat_members SET joined_at = now() - interval '31 days' WHERE room_id='${dm}';\n`
  + dmsg.filter((d) => d.i !== "new").map((d) => `UPDATE public.chat_messages SET created_at = now() - interval '720 hours' ${shift[d.i] ? `- interval '${shift[d.i]}'` : ""} WHERE message_id=${d.mid};`).join("\n"));
const state = () => Object.fromEntries([...comp, ...dmsg.map((d) => ({ ...d, room: dm }))].map((x) => [`${x.room === dm ? "친구" : "동행"}_${x.i}`,
  psql(`SELECT (body IS NOT NULL)::text || ',' || coalesce(to_char(deleted_at,'HH24:MI:SS.US'),'-') FROM public.chat_messages WHERE message_id=${x.mid}`)]));
const apiView = async (tk) => ({
  동행: Object.fromEntries(await Promise.all(comp.map(async (c) => [c.i, ((await call(`/chat-rooms/${c.room}/messages`, tk)).body?.items ?? []).map((m) => m.body)]))),
  친구: ((await call(`/chat-rooms/${dm}/messages`, tk)).body?.items ?? []).map((m) => `${m.seq}:${m.body}`),
});
note("5a_before_job", { db: state(), api_U: await apiView(tok.u) });
note("5b_job1", { out: job("purge_chat") });
const after1 = state();
note("5c_after_job", { db: after1, api_U: await apiView(tok.u), api_A_friend: (await apiView(tok.a)).친구, seq_order: psql(`SELECT string_agg(seq::text || (CASE WHEN body IS NULL THEN 'x' ELSE 'o' END), ',' ORDER BY seq) FROM public.chat_messages WHERE room_id='${dm}'`) });
await sleep(1500);
note("5d_job2", { out: job("purge_chat"), deleted_at_unchanged: JSON.stringify(state()) === JSON.stringify(after1) });
const rr = await call("/reports", tok.u, "POST", { target_type: "chat_message", target_id: dmsg.find((d) => d.i === "old").mid, reason: "other" });
note("5e_report_expired_message", { submit: hc(rr), admin_body: rr.body?.report_id ? (await call(`/admin/reports?report_id=${rr.body.report_id}`, tok.o)).body?.message?.body ?? null : "신고 불가" });

// 6) 관리자 화면
say("6) 운영자 O로 관리자 화면 신고 목록·상세");
const po = await (await browser.newContext({ viewport: { width: 1280, height: 900 }, locale: "ko-KR", timezoneId: "Asia/Seoul" })).newPage();
await po.goto(`${WEB}/admin/login`);
await po.getByLabel("관리자 이메일").fill(mail("o"));
await po.locator('input[name="password"]').fill(PW);
await po.getByRole("button", { name: "관리자 콘솔 로그인" }).click();
await po.waitForTimeout(2500);
await po.goto(`${WEB}/admin/reports`);
await po.waitForLoadState("networkidle");
await po.waitForTimeout(1500);
const detailBtn = po.getByRole("button", { name: "상세 보기" }).first();
if (await detailBtn.count()) { await detailBtn.click(); await po.waitForTimeout(1500); }
note("6_admin_ui", { url: new URL(po.url()).pathname, text: (await po.locator("main").innerText().catch(() => "")).replace(/\s+/g, " ").slice(0, 300) });
await po.screenshot({ path: `${OUT}/com10_3_admin_reports.jpg`, quality: 60, fullPage: true });
const other = {};
for (const path of ["/admin/members", "/admin/operations", "/admin/festival-management", "/admin/audit-logs"]) {
  await po.goto(`${WEB}${path}`); await po.waitForTimeout(2500);
  other[path] = new URL(po.url()).pathname;
}
note("6b_operator_other_pages", { landed: other, menu: (await po.locator("nav, aside").first().innerText().catch(() => "")).replace(/\s+/g, " ").slice(0, 200) });
await po.screenshot({ path: `${OUT}/com10_3b_operator_redirect.jpg`, quality: 60, fullPage: true });

await browser.close();
writeFileSync(`${OUT}/com10_result.json`, JSON.stringify(log, null, 2));
say("=== COM-TC-10 끝. 결과 파일: com10_result.json ===");
