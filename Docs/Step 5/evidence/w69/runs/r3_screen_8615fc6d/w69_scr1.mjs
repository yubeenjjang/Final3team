// W69 화면 1차 탐색: 공개 화면(지도·목록·상세·live)을 열어 캡처·보이는 글·API 응답을 남긴다
import { chromium } from "@playwright/test";
import { writeFileSync } from "node:fs";
const WEB = "http://127.0.0.1:13002", OUT = process.env.W128_OUT;
const SEOUL = "fst_01M835BYKKNJ8CZP9RP09ST18D", BUSAN = "fst_01M835AMPZKNH5E8D9DSD38HZT", ENDED = "fst_01M835BS5QZWZ6PFPG3G0ZKB22";
const pages = [
  ["map", "/map"], ["all", "/festivals/all"],
  ["seoul", `/festivals/${SEOUL}`], ["seoul_live", `/festivals/${SEOUL}/live`],
  ["busan", `/festivals/${BUSAN}`], ["busan_live", `/festivals/${BUSAN}/live`],
  ["ended_nocoord", `/festivals/${ENDED}`],
];
const b = await chromium.launch({ executablePath: process.env.W128_CHROME });
const ctx = await b.newContext({ viewport: { width: 1280, height: 900 }, locale: "ko-KR", geolocation: { latitude: 37.5665, longitude: 126.978 }, permissions: ["geolocation"] });
const res = {};
for (const [k, p] of pages) {
  const pg = await ctx.newPage(); const api = [];
  pg.on("response", async (r) => { const u = r.url(); if (!u.includes(":18002/")) return; let body = null; try { body = await r.json(); } catch {} api.push({ url: u.replace(/^.*\/api\/v1/, ""), status: r.status(), body }); });
  await pg.goto(WEB + p, { waitUntil: "networkidle", timeout: 45000 }).catch((e) => console.log(k, "goto", e.message));
  await pg.waitForTimeout(2500);
  await pg.screenshot({ path: `${OUT}/W69_${k}.png`, fullPage: true });
  const text = await pg.evaluate(() => document.body.innerText);
  res[k] = { path: p, final_url: pg.url(), api: api.map((a) => ({ url: a.url, status: a.status })) };
  writeFileSync(`${OUT}/W69_${k}.txt`, text);
  writeFileSync(`${OUT}/W69_${k}.api.json`, JSON.stringify(api, null, 1));
  console.log(k, pg.url(), api.length, "api", text.length, "자");
  await pg.close();
}
writeFileSync(`${OUT}/W69_scr1.json`, JSON.stringify(res, null, 1));
await b.close();
