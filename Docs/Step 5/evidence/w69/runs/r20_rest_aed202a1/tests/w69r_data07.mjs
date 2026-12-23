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

const rows=psql("select festival_id,region_code from festivals where review_status='approved' and published_at is not null and source_class_level2 in ('EV01','EV02','EV03')").split("\n").map(l=>l.split("|"));const by={};rows.forEach(([i,r])=>(by[r]??=[]).push(i));
const o={regions:Object.keys(by).length,db:rows.length,region_mismatch:[],wrong_code:0,detail_bad:[],coverage_bad:[]};let tot=0;
const all=(await call("GET","/festivals?page_size=1")).b.total;
for(const r of Object.keys(by)){const got=new Map();let total=null;for(let p=1;p<40;p++){const x=(await call("GET",`/festivals?region=${r}&page=${p}&page_size=50`)).b;if(!x?.items){o.err??=x;break;}total=x.total;x.items.forEach(i=>got.set(i.festival_id,i.region_code));if(p*50>=total)break;}
 tot+=got.size;o.wrong_code+=[...got.values()].filter(v=>v!==r).length;const miss=by[r].filter(i=>!got.has(i));if(miss.length||got.size!==by[r].length)o.region_mismatch.push([r,by[r].length,got.size,total]);
 const id=by[r][0];const d=(await call("GET",`/festivals/${id}`)).b;if(d?.festival_id!==id||d?.region_code!==r)o.detail_bad.push(r);for(const e of ["crowd","weather","facilities"]){const y=(await call("GET",`/festivals/${id}/${e}`)).b;if(y?.festival_id!==id||y?.coverage?.region_code!==r)o.coverage_bad.push([r,e]);}}
o.api_sum=tot;o.default_total=all;
o.route_fk=psql("select count(*) from route_requests q left join festivals f using(festival_id) where q.festival_id is not null and f.festival_id is null");
o.incident_orphans=psql("select (select count(*) from incident_outcomes o left join incident_logs i using(incident_id) where i.incident_id is null)||','||(select count(*) from recovery_attempts a left join incident_logs i using(incident_id) where i.incident_id is null)");
o.closed_without_one_outcome=psql("select count(*) from (select i.incident_id,count(o.incident_id) n from incident_logs i left join incident_outcomes o using(incident_id) where i.closed_at is not null group by 1) z where n<>1");
note("DATA-TC-07",o);writeFileSync(`${OUT}/data07.json`,JSON.stringify(log,null,1));await b.close();
