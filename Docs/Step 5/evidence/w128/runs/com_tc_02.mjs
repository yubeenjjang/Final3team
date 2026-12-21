// COM-TC-02: 신청 → 취소 → 재신청 → 승인/거절, 본인 글 신청, 같은 글 중복 신청
// 기대: 본인·중복 신청 거절. 승인된 사람만 방 멤버
// 실행: run_test.sh com_tc_02 (W128_PW·W128_CHROME·W128_OUT 환경 변수 필요)
import { chromium, devices } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";

const WEB = "http://127.0.0.1:13002";
const API = "http://127.0.0.1:18002/api/v1";
const PW = process.env.W128_PW;
const OUT = process.env.W128_OUT;
const RUN = Date.now().toString(36);
const FEST = "fst_01M835B7EV224XPNKDJ9C2MMKS"; // 수성빛예술제 12/24~1/3
const mail = (k) => `w128-com02${k}-${RUN}@example.test`;
const log = [];
const t0 = Date.now();
const say = (msg) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1).padStart(5)}s] ${msg}`);
const note = (step, v) => { log.push({ step, ...v }); say(`  └ 기록 ${step}: ${JSON.stringify(v).slice(0, 320)}`); };
const psql = (sql) => execFileSync("docker", ["exec", "-i", "nolw128-db", "psql", "-U", "postgres", "-d", "noldaga", "-At", "-F", "|", "-v", "ON_ERROR_STOP=1"], { input: sql }).toString().trim();
const json = { "Content-Type": "application/json" };
const signup = async (email, name) => (await fetch(`${API}/auth/signup`, { method: "POST", headers: json, body: JSON.stringify({ email, password: PW, display_name: name, birth_year: 1996, gender: "male" }) }).then((r) => r.json())).user_id;
const token = async (email) => (await fetch(`${API}/auth/login`, { method: "POST", headers: json, body: JSON.stringify({ email, password: PW }) }).then((r) => r.json())).access_token;
async function call(path, tok, method = "GET", body) {
  const r = await fetch(`${API}${path}`, { method, headers: { ...json, ...(tok ? { Authorization: `Bearer ${tok}` } : {}) }, body: body ? JSON.stringify(body) : undefined });
  const b = await r.json().catch(() => null);
  return { http: r.status, code: b?.error?.code, body: b };
}
const brief = (r) => ({ http: r.http, code: r.code, status: r.body?.status, post_status: r.body?.post_status });
async function login(page, email) {
  await page.goto(`${WEB}/auth/login`);
  await page.fill('input[name="email"]', email);
  await page.fill('input[name="password"]', PW);
  await page.locator('form button[type="submit"]').click();
  await page.waitForURL((u) => !u.pathname.startsWith("/auth/login"), { timeout: 15000 });
  await page.waitForLoadState("networkidle");
}
const shot = (page, n) => page.screenshot({ path: `${OUT}/com02_${n}.jpg`, quality: 60, fullPage: true });

say("=== COM-TC-02 시작 (main 5f2a24a, 시험 묶음 nolw128) ===");
const ids = {}, tok = {};
for (const [k, nm] of [["a", "작성자"], ["b", "신청자B"], ["c", "신청자C"], ["d", "신청자D"]]) {
  ids[k] = await signup(mail(k), `${k}2${RUN}`.slice(0, 12));
  tok[k] = await token(mail(k));
  await call("/me/festival-preferences", tok[k], "PUT", { scenarios: [], skip: true });
  say(`  ${nm} ${mail(k)} 가입`);
}
const post = await call("/companion-posts", tok.a, "POST", { festival_id: FEST, meet_at: "2026-12-26T18:00:00+09:00", capacity: 3, gender_pref: "any" });
const postId = post.body.post_id, roomId = post.body.room_id;
note("0_post", { http: post.http, post_id: postId, room_id: roomId, capacity: 3 });
const members = () => psql(`SELECT string_agg(CASE m.user_id WHEN '${ids.a}' THEN 'A' WHEN '${ids.b}' THEN 'B' WHEN '${ids.c}' THEN 'C' WHEN '${ids.d}' THEN 'D' END || ':' || m.status, ',' ORDER BY m.created_at) FROM public.chat_members m WHERE m.room_id='${roomId}'`);
const apps = (k) => psql(`SELECT string_agg(status, '>' ORDER BY created_at) FROM public.companion_applications WHERE post_id='${postId}' AND applicant_id='${ids[k]}'`);

const headed = process.env.W128_HEADED === "1";
const browser = await chromium.launch({ executablePath: process.env.W128_CHROME, headless: !headed, slowMo: headed ? 300 : 0 });
const mobile = { ...devices["iPhone 13"], locale: "ko-KR", timezoneId: "Asia/Seoul" };

// 1) B 화면: 신청 → 취소 → 재신청
say("1) 신청자 B 화면: 동행 신청 → 신청 취소 → 다시 신청");
const ctxB = await browser.newContext(mobile);
const pb = await ctxB.newPage();
await login(pb, mail("b"));
await pb.goto(`${WEB}/companions/${postId}`);
await pb.waitForLoadState("networkidle");
await pb.getByLabel("신청 메시지").fill("같이 가요!");
await pb.getByRole("button", { name: "동행 신청하기" }).click();
await pb.waitForTimeout(1500);
note("1a_apply_ui", { db: apps("b"), cancel_button: await pb.getByRole("button", { name: "신청 취소" }).count() });
await shot(pb, "1_b_pending");
say("   새로고침 뒤에도 [신청 취소]가 눌리는지 확인");
await pb.reload();
await pb.waitForLoadState("networkidle");
await pb.waitForTimeout(1000);
const cancelBtn = pb.getByRole("button", { name: "신청 취소" });
note("1b_after_reload", { cancel_enabled: await cancelBtn.isEnabled().catch(() => false) });
await cancelBtn.click();
await pb.waitForTimeout(1500);
note("1c_cancel_ui", { db: apps("b"), apply_button_back: await pb.getByRole("button", { name: "동행 신청하기" }).count() });
await pb.getByRole("button", { name: "동행 신청하기" }).click();
await pb.waitForTimeout(1500);
note("1d_reapply_ui", { db: apps("b") });
note("1e_members_before_decision", { members: members() });

// 2) C·D는 API로 신청, D는 같은 글 두 번
say("2) C·D 신청(API), D는 두 번 신청");
note("2a_c_apply", brief(await call(`/companion-posts/${postId}/applications`, tok.c, "POST", { message: "C" })));
note("2b_d_apply", brief(await call(`/companion-posts/${postId}/applications`, tok.d, "POST", {})));
note("2c_d_apply_again", brief(await call(`/companion-posts/${postId}/applications`, tok.d, "POST", {})));
note("2d_own_post_apply", brief(await call(`/companion-posts/${postId}/applications`, tok.a, "POST", {})));
const list = await call(`/companion-posts/${postId}/applications`, tok.a);
note("2e_author_list", { http: list.http, items: (list.body?.items ?? []).map((i) => ({ name: i.applicant_display_name, age: i.applicant_age, gender: i.applicant_gender, status: i.status, has_birth_year: "birth_year" in i })) });
note("2f_list_by_applicant", brief(await call(`/companion-posts/${postId}/applications`, tok.c)));

// 3) A 화면: B 승인, C 거절
say("3) 작성자 A 화면: B 승인, C 거절");
const ctxA = await browser.newContext(mobile);
const pa = await ctxA.newPage();
await login(pa, mail("a"));
await pa.goto(`${WEB}/companions/${postId}`);
await pa.waitForLoadState("networkidle");
await pa.waitForTimeout(1000);
await shot(pa, "2_a_applicants");
const row = (name) => pa.locator("li, article, div").filter({ hasText: name }).filter({ has: pa.getByRole("button", { name: "승인" }) }).last();
await row(`b2${RUN}`.slice(0, 12)).getByRole("button", { name: "승인" }).click();
await pa.waitForTimeout(1500);
await row(`c2${RUN}`.slice(0, 12)).getByRole("button", { name: "거절" }).click();
await pa.waitForTimeout(1500);
await shot(pa, "3_a_decided");
note("3a_after_ui_decisions", { b: apps("b"), c: apps("c"), d: apps("d"), members: members(), approved_count: Number(psql(`SELECT approved_count FROM public.companion_posts WHERE post_id='${postId}'`)) });

// 4) 결정 뒤 규칙
say("4) 결정 뒤: 거절된 C 재신청, 승인된 B 재신청·취소, 남의 신청 결정, D 스스로 승인");
const appId = (k, st) => psql(`SELECT application_id FROM public.companion_applications WHERE post_id='${postId}' AND applicant_id='${ids[k]}' AND status='${st}'`);
note("4a_c_reapply_after_reject", brief(await call(`/companion-posts/${postId}/applications`, tok.c, "POST", {})));
note("4b_b_apply_after_approve", brief(await call(`/companion-posts/${postId}/applications`, tok.b, "POST", {})));
note("4c_b_cancel_after_approve", brief(await call(`/companion-applications/${appId("b", "approved")}/cancel`, tok.b, "POST")));
note("4d_d_self_approve", brief(await call(`/companion-applications/${appId("d", "pending")}/approve`, tok.d, "POST")));
note("4e_b_decides_d", brief(await call(`/companion-applications/${appId("d", "pending")}/reject`, tok.b, "POST")));
note("4f_a_cancels_d", brief(await call(`/companion-applications/${appId("d", "pending")}/cancel`, tok.a, "POST")));
note("4g_a_reapprove_b", brief(await call(`/companion-applications/${appId("b", "approved")}/approve`, tok.a, "POST")));

// 5) 최종: 방 멤버·화면·알림
say("5) 최종 방 멤버, 신청자 화면, 알림 확인");
await pb.reload();
await pb.waitForLoadState("networkidle");
await shot(pb, "4_b_approved");
const ctxC = await browser.newContext(mobile);
const pc = await ctxC.newPage();
await login(pc, mail("c"));
await pc.goto(`${WEB}/companions/${postId}`);
await pc.waitForLoadState("networkidle");
await shot(pc, "5_c_rejected");
const notif = psql(`SELECT string_agg(CASE user_id WHEN '${ids.a}' THEN 'A' WHEN '${ids.b}' THEN 'B' WHEN '${ids.c}' THEN 'C' WHEN '${ids.d}' THEN 'D' END || ':' || type, ',' ORDER BY created_at) FROM public.notifications WHERE user_id IN ('${ids.a}','${ids.b}','${ids.c}','${ids.d}')`);
note("5a_final", {
  members: members(), b: apps("b"), c: apps("c"), d: apps("d"),
  post: psql(`SELECT status || ' approved=' || approved_count FROM public.companion_posts WHERE post_id='${postId}'`),
  system_messages: Number(psql(`SELECT count(*) FROM public.chat_messages WHERE room_id='${roomId}' AND msg_type = 'system'`)),
  notifications: notif,
  friends_created: Number(psql(`SELECT count(*) FROM public.friendships WHERE '${ids.b}' IN (user_a, user_b)`).split("\n")[0] || 0),
});
note("5b_b_view", { status: (await call(`/companion-posts/${postId}`, tok.b)).body?.my_application_status });
note("5c_c_view", { status: (await call(`/companion-posts/${postId}`, tok.c)).body?.my_application_status, apply_button: await pc.getByRole("button", { name: "동행 신청하기" }).count() });

await browser.close();
writeFileSync(`${OUT}/com02_result.json`, JSON.stringify(log, null, 2));
say("=== COM-TC-02 끝. 결과 파일: com02_result.json ===");
