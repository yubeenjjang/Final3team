// REC-TC-05: 인기·둘러보기·최신 목록을 같은 세션에서 2번, 다른 날 1번 조회
// 기대: 같은 세션 순서 동일(고정 시드), 최신은 published_at 순, 동률 순서 고정
// 실행: run_test.sh rec_tc_05 (W128_PW·W128_CHROME·W128_OUT 환경 변수 필요)
import { chromium, devices } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";

const WEB = "http://127.0.0.1:13002";
const API = "http://127.0.0.1:18002/api/v1";
const OUT = process.env.W128_OUT;
const log = [];
const t0 = Date.now();
const say = (msg) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1).padStart(5)}s] ${msg}`);
const note = (step, v) => { log.push({ step, ...v }); say(`  └ 기록 ${step}: ${JSON.stringify(v).slice(0, 260)}`); };
const psql = (sql) => execFileSync("docker", ["exec", "nolw128-db", "psql", "-U", "postgres", "-d", "noldaga", "-At", "-c", sql]).toString().trim();
const get = async (path) => { const r = await fetch(`${API}${path}`); return { http: r.status, body: await r.json().catch(() => null) }; };
const ids = (r) => (r.body?.items ?? []).map((i) => i.festival_id);
async function allIds(path) {
  const out = [];
  for (let p = 1; p < 40; p++) {
    const r = await get(`${path}${path.includes("?") ? "&" : "?"}page=${p}&page_size=50`);
    out.push(...(r.body?.items ?? []));
    if (!r.body || out.length >= r.body.total || r.body.items.length === 0) break;
  }
  return out;
}
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

say("=== REC-TC-05 시작 (main 26519c84, 시험 묶음 nolw128) ===");

// 1) 인기(A39)
say("1) 인기 목록 A39 /festivals/popular");
const pop = await get("/festivals/popular?page=1");
note("1_popular_a39", { http: pop.http, body: JSON.stringify(pop.body).slice(0, 120) });

// 2) 둘러보기(A40): 시드 고정 2번, 시드 없이 2번, 다른 날 시드
say("2) 둘러보기 A40 /festivals/discover");
const d1 = await get("/festivals/discover?page_size=20");
const seed = d1.body.seed;
const d2 = await get(`/festivals/discover?page_size=20&seed=${encodeURIComponent(seed)}`);
const d3 = await get("/festivals/discover?page_size=20");
const p2a = await get(`/festivals/discover?page=2&page_size=20&seed=${encodeURIComponent(seed)}`);
const p2b = await get(`/festivals/discover?page=2&page_size=20&seed=${encodeURIComponent(seed)}`);
const otherDaySeed = seed.replace(/^\d{8}/, "20261222");
const dDay = await get(`/festivals/discover?page_size=20&seed=${encodeURIComponent(otherDaySeed)}`);
const allD = await allIds(`/festivals/discover?seed=${encodeURIComponent(seed)}`);
note("2_discover_a40", {
  seed_format: seed.replace(/[0-9a-f]{8}$/, "xxxxxxxx"),
  same_seed_same_order: same(ids(d1), ids(d2)),
  same_seed_page2_same: same(ids(p2a), ids(p2b)),
  no_seed_new_order: !same(ids(d1), ids(d3)),
  other_day_seed_differs: !same(ids(d1), ids(dDay)),
  pages_total: allD.length, pages_unique: new Set(allD.map((i) => i.festival_id)).size, total: d1.body.total,
});

// 3) 최신(A41): published_at 내림차순, 동률은 festival_id 오름차순, 2번 같은가
say("3) 최신 A41 /festivals/recent (전체 페이지)");
const r1 = await allIds("/festivals/recent");
const r2 = await allIds("/festivals/recent");
let orderOk = true, ties = 0, tieOrderOk = true;
for (let i = 1; i < r1.length; i++) {
  const a = r1[i - 1], b = r1[i];
  const ta = Date.parse(a.published_at), tb = Date.parse(b.published_at);
  if (ta < tb) orderOk = false;
  if (ta === tb) { ties++; if (a.festival_id > b.festival_id) tieOrderOk = false; }
}
const dbTop = psql("select festival_id from public.festivals where review_status='approved' and published_at is not null and event_status<>'cancelled' and (end_date is null or end_date >= (now() at time zone 'Asia/Seoul')::date) order by published_at desc, festival_id asc limit 5").split("\n");
note("3_recent_a41", { total: r1.length, desc_by_published_at: orderOk, tie_pairs: ties, tie_order_by_id: tieOrderOk, twice_same: same(r1.map((i) => i.festival_id), r2.map((i) => i.festival_id)), top5_matches_db: same(r1.slice(0, 5).map((i) => i.festival_id), dbTop) });

// 4) 화면: 홈·축제 탭의 인기/새로 올라온 영역이 무엇을 쓰는가, 같은 세션 2번
const headed = process.env.W128_HEADED === "1";
const browser = await chromium.launch({ executablePath: process.env.W128_CHROME, headless: !headed, slowMo: headed ? 200 : 0 });
const ctx = await browser.newContext({ ...devices["iPhone 13"], locale: "ko-KR" });
const page = await ctx.newPage();
const calls = [];
page.on("request", (req) => { const u = new URL(req.url()); if (u.pathname.startsWith("/api/v1/festivals")) calls.push(u.pathname + u.search); });
const cards = async () => { await page.waitForLoadState("networkidle"); await page.waitForTimeout(1200); return page.locator('a[href^="/festivals/fst_"]').evaluateAll((as) => as.map((a) => a.getAttribute("href").split("/")[2])); };
const views = {};
for (const [key, path] of [["festivals_tab", "/festivals"], ["popular_all", "/festivals/all?section=popular"], ["new_all", "/festivals/all?section=new"], ["all_all", "/festivals/all?section=all"]]) {
  say(`4) 화면 ${path} 두 번 열기`);
  calls.length = 0;
  await page.goto(`${WEB}${path}`); const first = await cards();
  const apiCalls = [...new Set(calls)];
  await page.goto(`${WEB}${path}`); const second = await cards();
  views[key] = first;
  if (key === "festivals_tab") await page.screenshot({ path: `${OUT}/rec05_1_festivals_tab.png` });
  note(`4_screen_${key}`, { cards: first.length, same_twice: same(first, second), api_calls: apiCalls.slice(0, 4) });
}
note("5_section_lists_identical", { popular_eq_all: same(views.popular_all, views.all_all), new_eq_all: same(views.new_all, views.all_all), new_eq_recent_top: same(views.new_all.slice(0, 5), r1.slice(0, 5).map((i) => i.festival_id)) });
await browser.close();
writeFileSync(`${OUT}/rec05_result.json`, JSON.stringify(log, null, 2));
say("=== REC-TC-05 끝. 결과 파일: rec05_result.json ===");
