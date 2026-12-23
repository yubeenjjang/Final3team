import { chromium } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";
const WEB="http://127.0.0.1:13002", API="http://127.0.0.1:18002/api/v1", OUT=process.env.W128_OUT, PW=process.env.W128_PW;
const psql=(s)=>execFileSync("docker",["exec","-i","nolw128-db","psql","-U","postgres","-d","noldaga","-At","-F","|","-v","ON_ERROR_STOP=1"],{input:s}).toString().trim();
const log={}; const note=(k,v)=>{log[k]=v;console.log(k,JSON.stringify(v).slice(0,900));};
const call=async(m,p,b,t)=>{const r=await fetch(API+p,{method:m,headers:{"Content-Type":"application/json",...(t?{Authorization:"Bearer "+t}:{})},body:b?JSON.stringify(b):undefined});let j=null;try{j=await r.json()}catch{}return{s:r.status,b:j}};
const login=async(e)=>(await call("POST","/auth/login",{email:e,password:PW})).b?.access_token;
const b=await chromium.launch({executablePath:process.env.W128_CHROME});
const C=()=>b.newContext({viewport:{width:1280,height:900},locale:"ko-KR",timezoneId:"Asia/Seoul"});
const open=async(pg,p,w=2500)=>{await pg.goto(WEB+p,{waitUntil:"networkidle",timeout:45000}).catch(e=>console.log("이동",e.message.slice(0,80)));await pg.waitForTimeout(w);return (await pg.locator("body").innerText());};
const LANT="fst_01M835B57450M888RBNEFVRWWA",SEOUL="fst_01M835BYKKNJ8CZP9RP09ST18D",BUSAN="fst_01M835AMPZKNH5E8D9DSD38HZT";
const ADMIN=process.env.ADMIN_EM,USER=process.env.USER_EM;

const adm=await login(ADMIN),usr=await login(USER);
const T="fst_W69TMPCONFL01";
const clean=()=>psql(`delete from festival_review_queue where festival_id='${T}';delete from festival_change_history where festival_id='${T}';delete from festivals where festival_id='${T}';`);
clean();
try{
 const ctx=await C(),pg=await ctx.newPage();
 await pg.goto(WEB+"/admin/login");await pg.getByLabel("관리자 이메일").fill(ADMIN);await pg.locator('input[name="password"]').fill(PW);await pg.getByRole("button",{name:"관리자 콘솔 로그인"}).click();await pg.waitForTimeout(2500);
 // AT-08
 let t=await open(pg,"/admin/api-management");await pg.screenshot({path:`${OUT}/AT-08_providers.png`,fullPage:true});writeFileSync(`${OUT}/AT-08_providers.txt`,t);
 const api=(await call("GET","/admin/providers",null,adm)).b;
 const db=psql("select job_id,status,scanned,inserted,updated,rejected,floor(extract(epoch from started_at))::bigint,floor(extract(epoch from ended_at))::bigint from ingestion_jobs order by started_at desc,job_id desc limit 20").split("\n").map(l=>l.split("|"));
 const ep=x=>x?Math.floor(Date.parse(x)/1000)+"":"";
 const mism=api.recent_jobs.filter((j,i)=>[j.job_id,j.status,j.scanned,j.inserted,j.updated,j.rejected,ep(j.started_at),ep(j.ended_at)].join()!==db[i].join());
 note("AT-08",{api_jobs:api.recent_jobs.length,db_jobs:db.length,mismatch:mism.length,db_status:[...new Set(db.map(r=>r[1]))],
  screen_failed:(t.match(/실패/g)||[]).length,screen_success:(t.match(/성공/g)||[]).length,screen_jobs_excerpt:t.slice(t.indexOf("최근 수집"),t.indexOf("최근 수집")+500),member:(await call("GET","/admin/providers",null,usr)).s,anon:(await call("GET","/admin/providers")).s});
 // TC-35 관리자 화면
 t=await open(pg,"/admin/operations/api-status");await pg.screenshot({path:`${OUT}/TC-35_api_status.png`,fullPage:true});writeFileSync(`${OUT}/TC-35_api_status.txt`,t);
 const i=t.indexOf("TourAPI");note("TC-35_admin",{excerpt:t.slice(i-60,i+260),db_last_success:psql("select last_success_at from data_sources where source_id='tourapi'")});
 // TC-36: 시험용 축제에 일정 충돌 제안 1건 → 화면 확인 → 반려 → 값 그대로
 psql(`insert into festivals(festival_id,title,start_date,end_date,region_code,event_status,review_status,source_class_level2) values('${T}','W69 충돌 시험 축제','2026-12-20','2026-12-31','SEOUL','ongoing','pending','EV01');
 insert into festival_review_queue(festival_id,reason,proposed_value,approval_status) values('${T}','conflict','{"end_date":"2027-01-15","event_status":"cancelled"}','pending');`);
 const q=()=>psql(`select title,start_date,end_date,event_status,review_status,published_at from festivals where festival_id='${T}'`);const before=q();
 t=await open(pg,"/admin/festival-management");const tab=pg.getByRole("button",{name:/검토/}).first();const tab2=pg.getByRole("tab",{name:/검토/}).first();
 await ((await tab2.count())?tab2:tab).click();await pg.waitForTimeout(2000);
 const li=pg.locator("li",{hasText:"W69 충돌 시험 축제"}).first();await li.getByRole("button",{name:"검토 내용"}).click();await pg.waitForTimeout(600);
 const shown=(await li.innerText()).replace(/\s+/g," ");await pg.screenshot({path:`${OUT}/TC-36_queue.png`});
 const pubBefore=(await call("GET",`/festivals/${T}`)).s,mem=(await call("GET","/admin/festivals/review-queue",null,usr)).s;
 await li.locator('select[name="decision"]').selectOption("reject");await li.locator('textarea[name="note"]').fill("W69 반려 시험");await li.getByRole("button",{name:/검토 결과 저장/}).click();await pg.waitForTimeout(2000);
 await pg.screenshot({path:`${OUT}/TC-36_after.png`});
 note("TC-36",{shown,before,after:q(),same:before===q(),public_status:pubBefore,member:mem,queue:psql(`select reason,approval_status,reviewer is not null,reviewed_at is not null from festival_review_queue where festival_id='${T}'`),notice:((await pg.locator("body").innerText()).match(/[^\n]*검토를 처리[^\n]*/)||[""])[0]});
}catch(e){note("오류",e.message.slice(0,400));}finally{clean();note("정리",psql(`select count(*) from festivals where festival_id like 'fst_W69TMP%'`));}
writeFileSync(`${OUT}/admin.json`,JSON.stringify(log,null,1));await b.close();
