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

const ids=psql("select f.festival_id from festivals f where f.region_code='SEOUL' and f.latitude is not null and review_status='approved' order by (select count(*) from facilities x where abs(x.lat-f.latitude)<0.01 and abs(x.lng-f.longitude)<0.012) desc limit 2").split("\n");
const G={transport:"subway_station,bus_stop,bike_zone",safety:"toilet,parking,hospital,emergency"};
await Promise.all([...ids,BUSAN].map(async(id)=>{try{const ctx=await C(),pg=await ctx.newPage(),o={};
 for(const g of Object.keys(G)){let api=null;pg.removeAllListeners("response");pg.on("response",async r=>{if(/\/facilities\?/.test(r.url())){try{api=await r.json()}catch{}}});
  await open(pg,`/map?festival=${id}&group=${g}`,3000);const sec=pg.locator('section[aria-label="주변 시설 목록"]');const head=(await sec.locator("h2").locator("xpath=..").innerText()).replace(/\s+/g," ");
  for(let i=0;i<60;i++){const m=sec.getByRole("button",{name:/더보기/});if(!await m.count())break;await m.click();}
  const names=await sec.locator("li strong").allInnerTexts();const items=api?.items??[];const have=new Set(items.map(i=>i.name));
  const cats=await pg.locator('[aria-label="세부 시설 종류"] button').allInnerTexts();
  const txt=await sec.innerText();o[g]={head,buttons:cats.map(s=>s.trim()),api:items.length,status:api?.categories_status,listed:names.length,not_in_api:names.filter(n=>!have.has(n)).length,badge_open:(txt.match(/운영 중/g)||[]).length,bed_words:txt.match(/병상|잔여/g)||[]};
  if(g==="safety"&&items.some(i=>i.category==="hospital")){const h=items.find(i=>i.category==="hospital");await sec.getByRole("button",{name:`${h.name} 지도에서 보기`}).first().click();await pg.waitForTimeout(600);const a=pg.locator(`article[aria-label="${h.name} 상세 정보"]`).first();o.hospital={api:h,detail:(await a.innerText()).replace(/\s+/g," ")};await a.screenshot({path:`${OUT}/TC-16_hospital_${id.slice(-4)}.png`});}
  await pg.screenshot({path:`${OUT}/TC-16_${g}_${id.slice(-4)}.png`});}
 note("시설_"+id.slice(-4),o);await ctx.close();}catch(e){note("시설_오류_"+id.slice(-4),e.message.slice(0,300));}}));
writeFileSync(`${OUT}/facility.json`,JSON.stringify(log,null,1));await b.close();
