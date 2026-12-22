// W69 화면 5차(관리자): 격리 시험 B-2 "혼잡 정보 API 일부 장애" 주입(규칙 판단·모의 공급원) → 감지·진단·복구·검증 화면 기록
import { chromium } from "@playwright/test";
import { writeFileSync } from "node:fs";
const WEB = "http://127.0.0.1:13002", OUT = process.env.W128_OUT, PW = process.env.W128_PW, email = process.argv[2];
const SCN = process.env.W69_SCN || "B-2", FLOW = process.env.W69_FLOW || "조짐 없이 장애 발생";
const b = await chromium.launch({ executablePath: process.env.W128_CHROME });
const ctx = await b.newContext({ viewport: { width: 1400, height: 950 }, locale: "ko-KR", timezoneId: "Asia/Seoul" });
const pg = await ctx.newPage();
const snaps = []; pg.on("response", async (r) => { if (!r.url().includes("/local-recovery-trial")) return; try { const j = await r.json(); if (j?.trial) snaps.push(j.trial); } catch {} });
await pg.goto(`${WEB}/admin/login`);
await pg.getByLabel("관리자 이메일").fill(email);
await pg.locator('input[name="password"]').fill(PW);
await pg.getByRole("button", { name: "관리자 콘솔 로그인" }).click();
await pg.waitForTimeout(2500);
await pg.goto(`${WEB}/admin/operations`, { waitUntil: "networkidle" }); await pg.waitForTimeout(1500);
await pg.getByRole("button", { name: "정상 시험 요청 시작" }).click().catch((e) => console.log("정상 요청", e.message));
await pg.waitForTimeout(20000);
const sel = pg.locator("select").filter({ hasText: SCN }).first();
const opt = await sel.locator("option", { hasText: SCN }).first().getAttribute("value");
await sel.selectOption(opt);
const durSel = pg.locator("select").filter({ hasText: "30초" }).first(); if (await durSel.count()) await durSel.selectOption({ label: process.env.W69_DUR || "120초" }).catch(() => {});
await pg.getByText(FLOW, { exact: true }).first().click().catch(() => {});
await pg.screenshot({ path: `${OUT}/W69_LAB_${SCN}_0_before.png`, fullPage: true });
await pg.getByRole("button", { name: "장애 주입 시작" }).click();
const t0 = Date.now(); let last = "";
for (let i = 0; i < 40; i++) {
  await pg.waitForTimeout(10000);
  const t = await pg.locator("body").innerText();
  const res = (t.match(/복구 결과\n([^\n]*)/) || [, ""])[1];
  const step = (t.match(/(\d) \/ 6 단계 기록/) || [, "?"])[1];
  if (res + step !== last) { console.log(`${Math.round((Date.now() - t0) / 1000)}s 단계 ${step}/6 결과: ${res}`); last = res + step; }
  if (i === 3) await pg.screenshot({ path: `${OUT}/W69_LAB_${SCN}_1_during.png`, fullPage: true });
  if (!/결과 대기 중/.test(res) && (step === "6" || /해제|중단|실패|완료/.test(res))) break;
}
await pg.waitForTimeout(3000);
const t = await pg.locator("body").innerText();
await pg.screenshot({ path: `${OUT}/W69_LAB_${SCN}_2_after.png`, fullPage: true });
writeFileSync(`${OUT}/W69_LAB_${SCN}_after.txt`, t);
writeFileSync(`${OUT}/W69_LAB_${SCN}_trial.json`, JSON.stringify(snaps.at(-1) ?? null, null, 1));
await pg.getByRole("button", { name: /정상 시험 요청 (중지|멈춤|종료)/ }).click().catch(() => {});
await pg.goto(`${WEB}/admin/operations/incidents`, { waitUntil: "networkidle" }); await pg.waitForTimeout(1500);
await pg.getByRole("button", { name: "조회" }).click().catch(() => {}); await pg.waitForTimeout(2500);
await pg.screenshot({ path: `${OUT}/W69_LAB_${SCN}_3_incidents.png`, fullPage: true });
writeFileSync(`${OUT}/W69_LAB_${SCN}_incidents.txt`, await pg.locator("body").innerText());
console.log("끝", Math.round((Date.now() - t0) / 1000), "s");
await b.close();
