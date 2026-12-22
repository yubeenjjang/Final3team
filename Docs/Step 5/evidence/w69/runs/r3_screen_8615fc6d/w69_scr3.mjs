// W69 화면 3차: 지도 혼잡 표시(가로채기: ok·stale·source_error), 지역 필터(select), 종료 목록 건수
import { chromium } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";
const WEB = "http://127.0.0.1:13002", OUT = process.env.W128_OUT;
const psql = (sql) => execFileSync("docker", ["exec", "-i", "nolw128-db", "psql", "-U", "postgres", "-d", "noldaga", "-At", "-F", "|"], { input: sql }).toString().trim();
const log = {}; const note = (k, v) => { log[k] = v; console.log(k, JSON.stringify(v).slice(0, 500)); };
const b = await chromium.launch({ executablePath: process.env.W128_CHROME });
const shot = (pg, k) => pg.screenshot({ path: `${OUT}/W69_${k}.png`, fullPage: true });
const cards = (pg) => pg.$$eval('a[href^="/festivals/fst_"]', (as) => as.map((a) => ({ id: a.getAttribute("href").split("/")[2], text: a.innerText.replace(/\s+/g, " ").slice(0, 120) })));
const obs = new Date(Date.now() - 5 * 60000).toISOString();
const area = (lvl, color) => ({ area_code: "POI009", area_name: "광화문·덕수궁", relation_type: "contains", congest_level: lvl, congest_color: color, congest_message: "W69 가로채기 문구", population_min: 48000, population_max: 50000, observed_at: obs,
  forecast: Array.from({ length: 12 }, (_, i) => ({ time: new Date(Date.parse(obs) + (i + 1) * 3600000).toISOString(), congest_level: "보통", population_min: 30000, population_max: 32000 })), center: { lat: 37.5687, lng: 126.9777 }, boundary: null });
const body = (status, extra = {}) => ({ is_mock: true, festival_id: "x", status, coverage: { scope: "seoul_only", region_code: "SEOUL", supported: true }, source: "seoul_citydata", observed_at: obs, notices: [], error: null, areas: [area("붐빔", "red")], ...extra });
const cases = {
  ok: body("ok"),
  stale: body("stale", { error: { code: "SOURCE_STALE", message: "정보가 오래됐어요", retryable: false } }),
  source_error: { ...body("unavailable", { error: { code: "SOURCE_ERROR", message: "혼잡 원본을 지금 확인할 수 없어요", retryable: true } }), areas: [] },
};
for (const [k, fake] of Object.entries(cases)) {
  const ctx = await b.newContext({ viewport: { width: 1280, height: 900 }, locale: "ko-KR" });
  await ctx.route("**/festivals/*/crowd?*", (r) => r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fake) }));
  await ctx.route("**/festivals/*/crowd", (r) => r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fake) }));
  const pg = await ctx.newPage(); await pg.goto(WEB + "/map", { waitUntil: "networkidle" }); await pg.waitForTimeout(3000);
  const chip = pg.getByText("현재 혼잡도").first(); if (await chip.count()) { await chip.click().catch(() => {}); await pg.waitForTimeout(1500); }
  const t = await pg.locator("body").innerText(); await shot(pg, `MAP_crowd_${k}`); writeFileSync(`${OUT}/W69_MAP_crowd_${k}.txt`, t);
  note(`MAP_crowd_${k}`, { level: (t.match(/여유|보통|약간 붐빔|붐빔/g) || []).slice(0, 4), observed: (t.match(/서울시 관측[^\n]*/) || [""])[0], stale_label: t.includes("업데이트 지연"), error_text: (t.match(/확인할 수 없어요|불러올 수 없어요|오래됐어요/g) || []), danger: t.match(/위험|통제 중|대피|확정/g) || [], compare: t.match(/평소 ?대비|평소보다/g) || [], forecast: t.match(/전망|예보|시간 뒤|\d+시간 후/g) || [] });
  await ctx.close();
}
// 지역 select·종료 목록
const ctx = await b.newContext({ viewport: { width: 1280, height: 900 }, locale: "ko-KR" });
const pg = await ctx.newPage(); await pg.goto(WEB + "/festivals/all", { waitUntil: "networkidle" }); await pg.waitForTimeout(1500);
const sel = pg.locator("select").first(); await sel.selectOption("BUSAN"); await pg.waitForLoadState("networkidle"); await pg.waitForTimeout(2000);
let c = await cards(pg); await shot(pg, "TC-07_busan");
note("TC-07_busan", { cards: c.length, non_busan: c.filter((x) => !x.text.includes("부산")).map((x) => x.text), db_busan_active_or_upcoming: psql("select count(*) from public.festivals where review_status='approved' and region_code='BUSAN' and end_date>=current_date") });
await sel.selectOption({ index: 0 }); await pg.waitForTimeout(1500);
await pg.getByRole("button", { name: "종료", exact: true }).first().click(); await pg.waitForLoadState("networkidle"); await pg.waitForTimeout(2000);
for (let i = 0; i < 80; i++) { await pg.mouse.wheel(0, 4000); await pg.waitForTimeout(250); }
await pg.waitForTimeout(1500); c = await cards(pg);
const tail = (await pg.locator("body").innerText()).slice(-300).replace(/\s+/g, " ");
note("TC-08_ended_scroll", { cards: c.length, db_ended: psql("select count(*) from public.festivals where review_status='approved' and end_date<current_date"), tail });
writeFileSync(`${OUT}/W69_scr3.json`, JSON.stringify(log, null, 1));
await b.close();
