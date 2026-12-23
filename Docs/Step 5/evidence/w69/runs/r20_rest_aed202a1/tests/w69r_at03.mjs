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

const Q="W69 AT-03 서울 축제 알려줘";const ctx=await C(),pg=await ctx.newPage();const posts=[],polls=[];pg.on("request",r=>{if(/\/assistant\/query/.test(r.url())&&r.method()==="POST")posts.push(Date.now());if(/\/assistant\/runs\//.test(r.url()))polls.push(Date.now());});
await pg.goto(WEB+"/auth/login");await pg.locator('input[name="email"],input[type="email"]').first().fill(USER);await pg.locator('input[name="password"],input[type="password"]').first().fill(PW);await pg.getByRole("button",{name:"로그인",exact:true}).first().click();await pg.waitForURL(u=>!u.pathname.startsWith("/auth/login"),{timeout:15000});
const tok=await login(USER);await call("PUT",`/me/favorites/${LANT}`,null,tok);const uid=psql(`select user_id from users where email='${USER}'`);psql(`insert into favorites(user_id,festival_id) values('${uid}','${LANT}') on conflict do nothing`);
const n0=+psql("select count(*) from assistant_runs");await open(pg,"/assistant");const inp=pg.locator("form input").last();await inp.fill(Q);await inp.press("Enter");
let failed=null;const t0=Date.now();for(let i=0;i<50;i++){await pg.waitForTimeout(1000);const t=await pg.locator("body").innerText();const m=t.match(/[^\n]*(실패|못했어요|다시 시도|이용할 수 없|오류)[^\n]*/g);if(m){failed={s:Math.round((Date.now()-t0)/1000),text:m.slice(0,4)};break;}}
await pg.screenshot({path:`${OUT}/AT-03_failed.png`});const tf=Date.now(),p0=posts.length;
const p2=await ctx.newPage(),o={};for(const [k,p] of [["map",`/map?festival=${LANT}`],["detail",`/festivals/${LANT}`],["favorites","/festivals/favorites"]]){const s=Date.now();const t=await open(p2,p);o[k]={ms:Date.now()-s,ok:(k!=="favorites"||t.includes("서울빛초롱축제"))&&t.length>200&&!/오류가 발생|불러오지 못/.test(t),sample:t.replace(/\s+/g," ").slice(0,140)};await p2.screenshot({path:`${OUT}/AT-03_${k}.png`});}
await pg.waitForTimeout(Math.max(0,60000-(Date.now()-tf)));
note("AT-03",{failed,posts_total:posts.length,posts_after_fail:posts.length-p0,polls_after_fail:polls.filter(x=>x>tf+1500).length,watched_s:Math.round((Date.now()-tf)/1000),runs_added:+psql("select count(*) from assistant_runs")-n0,last_runs:psql("select row_to_json(a)::text from (select run_status,attempt,error_code,started_at,ended_at from assistant_runs order by created_at desc limit 1) a").slice(0,700),others:o});
psql(`delete from favorites where user_id='${uid}' and festival_id='${LANT}'`);writeFileSync(`${OUT}/at03.json`,JSON.stringify(log,null,1));await b.close();
