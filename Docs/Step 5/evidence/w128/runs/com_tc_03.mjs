// COM-TC-03: 정원 1자리 남은 글에 승인 요청 2건 동시
// 기대: 승인 1건만 성공, 정원 초과 0건, 모집 마감(full) 상태
// 방법: 정원 2명 글에 1명 먼저 승인(남은 자리 1) → 대기 2건을 같은 순간에 승인. 20회 반복 + 정원 1명 글 20회
// 실행: run_test.sh com_tc_03 (W128_PW·W128_OUT 환경 변수 필요, 화면 없음)
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";

const API = "http://127.0.0.1:18002/api/v1";
const PW = process.env.W128_PW;
const OUT = process.env.W128_OUT;
const RUN = Date.now().toString(36);
const FEST = "fst_01M835B7EV224XPNKDJ9C2MMKS"; // 수성빛예술제 12/24~1/3
const ROUNDS = 20;
const log = [];
const t0 = Date.now();
const say = (msg) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1).padStart(5)}s] ${msg}`);
const psql = (sql) => execFileSync("docker", ["exec", "-i", "nolw128-db", "psql", "-U", "postgres", "-d", "noldaga", "-At", "-F", "|", "-v", "ON_ERROR_STOP=1"], { input: sql }).toString().trim();
const json = { "Content-Type": "application/json" };
async function user(tag) {
  const email = `w128-com03${tag}-${RUN}@example.test`;
  await fetch(`${API}/auth/signup`, { method: "POST", headers: json, body: JSON.stringify({ email, password: PW, display_name: `${tag}${RUN}`.slice(-12), birth_year: 1997, gender: "female" }) });
  return (await fetch(`${API}/auth/login`, { method: "POST", headers: json, body: JSON.stringify({ email, password: PW }) }).then((r) => r.json())).access_token;
}
async function call(path, tok, method = "GET", body) {
  const r = await fetch(`${API}${path}`, { method, headers: { ...json, Authorization: `Bearer ${tok}` }, body: body ? JSON.stringify(body) : undefined });
  const b = await r.json().catch(() => null);
  return { http: r.status, code: b?.error?.code, post_status: b?.post_status };
}

// 로그인 제한(429)에 걸리지 않게 계정 4개(작성자 1, 신청자 3)를 만들어 매 회 새 글에 다시 쓴다
let author, pool;
async function round(kind, i) {
  const capacity = kind === "left1_of2" ? 2 : 1;
  const applicants = pool.slice(0, capacity + 1);
  const post = await fetch(`${API}/companion-posts`, { method: "POST", headers: { ...json, Authorization: `Bearer ${author}` }, body: JSON.stringify({ festival_id: FEST, meet_at: "2026-12-27T18:00:00+09:00", capacity, gender_pref: "any" }) }).then((r) => r.json());
  const appIds = [];
  for (const t of applicants) {
    const r = await fetch(`${API}/companion-posts/${post.post_id}/applications`, { method: "POST", headers: { ...json, Authorization: `Bearer ${t}` }, body: "{}" }).then((x) => x.json());
    appIds.push(r.application_id);
  }
  let racing = appIds;
  if (capacity === 2) {
    await call(`/companion-applications/${appIds[0]}/approve`, author, "POST");
    racing = appIds.slice(1);
  }
  const results = await Promise.all(racing.map((id) => call(`/companion-applications/${id}/approve`, author, "POST")));
  const [status, approved, cap, members, approvedApps, sysMsgs] = psql(`SELECT p.status, p.approved_count, p.capacity,
    (SELECT count(*) FROM public.chat_members m WHERE m.room_id=p.room_id AND m.status='joined'),
    (SELECT count(*) FROM public.companion_applications a WHERE a.post_id=p.post_id AND a.status='approved'),
    (SELECT count(*) FROM public.chat_messages c WHERE c.room_id=p.room_id AND c.msg_type='system')
    FROM public.companion_posts p WHERE p.post_id='${post.post_id}'`).split("|");
  const ok = results.filter((r) => r.http === 200).length;
  const row = {
    kind, i, post_id: post.post_id, race: results.map((r) => `${r.http}${r.code ? ":" + r.code : ""}`).join(" / "),
    success: ok, post_status: status, approved_count: Number(approved), capacity: Number(cap),
    joined_members: Number(members), approved_applications: Number(approvedApps), system_messages: Number(sysMsgs),
  };
  row.pass = ok === 1 && status === "full" && row.approved_count === row.capacity && row.approved_applications === row.capacity && row.joined_members === row.capacity + 1;
  log.push(row);
  say(`  ${kind} #${String(i).padStart(2)}: 동시 승인 ${row.race} → 성공 ${ok}, 상태 ${status}, 승인 ${approved}/${cap}, 방 멤버 ${members} ${row.pass ? "✓" : "✗ 기준 어긋남"}`);
}

say("=== COM-TC-03 시작 (main 5f2a24a, 시험 묶음 nolw128, API 동시 요청) ===");
author = await user("a");
pool = [];
for (const k of ["p0", "p1", "p2"]) pool.push(await user(k));
if ([author, ...pool].some((t) => !t)) { say("계정 로그인 실패(로그인 제한일 수 있음). 잠시 뒤 다시 실행"); process.exit(1); }
say("작성자 1명·신청자 3명 계정 준비(매 회 새 글)");
say(`가) 정원 2명 글: 1명 승인 뒤 남은 1자리에 대기 2건 동시 승인 × ${ROUNDS}회`);
for (let i = 1; i <= ROUNDS; i++) await round("left1_of2", i);
say(`나) 정원 1명 글: 빈 1자리에 대기 2건 동시 승인 × ${ROUNDS}회`);
for (let i = 1; i <= ROUNDS; i++) await round("cap1", i);

const total = log.length, passed = log.filter((r) => r.pass).length;
const over = log.filter((r) => r.approved_count > r.capacity || r.approved_applications > r.capacity || r.joined_members > r.capacity + 1).length;
const loserCodes = [...new Set(log.flatMap((r) => r.race.split(" / ").filter((x) => !x.startsWith("200"))))];
const summary = { rounds: total, passed, over_capacity: over, loser_responses: loserCodes };
say(`요약: ${JSON.stringify(summary)}`);
writeFileSync(`${OUT}/com03_result.json`, JSON.stringify({ summary, rounds: log }, null, 2));
say("=== COM-TC-03 끝. 결과 파일: com03_result.json ===");
