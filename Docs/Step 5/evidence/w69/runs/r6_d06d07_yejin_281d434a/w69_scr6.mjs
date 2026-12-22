// W69 화면 6차: D06(서울 미매핑 안내)·D07(상세 혼잡 카드 관측 시각·출처) 재확인. yejin 281d434a 화면, 모의
import { chromium } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";
const WEB = "http://127.0.0.1:13002", OUT = process.env.W128_OUT;
const SEOUL = "fst_01M835BYKKNJ8CZP9RP09ST18D", BUSAN = "fst_01M835AMPZKNH5E8D9DSD38HZT";
const log = {}; const note = (k, v) => { log[k] = v; console.log(k, JSON.stringify(v).slice(0, 500)); };
const b = await chromium.launch({ executablePath: process.env.W128_CHROME });
const ctx = await b.newContext({ viewport: { width: 1280, height: 900 }, locale: "ko-KR", timezoneId: "Asia/Seoul" });
const shot = (pg, k) => pg.screenshot({ path: `${OUT}/W69_${k}.png`, fullPage: true });
const crowdText = async (pg) => (await pg.locator('[data-testid="live-info-crowd"]').innerText().catch(() => "")).replace(/\s+/g, " ");
let pg = await ctx.newPage();
// D06: 서울 밖(부산)·서울 미매핑, 실제 API 응답 그대로
for (const [k, id] of [["busan", BUSAN], ["seoul_unmapped", SEOUL]]) {
  await pg.goto(`${WEB}/festivals/${id}`, { waitUntil: "networkidle" }); await pg.waitForTimeout(2000);
  await shot(pg, `D06_${k}`);
  note(`D06_${k}`, { crowd_card: await crowdText(pg), api_notices: JSON.parse(execFileSync("curl", ["-s", `http://127.0.0.1:18002/api/v1/festivals/${id}/crowd`]).toString()).notices });
}
// D07: 가로채기. ① 모의 표시(is_mock true) ② 실제 출처(is_mock false, seoul_citydata) — nearby_areas·areas 두 모양
const obs = new Date(Date.now() - 5 * 60000);
const area = { area_code: "POI009", area_name: "광화문·덕수궁", relation_type: "contains", congest_level: "붐빔", congest_color: "red", congest_message: "W69 가로채기", population_min: 48000, population_max: 50000, observed_at: obs.toISOString(), forecast: [], center: { lat: 37.5659, lng: 126.9751 }, boundary: null };
const base = { festival_id: SEOUL, status: "ok", coverage: { scope: "seoul_only", region_code: "SEOUL", supported: true }, source: "seoul_citydata", observed_at: obs.toISOString(), notices: [], error: null };
const cases = {
  mock_areas: { ...base, is_mock: true, areas: [area] },
  real_areas: { ...base, is_mock: false, areas: [area] },
  real_nearby: { ...base, is_mock: false, areas: [area], nearby_areas: [{ area_code: "POI009", area_name: "광화문·덕수궁", distance_m: 350, data: area, error: null }] },
};
for (const [k, body] of Object.entries(cases)) {
  const c2 = await b.newContext({ viewport: { width: 1280, height: 900 }, locale: "ko-KR", timezoneId: "Asia/Seoul" });
  await c2.route(`**/festivals/${SEOUL}/crowd*`, (r) => r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) }));
  const p = await c2.newPage(); await p.goto(`${WEB}/festivals/${SEOUL}`, { waitUntil: "networkidle" }); await p.waitForTimeout(2500);
  await p.screenshot({ path: `${OUT}/W69_D07_${k}.png`, fullPage: true });
  const t = await crowdText(p);
  const hhmm = obs.toLocaleTimeString("ko-KR", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Asia/Seoul" });
  note(`D07_${k}`, { crowd_card: t, observed_label: /관측 시각/.test(t), source_label: (t.match(/출처 [^ ]+( [^ ]+)*?(?= 관측| 추정|$)/) || [""])[0].slice(0, 40), obs_time_hint: hhmm });
  await c2.close();
}
writeFileSync(`${OUT}/W69_scr6.json`, JSON.stringify(log, null, 1));
await b.close();
