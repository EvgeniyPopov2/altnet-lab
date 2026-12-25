// Only bundled by tests/prepare-altwave-guest.py in a disposable Linux workspace.
// A synthetic CAR source supplies the test song. The native store, shell and player are real.
import React from "react";
import {createRoot} from "react-dom/client";
import {createAccount,unlockAccount,offlineMusicData} from "../src/core/identity/account";
import {digest} from "../src/core/identity/accountCrypto";
import {initializePolicy,policyStatus,panelSettings} from "../src/core/security/panelPolicy";
import {makeMovie} from "../src/core/sites/movieLibrary";
import {saveMusic,savedMusic,playOffline,removeMusic} from "../src/core/sites/offlineMusic";
import {emptyIndex,announce,inspectListing,advertised} from "../src/core/communities/catalogue";
import {snapshot} from "../src/core/communities/waveList";
import {compressCover} from "../src/core/communities/album";
import {emptyShelf} from "../src/core/sites/movieShelf";
import {filterWave} from "../src/core/communities/subscriptions";
import AltWave from "../src/screens/AltWave";
import CinemaPlayer from "../src/screens/CinemaPlayer";
initializePolicy();
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const flag=(step)=>document.body.dataset.step=step;
const root=createRoot(document.getElementById("root"));
const ctrl=new AbortController();
const sig=ctrl.signal;
const assert=(x,m)=>{if(!x)throw Error(m);};
async function run(password,second){
  flag("policy");
  for(let i=0;i<200&&policyStatus()==="loading";i++)await sleep(100);
  assert(policyStatus()==="ready","policy "+policyStatus());
  const profile=panelSettings().profile;
  assert(window.altNetRecords&&location.protocol==="resource:","native");
  flag("identity");
  const account=second?{session:await unlockAccount(localStorage.getItem("altnet.qa.altwave"),password)}:
    await createAccount({name:"Ветер",callsign:"Ветер-1",deviceName:"Стенд",password});
  const session=account.session;
  const owner=session.personas[profile].id;
  const scope=await digest("altwave-v1|"+profile+"|"+owner+"|"+session.deviceIds[profile]);
  const v={scope,profile,signal:sig,check(){sig.throwIfAborted();assert(panelSettings().profile===profile,"profile");},cipher:(mode,text)=>offlineMusicData(session,scope,mode,text)};
  let calls=0;
  if(!second){
    localStorage.setItem("altnet.qa.altwave",account.vault);
    flag("media");
    const plan=await makeMovie("Вечерний джаз",[new File([Uint8Array.from(atob("__SONG__"),c=>c.charCodeAt(0))],"song.webm",{type:"audio/webm"})],()=>{},sig);
    const list={name:"Орбита",mood:"night",cover:compressCover(new Uint8ClampedArray(2304).fill(91)),items:[{cid:plan.root,kind:"music",title:plan.title}]};
    flag("sign");
    const catalog=emptyIndex();
    await announce(catalog,profile,"Волна",[],Date.now(),snapshot(list,"jazz"));
    localStorage.setItem("altnet.qa.album",catalog.mine.token);
    window.qaAudio={batch:async(bucket,[req])=>{
      assert(bucket==="site-transport"&&req.profile===profile&&req.cid===plan.root,"wrong request");
      calls++;
      return [(req.volume?await plan.parts.get(req.volume)():plan.car).slice().buffer];
    }};
    flag("save");
    await saveMusic(v,plan.root,sig,{limited:()=>true,before:async()=>{},verified(){},received(){},retryBlock:async()=>{}},list.cover);
    assert(calls>=2,"no read");
  }
  window.qaAudio={batch:()=>{calls++;throw Error("transport forbidden");}};
  flag("verify");
  const ad=await inspectListing(profile,localStorage.getItem("altnet.qa.album"));
  const [track]=await savedMusic(v);
  assert(ad.wave.cover===track.cover&&track.cover&&track.cid===ad.wave.tracks[0][0],"persistence");
  const pub={...ad,id:await digest(ad.publisher),items:advertised(ad)};
  const shelf=emptyShelf();
  assert(filterWave([{clip:track,kind:"music",source:pub.id,mood:ad.wave.mood}],shelf,{mode:"mine",kind:"music",mood:"night"}).length===1,"mood");
  flag("artist");
  root.render(<AltWave owner={{id:owner,contacts:[],devices:[]}} data={shelf} marks={[]} sources={[pub]} kind="music" change={()=>{}} play={()=>{}}/>);
  for(let i=0;i<40&&!document.querySelector(".aw-artist");i++)await sleep(100);
  document.querySelector(".aw-artist").click();
  await sleep(350);
  assert(document.querySelector(".aw-hero canvas")&&document.querySelector(".aw-tracks button"),"artist");
  const previous=calls;
  flag("offline");
  const film=await playOffline(v,track.cid,sig);
  const action=document.createElement("button");
  action.id="play";
  action.textContent="Слушать офлайн";
  document.body.prepend(action);
  flag("click");
  await new Promise(resolve=>action.onclick=resolve);
  action.remove();
  flag("play");
  const event={};
  addEventListener("message",e=>{
    if(e.data?.type==="altnet.stage-state"&&e.data.at>0&&!e.data.muted&&!e.data.paused)event.time=e.data.at;
  });
  root.render(<CinemaPlayer film={{...film,start:0,kind:"music"}} sound={{volume:1,muted:false}} fade={1.5} onSound={()=>{}}
    onFault={()=>{event.fault=true;}} visible mini={false} stop={()=>{}} progress={()=>{}} fold={()=>{}} ended={()=>{event.done=true;}}/>);
  for(let i=0;i<240&&!event.done&&!event.fault;i++){
    await sleep(100);
    if(i>10&&!event.time&&i%20===0)document.querySelector('.deck-main[aria-label="Воспроизвести"]')?.click();
  }
  flag("played");
  assert(event.time>1&&event.done&&!event.fault&&previous===calls,"player "+JSON.stringify(event));
  if(second){
    const different={...v,profile:profile==="anon"?"fast":"anon"};
    let denied=false;
    try{await savedMusic(different);}catch{denied=true;}
    assert(denied,"second profile");
    await removeMusic(v,track.cid);
    assert(!(await savedMusic(v)).length,"delete");
  }
  return {native:true,profile,second,artist:true,cover:true,mood:true,size:track.size,seconds:event.time,ended:event.done,offlineRequests:calls-previous};
}
window.startTest=(p,s)=>{run(p,s).then(r=>document.body.dataset.result=JSON.stringify(r),e=>document.body.dataset.error=String(e)+" / "+String(e.stack).slice(0,200));};
flag("ready");
