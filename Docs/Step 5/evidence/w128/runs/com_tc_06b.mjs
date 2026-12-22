// COM-TC-06 보충: 차단 뒤 단체방 초대 거절(본 시험 6h에서 초대 대상 목록을 잘못 넣어 422로 끝나 다시 확인)
// A가 B를 차단한 뒤 ① A 방장 단체방에 B 초대 ② B 방장 단체방에 A 초대 ③ A가 B를 넣어 새 단체방 만들기
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";
const API = "http://127.0.0.1:18002/api/v1";
const PW = process.env.W128_PW, OUT = process.env.W128_OUT, RUN = Date.now().toString(36);
const json = { "Content-Type": "application/json" };
const t0 = Date.now(), log = [];
const say = (m) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1).padStart(5)}s] ${m}`);
const note = (s, v) => { log.push({ step: s, ...v }); say(`  └ 기록 ${s}: ${JSON.stringify(v)}`); };
async function call(path, tok, method = "GET", body) {
  const r = await fetch(`${API}${path}`, { method, headers: { ...json, Authorization: `Bearer ${tok}` }, body: body ? JSON.stringify(body) : undefined });
  const b = await r.json().catch(() => null);
  return { http: r.status, code: b?.error?.code, body: b };
}
const hc = (r) => `${r.http}${r.code ? ":" + r.code : ""}`;
const tok = {}, ids = {};
say("=== COM-TC-06 보충 (차단 뒤 단체방 초대) ===");
for (const k of ["a", "b", "c", "d"]) {
  const email = `w128-com06b${k}-${RUN}@example.test`;
  ids[k] = (await fetch(`${API}/auth/signup`, { method: "POST", headers: json, body: JSON.stringify({ email, password: PW, display_name: `${k}6b${RUN}`.slice(0, 12), birth_year: 1993, gender: "male" }) }).then((r) => r.json())).user_id;
  tok[k] = (await fetch(`${API}/auth/login`, { method: "POST", headers: json, body: JSON.stringify({ email, password: PW }) }).then((r) => r.json())).access_token;
}
const fr = async (x, y) => { const r = await call("/friend-requests", tok[x], "POST", { to_user_id: ids[y] }); await call(`/friend-requests/${r.body.request_id}/accept`, tok[y], "POST"); };
for (const [x, y] of [["a", "b"], ["a", "c"], ["a", "d"], ["b", "c"], ["b", "d"]]) await fr(x, y);
say("친구: A-B, A-C, A-D, B-C, B-D. A가 B 차단");
note("0_block", { http: (await call(`/me/blocks/${ids.b}`, tok.a, "PUT")).http });
const gA = await call("/chat-rooms", tok.a, "POST", { type: "friend_group", name: "A 방", invitee_ids: [ids.c, ids.d] });
note("1_a_owner_invites_b", { create: hc(gA), invite: hc(await call(`/chat-rooms/${gA.body.room_id}/invitations`, tok.a, "POST", { invitee_ids: [ids.b] })) });
const gB = await call("/chat-rooms", tok.b, "POST", { type: "friend_group", name: "B 방", invitee_ids: [ids.c, ids.d] });
note("2_b_owner_invites_a", { create: hc(gB), invite: hc(await call(`/chat-rooms/${gB.body.room_id}/invitations`, tok.b, "POST", { invitee_ids: [ids.a] })) });
note("3_a_creates_group_with_b", { create: hc(await call("/chat-rooms", tok.a, "POST", { type: "friend_group", name: "B 포함", invitee_ids: [ids.b, ids.c] })) });
note("4_b_creates_group_with_a", { create: hc(await call("/chat-rooms", tok.b, "POST", { type: "friend_group", name: "A 포함", invitee_ids: [ids.a, ids.c] })) });
const members = (room) => execFileSync("docker", ["exec", "nolw128-db", "psql", "-U", "postgres", "-d", "noldaga", "-At", "-c", `SELECT count(*) FROM public.chat_members WHERE room_id='${room}' AND user_id IN ('${ids.a}','${ids.b}') AND user_id <> (SELECT owner_id FROM public.chat_rooms WHERE room_id='${room}')`]).toString().trim();
note("5_blocked_party_in_rooms", { a_room_has_b: members(gA.body.room_id), b_room_has_a: members(gB.body.room_id) });
writeFileSync(`${OUT}/com06b_result.json`, JSON.stringify(log, null, 2));
say("=== 끝. 결과 파일: com06b_result.json ===");
