import {accountService as account,type Profile} from "./accountService";
import {fileDigest} from "./attachmentCrypto";
import {assets,checkDesign,type Reel,type Draft,type Asset} from "./storySeries";
import {checkedStory,prepareMessage,storyPicture} from "../security/cdr";
import {random} from "./accountCrypto";
import {fileTransfer,helperDevices} from "./fileTransfer";
import {storyEnd,visibleStory,respond,type AudienceRights,enqueue,momentKey,shareMoment,packet,receive,setPrefs,type Pair,type Action,type Preferences} from "./dialog";
import type {ReadSlots} from "./rangeReader";

export const wakeDialog="altnet:dialog-ready";
export async function post(profile:Profile,to:Pair,action:Action){
  const {check}=account.fileContact(profile,to.contact,to.device),id=random();
  await account.deviceSpace(profile,(s,origin)=>{check();enqueue(s,origin,to,action,id);});
  check();
  window.dispatchEvent(new CustomEvent(wakeDialog,{detail:to.device}));
}
export async function prepareSeries(profile:Profile,input:Draft,signal:AbortSignal){
  const {melody,volume}=input;
  const draft:Draft={slides:[],melody,volume};
  if(input.slides.length<1||input.slides.length>8)throw Error();
  let total=0;
  async function clean(file:File,audio=false){
    signal.throwIfAborted();
    if((total+=file.size)>32*1024*1024||file.size>10*1024*1024)throw Error("Превышен размер серии.");
    const kind=audio?"voice":file.type==="video/webm"?"circle":"png";
    if(kind==="circle"&&profile!=="fast")throw Error();
    if(checkedStory(file))return file;
    return kind==="png"?storyPicture(file):prepareMessage(file,kind);
  }
  for(const {asset,...props} of input.slides){
    const row={...props,text:props.text.trim()};
    checkDesign(row);
    if(!row.text&&!asset&&!row.sticker)throw Error("Пустой кадр.");
    draft.slides.push({...row,...(asset?{asset:await clean(asset)}:{})});
  }
  if(input.track)draft.track=await clean(input.track,true);
  signal.throwIfAborted();
  return draft;
}
export async function publishStory(profile:Profile,to:Pair,status:string,story:string,file?:File,signal=account.uploadSignal(),rights:AudienceRights={react:true,reply:true},expected?:number,draft?:Draft,pinned=false,cover?:import("./storySeries").Cover){
  const {check}=account.fileContact(profile,to.contact,to.device);
  const old=(await account.deviceSpace(profile)).moments[momentKey(to,true)];
  if(expected!==undefined&&expected!==old?.issued)throw Error();
  const kind=file?.type==="video/webm"?"circle":"png";
  if(file&&kind==="circle"&&profile!=="fast")throw Error();
  const link=draft?.track||draft?.slides.some(x=>x.asset)||file||assets(old).length?fileTransfer(profile,to.contact,to.device,signal,"dm-story"):undefined;
  const staged:Asset[]=[];
  try{
    const asset=file?await link!.postStory(file,kind,false,pinned):undefined;
    if(asset)staged.push(asset);
    let series:Reel|undefined;
    if(draft){
      series={slides:[],melody:draft.melody,volume:draft.volume};
      for(const {asset:src,...design} of draft.slides){
        signal.throwIfAborted();check();
        const value=src?await link!.postStory(src,src.type==="video/webm"?"circle":"png",true,pinned):undefined;
        if(value)staged.push(value);
        series.slides.push({...design,...(value?{asset:value}:{})});
      }
      if(draft.track){
        series.track=await link!.postStory(draft.track,"voice",true,pinned);
        staged.push(series.track);
      }
    }
    await account.deviceSpace(profile,s=>{
      signal.throwIfAborted();check();
      const current=s.moments?.[momentKey(to,true)];
      if(current&&storyEnd(current)>Date.now()&&current.issued!==old?.issued)throw Error();
      shareMoment(s,to,status,series?.slides[0]?.text??story,asset,rights,series,pinned,cover);
    });
  }catch(e){
    for(const x of staged)await link!.forget(x.id).catch(()=>{});
    throw e;
  }
  window.dispatchEvent(new CustomEvent(wakeDialog,{detail:to.device}));
  for(const x of assets(old))await link!.forget(x.id).catch(()=>{});
}

