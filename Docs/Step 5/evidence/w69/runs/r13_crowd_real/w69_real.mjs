// W69 TC-10·11·DATA-TC-06: 실제 서울 도시데이터·TourAPI로 축제 상세·현장 화면과 API 응답을 남긴다
import { chromium } from "@playwright/test";
import { writeFileSync, appendFileSync } from "node:fs";
const WEB = "http://127.0.0.1:13002", API = "http://127.0.0.1:18002/api/v1", OUT = process.env.W128_OUT, LOG = process.argv[2];
const say = (m) => { const l = `[${new Date().toTimeString().slice(0, 8)}] ${m}`; console.log(l); appendFileSync(LOG, l + "\n"); };
const FEST = { lantern: "fst_01M835B57450M888RBNEFVRWWA", cheonggye: "fst_01M835BMB1QD1DFYQEN3GR8FVK" };
const res = {};
for (const [k, id] of Object.entries(FEST)) {
  const r = await fetch(`${API}/festivals/${id}/visit-forecast`); const v = await r.json();
  writeFileSync(`${OUT}/visit_${k}.json`, JSON.stringify(v, null, 1));
  say(`방문 예측 API ${k}: HTTP ${r.status} 상태 ${v.status} 예측 ${v.forecast?.status} 장소 ${v.forecast?.attraction} ${v.forecast?.days?.length ?? 0}일 ${JSON.stringify((v.forecast?.days || []).slice(0, 3))} 지역수요 ${JSON.stringify(v.region_demand)}`);
  res[k] = { visit: { http: r.status, body: v } };
}
const b = await chromium.launch({ executablePath: process.env.W128_CHROME });
const ctx = await b.newContext({ viewport: { width: 1280, height: 900 }, locale: "ko-KR", timezoneId: "Asia/Seoul" });
for (const [k, id] of Object.entries(FEST)) {
  for (const [tag, path] of [["detail", `/festivals/${id}`], ["live", `/festivals/${id}/live`]]) {
    const pg = await ctx.newPage(); const api = [];
    pg.on("response", async (r) => { const u = r.url(); if (!u.includes(":18002/") || !/crowd|visit/.test(u)) return; let body = null; try { body = await r.json(); } catch {} api.push({ url: u.replace(/^.*\/api\/v1/, ""), status: r.status(), body }); });
    await pg.goto(WEB + path, { waitUntil: "networkidle", timeout: 60000 }).catch((e) => say(`${k}_${tag} 이동 오류 ${e.message.slice(0, 80)}`));
    await pg.waitForTimeout(4000);
    await pg.screenshot({ path: `${OUT}/${k}_${tag}.png`, fullPage: true });
    const crowdBox = await pg.locator('[data-testid="live-info-crowd"]').first().innerText({ timeout: 3000 }).catch(() => "");
    let crowdHtml = await pg.locator('[data-testid="live-info-crowd"]').first().evaluate((e) => { const out = []; e.querySelectorAll("*").forEach((n) => { const s = getComputedStyle(n); if (n.children.length === 0 && n.textContent.trim()) out.push([n.textContent.trim().slice(0, 40), s.color, s.backgroundColor]); }); return out; }).catch(() => []);
    const text = await pg.evaluate(() => document.body.innerText);
    writeFileSync(`${OUT}/${k}_${tag}.txt`, text); writeFileSync(`${OUT}/${k}_${tag}.api.json`, JSON.stringify(api, null, 1));
    const c = api.find((a) => /\/crowd/.test(a.url))?.body;
    const a0 = c?.areas?.[0];
    say(`${k}_${tag}: 혼잡 API ${c ? `${c.status} 지역 ${a0?.area_name} 단계 ${a0?.congest_level} 색 ${a0?.congest_color} 인구 ${a0?.population_min}~${a0?.population_max} 기준 ${a0?.observed_at ?? a0?.ppltn_time ?? ""} 전망 ${a0?.forecast?.length ?? 0}개` : "호출 없음"} | 방문 예측 호출 ${api.filter((a) => /visit/.test(a.url)).length}건`);
    say(`   화면 혼잡 칸: ${crowdBox.replace(/\s+/g, " ").slice(0, 220) || "(없음)"}`);
    say(`   화면 '예측·전망' 글자: ${(text.match(/[^\n]{0,20}(예측|전망|시간 후|집중)[^\n]{0,20}/g) || []).slice(0, 5).join(" / ") || "(없음)"}`);
    res[k][tag] = { crowd_api: c ?? null, crowd_box: crowdBox, crowd_styles: crowdHtml, api_urls: api.map((a) => `${a.status} ${a.url}`) };
    await pg.close();
  }
}
writeFileSync(`${OUT}/w69_real.json`, JSON.stringify(res, null, 1));
await b.close();
