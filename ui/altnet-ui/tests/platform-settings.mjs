// Pair coverage checks persistence through the real stores, without any delivery endpoints.
import {chromium,firefox} from "playwright";
import {register} from "./qa-accounts.mjs";
import {strict as assert} from "node:assert";
import {parseArgs} from "node:util";
import {writeFileSync} from "node:fs";
import {join} from "node:path";
const {values:{url}}=parseArgs({options:{url:{type:"string"}}});
assert.match(url,/^http:\/\/127\.0\.0\.1:\d+\/$/);

// Seed a row with an uncovered pair. Pick other values covering the most
// remaining pairs, then independently verify coverage from the generated rows.
function pairwise(fields){
  const keys=Object.keys(fields),values=Object.values(fields),pending=new Set(),rows=[];
  const id=(i,a,j,b)=>i<j?[i,a,j,b].join():[j,b,i,a].join();
  for(let i=0;i<keys.length;i++)for(let j=i+1;j<keys.length;j++)
    for(const a of values[i].keys())for(const b of values[j].keys())pending.add(id(i,a,j,b));
  const pairs=pending.size;
  while(pending.size){
    const [i,a,j,b]=pending.values().next().value.split(",").map(Number);
    const used=new Map([[i,a],[j,b]]);
    for(const k of keys.keys())if(!used.has(k)){
      let best=-1;
      for(const v of values[k].keys()){
        let score=0;
        for(const [f,x] of used)if(f!==k&&pending.has(id(f,x,k,v)))score++;
        if(score>best){best=score;used.set(k,v);}
      }
    }
    for(const [f,x] of used)for(const [g,y] of used)if(f<g)pending.delete(id(f,x,g,y));
    rows.push(Object.fromEntries(keys.map((k,f)=>[k,values[f][used.get(f)]])));
  }
  for(const [i,x] of keys.entries())for(const y of keys.slice(i+1))
    for(const a of fields[x])for(const b of fields[y])
      assert.ok(rows.some(row=>row[x]===a&&row[y]===b),x+"/"+y);
  return {keys,pairs,rows};
}
const voice=pairwise({
  inputMode:["vad","ptt"],inputProcessingProfile:["isolation","studio","custom"],
  micVolume:[0,1,50,99,100],outputVolume:[0,1,50,99,100],vadThreshold:[0,1,65,99,100],
  ducking:["off","when_i_speak","when_others_speak"],highPriorityPackets:[false,true],
  pttHotkey:["Не назначено","Ctrl+Shift+V","Space"],preset:["off","balanced","strong","music"],
  aec:[false,true],agc:[false,true],dtx:[false,true],
});
const results=[];
for(const engine of [chromium,firefox]){
  const browser=await engine.launch();
  try{
    const p=await browser.newPage();
    const errors=[];
    p.on("pageerror",e=>errors.push(e.message));
    await p.goto(url+"tests/fixtures/platform-dialog.html");
    const flags=await p.evaluate(async()=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      await a.initialize();
      const {defaults}=await import("/src/core/mail/organizer.ts");
      return Object.keys(defaults()).filter(k=>typeof defaults()[k]==="boolean");
    });
    await register(p,[]);
    const mail=pairwise({
      ...Object.fromEntries(flags.map(k=>[k,[true,false]])),mailQuota:[16,32,64,128,256],
      theme:["inherit","midnight","paper","forest"],density:["roomy","compact"],pane:["right","single"],
      pages:[10,25,50,100],sort:["date","unread","important","old"],advance:["list","next","previous"],
      readAfter:[-1,0,3,10,30],undo:[0,5,10,20,30],font:["system","serif","mono"],size:[14,16,18,20],
      alerts:["all","important","off"],interval:[0,45,120,300,900],remind:[0,1,3,7],
    });
    const network=await p.evaluate(async({mail,voice})=>{
      const {accountService:a}=await import("/src/core/identity/accountService.ts");
      const {defaults}=await import("/src/core/mail/organizer.ts");
      const {openMail}=await import("/src/core/mail/mailbox.ts");
      const av=await import("/src/core/settings/voiceVideo.ts");
      const audio=await import("/src/core/rtc/audio.ts");
      const {inWindow,scheduleFrom,effectiveLimit}=await import("/src/core/sites/networkPlan.ts");
      const check=(ok,name)=>{if(!ok)throw Error(name);};
      const {setPrivacyProfile}=await import("/src/core/settings/profile.ts");
      const read=profile=>({...av.readVoiceVideoSettings(profile),...audio.readRtcAudioConfig(profile)});
      async function open(profile){
        const me=a.getSnapshot().profiles[profile],controller=new AbortController();
        const box=await openMail(profile,me.id,me.deviceId,controller.signal,()=>{});
        return {box,close:()=>controller.abort()};
      }
      for(const profile of ["anon","fast"]){
        const other=profile==="anon"?"fast":"anon";
        const baseline=JSON.stringify(read(other));
        check(await setPrivacyProfile(other),"select other");
        const untouched=await open(other);
        const snapshot=JSON.stringify(untouched.box.snapshot().settings);
        untouched.close();
        check(await setPrivacyProfile(profile),"select current");
        let denied=false;
        try{await open(other);}catch{denied=true;}
        check(denied,"inactive archive exposed");
        for(const row of voice){
          const {preset,aec,agc,dtx,...cfg}=row;
          const state={...av.getDefaultVoiceVideoSettings(profile),...cfg,cameraDeviceId:"camera-"+profile};
          check(av.writeVoiceVideoSettings(profile,state),"write voice");
          check(audio.writeRtcAudioConfig(profile,{preset,aec,agc,dtx}),"write audio");
          const actual=read(profile);
          for(const [k,v] of Object.entries({...state,...row}))check(actual[k]===v,"read "+k);
          check(JSON.stringify(read(other))===baseline,"voice isolation");
        }
        let current=await open(profile);
        for(const row of mail){
          await current.box.configure({...defaults(),...row});
          current.close();
          current=await open(profile);
          const got=current.box.snapshot().settings;
          for(const [k,v] of Object.entries(row))check(got[k]===v,"mail "+k);
        }
        current.close();
        check(await setPrivacyProfile(other),"reselect other");
        const compare=await open(other);
        check(JSON.stringify(compare.box.snapshot().settings)===snapshot,"mail isolation");
        compare.close();
      }
      let periods=0,limits=0;
      const monday=Date.UTC(2026,0,5);
      for(const [start,end] of [[420,1320],[1320,420],[0,0],[0,1],[1439,0]]){
        for(const days of [1,2,4,8,16,32,64,31,96,127])for(const enabled of [true,false]){
          const rule=scheduleFrom({enabled,start,end,days,sharingPaused:false});
          const week=new Uint8Array(10080);
          const duration=start===end?1440:(end-start+1440)%1440;
          for(let d=0;d<7;d++)if(days&(1<<d))
            for(let t=0;t<duration;t++)week[(d*1440+start+t)%week.length]=1;
          for(let t=0;t<week.length;t++){
            check(inWindow(rule,new Date(monday+t*60000))===(!enabled||!!week[t]),"UTC window "+[start,end,days,t]);
          }
          periods++;
        }
      }
      for(const manual of [0,1,128,1024,65536])for(const limit of [0,1,128,1024,65536]){
        check(effectiveLimit(manual,{limit})===([manual,limit].filter(Boolean).sort((a,b)=>a-b)[0]??0),"limit");
        limits++;
      }
      return {periods,limits};
    },{mail:mail.rows,voice:voice.rows});
    assert.deepEqual(errors,[]);
    for(const [name,plan] of [["Почта",mail],["Голос и видео",voice]]){
      results.push({engine:engine.name(),name,fields:plan.keys.length,pairs:plan.pairs,rows:plan.rows.length,profiles:2});
    }
    results.push({engine:engine.name(),name:"Расписание и скорость",...network});
    console.log(results.slice(-3));
    writeFileSync(join(process.env.ALT_QA_OUT,"matrix.json"),JSON.stringify(results));
  }finally{await browser.close();}
}