export async function respondToStory(profile:Profile,to:Pair,token:string,change:{reply:string}|{reaction:string}){
  const {check}=account.fileContact(profile,to.contact,to.device);
  await account.deviceSpace(profile,s=>{check();respond(s,to,token,change);});
  window.dispatchEvent(new CustomEvent(wakeDialog,{detail:to.device}));
}
// Cache only a live, addressed story. The native inbox stores ciphertext, never preview bytes.
export async function cacheStory(profile:Profile,to:Pair,issued:number,signal:AbortSignal,slots:ReadSlots,automatic=false){
  const k=momentKey(to,false),{check}=account.fileContact(profile,to.contact,to.device);
  function guard(){
    signal.throwIfAborted();check();
    if(!slots())throw Error("Передача приостановлена.");
  }
  guard();
  const state=await account.deviceSpace(profile),m=state.moments[k];
  if(!m||m.issued!==issued||!visibleStory(m)||state.hiddenStories.includes(to.contact)||
    automatic&&!state.cacheStories||state.offlineStories[k]?.ready&&state.offlineStories[k].issued===issued)return;
  const needs=assets(m);
  if(!needs.length||profile==="anon"&&needs.some(x=>x.kind==="circle"))return;
  const link=fileTransfer(profile,to.contact,to.device,signal,"dm-story",undefined,false,slots);
  const local=await link.list("inbox",true);
  const missing=needs.some(x=>!local.some(o=>o.id===x.id&&o.kind===x.kind));
  const sources=missing?[...local,...await link.list("list",true)]:local;
  const rows=needs.map(x=>{
    const row=sources.find(o=>o.id===x.id&&o.kind===x.kind&&o.expires>Date.now()&&
      !!m.pinned===!!o.delivery?.caption.startsWith("pin-"));
    if(!row||row.paused)throw Error("Нужен автор.");
    return row;
  });
  const bytes=rows.reduce((v,r)=>v+r.size,0),expires=Math.min(storyEnd(m),...rows.map(r=>r.expires));
  async function reserve(ready:boolean){
    await account.deviceSpace(profile,s=>{
      guard();
      if(expires<=Date.now()||s.moments?.[k]?.issued!==issued||s.hiddenStories?.includes(to.contact)||automatic&&!s.cacheStories)throw Error();
      const others=Object.entries(s.offlineStories??{}).filter(([id,r])=>id!==k&&r.expires>Date.now());
      if(bytes>32*1048576||others.reduce((sum,[,r])=>sum+r.bytes,bytes)>64*1048576)throw Error("Не хватает места для историй.");
      (s.offlineStories??={})[k]={issued,bytes,expires,ready};
    });
  }
  await reserve(false);
  for(const row of rows){
    guard();
    const current=await account.deviceSpace(profile);
    if(current.moments[k]?.issued!==issued||current.hiddenStories.includes(to.contact)||automatic&&!current.cacheStories)throw Error();
    await link.cacheStory(row);
  }
  await reserve(true);
}
export async function readStory(profile:Profile,to:Pair,asset:Asset,mine:boolean,signal:AbortSignal){
  const guard=async()=>{
    signal.throwIfAborted();
    const m=(await account.deviceSpace(profile)).moments[momentKey(to,mine)];
    if(!m||!assets(m).some(x=>x.id===asset.id&&x.kind===asset.kind)||storyEnd(m)<=Date.now()||
       asset.kind==="circle"&&profile!=="fast")throw Error();
  };
  await guard();
  const link=fileTransfer(profile,to.contact,to.device,signal,"dm-story");
  const find=async(action:"inbox"|"outbox"|"list")=>(await link.list(action,true)).find(o=>o.id===asset.id&&o.kind===asset.kind);
  const row=mine?await find("outbox"):await find("inbox")??await find("list");
  const latest=(await account.deviceSpace(profile)).moments[momentKey(to,mine)];
  if(!row||!latest||!!latest.pinned!==!!row.delivery?.caption.startsWith("pin-"))throw Error();
  await guard();
  const file=await link.receive(row,()=>{});
  await guard();signal.throwIfAborted();
  if(!(file instanceof File)||row.expires<=Date.now())throw Error();
  return file;
}
export async function configure(profile:Profile,to:Pair,change:Partial<Preferences>){
  const {check}=account.fileContact(profile,to.contact,to.device);
  await account.deviceSpace(profile,(s,origin)=>{check();setPrefs(s,origin,to.contact,change);});
}
// Outgoing ciphertext is a disposable transport cache. Only the encrypted profile owns the queue.
export async function exchange(profile:Profile,origin:string,to:Pair,signal:AbortSignal,slots:ReadSlots,processed:Set<string>){
  const {check}=account.fileContact(profile,to.contact,to.device);
  function guard(){
    signal.throwIfAborted();check();
    if(!slots()||origin!==account.getSnapshot().profiles?.[profile].deviceId)throw Error("Обмен приостановлен.");
  }
  guard();
  const link=fileTransfer(profile,to.contact,to.device,signal,"dm-sync",undefined,false,slots);
  const k=momentKey(to,false);
  let previous:Asset[]=[];
  async function publish(){
    const snapshot=await account.deviceSpace(profile);
    guard();
    if(!changed)previous=assets(snapshot.moments[k]);
    const raw=packet(snapshot.messages,origin,to,snapshot.moments[momentKey(to,true)],snapshot.responses[momentKey(to,false)]);
    try{
      const cached=await link.list("outbox",true);
      guard();
      const cid=raw&&await fileDigest(raw);
      const current=cached.find(x=>x.cid===cid&&x.expires>Date.now()+86400000);
      // Publish before retiring the previous version so a transient failure cannot lose a batch.
      if(raw&&!current){guard();await link.postDialog(raw);}
      for(const row of cached)if(row!==current){guard();await link.forget(row.id);}
    }finally{raw?.fill(0);}
  }
  let changed=false;
  await publish();
  const rows=await link.list("list",true);
  for(const row of rows.slice(0,3)){
    guard();
    if(processed.has(row.id))continue;
    const raw=await link.routeBytes(row,guard);
    try{
      await account.deviceSpace(profile,(s,by)=>{guard();receive(s,by,to,raw);});
      guard();
      if(processed.size>=16)processed.clear();
      processed.add(row.id);
      changed=true;
    }finally{raw.fill(0);}
  }
  if(changed)await publish();
  const snapshot=await account.deviceSpace(profile),m=snapshot.moments[k];
  if(changed&&previous.length){
    // Never use an identifier supplied in a story to delete an arbitrary attachment.
    const removed=previous.filter(x=>!assets(m).some(a=>a.id===x.id));
    if(removed.length){
      const inbox=fileTransfer(profile,to.contact,to.device,signal,"dm-story");
      for(const file of await inbox.list("inbox",true)){
        if(removed.some(x=>x.id===file.id&&x.kind===file.kind)){guard();await inbox.forget(file.id);}
      }
    }
  }
  if(m&&snapshot.cacheStories&&!snapshot.hiddenStories.includes(to.contact)&&!snapshot.offlineStories[k]?.ready){
    // A media failure must not invalidate receipts or put the conversation into backoff.
    try{await cacheStory(profile,to,m.issued,signal,slots,true);}catch{guard();}
  }
  return changed;
}

