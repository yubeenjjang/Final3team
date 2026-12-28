// 신고 버튼(PR #34) 접수→관리자 처리 연결 시험. 로컬 시험 DB(nolw128)만 쓴다.
import { chromium, devices } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { writeFileSync } from "node:fs";
const WEB="http://127.0.0.1:13012", API="http://127.0.0.1:18002/api/v1", WS="ws://127.0.0.1:18002/api/v1/ws/chat";
const PW=process.env.W128_PW, OUT=process.env.W128_OUT, RUN=Date.now().toString(36);
const mail=k=>`w128-rp34${k}-${RUN}@example.test`, json={"Content-Type":"application/json"}, sleep=ms=>new Promise(r=>setTimeout(r,ms));
const res=[]; const ck=(n,ok,v)=>{res.push({name:n,ok:!!ok,value:v});console.log(ok?"통과":"실패",n,"|",JSON.stringify(v)?.slice(0,260));};
const psql=s=>execFileSync("docker",["exec","-i","nolw128-db","psql","-U","postgres","-d","noldaga","-At","-F","|","-v","ON_ERROR_STOP=1"],{input:s}).toString().trim();
async function call(p,t,m="GET",b){const r=await fetch(API+p,{method:m,headers:{...json,...(t?{Authorization:`Bearer ${t}`}:{})},body:b?JSON.stringify(b):undefined});const j=await r.json().catch(()=>null);return{http:r.status,code:j?.error?.code,body:j};}
const tok={},ids={};
for(const k of["a","b","o","u"]){const r=await call("/auth/signup",null,"POST",{email:mail(k),password:PW,display_name:`${k}34${RUN}`.slice(0,12),birth_year:1990,gender:"female"});ids[k]=r.body?.user_id;if(!ids[k])throw Error("가입 실패 "+JSON.stringify(r));}
psql(`UPDATE public.profiles SET role='admin' WHERE user_id='${ids.o}'`);
for(const k of["a","b","o","u"]){let r;while((r=await call("/auth/login",null,"POST",{email:mail(k),password:PW})).http===429)await sleep(((r.body?.error?.retry_after??30)+1)*1000);tok[k]=r.body.access_token;if(k!=="o")await call("/me/festival-preferences",tok[k],"PUT",{scenarios:[],skip:true});}
const fr=await call("/friend-requests",tok.a,"POST",{to_user_id:ids.b});await call(`/friend-requests/${fr.body.request_id}/accept`,tok.b,"POST");
const room=(await call("/chat-rooms",tok.a,"POST",{type:"direct",friend_id:ids.b})).body.room_id;
async function send(t,text){const k=await call("/ws-tickets",t,"POST",{});const ws=new WebSocket(`${WS}?ticket=${encodeURIComponent(k.body.ticket)}`);await new Promise(r=>{ws.addEventListener("open",r);ws.addEventListener("close",r);});ws.send(JSON.stringify({type:"subscribe",room_id:room,after_seq:0}));await sleep(500);ws.send(JSON.stringify({type:"send",room_id:room,client_message_id:`rp34-${Math.random().toString(36).slice(2,10)}`,body:text}));await sleep(700);ws.close();return psql(`SELECT message_id FROM public.chat_messages WHERE room_id='${room}' AND body='${text}'`);}
const bad=await send(tok.b,"신고될 메시지"), ok=await send(tok.b,"평범한 메시지"), mine=await send(tok.a,"내가 쓴 메시지");
const fest=psql("SELECT festival_id FROM public.companion_posts ORDER BY created_at DESC LIMIT 1");
const at=new Date(Date.now()+2*864e5).toISOString();
const mk=async(t,memo)=>{for(const f of [fest,"fst_01M835B7EV224XPNKDJ9C2MMKS"]){const r=await call("/companion-posts",t,"POST",{festival_id:f,meet_at:f===fest?at:"2026-12-30T14:00:00+09:00",capacity:3,gender_pref:"any",memo});if(r.http<300)return r.body.post_id;console.log("모집글",r.http,r.code);}throw Error("모집글 준비 실패");};
const post=await mk(tok.b,"신고될 모집 글"), own=await mk(tok.a,"내 모집 글");
const br=await chromium.launch({executablePath:process.env.W128_CHROME});
const ctx=async()=>{const c=await br.newContext({...devices["iPhone 13"],locale:"ko-KR",timezoneId:"Asia/Seoul"});const p=await c.newPage();p.errs=[];p.on("pageerror",e=>p.errs.push(String(e).slice(0,150)));p.reqs=[];p.on("response",r=>{if(/\/reports/.test(r.url()))p.reqs.push([r.request().method(),r.status(),r.request().postData()]);});return p;};
async function login(p,k){for(let i=0;i<3;i++){await p.goto(`${WEB}/auth/login`);await p.fill('input[name="email"]',mail(k));await p.fill('input[name="password"]',PW);await p.locator('form button[type="submit"]').click();try{await p.waitForURL(u=>!u.pathname.startsWith("/auth/login"),{timeout:12000});return;}catch{await sleep(20000);}}throw Error("화면 로그인 실패 "+k);}
const pa=await ctx(); await login(pa,"a");
const PG=id=>`${WEB}/companions/${id}`, body=p=>p.locator("body").innerText();
// 비로그인·본인 글
const pn=await ctx();await pn.goto(PG(post));await pn.getByText("신고될 모집 글").first().waitFor();await sleep(1500);ck("비로그인: 모집글 신고 버튼 없음",await pn.getByRole("button",{name:"모집글 신고"}).count()===0,await pn.getByRole("button",{name:"모집글 신고"}).count());
await pa.goto(PG(own));await pa.getByText("내 모집 글").first().waitFor();await sleep(1500);ck("내 모집글: 신고 버튼 없음",await pa.getByRole("button",{name:"모집글 신고"}).count()===0,await pa.getByRole("button",{name:"모집글 신고"}).count());
async function report(p,open,label){await open.click();const d=p.locator("dialog[open]");await d.waitFor();const opts=(await d.locator("select option").allInnerTexts()).slice(1);const dis=await d.getByRole("button",{name:"신고 접수"}).isDisabled();await d.locator("select").selectOption({label});await p.screenshot({path:`${OUT}/dialog_${label.replace(/\W/g,"")||"x"}_${p.reqs.length}.png`});await d.getByRole("button",{name:"신고 접수"}).click();await d.getByRole("status").waitFor({timeout:8000});const t=await d.getByRole("status").innerText();await d.getByRole("button",{name:"확인"}).click();return{t,opts,dis,left:await p.locator("dialog[open]").count()};}
await pa.goto(PG(post));const pb=pa.getByRole("button",{name:"모집글 신고"});await pb.waitFor();
let r=await report(pa,pb,"사기");ck("모집글 신고 접수",r.t==="신고가 접수되었습니다."&&pa.reqs.at(-1)[1]===201&&r.left===0,[r.t,pa.reqs.at(-1)]);ck("사유 6개, 고르기 전 접수 불가",r.opts.length===6&&r.dis,r.opts);
r=await report(pa,pb,"스팸");ck("모집글 같은 날 중복 안내",r.t.includes("오늘 이미")&&pa.reqs.at(-1)[1]===409,[r.t,pa.reqs.at(-1)[1]]);
await pa.goto(`${WEB}/chats/${room}`);await pa.getByText("신고될 메시지").first().waitFor();await sleep(800);
const mb=pa.getByRole("button",{name:"메시지 신고"});ck("채팅: 상대 메시지 2개에만 버튼",await mb.count()===2,await mb.count());await pa.screenshot({path:`${OUT}/chat.png`});
r=await report(pa,mb.nth(0),"욕설·비방");ck("메시지 신고 접수",pa.reqs.at(-1)[1]===201&&JSON.parse(pa.reqs.at(-1)[2]).target_id===bad,[r.t,pa.reqs.at(-1)]);
r=await report(pa,mb.nth(0),"기타");ck("메시지 같은 날 중복 안내",r.t.includes("오늘 이미")&&pa.reqs.at(-1)[1]===409,r.t);
r=await report(pa,mb.nth(1),"기타");ck("두 번째 메시지 신고(기각할 것)",pa.reqs.at(-1)[1]===201&&JSON.parse(pa.reqs.at(-1)[2]).target_id===ok,r.t);
const rows=psql(`SELECT target_type,reason,status,report_id FROM public.reports WHERE reporter_id='${ids.a}' ORDER BY created_at`).split("\n").map(x=>x.split("|"));ck("DB에 신고 3건 접수",rows.length===3&&rows.every(x=>x[2]==="received"),rows.map(x=>x.slice(0,3)));
const [RP,RM,RD]=rows.map(x=>x[3]);
// 권한
const pu=await ctx();await login(pu,"u");await pu.goto(`${WEB}/admin/reports`);await sleep(2500);const ut=await body(pu);ck("일반 회원: 관리자 신고 화면·API 차단",!ut.includes(RP)&&(await call("/admin/reports",tok.u)).http===403&&(await call("/admin/reports")).http===401,ut.replace(/\s+/g," ").slice(0,120));
// 관리자 화면
const c=await br.newContext({viewport:{width:1280,height:900},locale:"ko-KR",timezoneId:"Asia/Seoul"});const po=await c.newPage();
await po.goto(`${WEB}/admin/login`);await po.getByLabel("관리자 이메일").fill(mail("o"));await po.locator('input[name="password"]').fill(PW);await po.getByRole("button",{name:"관리자 콘솔 로그인"}).click();await po.waitForTimeout(2500);
async function decide(id,label,want){await po.goto(`${WEB}/admin/reports`);const li=po.locator("li",{hasText:id}).last();await li.waitFor();const line=(await li.innerText()).replace(/\s+/g," ");await li.getByRole("button",{name:"상세 보기"}).click();const d=po.locator("#report-details");await d.locator("select").waitFor();const det=(await d.innerText()).replace(/\s+/g," ");await d.locator("select").selectOption({label});await d.locator("textarea").fill("QA 시험 처리");await po.screenshot({path:`${OUT}/admin_${want}_${label.slice(0,3)}.png`,fullPage:true});await d.getByRole("button",{name:"신고 처리"}).click();await d.getByText("처리 결과").waitFor();const after=(await d.innerText()).replace(/\s+/g," ");const db=psql(`SELECT r.status,m.action FROM public.reports r JOIN public.report_moderation m USING(report_id) WHERE report_id='${id}'`);return{line,det:det.slice(0,170),after:after.slice(0,200),db};}
let d=await decide(RP,"모집글 숨기기","post");ck("관리자: 모집글 신고 목록·사유·숨기기",d.line.includes("사기")&&d.db==="actioned|hide_post",d);
d=await decide(RM,"메시지 숨기기","msg");ck("관리자: 메시지 원문·사유 확인 후 숨기기",d.line.includes("욕설·비방")&&d.det.includes("신고될 메시지")&&d.db==="actioned|hide_message",d);
d=await decide(RD,"기각","dismiss");ck("관리자: 기각",d.db==="dismissed|dismiss",d.after);
ck("메시지 열람 기록 남음",Number(psql(`SELECT count(*) FROM public.chat_admin_access WHERE report_id='${RM}'`))>0,psql(`SELECT count(*) FROM public.chat_admin_access WHERE report_id='${RM}'`));
// 회원 화면 반영
await pa.goto(`${WEB}/chats/${room}`);await pa.getByText("평범한 메시지").first().waitFor();await sleep(800);let t=await body(pa);ck("회원 채팅: 숨긴 메시지 사라짐, 기각한 메시지 남음",!t.includes("신고될 메시지")&&t.includes("내가 쓴 메시지"),t.replace(/\s+/g," ").slice(0,240));ck("숨긴 메시지에는 신고 버튼 없음",await mb.count()===1,await mb.count());await pa.screenshot({path:`${OUT}/chat_after.png`});
await pa.goto(PG(post));await sleep(2500);t=await body(pa);ck("회원: 숨긴 모집글 안 보임",!t.includes("신고될 모집 글")&&(await call(`/companion-posts/${post}`,tok.u)).http===404,t.replace(/\s+/g," ").slice(0,160));
ck("화면 오류 0",pa.errs.length+pu.errs.length+pn.errs.length===0,[...pa.errs,...pu.errs,...pn.errs]);
await br.close();writeFileSync(`${OUT}/result.json`,JSON.stringify(res,null,2));console.log("합계",res.filter(x=>x.ok).length,"/",res.length);
