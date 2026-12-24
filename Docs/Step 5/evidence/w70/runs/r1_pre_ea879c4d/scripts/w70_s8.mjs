// W70 S8: 시연 4종 사건이 관리자 사건 화면에 같은 번호·상태·결과로 보이는지 확인(조회만)
import { chromium } from "@playwright/test";
import { readFileSync, writeFileSync } from "node:fs";
const WEB="http://127.0.0.1:13002", OUT=process.env.W128_OUT, LAB=`${process.env.HOME}/tmp/w70/runs/lab`;
const b=await chromium.launch({executablePath:process.env.W128_CHROME});
const pg=await (await b.newContext({viewport:{width:1400,height:950},locale:"ko-KR",timezoneId:"Asia/Seoul"})).newPage();
const errs=[]; pg.on("pageerror",(e)=>errs.push(String(e)));
await pg.goto(`${WEB}/admin/login`); await pg.getByLabel("관리자 이메일").fill("w128-com10o-mxwol44w@example.test");
await pg.locator('input[name="password"]').fill(process.env.W128_PW); await pg.getByRole("button",{name:"관리자 콘솔 로그인"}).click(); await pg.waitForTimeout(2500);
await pg.goto(`${WEB}/admin/operations/incidents`,{waitUntil:"networkidle"}); await pg.waitForTimeout(1500);
await pg.getByRole("button",{name:"조회"}).click().catch(()=>{}); await pg.waitForTimeout(2000);
await pg.screenshot({path:`${OUT}/w70_s8_list.png`,fullPage:true}); writeFileSync(`${OUT}/w70_s8_list.txt`,await pg.locator("body").innerText());
for (const s of ["DEMO_B1","DEMO_B2","DEMO_C1","DEMO_C2"]) {
  const inc=JSON.parse(readFileSync(`${LAB}/${s}.json`)).incident; const id=inc.incident_id;
  const idx=await pg.evaluate((id)=>{const bs=[...document.querySelectorAll('button,a')].filter(x=>x.innerText.trim()==='상세');return bs.findIndex(x=>{let e=x;while(e&&!e.innerText.includes('inc_'))e=e.parentElement;return e&&e.innerText.includes(id)&&(e.innerText.match(/inc_/g)||[]).length===1})},id); const n=idx+1;
  if (n) { await pg.locator('button,a').filter({hasText:/^\s*상세\s*$/}).nth(idx).click(); await pg.waitForTimeout(2500); }
  const t=await pg.locator("body").innerText(); writeFileSync(`${OUT}/w70_s8_${s}.txt`,t); await pg.screenshot({path:`${OUT}/w70_s8_${s}.png`,fullPage:true});
  const hhmmss=(z)=>new Date(z).toLocaleTimeString("en-GB",{timeZone:"Asia/Seoul"});
  await pg.goto(`${WEB}/admin/operations/incidents`,{waitUntil:'networkidle'}); await pg.waitForTimeout(1200); await pg.getByRole('button',{name:'조회'}).click().catch(()=>{}); await pg.waitForTimeout(1500);
  console.log(s,id,"목록",n>0,"감지",t.includes(hhmmss(inc.detected_at)),"종료",t.includes(hhmmss(inc.closed_at)),"final",inc.final_mode);
}
console.log("화면 오류",errs.length); await b.close();
