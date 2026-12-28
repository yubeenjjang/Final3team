// W70 S3·S4 사전 점검: 챗봇 화면에서 질문 → 답변, 귀가 질문 → 경로 화면 연결(외부·AI 호출 0)
import { chromium } from "@playwright/test"; import { writeFileSync } from "node:fs";
const WEB="http://127.0.0.1:13002",OUT=process.env.W128_OUT,F="fst_01M835B57450M888RBNEFVRWWA",log={};
const b=await chromium.launch({executablePath:process.env.W128_CHROME});
const ask=async(k,path,q,dest)=>{const c=await b.newContext({viewport:{width:1280,height:900},locale:"ko-KR",timezoneId:"Asia/Seoul"}),p=await c.newPage(),api=[],errs=[],ext=new Set();
 p.on("pageerror",e=>errs.push(e.message.slice(0,150)));p.on("request",r=>{const h=new URL(r.url()).hostname;if(h&&h!=="127.0.0.1")ext.add(h)});
 p.on("response",async r=>{const u=new URL(r.url());if(/\/assistant\/|\/routes\/return/.test(u.pathname)&&u.pathname.includes("/api/")){let j=null;try{j=await r.json()}catch{}api.push([r.request().method(),u.pathname.replace(/run_\w+|rr_\w+/g,"<id>"),r.status(),j?.run_status,j?.route?.route_status??j?.route_status,j?.error?.code])}});
 await p.goto(WEB+path,{waitUntil:"networkidle"}).catch(()=>{});
 if(dest){const d=p.getByPlaceholder("예: 서울역");if(await d.count())await d.fill(dest);else log[k+"_목적지칸"]="없음";}
 const i=p.getByLabel("AI 질문 입력").first();await i.fill(q);await p.getByLabel("AI에게 질문하기").first().click();await p.waitForTimeout(16000);
 const t=(await p.locator("body").innerText()).replace(/\s+/g," ");await p.screenshot({path:`${OUT}/w70_chat_${k}.png`,fullPage:true});
 log[k]={url:new URL(p.url()).pathname,api:api.filter((x,n)=>JSON.stringify(x)!==JSON.stringify(api[n-1])),errs,ext:[...ext],링크:await p.locator('a[href*="/routes/return"]').count(),text:t.slice(-900)};console.log(k,JSON.stringify(log[k]));await c.close();};
await Promise.all([ask("일반",`/assistant?festival_id=${F}`,"이 축제 언제까지 해?"),ask("귀가",`/assistant?festival_id=${F}`,"집에 가는 길 알려줘","서울역"),ask("코스",`/assistant?festival_id=${F}`,"이번 주말 서울에서 하루 코스 짜줘")]);
writeFileSync(`${OUT}/w70_chat.json`,JSON.stringify(log,null,1));await b.close();
