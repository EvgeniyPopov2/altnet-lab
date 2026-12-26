// Изолированные окна Vite. В тесте подставлены CAR, доставка пакетов и нативный Эфир. Подписи и доступ проверяет приложение.
import {chromium} from "playwright";
import {join} from "node:path";
import {readFileSync,writeFileSync} from "node:fs";
import assert from "node:assert/strict";
import {createHash} from "node:crypto";
import {execFileSync} from "node:child_process";
const [sequel]=JSON.parse(execFileSync(process.execPath,["tests/movie-fixture.mjs","--short-clip"],{windowsHide:true}));

const base=process.env.ALTNET_TEST_URL,dir=process.env.ALTNET_SHOTS;
if(new URL(base).hostname!=="127.0.0.1")throw Error("Только локальный стенд");
const film=JSON.parse(readFileSync(join(process.env.ALTNET_QA_MEDIA||dir,"screening.json")));
const music=readFileSync(join(process.env.ALTNET_QA_MEDIA||dir,"media-fixture3/public-mp3-0.webm")).toString("base64");
const client=await chromium.launch({args:["--autoplay-policy=no-user-gesture-required"]});
const errors=[],pages=[],cards=[],tag="c123456789012345";
const player=p=>p.frameLocator(".cinema-deck iframe").locator("video");
const screen=async(p,name)=>p.screenshot({path:join(dir,name+".png"),animations:name==="hall-desktop"?"allow":"disabled"});
let sent=0;
// Нативная очередь подтверждает приём локально. Ожидание записи на другой
// стороне здесь блокировало бы два встречных последовательных обработчика.
const deliveries=new Map();
function enqueue(dest,sender,token){
  const next=(deliveries.get(dest)??Promise.resolve()).then(()=>dest.evaluate(async({id,device,token})=>{
    const a=window.client;
    await a.rooms("fast",a.getSnapshot().profiles.fast.id,{op:"incoming",id,device,token});
  },{id:sender.id,device:sender.device,token})).catch(e=>{errors.push(e.name);});
  deliveries.set(dest,next);
  return {id:createHash("sha256").update(token).digest("hex")};
}
try{
  for(const [i,name] of ["Маяк","Север","Орбита"].entries()){
    const p=await client.newPage({viewport:{width:1360,height:910},reducedMotion:"reduce",locale:"ru-RU"});
    pages.push(p);
    p.setDefaultTimeout(9000);
    p.on("pageerror",e=>errors.push(e.message));
    await p.route(/^https?:/,async route=>{
      const u=new URL(route.request().url());
      if(u.origin!==base){errors.push("Внешний запрос");return route.abort();}
      if(!["/src/screens/VideoHub.tsx","/src/core/sites/movieLibrary.ts"].includes(u.pathname))return route.continue();
      const response=await route.fetch();
      const body=(await response.text()).replaceAll("workspaceRecords()","window.testRecords");
      return route.fulfill({response,body});
    });
    await p.addInitScript(()=>{
      if(window.top!==window)return;
      localStorage.setItem("altnet.security.dismissed.v1",'["intro/anon","intro/fast"]');
      localStorage.setItem("altnet.appearance.v1","pulse");
      localStorage.setItem("altnet.profile.v1","fast");
    });
    await p.goto(base+"/admin#section/profile");
    await p.locator('[data-identity-state=absent]').waitFor();
    cards.push(await p.evaluate(async({i,name,film,tag,music,sequel})=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      window.client=a;
      const call=window.call={room:null,host:null,invite:null,roster:[],delivery:{},state:{phase:"idle",muted:true}};
      window.altNetVoice={air:async(op,raw)=>{
        const arg=JSON.parse(raw);
        if(arg.live){
          if(op==="airTrackOpen"){
            if(!navigator.userActivation.isActive)throw Error("Нет согласия");
            if(arg.action==="mic"){window.liveSession.mic=true;return {};}
            window.liveSession=arg;
            const canvas=document.createElement("canvas");
            canvas.width=640;canvas.height=360;
            const ctx=canvas.getContext("2d");
            const bg=ctx.createLinearGradient(0,0,640,360);
            bg.addColorStop(0,"#152b4c");bg.addColorStop(1,"#135761");
            ctx.fillStyle=bg;ctx.fillRect(0,0,640,360);
            for(let x=0;x<90;x++){
              const h=7+Math.sin(x*.035)**4*(75+Math.sin(x*.49)*55);
              ctx.fillStyle="#c1eb87";ctx.fillRect(x*8,180-h/2,4,h);
            }
            ctx.fillStyle="white";ctx.font="bold 19px sans-serif";ctx.fillText("СЕВЕР   /   ЧАСТОТА 01",24,45);
            const enc=new VideoEncoder({output:c=>{
              const data=new Uint8Array(c.byteLength);c.copyTo(data);
              window.testFrame=btoa(String.fromCharCode(...data));
            },error:e=>{throw e;}});
            enc.configure({codec:"vp8",width:640,height:360,latencyMode:"realtime"});
            const frame=new VideoFrame(canvas,{timestamp:0});
            enc.encode(frame,{keyFrame:true});frame.close();await enc.flush();enc.close();return {};
          }
          if(op==="airTrackStop"){window.liveSession=null;return {};}
          if(op==="airTrackPoll"){
            window.livePrefs=arg;
            return {frames:[{data:window.testFrame,ms:Math.round(performance.now())}],audio:true,video:true,level:2,
              relay:{branches:i?0:1,slots:i?window.liveSession?.slots:4,assigned:!window.liveSession?.only,indirect:!!i,waiting:0,capacity:256,prepared:window.liveSession?.only?0:1,available:window.liveSession?.only?0:4,reason:window.liveSession?.only?"battery":""},
              viewers:(window.liveSession?.allow??[]).map(v=>({...v,level:2,kbps:258,fps:15})),mic:!!window.liveSession?.mic};
          }
        }
        if(op==="airEndpoint")return {device:arg.device,address:"200::"+(i+1),certificate:btoa(String(i).repeat(160))};
        if(op==="airEnable")return {available:arg.contacts.map(c=>c.id)};
        if(["airChannelSync","airReputationSend"].includes(op))return (i?window.reply:window.deliver)(op,raw);
        if(op==="airPoll"){window.hall=arg.cinema;return structuredClone(call);}
        if(op==="airDecline"){
          if(!call.invite||arg.room!==call.invite.room)throw Error("Неизвестное приглашение");
          window.declined=arg.room;call.invite=null;return structuredClone(call);
        }
        if(op==="airCreate"||op==="airAccept"){
          if(!navigator.userActivation.isActive)throw Error("Нет согласия");
          if(op==="airCreate")window.sentOffer=arg;
          else if(call.invite?.cinema!==arg.cinema.key)throw Error("Неверное приглашение");
          Object.assign(call,{room:"a".repeat(64),cinema:arg.cinema.key,host:arg.cinema.host,
            invite:null,roster:Object.keys(arg.cinema.seats),state:{phase:"connected",muted:true,participants:[]}});
        }else if(op==="airVideoFrames"||op==="airCameraOff"||op==="airCameraOn"){
          if(op!=="airVideoFrames")window.camera=op==="airCameraOn";
          return {active:!!window.camera,frames:{},devices:{}};
        }else if(op==="airUnmute"||op==="airMute")call.state.muted=op==="airMute";
        else if(op==="airLeave")Object.assign(call,{room:null,cinema:undefined,state:{phase:"idle",muted:true}});
        else return null;
        return structuredClone(call);
      }};
      await a.register({name,callsign:"Сигнал-"+i,fastName:name,fastCallsign:"Станция-"+i,deviceName:"Стенд",password:crypto.randomUUID()});
      if(!i)await a.rename("fast",{name,callsign:"Станция",showcase:{glyph:"comet",palette:"frost",bio:"Клуб",items:[
        {title:"▶ #"+tag+" ◈1e Полярный кинотеатр",cid:film.cid}]}});
      const {makeMovie}=await import("/src/core/sites/movieLibrary.ts");
      const bytes=s=>Uint8Array.from(atob(s),x=>x.charCodeAt(0));
      const data=new Map(Object.entries(film.files).map(([k,v])=>[k,bytes(v)]));
      const plan=await makeMovie("Пульс · Северное сияние",[new File([bytes(music)],"test.webm",{type:"audio/webm"})],()=>{},new AbortController().signal);
      const second=await makeMovie("Север",[new File([bytes(sequel)],"sequel.webm",{type:"video/webm"})],()=>{},new AbortController().signal);
      window.sequel=second.root;
      data.set(second.root,second.car);
      for(const [k,read] of second.parts)data.set(k,await read());
      window.song=plan.root;
      data.set(plan.root,plan.car);
      for(const [k,read] of plan.parts)data.set(k,await read());
      const other=await makeMovie("Пульс · Восход",[new File([bytes(music)],"two.webm",{type:"audio/webm"})],()=>{},new AbortController().signal);
      data.set(other.root,other.car);
      for(const [k,read] of other.parts)data.set(k,await read());
      window.songs=[plan.root,other.root];
      if(i===1){
        const {videoSelection}=await import("/src/core/sites/movieShelf.ts");
        await a.rename("fast",{name,callsign:"Станция-1",showcase:{glyph:"wave",palette:"frost",bio:"Тестовый канал",items:[
          videoSelection({cid:plan.root,kind:"music",title:"Полярная ночь"}),
          videoSelection({cid:other.root,kind:"music",title:"Восход"}),
          videoSelection({cid:film.cid,kind:"short",title:"На орбите"})]}});
      }
      window.loads=0;
      window.testRecords={batch:async(bucket,[{cid,volume,profile}])=>{
        if(bucket!=="site-transport"||profile!=="fast")throw Error("Неверный профиль");
        window.loads++;
        return [data.get(volume??cid).slice().buffer];
      }};
      const me=a.getSnapshot().profiles.fast;
      return {id:me.id,device:me.deviceId,token:await a.exportCard("fast")};
    },{i,name,film,tag,music,sequel}));
  }
  const [host,b,c]=pages;
  for(const [i,p] of pages.entries()){
    await p.evaluate(async list=>{
      for(const x of list)await window.client.trustContact("fast",x.token,x.id);
      location.hash="#section/explore";
    },i?[cards[0]]:cards.slice(1));
    if(i)await p.locator("[data-community] summary").first().click();
    await p.locator(i?"[data-community-join]":"[data-community-open]").first().click();
    await p.locator("[data-community-room]").waitFor();
  }
  for(const [i,p] of pages.entries()){
    if(!i)continue;
    await p.exposeFunction("reply",async(op,raw)=>{
      if(!["airReputationSend","airChannelSync"].includes(op))return {airError:"Отключено"};
      const {contact,device,token}=JSON.parse(raw);
      assert.equal(contact,cards[0].id);
      assert.equal(device,cards[0].device);
      assert(!token.includes(tag));
      return enqueue(host,cards[i],token);
    });
  }
  await host.exposeFunction("deliver",async(op,raw)=>{
    if(op!=="airChannelSync")return {airError:"Отключено"};
    const {contact,device,token}=JSON.parse(raw);
    assert(!token.includes(film.cid)&&!token.includes(tag));
    const i=cards.findIndex(c=>c.id===contact&&c.device===device);
    assert(i>0);
    sent++;
    return enqueue(pages[i],cards[0],token);
  });
  await host.evaluate(async({tag,cards})=>{
    const {snapshotFor,hosted}=await import("/src/core/communities/rooms.ts");
    const a=window.client,id=cards[0].id;
    for(const {id:other,device} of cards.slice(1)){
      const peer={id:other,device};
      const {state}=await a.rooms("fast",id,{op:"edit",tag,edit:{op:"grant",peer,role:"reader",chat:true}});
      await a.rooms("fast",id,{op:"enable",peer,packet:snapshotFor(hosted(state,tag),peer)});
    }
  },{cards,tag});
  await host.locator(".cinema-start:not(.live-start) summary").click();
  if(process.argv.includes("--sessions")){
    const ticket=p=>p.locator("[data-show-ticket]");
    const lobby=host.locator(".cinema-start:not(.live-start)");
    const when=Math.ceil((Date.now()+32000)/60000)*60000;
    await lobby.getByRole("button",{name:"По расписанию"}).click();
    await lobby.getByLabel("Название сеанса").fill("Кино на орбите");
    await lobby.getByLabel("Начало по местному времени").fill(new Date(when-new Date(when).getTimezoneOffset()*60000).toISOString().slice(0,16));
    await lobby.getByLabel("Станция-1").check();
    await lobby.getByLabel("Станция-2").check();
    await lobby.getByLabel("Название первого фильма").fill("На орбите");
    await lobby.getByLabel("Выбрать фильм голосованием").check();
    await lobby.getByLabel("Название варианта 1").fill("Север");
    await lobby.getByLabel("CID варианта 1").fill(await host.evaluate(()=>window.sequel));
    await lobby.getByRole("button",{name:"Разослать приглашения"}).click();
    await ticket(host).waitFor();
    await lobby.locator("summary").click();
    for(const p of [b,c]){
      await ticket(p).getByRole("button",{name:"Подключить чат для ответа"}).click();
      await p.locator("[data-room-send]").click();
      await ticket(p).locator("[data-show-rsvp]").click();
      await ticket(p).locator('[data-show-rsvp][aria-pressed=true]').waitFor();
      await ticket(p).getByRole("button",{name:/Север/}).click();
      await ticket(p).locator('.show-choice[aria-pressed=true]').waitFor();
    }
    await ticket(host).locator('[aria-label="Голосов 2"]').waitFor();
    assert.equal(await host.locator("[data-show-start]").count(),0);
    await b.setViewportSize({width:390,height:844});
    for(const [p,label] of [[host,"desktop"],[b,"mobile"]]){
      await ticket(p).evaluate(n=>n.scrollIntoView({block:"center"}));
      assert(await ticket(p).evaluate(n=>n.scrollWidth<=n.clientWidth+1&&n.getBoundingClientRect().right<=innerWidth+1));
      await screen(p,"schedule-"+label);
    }
    await c.evaluate(()=>{location.hash="#section/video";});
    await c.locator('[data-video-tab="Календарь"]').click();
    const card=c.locator("[data-calendar-show]").filter({hasText:"Кино на орбите"});
    await card.waitFor();
    assert.match(await card.innerText(),/Пойду/);
    await card.click();
    await ticket(c).waitFor();
    console.log("Проверены приглашения и голоса. До старта, с",Math.round((when-Date.now())/1000));
    await b.locator(".gc-notice").filter({hasText:"Время встречи"}).waitFor({timeout:100000});
    await b.locator(".gc-notice button").first().click();
    await ticket(host).locator("[data-show-start]").click({timeout:13000});
    for(const p of [b,c]){
      await p.locator("[data-show-selected]").filter({hasText:"Север"}).waitFor({timeout:15000});
      await p.locator("[data-cinema-join]").click({timeout:15000});
      await p.frameLocator(".cinema-deck iframe").locator('video[src^="blob:"]').waitFor();
    }
    for(const p of pages){
      await p.waitForFunction(()=>window.loads>0);
      await p.frameLocator(".cinema-deck iframe").locator("video").evaluate(async v=>{
        if(v.readyState<2)await new Promise((resolve,reject)=>{
          const timer=setTimeout(()=>reject(Error("Нет кадра за 10 секунд")),10000);
          v.addEventListener("loadeddata",()=>{clearTimeout(timer);resolve();},{once:true});
        });
        if(!(v.videoWidth>0&&v.videoHeight>0))throw Error("Нет кадра фильма");
      });
      assert.equal(await p.locator("[data-show-start]").count(),0);
    }
    const selected=await host.evaluate(async({tag,id})=>{
      const a=window.client,r=await a.rooms("fast",id);
      const h=r.state.hosted.find(h=>h.tag===tag);
      return h.cinema?.cid===window.sequel&&h.cinema?.audience?.closed&&h.server.events[0].programme.started===h.cinema.session;
    },{tag,id:cards[0].id});
    assert(selected);assert.deepEqual(errors,[]);
    writeFileSync(join(dir,"sessions.json"),JSON.stringify({windows:3,realClock:true,calendar:true,frames:3,selected,invited:2,ballots:2,joined:2,sent}));
    console.log("Сеанс запущен, оба зрителя открыли выбранный фильм");
  }else{
  await host.getByLabel("Голосование за следующий фильм").check();
  const add=host.getByRole("button",{name:"+ Вариант",exact:true});
  const remove=host.getByRole("button",{name:"Убрать последний",exact:true});
  await add.click();await add.click();assert.equal(await add.count(),0);
  assert.equal(await host.getByLabel(/^CID варианта /).count(),4);
  await remove.click();await remove.click();assert.equal(await remove.count(),0);
  assert.equal(await host.getByLabel(/^CID варианта /).count(),2);
  const chosen=await host.evaluate(()=>window.sequel);
  for(const [i,title] of ["Север","Сияние"].entries()){
    await host.getByLabel("Название варианта "+(i+1)).fill(title);
    await host.getByLabel("CID варианта "+(i+1)).fill((i?
      "bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq":chosen));
  }
  await host.getByText("Начать показ",{exact:true}).click();
  await host.locator('.deck-main[aria-label="Пауза"]').click();
  await host.locator('.deck-main[aria-label="Воспроизвести"]').waitFor();
  for(const p of [b,c]){
    await p.locator("[data-cinema-join]").waitFor();
    assert.equal(await p.evaluate(()=>window.loads),0);
    if(p===b)await screen(p,"cinema-room");
    await p.locator("[data-cinema-join]").click();
    await p.frameLocator(".cinema-deck iframe").locator('video[src^="blob:"]').waitFor();
    await p.locator('.deck-main[aria-label="Воспроизвести"]').waitFor();
  }
  await host.locator("[data-hall-open]").click();
  for(const p of [b,c]){
    await p.locator("[data-hall-open]").click();
    await p.getByText("Подтвердить участие",{exact:true}).click();
    await p.locator("[data-hall-confirm]").waitFor({state:"detached"});
  }
  await host.locator("[data-hall-seat]").nth(2).waitFor();
  await b.locator("[data-react='3']").click();
  await c.locator(".hall-sparks span").waitFor();
  await b.locator("[data-vote='0']").click();
  await c.locator("[data-vote='1']").click();
  await host.getByText("Ничья",{exact:false}).waitFor();
  await c.locator("[data-vote='0']").click();
  await host.locator("[data-vote='0'] b").getByText("2").waitFor();
  await host.getByLabel("Микрофон · Станция-1",{exact:true}).click();
  await host.locator('[aria-label="Микрофон · Станция-1"][aria-pressed=true]').waitFor();
  await host.getByLabel("Камера · Станция-2",{exact:true}).click();
  await host.locator('[aria-label="Камера · Станция-2"][aria-pressed=true]').waitFor();
  for(const p of [b,c])await p.getByText("Участвовать в Эфире",{exact:true}).click();
  for(const p of pages)await p.waitForFunction(()=>window.hall&&Object.keys(window.hall.seats).length===3);
  await host.getByText("Начать обсуждение",{exact:false}).click();
  await host.waitForFunction(()=>!!window.sentOffer);
  const grant=await host.evaluate(()=>window.sentOffer);
  assert.deepEqual(cards.map(x=>grant.cinema.seats[x.id]),[3,1,2]);
  assert.equal(grant.cards.length,3);
  const offer=async code=>{
    await b.evaluate(({s,room})=>{window.call.invite={sender:s.cinema.host,cinema:s.cinema.key,room,
      group:"a".repeat(64),cards:s.cards};},{s:grant,room:code.repeat(64)});
    await b.getByText("Войти без микрофона",{exact:true}).waitFor();
  };
  await offer("b");
  await b.getByText("Отклонить",{exact:true}).click();
  await b.waitForFunction(()=>window.declined==="b".repeat(64)&&!window.call.invite&&!window.call.room);
  await offer("d");
  await b.getByText("Отозвать согласие",{exact:true}).click();
  await b.getByText("Отклонить устаревшее приглашение",{exact:true}).click();
  await b.waitForFunction(()=>window.declined==="d".repeat(64)&&!window.call.invite&&!window.call.room);
  await b.getByText("Участвовать в Эфире",{exact:true}).click();
  for(const p of pages)await p.waitForFunction(()=>window.hall&&Object.keys(window.hall.seats).length===3);
  console.log("Отказ и отзыв согласия до подключения проверены");
  for(const p of [b,c]){
    await p.evaluate(s=>{window.call.invite={sender:s.cinema.host,cinema:s.cinema.key,room:"e".repeat(64),
      group:"a".repeat(64),cards:s.cards};},grant);
    await p.getByText("Войти без микрофона",{exact:true}).click();
    await p.getByText("Выйти из Эфира",{exact:true}).waitFor();
    assert(await p.evaluate(()=>window.call.state.muted&&!window.camera));
  }
  assert(await b.getByText("Включить камеру",{exact:true}).isDisabled());
  assert(await c.getByText("Включить микрофон",{exact:true}).isDisabled());
  await b.getByText("Включить микрофон",{exact:true}).click();
  await c.getByText("Включить камеру",{exact:true}).click();
  await b.waitForFunction(()=>!window.call.state.muted);
  await c.waitForFunction(()=>window.camera);
  for(const [i,p] of pages.entries()){
    await p.evaluate(({cards,i})=>{
      window.call.state.participants=cards.map(({id},index)=>({id,name:index?"Станция-"+index:"Станция"})).filter((_,j)=>j!==i);
    },{cards:cards.map(({id})=>({id})),i});
    await p.locator(".hall-talk").getByText("На связи",{exact:false}).waitFor();
    await p.locator(".hall-panel").evaluate(el=>el.scrollTop=0);
  }
  await host.setViewportSize({width:1550,height:940});
  await c.locator("[data-react='1']").click();
  await host.locator(".hall-sparks span").filter({hasText:"❤️"}).waitFor();
  await host.waitForTimeout(330);
  await screen(host,"hall-desktop");
  const rect=await host.locator(".vh-frame").boundingBox(),bubble=await host.locator(".hall-sparks span").last().boundingBox();
  assert(bubble&&bubble.y>=rect.y&&bubble.y+bubble.height<=rect.y+rect.height-45);
  await b.setViewportSize({width:390,height:844});
  await screen(b,"hall-mobile");
  const content=await b.locator(".vh-frame").boundingBox(),panel=await b.locator(".hall-panel").boundingBox();
  assert(content.y+content.height<=panel.y&&panel.height>200&&panel.y+panel.height<=844);
  await b.locator(".hall-panel").evaluate(el=>el.scrollTop=el.scrollHeight);
  await screen(b,"hall-mobile-air");
  assert(await b.locator(".hall-panel").evaluate(el=>el.scrollWidth<=el.clientWidth+1));
  await b.setViewportSize({width:1360,height:910});
  for(const p of pages)await p.getByLabel("Скрыть зал").click();
  await c.waitForFunction(()=>!window.camera);
  await b.getByText("Микрофон включён",{exact:false}).first().waitFor();
  await b.getByLabel("Свернуть плеер").click();
  await b.waitForFunction(()=>window.call.state.muted);
  await b.getByLabel("Развернуть плеер").click();
  for(const p of pages){
    await p.locator("[data-hall-open]").click();
    await p.getByText("Выйти из Эфира",{exact:true}).click();
    await p.getByLabel("Скрыть зал").click();
  }
  await player(host).evaluate(v=>v.currentTime=1.5);
  for(const p of [b,c])await player(p).evaluate(v=>new Promise((resolve,reject)=>{
    const t=setInterval(()=>{if(v.paused&&Math.abs(v.currentTime-1.5)<.2){clearInterval(t);resolve();}},60);
    setTimeout(()=>{clearInterval(t);reject(Error("Нет перемотки"));},6000);
  }));
  await host.locator(".deck-main").click();
  for(const p of [b,c])await p.locator('.deck-main[aria-label="Пауза"]').waitFor();
  await b.locator(".deck-main").click();
  await b.getByText("К эфиру",{exact:true}).waitFor();
  await b.locator('.deck-main[aria-label="Воспроизвести"]').waitFor();
  assert(await player(b).evaluate(v=>v.paused));
  assert(await player(c).evaluate(v=>!v.paused));
  await b.locator(".deck-sync").click();
  await b.locator('.deck-main[aria-label="Пауза"]').waitFor();
  await host.locator(".deck-main").click();
  await b.locator('.deck-main[aria-label="Воспроизвести"]').waitFor();
  assert.equal(await player(b).evaluate(v=>v.controls),false);
  await b.getByLabel("Громкость",{exact:true}).press("ArrowLeft");
  await b.waitForTimeout(140);
  assert.equal(await player(b).evaluate(v=>v.volume),.98);
  assert.equal(await player(c).evaluate(v=>v.volume),1);
  await screen(b,"cinema-view");
  await b.getByLabel("На весь экран",{exact:true}).click();
  await b.locator(".an-wide").waitFor();
  assert((await b.locator(".vh-frame").boundingBox()).height>650);
  await b.keyboard.press("Escape");
  await b.locator(".an-wide").waitFor({state:"detached"});
  await b.locator('[data-media-mode="expanded"]').waitFor();
  await host.locator("[data-hall-open]").click();
  await host.getByText("Завершить показ и начать следующий",{exact:true}).click();
  await host.locator('[data-video-player="'+chosen+'"]').waitFor();
  await host.locator('.deck-main[aria-label="Пауза"]').click();
  await player(host).waitFor();
  for(const p of [b,c])await p.locator("[data-video-player]").waitFor({state:"detached"});
  await host.getByLabel("Свернуть плеер").click();
  await host.locator('.an-rail-link[aria-label="Путешествия"]').click();
  await host.locator("[data-community-open]").first().click();
  await host.evaluate(()=>{
    const rooms=window.client.rooms.bind(window.client);
    window.finishes=0;
    window.client.rooms=(...args)=>{
      if(args[2]?.edit?.op==="finish")window.finishes++;
      return rooms(...args);
    };
  });
  await host.locator("[data-cinema-live]").getByRole("button",{name:"Завершить",exact:true}).click();
  await host.locator("[data-cinema-live]").waitFor({state:"detached"});
  await host.locator("[data-video-player]").waitFor({state:"detached"});
  assert.equal(await host.evaluate(()=>window.finishes),1,"Одно завершение показа из канала");
  assert.equal(await host.getByText(/Не удалось отправить завершение/).count(),0);
  console.log("Переход к фильму по итогам голосования и завершение из канала проверены");
  await host.locator(".cinema-start:not(.live-start) summary").click();
  await host.getByText("Закрытый",{exact:true}).click();
  await host.locator(".cinema-start:not(.live-start)").getByLabel("Станция-1").check();
  await host.getByText("Начать показ",{exact:true}).click();
  await host.locator('.deck-main[aria-label="Пауза"]').click();
  await b.locator('.an-rail-link[aria-label="Путешествия"]').click();
  await b.locator("[data-community-open]").first().click();
  await b.locator("[data-cinema-join]").waitFor();
  await c.waitForTimeout(500);
  assert(await c.evaluate(async()=>{
    const a=window.client;
    return !(await a.rooms("fast",a.getSnapshot().profiles.fast.id)).state.inbox.find(l=>l.packet.kind==="board")?.packet.cinema;
  }));
  await b.locator("[data-cinema-join]").click();
  await host.locator("[data-hall-open]").click();
  await host.locator("[data-hall-seat]").nth(1).waitFor();
  assert.equal(await host.locator("[data-hall-seat] button").count(),0);
  await host.locator("[data-video-close]").click();
  await b.locator("[data-video-player]").waitFor({state:"detached"});
  for(const p of [host,b]){
    await p.locator('.an-rail-link[aria-label="Путешествия"]').click();
    await p.locator("[data-community-open]").first().click();
  }
  await host.locator("[data-live-setup] summary").click();
  const setup=host.locator("[data-live-setup]");
  for(const name of ["Окно или экран","Камера","Окно или экран"]){
    const button=setup.getByRole("button",{name,exact:true});
    await button.click();
    assert.equal(await button.getAttribute("aria-pressed"),"true");
    assert.equal(await setup.locator("button[aria-pressed=true]").count(),1);
  }
  await host.getByLabel("Название трансляции").fill("Север · открытая студия");
  await host.getByLabel("Только по приглашению",{exact:true}).check();
  await host.locator("[data-live-setup]").getByLabel("Станция-1").check();
  await host.locator("[data-live-announce]").click();
  for(const p of [host,b]){
    await p.locator("[data-live-open]").waitFor();
    assert(!await p.evaluate(()=>window.liveSession));
    await p.locator("[data-live-open]").click();
    await p.locator("[data-live-panel] canvas").waitFor();
    await p.waitForFunction(()=>document.querySelector("[data-live-panel] canvas")?.width===640);
  }
  assert.equal(await c.locator("[data-live-open]").count(),0);
  assert.equal(await b.locator("[data-live-mic]").count(),0);
  assert.equal(await host.evaluate(()=>window.liveSession.allow.length),1);
  assert.equal(await host.evaluate(()=>window.liveSession.distributed),true);
  assert.equal(await b.evaluate(()=>window.liveSession.slots),0);
  await host.locator("[data-live-mic]").click();
  await host.locator('[data-live-mic][aria-pressed=true]').waitFor();
  await b.getByLabel("Качество просмотра").selectOption("2");
  await b.waitForFunction(()=>window.livePrefs?.limit===2);
  const viewer=b.locator("[data-live-panel]");
  for(const muted of [true,false]){
    await viewer.getByLabel(muted?"Выключить звук":"Включить звук",{exact:true}).click();
    await b.waitForFunction(v=>window.livePrefs?.limit===2&&window.livePrefs.muted===v,muted);
  }
  const full=viewer.getByLabel("На весь экран",{exact:true});
  await full.click();
  await b.waitForFunction(()=>document.fullscreenElement?.hasAttribute("data-live-panel"));
  await full.click();
  await b.waitForFunction(()=>document.fullscreenElement===null);
  await host.locator(".live-list summary").click();
  await host.locator("[data-live-panel]").scrollIntoViewIfNeeded();
  await screen(host,"live-desktop");
  await b.setViewportSize({width:390,height:844});
  await b.locator("[data-live-panel]").scrollIntoViewIfNeeded();
  assert(await b.locator("[data-live-panel]").evaluate(el=>el.scrollWidth<=el.clientWidth+1&&el.clientWidth<=390));
  await b.getByText("Резерв готов",{exact:true}).waitFor();
  await screen(b,"live-mobile");
  await b.setViewportSize({width:1360,height:910});
  await b.locator("[data-live-stop]").click();
  await b.getByLabel("Раздача потока").selectOption("2");
  await b.getByLabel("Только раздача").check();
  await b.setViewportSize({width:390,height:844});
  await b.locator("[data-live-panel]").scrollIntoViewIfNeeded();
  assert(await b.locator("[data-live-panel]").evaluate(el=>el.scrollWidth<=el.clientWidth+1&&el.clientWidth<=390));
  await screen(b,"relay-choice");
  await b.locator("[data-live-open]").click();
  await b.locator("[data-live-stop]").waitFor();
  assert.equal(await b.evaluate(()=>window.liveSession.slots),2);
  assert.equal(await b.evaluate(()=>window.liveSession.only),true);
  assert(!await b.locator(".live-stage").isVisible());
  await b.locator(".live-share strong").waitFor();
  await b.getByText(/Низкий заряд/).waitFor();
  await screen(b,"relay-only");
  await b.setViewportSize({width:1360,height:910});
  assert.equal(await b.locator("[data-live-mic]").count(),0);
  await b.locator("[data-live-stop]").click();
  await host.locator("[data-live-stop]").click();
  for(const p of [host,b]){
    await p.locator("[data-live-panel]").waitFor({state:"detached"});
    assert(!await p.evaluate(()=>window.liveSession));
  }
  await host.locator("[data-server-video]").first().click();
  const deck=host.locator("[data-video-player]");
  const control=name=>deck.getByRole("button",{name,exact:true});
  const close=async()=>{await deck.locator("[data-video-close]").click();await deck.waitFor({state:"detached"});};
  const songs=await host.evaluate(()=>window.songs);
  assert.notEqual(songs[0],songs[1]);
  const start=async()=>{
    await deck.locator('.deck-main[aria-label="Пауза"]').waitFor();
    assert.ok(songs.includes(await deck.getAttribute("data-video-player")));
    assert.ok(await player(host).evaluate(v=>!v.paused&&!v.error));
  };
  const travel=async tab=>{
    await host.locator('.an-rail-link[aria-label="Путешествия"]').click();
    await host.locator('[data-tr-tab="'+tab+'"]').click();
  };
  await travel("music");
  await host.locator("[data-tr-all]").click();await start();
  const record=async()=>{
    await player(host).evaluate(v=>new Promise((resolve,reject)=>{
      const timer=setTimeout(()=>reject(Error("Нет движения по шкале воспроизведения")),6000);
      v.addEventListener("timeupdate",function tick(){
        if(v.currentTime>1.3){clearTimeout(timer);v.removeEventListener("timeupdate",tick);resolve();}
      });
    }));
  };
  await record();
  const initial=await deck.getAttribute("data-video-player");
  const second=songs.find(cid=>cid!==initial);
  assert.ok(await control("Назад").isDisabled());
  await control("Выключить звук").click();await control("Включить звук").waitFor();
  assert.ok(await player(host).evaluate(v=>v.muted));
  await control("Включить звук").click();await control("Выключить звук").waitFor();
  assert.ok(!await player(host).evaluate(v=>v.muted));
  await control("Дальше").click();await host.locator('[data-video-player="'+second+'"]').waitFor();
  await start();await record();
  assert.ok(await control("Дальше").isDisabled());
  await control("Назад").click();await host.locator('[data-video-player="'+initial+'"]').waitFor();
  await start();
  const repeat=control("Повтор списка");
  assert.equal(await repeat.getAttribute("aria-pressed"),"false");
  await repeat.click();assert.equal(await repeat.getAttribute("aria-pressed"),"true");
  for(const cid of [second,initial]){
    await control("Дальше").click();await host.locator('[data-video-player="'+cid+'"]').waitFor();await start();
  }
  await repeat.click();await close();
  await travel("music");
  await host.getByRole("button",{name:"Перемешать",exact:true}).click();await start();await close();
  await travel("music");await host.locator("[data-tr-play]").nth(1).click();await start();
  assert.equal(await deck.getAttribute("data-video-player"),second);await close();
  const musicTab=host.locator('[data-video-tab="Музыка"]');
  await host.locator(".an-rail-links").getByRole("button",{name:"Музыка",exact:true}).click();
  await musicTab.click();
  const library=host.locator(".ms-library");
  for(const item of [library.getByRole("button",{name:"Слушать",exact:true}),
      library.getByLabel("Перемешать и включить"),library.locator(".ms-item button").first()]){
    await item.click();await start();await close();
  }
  await travel("short");await host.locator("[data-tr-play]").first().click();
  const reel=control("Клип · пауза или воспроизведение");
  await control("Пауза").waitFor();
  await reel.click();await control("Воспроизвести").waitFor();
  assert.ok(await player(host).evaluate(v=>v.paused));
  await reel.press("Enter");await control("Пауза").waitFor();await close();
  await host.locator('[data-video-tab="История"]').click();
  const entries=host.locator('[aria-label^="Удалить из истории "]');
  await entries.first().waitFor();
  const seen=await entries.count();assert.ok(seen>=2);
  await entries.first().click();await entries.nth(seen-1).waitFor({state:"detached"});
  await host.getByRole("button",{name:"Очистить историю"}).click();
  await host.getByText("История пуста").waitFor();
  assert.equal(await entries.count(),0);
  console.log("Очередь, переходы, звук, клипы и история проверены");
  await host.locator("[data-video-link]").click();
  await host.locator("[data-video-address]").fill(await host.evaluate(()=>window.song));
  await host.locator("[data-video-address]").press("Enter");
  await host.locator('.deck-main[aria-label="Пауза"]').waitFor();
  const at=await player(host).evaluate(v=>{v.dataset.keep="true";return v.currentTime});
  await host.getByLabel("Свернуть плеер").click();
  for(const name of ["Путешествия","Сообщения"]){
    await host.locator('.an-rail-link[aria-label="'+name+'"]').click();
    await host.waitForTimeout(500);
    if(name==="Путешествия")await screen(host,"music-explore");
    assert(await player(host).evaluate((v,t)=>!v.paused&&v.currentTime>t&&v.dataset.keep==="true",at));
  }
  await screen(host,"background");
  const box=host.locator(".cinema-deck"),grip=await host.locator(".deck-grip").boundingBox();
  const old=await box.boundingBox();
  await host.mouse.move(grip.x+9,grip.y+9);
  await host.mouse.down();
  await host.mouse.move(grip.x-120,grip.y-100,{steps:5});
  await host.mouse.up();
  assert((await box.boundingBox()).x<old.x-100);
  assert(await player(host).evaluate(v=>!v.paused&&v.dataset.keep==="true"));
  await host.evaluate(async()=>{const {setPrivacyProfile}=await import("/src/core/settings/profile.ts");await setPrivacyProfile("anon")});
  await host.locator("[data-video-player]").waitFor({state:"detached"});
  await Promise.all(deliveries.values());
  assert.deepEqual(errors,[]);
  writeFileSync(join(dir,"cinema-app.json"),JSON.stringify({windows:3,livePanel:true,relayOptIn:true,relayOnly:true,closed:true,open:true,reactions:true,ballot:true,permissions:true,airUi:true,sent,explicitJoin:true,personalPause:true,seek:true,resync:true,stop:true,background:true,profileSwitch:true,drag:true,volume:true,fullWindow:true},null,2));
  console.log("Проверены кинозал, два зрителя, переключение раздела и профиля",sent);
  }
}catch(e){
  console.log(errors.slice(0,3));
  for(const [i,p] of pages.entries()){
    console.log(i,await p.evaluate(()=>[location.hash.slice(0,20),document.querySelector('[role=alert]')?.innerText?.slice(0,130),window.loads]));
    await screen(p,"app-debug"+i);
  }
  throw e;
}finally{await client.close();}
