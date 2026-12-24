// W70 사전 점검(외부 호출 0). 결과: $W128_OUT/w70_pre.json
import { chromium } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";
const WEB="http://127.0.0.1:13002", API="http://127.0.0.1:18002/api/v1", OUT=process.env.W128_OUT, PW=process.env.W128_PW, USER=process.env.USER_EM;
const psql=(s)=>execFileSync("docker",["exec","-i","nolw128-db","psql","-U","postgres","-d","noldaga","-At","-F","|"],{input:s}).toString().trim();
const log={}; const note=(k,v)=>{log[k]=v;console.log(k,JSON.stringify(v).slice(0,1500));};
const call=async(m,p,b,h={})=>{const r=await fetch(API+p,{method:m,headers:{"Content-Type":"application/json",...h},body:b?JSON.stringify(b):undefined});let j=null;try{j=await r.json()}catch{}return{s:r.status,b:j,h:r.headers}};
const run=async(k,f)=>{try{await f()}catch(e){note(k+"_오류",String(e.message).slice(0,400))}};
const LANT="fst_01M835B57450M888RBNEFVRWWA",BUSAN="fst_01M835AMPZKNH5E8D9DSD38HZT";
const b=await chromium.launch({executablePath:process.env.W128_CHROME});
const C=()=>b.newContext({viewport:{width:1280,height:900},locale:"ko-KR",timezoneId:"Asia/Seoul"});
const ext=new Set();
const page=async(ctx)=>{const p=await ctx.newPage();p.on("request",r=>{const h=new URL(r.url()).hostname;if(h&&h!=="127.0.0.1")ext.add(h)});return p};
const open=async(pg,p,w=2000)=>{await pg.goto(WEB+p,{waitUntil:"networkidle",timeout:45000}).catch(()=>{});await pg.waitForTimeout(w);return pg.locator("body").innerText();};

await run("AT-11",async()=>{const ids=[],codes=[];let total=0,p=1,t0=Date.now();for(;;p++){const r=await call("GET",`/festivals?page=${p}&page_size=100`);codes.push(r.s);if(r.s!==200)break;total=r.b.total;ids.push(...r.b.items.map(i=>i.festival_id));if(!r.b.items.length||ids.length>=total)break;}
 const db=psql("select count(*) from festivals where review_status='approved' and published_at is not null");
 note("AT-11",{pages:p,codes,total,received:ids.length,unique:new Set(ids).size,db_approved:db,ms:Date.now()-t0,bbox:(await call("GET","/festivals?bbox=124,33,132,39&page_size=1")).s});});

let queued;
await run("귀가_API",async()=>{const body=(f,i)=>({request_id:`w70-${Date.now()}-${i}`,festival_id:f,origin:{type:"festival"},destination:{type:"place",query:"서울역"},travel_mode:"transit"});
 const o={};for(const [k,f] of [["서울",LANT],["부산",BUSAN]]){const s=await call("POST","/routes/return",body(f,k==="서울"?1:2));o[k]={submit:s.s,status:s.b?.route_status,err:s.b?.error,id_kept:s.b?.festival_id};const id=s.b?.route_request_id,t=s.b?.route_access_token??s.h.get("x-route-access-token");if(!id)continue;queued??={id,t};
  let g;for(let i=0;i<6;i++){g=await call("GET",`/routes/return/${id}`,null,{"X-Route-Access-Token":t});if(g.b?.route_status==="ready")break;await new Promise(r=>setTimeout(r,1500));}
  o[k].poll={s:g.s,status:g.b?.route_status,festival_id:g.b?.festival_id,provider:g.b?.provider,is_mock:g.b?.is_mock,queried_at:!!g.b?.queried_at,cands:g.b?.candidates?.length};}
 o.토큰없음=await call("GET",`/routes/return/${queued.id}`).then(r=>[r.s,r.b?.error?.code]);
 o.틀린토큰=await call("GET",`/routes/return/${queued.id}`,null,{"X-Route-Access-Token":"rrt_"+"x".repeat(32)}).then(r=>[r.s,r.b?.error?.code]);
 const other=await call("POST","/routes/return",body(LANT,3));o.남의토큰=await call("GET",`/routes/return/${queued.id}`,null,{"X-Route-Access-Token":other.b?.route_access_token??""}).then(r=>[r.s,r.b?.error?.code]);
 o.내부토큰_위조=await call("POST","/routes/return",body(LANT,4),{"X-Assistant-Internal-Token":"fake","X-Assistant-Run-ID":"run_fake"}).then(r=>[r.s,r.b?.error?.code]);
 note("귀가_API",o);});

