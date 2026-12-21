// W69 화면 2차: TC-06~09(목록·필터·상세 연결), TC-12·DATA-TC-03(미지원), TC-11·13·14·DEMO-TC-01·DATA-TC-06(혼잡 표시: 응답 가로채기)
import { chromium } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";
const WEB = "http://127.0.0.1:13002", OUT = process.env.W128_OUT;
const SEOUL = "fst_01M835BYKKNJ8CZP9RP09ST18D", BUSAN = "fst_01M835AMPZKNH5E8D9DSD38HZT";
const psql = (sql) => execFileSync("docker", ["exec", "-i", "nolw128-db", "psql", "-U", "postgres", "-d", "noldaga", "-At", "-F", "|"], { input: sql }).toString().trim();
const log = {}; const note = (k, v) => { log[k] = v; console.log(k, JSON.stringify(v).slice(0, 400)); };
const b = await chromium.launch({ executablePath: process.env.W128_CHROME });
const ctx = await b.newContext({ viewport: { width: 1280, height: 900 }, locale: "ko-KR" });
const shot = (pg, k) => pg.screenshot({ path: `${OUT}/W69_${k}.png`, fullPage: true });
const cards = (pg) => pg.$$eval('a[href^="/festivals/fst_"]', (as) => as.map((a) => ({ id: a.getAttribute("href").split("/")[2], text: a.innerText.replace(/\s+/g, " ").slice(0, 120) })));
const api = []; ctx.on("response", async (r) => { if (r.url().includes("/api/v1/festivals") && r.request().method() === "GET") api.push({ url: r.url().replace(/^.*\/api\/v1/, ""), status: r.status() }); });

// TC-06: 홈 첫 화면(전국 지도·카드)
let pg = await ctx.newPage();
await pg.goto(WEB + "/", { waitUntil: "networkidle" }); await pg.waitForTimeout(2500); await shot(pg, "TC-06_home");
note("TC-06_home", { markers: await pg.locator(".leaflet-marker-icon, [data-testid*=marker]").count(), cards: (await cards(pg)).length });
await pg.goto(WEB + "/map", { waitUntil: "networkidle" }); await pg.waitForTimeout(2000);
note("TC-06_map", { markers: await pg.locator(".leaflet-marker-icon, [data-testid*=marker]").count(), select_text: (await pg.locator("body").innerText()).slice(0, 80) });

// TC-07·08: 전체 목록 필터
await pg.goto(WEB + "/festivals/all", { waitUntil: "networkidle" }); await pg.waitForTimeout(2000);
const all0 = await cards(pg); await shot(pg, "TC-07_all_initial");
note("TC-07_initial", { cards: all0.length, sample: all0.slice(0, 3) });
const db = psql(`select count(*) filter (where region_code='BUSAN' and end_date>=current_date), count(*) filter (where start_date>current_date), count(*) filter (where end_date<current_date), count(*) filter (where current_date between start_date and end_date) from public.festivals where review_status='approved'`).split("|");
note("DB_counts", { busan_active: db[0], upcoming: db[1], ended: db[2], ongoing: db[3] });
async function clickText(t) { const el = pg.getByRole("button", { name: t, exact: true }).first(); if (await el.count()) { await el.click(); } else { await pg.getByText(t, { exact: true }).first().click(); } await pg.waitForLoadState("networkidle"); await pg.waitForTimeout(1500); }
async function scrollAll() { for (let i = 0; i < 15; i++) { const more = pg.getByRole("button", { name: /더 ?보기/ }); if (await more.count()) { await more.first().click().catch(() => {}); await pg.waitForTimeout(800); } else break; } }
try { await clickText("부산"); await scrollAll(); const c = await cards(pg); await shot(pg, "TC-07_busan");
  note("TC-07_busan", { cards: c.length, non_busan: c.filter((x) => !x.text.includes("부산")).map((x) => x.text) }); } catch (e) { note("TC-07_busan", { error: e.message }); }