export function startDialogs(profile:Profile,origin:string,slots:ReadSlots){
  const ctl=new AbortController(),{signal}=ctl;
  type Poll={due:number;fails:number;processed:Set<string>;busy:boolean};
  const peers=new Map<string,Poll>();
  let running=0,timer=0;
  function tick(){
    if(signal.aborted)return;
    window.clearTimeout(timer);
    timer=window.setTimeout(tick,1200);
    if(!slots()||running>=slots()||navigator.onLine===false)return;
    const contacts=helperDevices(profile,[]),now=Date.now();
    const ids=new Set(contacts.map(c=>c.id+c.device));
    for(const key of peers.keys())if(!ids.has(key))peers.delete(key);
    for(const {id,device} of contacts)if(!peers.has(id+device))
      peers.set(id+device,{due:0,fails:0,processed:new Set(),busy:false});
    for(const {id,device} of contacts.sort((a,b)=>peers.get(a.id+a.device)!.due-peers.get(b.id+b.device)!.due)){
      if(running>=slots())break;
      const task=peers.get(id+device)!;
      if(task.busy||task.due>now)continue;
      task.busy=true;task.due=Infinity;running++;
      void exchange(profile,origin,{contact:id,device},signal,slots,task.processed).then(changed=>{
        task.fails=0;
        task.due=Math.min(task.due,Date.now()+(changed?1100:document.hidden?30000:5500));
      },()=>{
        task.due=Math.min(task.due,Date.now()+Math.min(90000,1800*2**Math.min(++task.fails,6)));
      }).finally(()=>{running--;task.busy=false;});
    }
  }
  function wake(e:Event){
    const target=e instanceof CustomEvent?e.detail:undefined;
    for(const [key,p] of peers)if(!target||key.endsWith(target))p.due=-1;
    tick();
  }
  window.addEventListener("online",wake,{signal});
  window.addEventListener(wakeDialog,wake,{signal});
  tick();
  return ()=>{ctl.abort();window.clearTimeout(timer);peers.clear();};
}