await run("귀가_화면",async()=>{const ctx=await C(),pg=await page(ctx),o={};
 const fill=async()=>{await open(pg,`/routes/return?direction=return&festivalId=${LANT}`,3000);await pg.locator('select[aria-label="이동 수단"]').selectOption("transit").catch(()=>{});const d=pg.locator('[aria-label="도착지"]');await d.fill("서울역");await d.press("Enter");};
 await fill();await pg.waitForTimeout(7000);let t=await pg.locator("body").innerText();await pg.screenshot({path:`${OUT}/w70_return_ready.png`,fullPage:true});
 o.정상={festival:t.includes("빛초롱"),mock_label:/모의|예시|시험용|mock/i.test(t),cand:await pg.locator('[data-testid^="route-detail-"]').count(),text:t.replace(/\s+/g," ").slice(0,900)};
 o.접근성={문구:t.match(/[^\n]*(승강기|이동 편|접근성|계단|안전해|안전한)[^\n]*/g)||[]};
 note("귀가_화면",o);await ctx.close();});
await run("귀가_상태",async()=>{const o={};for(const [k,resp] of [["대기",{route_status:"queued"}],["거절",{route_status:"rejected",error:null}],["시간초과",{route_status:"timed_out",error:null}],["확인불가",{route_status:"unavailable",error:null}],["과부하503",503]]){const ctx=await C(),pg=await page(ctx);
  await ctx.route(/\/routes\/return(\/|\?|$)/,async r=>{const u=new URL(r.request().url());if(!u.pathname.startsWith("/api/"))return r.continue();if(resp===503)return r.fulfill({status:503,contentType:"application/json",body:JSON.stringify({error:{code:"ROUTE_OVERLOADED",message:"x",request_id:"req_w70",retryable:true}})});
   const st=k==="대기"?202:200;return r.fulfill({status:st,contentType:"application/json",body:JSON.stringify({route_request_id:"rr_w70test0000",route_access_token:"rrt_w70test",status_url:"/api/v1/routes/return/rr_w70test0000",festival_id:LANT,is_mock:true,retry_after_s:2,notices:[],candidates:[],...resp})});});
  await open(pg,`/routes/return?direction=return&festivalId=${LANT}`,3000);const d=pg.locator('[aria-label="도착지"]');await d.fill("서울역");await d.press("Enter");await pg.waitForTimeout(1500);
  const first=(await pg.locator('[role=status],[role=alert]').allInnerTexts()).join(" / ").slice(0,300);await pg.waitForTimeout(k==="대기"?25000:500);
  const last=(await pg.locator('[role=status],[role=alert]').allInnerTexts()).join(" / ").slice(0,300);o[k]={first,last,결과카드:await pg.locator("#return-results-heading").count()};await pg.screenshot({path:`${OUT}/w70_return_${k}.png`,fullPage:true});
  if(k==="확인불가"){const m=await open(pg,`/map?festival=${LANT}`);o[k].지도정상=m.includes("빛초롱");}await ctx.close();}
 note("RETURN-TC-03·11",o);});
await run("지도",async()=>{const ctx=await C(),pg=await page(ctx);let t=await open(pg,`/map?festival=${LANT}`,3500);const safe=pg.getByText("편의·안전",{exact:false}).first();if(await safe.count())await safe.click().catch(()=>{});await pg.waitForTimeout(2500);t=await pg.locator("body").innerText();await pg.screenshot({path:`${OUT}/w70_map.png`,fullPage:true});note("D15_운영중배지",{count:(t.match(/운영 중/g)||[]).length});await ctx.close();});
await run("주요화면",async()=>{const ctx=await C(),pg=await page(ctx),o={};const errs=[];pg.on("pageerror",e=>errs.push(e.message.slice(0,150)));for(const p of ["/","/festivals","/festivals/all","/recommendations",`/festivals/${LANT}`,`/festivals/${LANT}/live`,"/map","/routes/return","/companions","/friends","/chats","/assistant","/me","/admin/login"]){const r=await pg.goto(WEB+p,{waitUntil:"networkidle",timeout:45000}).catch(()=>null);await pg.waitForTimeout(800);o[p]=[r?.status(),new URL(pg.url()).pathname,(await pg.locator("body").innerText()).length];}note("주요화면",o);note("화면오류",errs);await ctx.close();});
note("외부요청호스트",[...ext]);
writeFileSync(`${OUT}/w70_pre.json`,JSON.stringify(log,null,1));await b.close();
