import {accountService as account,type Profile} from "./accountService";
import {fileDigest} from "./attachmentCrypto";
import {assets,checkDesign,type Reel,type Draft,type Asset} from "./storySeries";
import {checkedStory,prepareMessage,storyPicture} from "../security/cdr";
import {random} from "./accountCrypto";
import {fileTransfer,helperDevices} from "./fileTransfer";
import {respond,type AudienceRights,enqueue,momentKey,shareMoment,packet,receive,setPrefs,type Pair,type Action,type Preferences} from "./dialog";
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
export async function publishStory(profile:Profile,to:Pair,status:string,story:string,file?:File,signal=account.uploadSignal(),rights:AudienceRights={react:true,reply:true},expected?:number,draft?:Draft){
  const {check}=account.fileContact(profile,to.contact,to.device);
  const old=(await account.deviceSpace(profile)).moments[momentKey(to,true)];
  if(expected!==undefined&&expected!==old?.issued)throw Error();
  const kind=file?.type==="video/webm"?"circle":"png";
  if(file&&kind==="circle"&&profile!=="fast")throw Error();
  const link=draft?.track||draft?.slides.some(x=>x.asset)||file||assets(old).length?fileTransfer(profile,to.contact,to.device,signal,"dm-story"):undefined;
  const staged:Asset[]=[];
  try{
    const asset=file?await link!.postStory(file,kind):undefined;
    if(asset)staged.push(asset);
    let series:Reel|undefined;
    if(draft){
      series={slides:[],melody:draft.melody,volume:draft.volume};
      for(const {asset:src,...design} of draft.slides){
        signal.throwIfAborted();check();
        const value=src?await link!.postStory(src,src.type==="video/webm"?"circle":"png",true):undefined;
        if(value)staged.push(value);
        series.slides.push({...design,...(value?{asset:value}:{})});
      }
      if(draft.track){
        series.track=await link!.postStory(draft.track,"voice",true);
        staged.push(series.track);
      }
    }
    await account.deviceSpace(profile,s=>{
      signal.throwIfAborted();check();
      const current=s.moments?.[momentKey(to,true)];
      if(current&&current.issued+86400000>Date.now()&&current.issued!==old?.issued)throw Error();
      shareMoment(s,to,status,series?.slides[0]?.text??story,asset,rights,series);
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
export async function readStory(profile:Profile,to:Pair,asset:Asset,mine:boolean,signal:AbortSignal){
  const guard=async()=>{
    signal.throwIfAborted();
    const m=(await account.deviceSpace(profile)).moments[momentKey(to,mine)];
    if(!m||!assets(m).some(x=>x.id===asset.id&&x.kind===asset.kind)||m.issued+86400000<=Date.now()||
       asset.kind==="circle"&&profile!=="fast")throw Error();
  };
  await guard();
  const link=fileTransfer(profile,to.contact,to.device,signal,"dm-story");
  const find=async(action:"inbox"|"outbox"|"list")=>(await link.list(action,true)).find(o=>o.id===asset.id&&o.kind===asset.kind);
  const row=mine?await find("outbox"):await find("inbox")??await find("list");
  if(!row)throw Error();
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
  async function publish(){
    const snapshot=await account.deviceSpace(profile);
    guard();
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
  await publish();
  const rows=await link.list("list",true);
  let changed=false;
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
