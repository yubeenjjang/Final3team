// W69 TC-10 재시험(D10): 실제 서울 도시데이터로 상세 혼잡 카드의 단계·추정 인구·관측 시각·출처를 API 응답과 구역별로 대조하고 현장 화면을 남긴다
import { chromium } from "@playwright/test";
import { writeFileSync, appendFileSync } from "node:fs";
const WEB = "http://127.0.0.1:13002", OUT = process.env.W128_OUT, LOG = process.argv[2];
const say = (m) => { const l = `[${new Date().toTimeString().slice(0, 8)}] ${m}`; console.log(l); appendFileSync(LOG, l + "\n"); };
const FEST = { lantern: "fst_01M835B57450M888RBNEFVRWWA", cheonggye: "fst_01M835BMB1QD1DFYQEN3GR8FVK" };
const kst = (iso) => new Date(iso).toLocaleTimeString("en-GB", { timeZone: "Asia/Seoul", hour: "2-digit", minute: "2-digit" });
const res = {};
const b = await chromium.launch({ executablePath: process.env.W128_CHROME });
const ctx = await b.newContext({ viewport: { width: 1280, height: 900 }, locale: "ko-KR", timezoneId: "Asia/Seoul" });
for (const [k, id] of Object.entries(FEST)) for (const [tag, path] of [["detail", `/festivals/${id}`], ["live", `/festivals/${id}/live`]]) {
  const pg = await ctx.newPage(); let crowd = null, http = null;
  pg.on("response", async (r) => { if (/\/api\/v1\/festivals\/[^/]+\/crowd/.test(r.url())) { http = r.status(); try { crowd = await r.json(); } catch {} } });
  await pg.goto(WEB + path, { waitUntil: "networkidle", timeout: 60000 }).catch((e) => say(`${k}_${tag} 이동 오류 ${e.message.slice(0, 80)}`));
  await pg.waitForTimeout(4000);
  const card = pg.locator('[data-testid="live-info-crowd"]').first();
  const rows = await card.locator("li").evaluateAll((ls) => ls.map((l) => ({ text: l.innerText.replace(/\s+/g, " "), time: l.querySelector("time")?.getAttribute("datetime") ?? null, shown: l.querySelector("time")?.innerText ?? null }))).catch(() => []);
  await pg.screenshot({ path: `${OUT}/${k}_${tag}.png`, fullPage: true });
  if (rows.length) await card.screenshot({ path: `${OUT}/${k}_${tag}_card.png` });
  writeFileSync(`${OUT}/${k}_${tag}.txt`, await pg.evaluate(() => document.body.innerText));
  writeFileSync(`${OUT}/${k}_${tag}.api.json`, JSON.stringify(crowd, null, 1));
  say(`${k}_${tag}: 혼잡 API HTTP ${http} 상태 ${crowd?.status} 모의 ${crowd?.is_mock} 출처 ${crowd?.source} 기준 ${crowd?.observed_at} 오류 ${crowd?.error?.code ?? "없음"}`);
  const checks = (crowd?.nearby_areas ?? []).map((a) => {
    const row = rows.find((r) => r.text.includes(a.area_name + " ") || r.text.startsWith(a.area_name)); const d = a.data;
    if (!d) return { area: a.area_name, api: null, row: row?.text ?? null };
    const at = d.observed_at ?? crowd.observed_at; const n = (x) => x.toLocaleString("ko-KR");
    return { area: a.area_name, level: !!row?.text.includes(d.congest_level), population: !!row?.text.includes(`${n(d.population_min)}~${n(d.population_max)}명`), time_attr: row?.time === at, time_shown: !!row?.shown?.includes(kst(at)), source: !!row?.text.includes("출처 서울시 실시간 도시데이터"), api_time: at, row: row?.text ?? null, shown: row?.shown ?? null };
  });
  if (tag === "detail") checks.forEach((c) => say(`   ${JSON.stringify(c)}`));
  else say(`   현장 화면 혼잡 글자: ${((await pg.evaluate(() => document.body.innerText)).match(/주변 혼잡[\s\S]{0,40}/) || ["(없음)"])[0].replace(/\s+/g, " ")}`);
  res[`${k}_${tag}`] = { http, status: crowd?.status, is_mock: crowd?.is_mock, rows, checks };
  await pg.close();
}
writeFileSync(`${OUT}/w69_tc10.json`, JSON.stringify(res, null, 1));
await b.close();