try { await clickText("전체"); } catch {}
for (const st of ["예정", "종료", "진행 중"]) {
  try { await clickText(st); await scrollAll(); const c = await cards(pg); await shot(pg, `TC-08_${st.replace(" ", "")}`);
    const ids = c.map((x) => `'${x.id}'`).join(",") || "''";
    const rows = c.length ? psql(`select festival_id, start_date, end_date from public.festivals where festival_id in (${ids})`).split("\n").map((l) => l.split("|")) : [];
    const today = psql("select current_date");
    const bad = rows.filter(([, s, e]) => st === "예정" ? !(s > today) : st === "종료" ? !(e < today) : !(s <= today && e >= today));
    note(`TC-08_${st}`, { cards: c.length, wrong_period: bad, labels: [...new Set(c.map((x) => (x.text.match(/진행 중|예정|종료/) || ["?"])[0]))] });
  } catch (e) { note(`TC-08_${st}`, { error: e.message }); }
}
// TC-09: 카드 선택 → 같은 ID 상세·공식 링크
await pg.goto(WEB + "/festivals/all", { waitUntil: "networkidle" }); await pg.waitForTimeout(1500);
const first = (await cards(pg))[3];
await pg.locator(`a[href="/festivals/${first.id}"]`).first().click(); await pg.waitForLoadState("networkidle"); await pg.waitForTimeout(1500);
const title = psql(`select title, official_url from public.festivals where festival_id='${first.id}'`).split("|");
const links = await pg.$$eval("a[href^=http]", (as) => as.map((a) => a.href));
await shot(pg, "TC-09_detail");
note("TC-09", { card: first, url: pg.url(), url_has_id: pg.url().includes(first.id), db_title: title[0], title_shown: (await pg.locator("h1, h2").first().innerText()).trim(), official_url_db: title[1], official_link_shown: links.some((l) => title[1] && l.startsWith(title[1].replace(/\/$/, ""))) });

// TC-12·DATA-TC-03: 서울 밖(부산)·서울 미매핑 상세
for (const [k, id] of [["busan", BUSAN], ["seoul_unmapped", SEOUL]]) {
  await pg.goto(`${WEB}/festivals/${id}`, { waitUntil: "networkidle" }); await pg.waitForTimeout(2000);
  const crowd = await pg.locator('[data-testid="live-info-crowd"]').innerText().catch(() => "");
  const body = await pg.locator("body").innerText();
  await shot(pg, `TC-12_${k}`);
  note(`TC-12_${k}`, { crowd: crowd.replace(/\s+/g, " "), detail_kept: body.includes("축제 정보") && body.includes("주소"), weather: /현장 날씨/.test(body), facilities: /화장실/.test(body), api_crowd: JSON.parse(execFileSync("curl", ["-s", `http://127.0.0.1:18002/api/v1/festivals/${id}/crowd`]).toString()).notices });
}

// 혼잡 표시(응답 가로채기): 서울 축제에 '붐빔' 구역 1개, 평소 대비 필드 없음, 12시간 전망
const now = new Date(); const obs = new Date(now.getTime() - 5 * 60000);
const area = { area_code: "POI009", area_name: "광화문·덕수궁", relation_type: "contains", congest_level: "붐빔", congest_color: "red", congest_message: "사람이 몰려 있어 가급적 피하세요(W69 가로채기)", population_min: 48000, population_max: 50000, observed_at: obs.toISOString(),
  forecast: Array.from({ length: 12 }, (_, i) => ({ time: new Date(obs.getTime() + (i + 1) * 3600000).toISOString(), congest_level: i < 3 ? "붐빔" : "보통", population_min: 30000, population_max: 32000 })), center: { lat: 37.5659, lng: 126.9751 }, boundary: null };
const fake = { is_mock: true, festival_id: SEOUL, status: "ok", coverage: { scope: "seoul_only", region_code: "SEOUL", supported: true }, source: "seoul_citydata", observed_at: obs.toISOString(), notices: [], error: null, areas: [area] };
await ctx.route(`**/festivals/${SEOUL}/crowd*`, (r) => r.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(fake) }));
for (const [k, p] of [["detail", `/festivals/${SEOUL}`], ["live", `/festivals/${SEOUL}/live`]]) {
  pg = await ctx.newPage(); await pg.goto(WEB + p, { waitUntil: "networkidle" }); await pg.waitForTimeout(2500);
  for (const t of ["확인하기", "주변 혼잡"]) { const el = pg.getByText(t, { exact: true }).first(); if (await el.count()) { await el.click().catch(() => {}); await pg.waitForTimeout(2000); break; } }
  const body = await pg.locator("body").innerText(); await shot(pg, `TC-13_${k}`);
  writeFileSync(`${OUT}/W69_TC-13_${k}.txt`, body);
  note(`TC-13_${k}`, { level_shown: body.includes("붐빔"), danger_words: (body.match(/위험|통제|대피|사고 발생|확정/g) || []), compare_words: (body.match(/평소 ?대비|평소보다|평균 대비/g) || []), observed_shown: /관측|기준/.test(body), source_shown: /서울|출처/.test(body), forecast_words: (body.match(/전망|예측|이후|시간 뒤|\d+시/g) || []).slice(0, 8) });
}
writeFileSync(`${OUT}/W69_scr2.json`, JSON.stringify({ log, api: api.slice(0, 200) }, null, 1));
await b.close();
