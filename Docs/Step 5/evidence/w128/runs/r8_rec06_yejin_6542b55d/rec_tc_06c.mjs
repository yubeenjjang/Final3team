// REC-TC-06: 사진 없음·태그 없음·추천 0건·추천 API 500
// 기대: 사진 없음 → 대체 이미지, 추천 0건 → 빈 상태 배너, 500 → 전체 보기 안내가 각각 표시됨.
//       네 경우 모두 깨진 이미지·빈 카드 0건, 같은 화면의 축제 목록은 정상.
// 방법: 브라우저에서 추천 API(A38) 응답만 가로채 바꾼다(서버·DB는 그대로). 나머지 API는 실제 응답.
// 실행: run_test.sh rec_tc_06 (W128_PW·W128_CHROME·W128_OUT 환경 변수 필요)
import { chromium, devices } from "@playwright/test";
import { writeFileSync } from "node:fs";

const WEB = "http://127.0.0.1:13002";
const API = "http://127.0.0.1:18002/api/v1";
const PW = process.env.W128_PW;
const OUT = process.env.W128_OUT;
const RUN = Date.now().toString(36);
const EMAIL = `w128-rec06-${RUN}@example.test`;
const log = [];
const t0 = Date.now();
const say = (msg) => console.log(`[${((Date.now() - t0) / 1000).toFixed(1).padStart(5)}s] ${msg}`);
const note = (step, v) => { log.push({ step, ...v }); say(`  └ 기록 ${step}: ${JSON.stringify(v).slice(0, 300)}`); };

say("=== REC-TC-06 시작 (yejin 6542b55d, 시험 묶음 nolw128) ===");
await fetch(`${API}/auth/signup`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email: EMAIL, password: PW, display_name: `r6${RUN}`.slice(0, 12), birth_year: 1995, gender: "female" }) });
const tok = (await fetch(`${API}/auth/login`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email: EMAIL, password: PW }) }).then((r) => r.json())).access_token;
const H = { Authorization: `Bearer ${tok}`, "Content-Type": "application/json" };
await fetch(`${API}/me/festival-preferences`, { method: "PUT", headers: H, body: JSON.stringify({ scenarios: ["family_relaxed", "friends_activity"], skip: false }) });
const real = await fetch(`${API}/festivals/recommended?page=1&page_size=20`, { headers: H }).then((r) => r.json());
say(`실제 추천 ${real.total}건을 바탕으로 네 경우를 만든다`);

const CASES = {
  photo_none: () => ({ status: 200, body: { ...real, items: real.items.map((it, i) => i === 0 ? { ...it, image_url: null, thumbnail_url: null } : i === 1 ? { ...it, image_url: "http://127.0.0.1:9/no-such-image.jpg", thumbnail_url: null } : it) } }),
  tags_none: () => ({ status: 200, body: { ...real, items: real.items.map((it) => ({ ...it, applied_tags: [], recommendation_reason: [] })) } }),
  zero: () => ({ status: 200, body: { ...real, items: [], total: 0, fallback: null } }),
  api_500: () => ({ status: 500, body: { error: { code: "INTERNAL_ERROR", message: "시험용 500", request_id: "req_test", retryable: true } } }),
};
const SCREENS = [["recommendations", "/recommendations"], ["home", "/"], ["festivals_tab", "/festivals"], ["personal_all", "/festivals/all?section=personal"]];

const headed = process.env.W128_HEADED === "1";
const browser = await chromium.launch({ executablePath: process.env.W128_CHROME, headless: !headed, slowMo: headed ? 150 : 0 });
const ctx = await browser.newContext({ ...devices["iPhone 13"], locale: "ko-KR" });
const page = await ctx.newPage();
await page.goto(`${WEB}/auth/login`);
await page.fill('input[name="email"]', EMAIL);
await page.fill('input[name="password"]', PW);
await page.locator('form button[type="submit"]').click();
await page.waitForURL((u) => !u.pathname.startsWith("/auth/login"), { timeout: 15000 });

let current = null;
await page.route("**/api/v1/festivals/recommended**", async (route) => {
  if (!current) return route.continue();
  const { status, body } = CASES[current]();
  await route.fulfill({ status, contentType: "application/json", body: JSON.stringify(body) });
});

const recIds = new Set(real.items.map((i) => i.festival_id));
for (const caseName of Object.keys(CASES)) {
  current = caseName;
  for (const [screen, path] of SCREENS) {
    say(`${caseName} / ${path}`);
    await page.goto(`${WEB}${path}`);
    await page.waitForLoadState("networkidle");
    await page.waitForTimeout(1800);
    const r = await page.evaluate((ids) => {
      const imgs = [...document.querySelectorAll("img")].filter((img) => img.getBoundingClientRect().width > 40);
      const broken = imgs.filter((img) => img.complete && img.naturalWidth === 0).map((img) => img.getAttribute("alt") || img.src.slice(0, 60));
      const links = [...document.querySelectorAll('a[href^="/festivals/fst_"]')];
      const recCards = [...new Set(links.map((a) => a.getAttribute("href").split("/")[2]).filter((id) => ids.includes(id)))];
      const allCards = [...new Set(links.map((a) => a.getAttribute("href").split("/")[2]))];
      const articles = [...document.querySelectorAll("article")];
      const emptyCards = articles.filter((a) => !a.innerText.trim()).length;
      const text = document.body.innerText;
      const msgs = ["준비 중이에요", "추천할 축제가 없", "없어요", "불러오지 못했어요", "전체 축제", "전체보기", "다시 시도"].filter((m) => text.includes(m));
      const alerts = [...document.querySelectorAll('[role="alert"],[role="status"]')].map((e) => e.innerText.trim()).filter((t) => t && t !== document.title);
      return { cards_total: allCards.length, rec_cards: recCards.length, broken_images: broken, empty_articles: emptyCards, messages: msgs, alerts };
    }, [...recIds]);
    await page.screenshot({ path: `${OUT}/rec06_${caseName}_${screen}.png` });
    note(`${caseName}/${screen}`, r);
  }
}
await browser.close();
writeFileSync(`${OUT}/rec06_result.json`, JSON.stringify(log, null, 2));
say("=== REC-TC-06 끝. 결과 파일: rec06_result.json ===");
