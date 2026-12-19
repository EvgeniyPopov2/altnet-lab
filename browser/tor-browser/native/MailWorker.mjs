import {digest} from "../../../ui/altnet-ui/src/core/identity/accountCrypto.ts";
// Процесс получает только отдельные ключи пары. Аккаунт, пароль, доступ
// к SQLite и право сформировать подписанную оценку остаются у родителя.
async function lines(proc,limit,consume){
  let pending="",part;
  while((part=await proc.stdout.readString())){
    pending+=part;
    let at;
    while((at=pending.indexOf("\n"))>=0){
      if(at>limit)throw Error();
      const event=JSON.parse(pending.slice(0,at));
      pending=pending.slice(at+1);
      await consume(event);
    }
    if(pending.length>limit)throw Error();
  }
  if(pending)throw Error();
}
export async function makeEndpoint({spawn,after,cancel}){
  const proc=await spawn("create");
  const timer=after(()=>proc.kill(0),35000);
  try{
    await proc.stdin.close();
    let result;
    await lines(proc,4096,event=>{if(result)throw Error();result=event;});
    if((await proc.wait()).exitCode!==0||!result)throw Error();
    return result;
  }finally{cancel(timer);await proc.kill();await proc.wait();}
}
// Только длительности и счётчики. Диагностика не участвует в проверке документа.
function deliveryTiming(value){
  if(!value||typeof value!=="object"||Array.isArray(value))return;
  const keys=["attempts","refreshes","spares","renewals","renewalWins","routeMs","secureMs","receiptMs"];
  if(!keys.every(k=>Number.isSafeInteger(value[k])&&value[k]>=0&&value[k]<=2147483647))return;
  if(!value.attempts||value.spares>value.refreshes||value.renewals>value.spares||
     value.renewalWins>value.renewals||value.refreshes>value.attempts*2)return;
  return Object.fromEntries(keys.map(k=>[k,value[k]]));
}
function displayPeers(snapshot){
  const {routes}=snapshot;
  return snapshot.peers.filter(p=>p.local||p.own).map(p=>({
    issuer:p.issuer,device:p.device,expires:routes.find(r=>snapshot.peers[r.index]===p)?.expires??p.local?.expires??0,
    ...(p.own?{own:true,review:0,lastSeen:0}:{}),
    ...(p.cards?{cards:true}:{}),
    ...(p.cards&&p.letters?.length&&routes.some(r=>snapshot.peers[r.index]===p&&r.host)?
      {letters:p.letters.map(l=>l.token)}:{}),
    state:p.own?(routes.some(r=>snapshot.peers[r.index]===p)?"connecting":"invalid"):routes.some(r=>snapshot.peers[r.index]===p&&r.host)?"paired":
      routes.some(r=>snapshot.peers[r.index]===p&&r.meet)?"linking":
      !p.remote&&!p.meeting&&p.local.expires>Math.floor(Date.now()/1000)?"offer":"invalid",
    jobs:p.jobs.map(job=>{
      const {kind,id,hash}=job;
      const saved=job.saved && snapshot.receipts.has(job);
      return {kind,id,hash,saved,outdated:!saved &&
        !routes.find(r=>snapshot.peers[r.index]===p)?.jobs.some(j=>j.hash===hash)};
    }),
  }));
}
function sameDestinations(old,fresh){
  if(old.replicaScope!==fresh.replicaScope)return false;
  const identity=r=>JSON.stringify([r.index,r.host,r.auth,r.cert,r.expires,r.local,r.showcase]);
  return old.routes.length===fresh.routes.length && old.routes.every((r,i)=>{
    const next=fresh.routes[i],a=old.peers[r.index],b=fresh.peers[next.index];
    if(!a||!b||a.issuer!==b.issuer||a.device!==b.device||r.index!==next.index||
       !(r.expires>Math.floor(Date.now()/1000)))return false;
    if(r.deviceSync){
      // Минутное окно нужно только в начале встречи. Не запускаем новую
      // встречу и не продлеваем срок уже открытого канала.
      return a.own===true && b.own===true && next.deviceSync===true &&
        !r.host && !next.host && !r.jobs.length && !next.jobs.length &&
        next.expires>=r.expires && typeof r.meet?.listen==="boolean" &&
        next.meet?.listen===r.meet.listen && ["key","auth","server","client"].every(k=>
          typeof r.meet[k]==="string" && r.meet[k] && r.meet[k]===next.meet[k]);
    }
    return r.host && !a.own && !b.own && !r.meet && !next.meet && !next.deviceSync && identity(r)===identity(next);
  });
}
export function runMailbox(box,{spawn,after,cancel,guard,changed,copiesChanged,failedRollback,saveMirror}){
  let closed=false,timer,proc,running,delay=3000,phase="starting",transport=null,peers=[];
  let syncing;
  let held=false,processing=false,snapshot,closing,holdTimer,resumeIdle;
  const valid=()=>{if(closed||held)throw Error();guard();};
  let request=0,mirroring=false,repairEpoch=0;
  const transfers={placedBytes:0,repairBytes:0,repaired:0};
  const queuedCopies=new Map();
  let activeCopy;
  const countTransfer=key=>{transfers[key]=(transfers[key]??0)+1;};
  let voicePriority=false;
  function setVoicePriority(active){
    if(voicePriority===active)return;
    voicePriority=active;
    if(!active)Promise.resolve().then(nextCopy);
    const child=proc;
    if(child&&!closed)void child.stdin.write(JSON.stringify({voicePriority})+"\n").catch(()=>{});
  }
  let demand;
  const waitingForOffers=new Set(),cooldown=new Map();
  let nextInventoryRefresh=0;
  function wakeLookups(){
    for(const resume of waitingForOffers)resume();
  }
  function waitForOffers(ms=500){
    return new Promise(resolve=>{
      const resume=()=>{
        if(!waitingForOffers.delete(resume))return;
        cancel(timer);
        resolve();
      };
      const timer=after(resume,ms);
      waitingForOffers.add(resume);
    });
  }
  const pairSize=bytes=>68+2*Math.ceil(bytes/4);
  function cancelRepair(){
    repairEpoch++;
    for(const offer of offers.values())if(offer)delete offer.repair;
  }
  const sources=new Map(),offers=new Map(),reads=new Map();
  const activeVolumes=new Set();
  // Разрешения храним в памяти одного сеанса, без записи связей между контактами.
  const standby=new Map();
  const reserveLifetime=24*60*60*1000;
  function clearCatalog(){
    standby.clear();
    queuedCopies.clear();
    recentReads.clear();
    rates.clear();
    warm=undefined;
    search=undefined;
    demand=undefined;
    cooldown.clear();
    wakeLookups();
    sources.clear();
    offers.clear();
    activeVolumes.clear();
    for(const job of reads.values())job.finish(false);
  }
  const retryRead=Symbol("retryRead");
  const yieldEmpty=Symbol("yieldEmpty");
  function sitePart(event){
    const job=reads.get(event.lookup);
    if(!job)return; // ответ после отмены
    const {size,chunk}=event;
    try{
      job.check();
      if(job.index!==event.index)throw Error();
      if(event.standby===true){
        if(job.assignment || job.replica || !job.mirror || job.bytes || "end" in event || "chunk" in event)throw Error();
        job.finish(true,true);
        return;
      }
      if("end" in event){
        if(job.assignment && event.end===true){
          if(![0,1,2].includes(event.group))throw Error();
          const packed=event.packed;
          if(packed!==undefined&&(typeof packed!=="string"||!/^[a-f0-9]{64}$/.test(packed)))throw Error();
          if(job.offset!==(packed?pairSize(job.mirror):job.mirror))throw Error();
          job.assignment.group=event.group;
          job.assignment.packed=packed;
        }else if("group" in event)throw Error();
        if(job.repair && event.end===true){
          if(event.repairBytes!==2*job.repair.bytes || pairSize(job.offset)!==job.repair.bytes)throw Error();
          job.repair.received=event.repairBytes;
        }
        if(event.end===false && event.retryable===true && (!job.bytes || job.attachment?.part!==undefined) && !job.mirror && !job.repair &&
           !("chunk" in event) && !("size" in event)){
          job.finish(false,false,retryRead);
          return;
        }
        const complete=event.end===true && !!job.bytes && job.bytes.length===job.offset;
        if(complete && !job.mirror && !job.repair){
          const media=Array.isArray(job.select);
          if(job.select){
            const key=media?"attachmentBytes":"pageBytes";
            transfers[key]=(transfers[key]??0)+job.offset;
          }
          if(event.reused===true){
            const key=media?"attachmentReused":"reused";
            transfers[key]=(transfers[key]??0)+1;
          }
        }
        job.finish(complete);
        return;
      }
      if(!Number.isSafeInteger(size) || size<=0 || size>72*1024*1024 || (job.attachment && size>(192*1024+16)*(job.attachment.span??1)) ||
         (job.partsOnly && size>524544+262208*job.select.length) ||
         (job.mirror!==undefined && size!==job.mirror && !(job.assignment&&size===pairSize(job.mirror))) ||
         (job.repair && pairSize(size)!==job.repair.bytes) ||
         typeof chunk!=="string" || chunk.length>43691 || !/^[\w-]+$/.test(chunk))throw Error();
      job.bytes??=new Uint8Array(size);
      if(job.bytes.length!==size)throw Error();
      const part=new Uint8Array(ChromeUtils.base64URLDecode(chunk,{padding:"reject"}));
      if(!part.length||part.length>32768)throw Error();
      job.bytes.set(part,job.offset);
      job.offset+=part.length;
      job.progress?.(job.offset);
    }catch{job.abort();}
  }
  // Одна заявка на контакт. Очередь не хранит данные сайта и очищается
  // при смене сеанса. Разрешение проверяется повторно перед чтением.
  function nextCopy(){
    if(closed || held || voicePriority || reads.size || mirroring || !proc)return;
    for(const [index,pending] of queuedCopies){
      queuedCopies.delete(index);
      if(pending.child===proc && pending.until>Date.now())
        void mirrorSite(pending.event,proc).catch(()=>{});
      if(mirroring)return;
    }
  }
  async function persistCopy(cid,car,check,...options){
    const delays=[1500,6000];
    for(let i=0;;i++){
      check();
      try{
        await saveMirror(cid,car,check,...options);
        check();
        copiesChanged?.();
        return;
      }catch(error){
        if(!error?.retryMirror || i>=delays.length || !car.byteLength)throw error;
        check();
        countTransfer("copyRetries");
        await new Promise(resolve=>after(resolve,delays[i]));
      }
    }
  }
  // Фоновая передача занимает не более одного из двух слотов. Она
  // привязана к карточке автора или к свежему подтверждению посредника.
  async function mirrorSite(event,child){
    const {index,cid,bytes}=event;
    if(!saveMirror || !snapshot?.replicaScope ||
       !Number.isSafeInteger(bytes) || bytes<=0 || bytes>72*1024*1024 ||
       typeof cid!=="string" || !/^b[a-z2-7]{58}$/.test(cid))return;
    const route=snapshot.routes.find(r=>r.index===index && r.showcase);
    const via=event.via===true,permit=offers.get(index)?.permit;
    if(via && (event.striped || permit?.cid!==cid || permit.bytes!==bytes))return;
    const check=()=>{
      valid();
      if(child!==proc || !route || phase!=="listening" || route.expires<=Date.now()/1000 ||
         (via?(!sources.has(index) || offers.get(index)?.permit!==permit || offers.get(index).until<=Date.now()):
              !sources.get(index)?.includes(cid)))throw Error();
    };
    check();
    if(mirroring || reads.size || voicePriority){
      if(activeCopy?.cid!==cid || activeCopy.index!==index)
        queuedCopies.set(index,{event,child,until:Date.now()+90000});
      return;
    }
    activeCopy=event;
    mirroring=true;
    let stage="copyReadErrors";
    try{
      const assignment=event.striped===true?{}:undefined;
      const car=await download(child,route,cid,check,Date.now()+(via?180000:110000),via,bytes,assignment,undefined,undefined,via);
      check();
      if(car===null){
        standby.set(index,{cid,bytes,issued:Date.now()});
        return;
      }
      // При компактной передаче подпись точных байтов проверил транспорт.
      // Декодер сайта получает исключительно восстановленный, проверенный CAR.
      stage="copyVerifyErrors";
      if(!assignment?.packed)await box.verifyMirror(car,cid);
      check();
      stage="copyWriteErrors";
      const received=car.byteLength;
      if(via){
        await persistCopy(cid,car,check,undefined,undefined,false,true);
        transfers.viaBytes=(transfers.viaBytes??0)+received;
      }else{
        await persistCopy(cid,car,check,assignment?.group,assignment?.packed);
        transfers.placedBytes+=received;
        // Квитанция идёт только по сохранённому каналу автора. При потере
        // канала обычный опрос всё равно обнаружит проверенную запись.
        if(child===proc)void child.stdin.write(JSON.stringify({copyStored:index,cid})+"\n").catch(()=>{});
      }
    }catch{
      countTransfer(stage);
    }finally{
      activeCopy=undefined;
      mirroring=false;
      nextCopy();
    }
  }
  function pruneStandby(){
    for(const [index,permit] of standby){
      const age=Date.now()-permit.issued;
      if(age<0 || age>=reserveLifetime || !sources.get(index)?.includes(permit.cid))
        standby.delete(index);
    }
  }
  async function repairPair(child){
    const state=snapshot,epoch=repairEpoch;
    const fresh=r=>r.showcase && sources.has(r.index) && r.expires>Date.now()/1000 &&
      offers.get(r.index)?.until>Date.now();
    for(const lead of state.routes){
      if(!fresh(lead))continue;
      const hint=offers.get(lead.index).repair;
      if(!hint)continue;
      const {cid,group,bytes}=hint;
      if(typeof cid!=="string" || !/^b[a-z2-7]{58}$/.test(cid) || ![0,1,2].includes(group) ||
         !Number.isSafeInteger(bytes)||bytes<=68||bytes>pairSize(72*1024*1024)||bytes%2)continue;
      const available=[0,1,2].filter(g=>g!==group);
      const live=new Map();
      for(const r of state.routes){
        if(!fresh(r))continue;
        const offer=offers.get(r.index);
        const g=await stripeGroup(offer,cid);
        if(offers.get(r.index)!==offer || state!==snapshot || epoch!==repairEpoch)return;
        if(g===group){live.clear();break;}
        if(g!==undefined && (r===lead || !live.has(g)))live.set(g,r);
      }
      const other=live.get(available[1]);
      if(live.get(available[0])!==lead || !other ||
         state.peers[lead.index].issuer===state.peers[other.index].issuer)continue;
      const check=()=>{
        valid();
        const active=offers.get(lead.index)?.repair;
        if(proc!==child || state!==snapshot || epoch!==repairEpoch || phase!=="listening" ||
           !fresh(lead)||!fresh(other)||active?.cid!==cid||active.group!==group||active.bytes!==bytes)throw Error();
      };
      if(mirroring || reads.size)return;
      check();
      mirroring=true;
      try{
        const repair={cid,group,bytes};
        const parts=[[lead.index,available[0]],[other.index,available[1]]];
        const car=await download(child,lead,cid,check,Date.now()+110000,true,undefined,undefined,parts,repair);
        check();
        await box.verifyMirror(car,cid);
        check();
        await persistCopy(cid,car,check,group,undefined,true);
        transfers.repairBytes+=repair.received;
        transfers.repaired++;
        delete offers.get(lead.index)?.repair;
      }finally{mirroring=false;nextCopy();}
      return;
    }
  }
  async function repair(child){
    pruneStandby();
    if(mirroring || reads.size || !saveMirror || phase!=="listening")return;
    if(snapshot?.replicaScope && [...offers.values()].some(o=>o?.repair))await repairPair(child);
    if(!standby.size || mirroring || reads.size || child!==proc)return;
    const state=snapshot;
    for(const [author,permit] of standby){
      const {cid,bytes,issued}=permit;
      if(Date.now()-issued<180000)continue;
      const owner=state.routes.find(r=>r.index===author);
      const holders=new Map();
      for(const r of state.routes){
        const index=r.index,offer=offers.get(index);
        if(!r.showcase || state.peers[index].issuer===state.peers[author].issuer ||
           !sources.has(index) || !offer?.tags || offer.until<=Date.now() || r.expires<=Date.now()/1000)continue;
        const tag=await digest("altnet-replica-v1:"+offer.salt+":"+cid);
        if(offers.get(index)!==offer || state!==snapshot)return;
        if(offer.tags.has(tag))holders.set(state.peers[index].issuer,{r,offer});
      }
      if(holders.size!==1 || mirroring || reads.size)continue;
      const {r,offer}=holders.values().next().value;
      const check=()=>{
        valid();
        const now=Date.now();
        if(child!==proc || state!==snapshot || phase!=="listening" || standby.get(author)!==permit ||
           !sources.get(author)?.includes(cid) || owner.expires<=now/1000 || now-issued<180000 ||
           now-issued>=reserveLifetime || !sources.has(r.index) ||
           offers.get(r.index)!==offer || now>=offer.until)throw Error();
      };
      check();
      mirroring=true;
      try{
        const car=await download(child,r,cid,check,Date.now()+110000,true,bytes);
        check();
        await box.verifyMirror(car,cid);
        check();
        await persistCopy(cid,car,check);
        standby.delete(author);
      }finally{mirroring=false;nextCopy();}
      return;
    }
  }
  async function stripeGroup(offer,cid){
    for(const group of [0,1,2]){
      if(offer.tags.has(await digest("altnet-stripe-v1:"+group+":"+offer.salt+":"+cid)))return group;
    }
  }
  // Владельца учитываем один раз даже при нескольких устройствах. Чтобы
  // сорвать сборку, достаточно убрать все полные копии и оставить одну
  // группу полос. Перебираем три варианта, не перебирая подмножества пиров.
  async function copyHealth(cid,publication=true){
    valid();
    const current=snapshot;
    if(!current?.routes.some(r=>r.showcase && (!publication || r.showcase.items.includes(cid))))return null;
    const rows=[];
    for(const {index,expires,showcase} of current.routes){
      const offer=offers.get(index);
      if(!showcase || !sources.has(index) || !offer?.tags || offer.until<=Date.now())continue;
      const full=offer.tags.has(await digest("altnet-replica-v1:"+offer.salt+":"+cid));
      const group=full?undefined:await stripeGroup(offer,cid);
      valid();
      if(current!==snapshot)return null;
      if(full || group!==undefined)rows.push({index,expires,offer,full,group});
    }
    const now=Date.now();
    const live=rows.filter(r=>sources.has(r.index) && offers.get(r.index)===r.offer &&
      r.expires*1000>now && r.offer.until>now);
    const count=entries=>new Set(entries.map(r=>current.peers[r.index].issuer)).size;
    const losses=entries=>Math.min(...[0,1,2].map(g=>count(entries.filter(r=>r.full || r.group!==g))));
    const stable=live.filter(r=>!r.offer.relief);
    const groups=[0,1,2].map(g=>count(live.filter(r=>r.group===g)));
    return {
      owners:count(live),full:count(live.filter(r=>r.full)),groups,
      ...(publication && demand?.cid===cid && demand.until>now?{target:3}:{}),
      ...(publication && live.some(r=>r.full && r.offer.indirect===cid)?{indirect:true}:{}),
      available:losses(live)>0,tolerated:Math.max(0,losses(live)-1),
      stable:losses(stable)>0,stableFull:count(stable.filter(r=>r.full)),
      stableGroups:[0,1,2].filter(g=>stable.some(r=>r.group===g)).length,
      relief:count(live.filter(r=>r.offer.relief)),
      validUntil:live.length?Math.min(...live.map(r=>Math.min(r.expires*1000,r.offer.until))):null
    };
  }
  // Запоминаем только скорость на этом канале. Время включает ожидание
  // первого байта, но не распаковку, сверку хешей и отрисовку.
  const rates=new Map();
  function rate(index){
    const row=rates.get(index);
    const age=Date.now()-row?.at;
    return age>=0 && age<90000 ? row.speed : 0;
  }
  function measured(index,bytes,ms){
    if(bytes<65536 || !(ms>0 && ms<120000))return;
    const value=bytes*1000/(1024*Math.max(ms,10)),old=rate(index);
    rates.set(index,{speed:old?0.6*value+0.4*old:value,at:Date.now()});
    countTransfer("speedSamples");
  }
  function selectedRate(fast,slow){
    countTransfer("speedChoices");
    transfers.chosenKiBps=Math.round(fast);
    transfers.alternativeKiBps=Math.round(slow);
  }
  // Для сравнения используем только нужные читателю блоки. Пробуем
  // соседний канал после свежего ответа, без дублирования запроса.
  async function blockKeeper(order,initial,cid,scope,matches,tried){
    const first=initial.index,owner=snapshot.peers[first]?.issuer;
    const speed=rate(first);
    const busy=Array.from(reads.values()).some(job=>job.index===first);
    if(!owner || (!speed && !busy) || !usable(initial,offers.get(first),Date.now()))return;
    let best,trial;
    for(const r of order){
      const index=r.index,offer=offers.get(index),other=snapshot.peers[index]?.issuer;
      if(!other || other===owner || tried.has("copy"+index) || !usable(r,offer,Date.now()))continue;
      // Не оценивать молчащий контакт из старого списка после нового опроса.
      if(search?.indexes.includes(index) && offer.sequence<=search.after)continue;
      const value=rate(index);
      if(!value && (offer.readyUntil+12000<=Date.now() ||
         Array.from(reads.values()).some(job=>job.index===index)))continue;
      if(!matches.has(offer)){
        const tag=await digest("altnet-replica-v1:"+offer.salt+":"+cid);
        valid();scope();
        matches.set(offer,offer.tags.has(tag));
      }
      if(offers.get(index)!==offer || !matches.get(offer))continue;
      if(value && (!best || value>best.value))best={r,value};
      if(!value && !trial)trial=r;
    }
    if(trial && (!best || busy))return {r:trial};
    if(!speed || !best)return;
    if(best.value>speed*1.25)return {r:best.r,fast:best.value,slow:speed};
    if(speed>best.value*1.25)return {r:initial,fast:speed,slow:best.value};
  }
  const recentReads=new Map();
  let warm;
  let turn=0;
  // Только разные подтверждённые владельцы, которые уже объявили этот CID.
  // В канал не попадают адреса других хранителей или идентификатор зрителя.
  async function nextHolder(cid,owners,used,check){
    const routes=[...(snapshot?.routes??[])].sort((a,b)=>rate(b.index)-rate(a.index));
    for(const r of routes){
      check();
      const offer=offers.get(r.index),owner=snapshot.peers[r.index]?.issuer;
      const eligible=()=>owner && owners.size<4 && !owners.has(owner) && !used.has(r.index) &&
        snapshot.peers[r.index]?.issuer===owner && offer?.selective && offers.get(r.index)===offer &&
        usable(r,offer,Date.now());
      if(!eligible())continue;
      const tag=await digest("altnet-replica-v1:"+offer.salt+":"+cid);
      check();
      // Два освободившихся канала могут одновременно искать замену.
      if(!eligible() || !offer.tags.has(tag))continue;
      owners.add(owner);
      used.add(r.index);
      return {r,owner,offer,cid,partsOnly:true};
    }
  }

  // Ключ — документ нативной вкладки. Не храним CID, адрес или список
  // контактов и не создаём таймеров, продолжающих работу после закрытия.
  const playing=new WeakMap();
  function findPlaybackPeer(child,first,now){
    if(!snapshot?.replicaScope || now<nextInventoryRefresh || phase!=="listening" ||
       voicePriority || child!==proc || reads.size || offers.get(first.r.index)!==first.offer ||
       !usable(first.r,first.offer,now))return;
    // Если один хранитель уже найден, обычный поиск больше не запрашивает
    // списки. При первом чтении фильма будим опрос ещё одного владельца.
    // Данные ему можно запросить только после проверки новой метки тома.
    const other=snapshot.routes.find(r=>{
      const issuer=snapshot.peers[r.index]?.issuer,offer=offers.get(r.index);
      return issuer && issuer!==first.owner && r.host && r.showcase && sources.has(r.index) &&
        r.expires>now/1000 && !(cooldown.get(r.index)>now) && !offer?.relief &&
        (!offer || (offer.selective && offer.readyUntil<=now));
    });
    if(!other)return;
    nextInventoryRefresh=now+30000;
    countTransfer("inventoryRequests");
    countTransfer("playbackPolls");
    // Успех опроса не является условием выдачи уже доступной части.
    void child.stdin.write(JSON.stringify({refreshOffers:[other.index]})+"\n").catch(()=>{});
  }

  async function lookupVolume(cid,scope,select,verifyPart,options={}){
    valid();scope();
    if(!Array.isArray(select)||!select.length||select.length>64||new Set(select).size!==select.length||
       !/^b[a-z2-7]{58}$/.test(cid)||voicePriority)throw Error();
    const child=proc;
    const doc=options.playback;
    let play=doc && playing.get(doc);
    const opening=doc && !play;
    if(opening){
      play={start:Date.now(),paired:false};
      playing.set(doc,play);
    }
    if(child && !reads.size && (select.length>=2 || opening)){
      const picks=[],owners=new Set(),used=new Set();
      const check=()=>{
        valid();scope();
        if(child!==proc || voicePriority)throw Error();
      };
      while(picks.length<2){
        const target=await nextHolder(cid,owners,used,check);
        if(!target)break;
        picks.push(target);
      }
      check();
      if(opening && picks.length===1)findPlaybackPeer(child,picks[0],Date.now());
      const a=rate(picks[0]?.r.index),b=rate(picks[1]?.r.index);
      if(!reads.size && select.length>=2 && ((picks.length===2 && !(b && a>=2*b && select.length===2)) ||
         (picks.length===1 && select.length>=8))){
        return parallelParts(child,picks,owners,used,cid,scope,select,verifyPart,play);
      }
    }
    const data=await lookup(cid,scope,options.whole?undefined:select,!!options.opening,!!options.refresh,verifyPart);
    valid();scope();
    return [data];
  }

  async function parallelParts(child,picks,owners,used,cid,scope,select,verifyPart,play){
    const queue=select.slice(),results=[],completed=new Map(),verified=new Set(),failed=new Set();
    const deadline=Date.now()+105000,initial=new Set(picks.map(p=>p.r.index));
    let requested=0,reassigned=0,retained=0,discardedBytes=0,grace;
    const session=()=>{
      scope();valid();
      if(child!==proc || phase!=="listening" || voicePriority || Date.now()>=deadline)throw Error();
    };
    async function receive(i){
      while(queue.length){
        session();
        const target=picks[i],{r}=target;
        const check=()=>{
          session();
          if(snapshot.peers[r.index]?.issuer!==target.owner || !target.offer.selective ||
             offers.get(r.index)!==target.offer || !usable(r,target.offer,Date.now()))throw Error();
        };
        const other=picks[1-i];
        const ownRate=rate(r.index),otherRate=rate(other?.r.index);
        let count=select.length>=8?2:1;
        if(ownRate && otherRate && ownRate>=otherRate*1.25)count*=2;
        if(completed.has(r.index) && select.length>=16)count*=2;
        if(!other || failed.has(other))count=8;
        if(!requested && other)count=Math.min(count,select.length-1);
        // Порция находится либо в очереди, либо у одного из хранителей.
        const ids=queue.splice(0,Math.min(8,count));
        if(ids.some(id=>verified.has(id)))throw Error();
        target.received=0;
        try{
          check();
          if(reads.size>=2)throw Error();
          recentReads.set(r.index,++turn);
          const started=Date.now();
          requested+=ids.length;
          const data=await download(child,r,cid,check,Math.min(deadline,started+45000),true,undefined,
            undefined,undefined,undefined,false,ids,target);
          check();
          const elapsed=Date.now()-started;
          await verifyPart(new Uint8Array(data),cid,ids,true);
          check();
          measured(r.index,data.byteLength,elapsed);
          results.push({first:select.indexOf(ids[0]),data});
          for(const id of ids)verified.add(id);
          completed.set(r.index,(completed.get(r.index)??0)+ids.length);
        }catch(error){
          session();
          failed.add(target);
          activeVolumes.delete(target);
          // Если клиент сам уступил ещё пустую порцию освободившемуся каналу,
          // это не отказ хранителя. Пробуем его снова на следующем диапазоне
          // после короткой паузы и всех обычных проверок объявления и профиля.
          const yielded=error===yieldEmpty && !target.received;
          cooldown.set(r.index,Date.now()+(yielded?6000:90000));
          if(yielded)countTransfer("deferredParts");
          queue.unshift(...ids);
          retained=Math.max(retained,verified.size);
          reassigned+=ids.length;
          discardedBytes+=target.received;
          const spare=await nextHolder(cid,owners,used,session);
          session();
          if(!spare || !queue.length)return;
          picks[i]=spare;
          activeVolumes.add(spare);
        }
      }
      // Переназначаем только молчащий запрос, когда второй канал уже свободен.
      const last=picks[1-i];
      if(last?.empty?.() && grace===undefined){
        const cancelEmpty=last.cancelIfEmpty;
        grace=after(()=>cancelEmpty?.(yieldEmpty),3000);
      }
    }
    for(const target of picks)activeVolumes.add(target);
    try{
      const settled=await Promise.allSettled(picks.map((_,i)=>receive(i)));
      session();
      if(settled.some(row=>row.status==="rejected"))throw Error();
      // Ошибка может вернуть порцию уже после завершения второго работника.
      for(let i=0;queue.length && i<picks.length;i++)if(!failed.has(picks[i]))await receive(i);
      session();
      if(queue.length || verified.size!==select.length)throw Error("Проверенных блоков недостаточно");
      if(completed.size>1){
        countTransfer("dualReads");
        if(play && !play.paired){
          play.paired=true;
          transfers.playbackFirstPairMs=Math.max(0,Date.now()-play.start);
        }
        transfers.parallelBlocks=(transfers.parallelBlocks??0)+select.length;
        transfers.lastSplit=[...completed.values()];
      }
      if(reassigned){
        transfers.reassignedBlocks=(transfers.reassignedBlocks??0)+reassigned;
        transfers.lastRecovery={blocks:verified.size,requested,reassigned,retained,discardedBytes,
          replacements:[...completed.keys()].filter(index=>!initial.has(index)).length};
      }
      return results.sort((a,b)=>a.first-b.first).map(row=>row.data);
    }finally{
      if(grace!==undefined)cancel(grace);
      for(const target of picks)activeVolumes.delete(target);
    }
  }
  // Запрашиваем только списки. Открывать две передачи сайта одновременно
  // нельзя даже для маленькой страницы: у старого клиента ответом будет весь CAR.
  let offerSequence=0,search;
  const usable=(r,offer,now)=>r.host && r.showcase && sources.has(r.index) &&
    r.expires>now/1000 && offer?.tags && offer.until>now &&
    !offer.relief && !(cooldown.get(r.index)>now);
  async function chooseKeeper(order,child,cid,scope,matches,deadline){
    const check=()=>{
      scope();valid();
      if(child!==proc || phase!=="listening" || voicePriority || Date.now()>=deadline)throw Error();
    };
    check();
    const seen=new Set(),picks=[];
    for(const r of order){
      const offer=offers.get(r.index);
      const owner=snapshot.peers[r.index]?.issuer;
      if(!owner || seen.has(owner) || !usable(r,offer,Date.now()))continue;
      if(!matches.has(offer)){
        const tag=await digest("altnet-replica-v1:"+offer.salt+":"+cid);
        check();
        matches.set(offer,offer.tags.has(tag));
      }
      if(offers.get(r.index)!==offer || !matches.get(offer))continue;
      // Свежий ответ уже подтверждает доступность. Не ждём второго.
      if(offer.readyUntil>Date.now())return r;
      picks.push(r);seen.add(owner);
      if(picks.length===2)break;
    }
    const now=Date.now();
    if(picks.length!==2 || reads.size || picks.some(r=>!usable(r,offers.get(r.index),now) ||
       !matches.get(offers.get(r.index))))return;
    if(now>=nextInventoryRefresh){
      const indexes=picks.map(r=>r.index);
      search={child,indexes,after:offerSequence,until:now+6000};
      nextInventoryRefresh=now+30000;
      transfers.keeperSearches=(transfers.keeperSearches??0)+1;
      await child.stdin.write(JSON.stringify({refreshOffers:indexes})+"\n");
    }
    // Одновременные открытия с теми же владельцами разделяют один опрос.
    const round=search;
    if(!round || child!==round.child || !picks.every(r=>round.indexes.includes(r.index)))return;
    while(true){
      check();
      const left=Math.min(round.until,deadline)-Date.now();
      if(left<=0)return;
      const live=picks.filter(r=>usable(r,offers.get(r.index),Date.now()));
      if(!live.length)return;
      let waiting=false;
      const version=offerSequence;
      for(const r of live.sort((a,b)=>offers.get(a.index).sequence-offers.get(b.index).sequence)){
        const offer=offers.get(r.index);
        if(!usable(r,offer,Date.now()))continue;
        if(offer.sequence<=round.after){waiting=true;continue;}
        if(!matches.has(offer)){
          const tag=await digest("altnet-replica-v1:"+offer.salt+":"+cid);
          check();
          matches.set(offer,offer.tags.has(tag));
        }
        if(offers.get(r.index)!==offer){waiting=true;continue;}
        if(matches.get(offer) && usable(r,offer,Date.now())){
          transfers.keeperMatches=(transfers.keeperMatches??0)+1;
          return r;
        }
      }
      // Второй ответ мог прийти, пока считалась метка первого.
      if(version!==offerSequence)continue;
      if(!waiting)return;
      await waitForOffers(Math.min(500,left));
    }
  }
  async function lookup(cid,scope,select,waitForPublication=false,refreshInventory=false,verifyPart){
    const blocks=Array.isArray(select);
    valid();scope();
    if(!/^b[a-z2-7]{58}$/.test(cid) || reads.size>=2)throw Error();
    const deadline=Date.now()+118000;
    const publicationDeadline=deadline-43000;
    const tried=new Set(),matches=new WeakMap(),stripes=new WeakMap();
    let pendingRetry,retried=false,inventoryRounds=0,compared=false;
    // Сверяем CID с объявлениями в памяти родителя. Ожидание отключённого
    // автора не мешает использовать готовую копию другого участника.
    while(Date.now()<deadline){
      valid();scope();
      if(phase==="policy" || phase==="idle" || reads.size>=2)break;
      const child=proc;
      let candidate,replica=false,waiting=!snapshot;
      const pairs=new Map();
      // Равномерная очередь среди доступных источников. Попросившие
      // подстраховку остаются доступны, если других копий нет.
      const order=[...(snapshot?.routes??[])];
      const now=Date.now();
      const cost=r=>cooldown.get(r.index)>now?2:offers.get(r.index)?.relief?1:0;
      const last=r=>recentReads.get(r.index)??0;
      const ready=r=>select && warm?.cid===cid && warm.until>now && warm.index===r.index ? 1 : 0;
      const known=r=>blocks && rate(r.index) ? 1 : 0;
      for(const r of order.sort((a,b)=>cost(a)-cost(b)||ready(b)-ready(a)||known(b)-known(a)||last(a)-last(b))){
        if(!r.showcase || r.expires<=Date.now()/1000)continue;
        const index=r.index,offer=offers.get(index);
        if(!sources.has(index)){
          if(r.knownItems?.includes(cid) || snapshot.replicaScope)waiting=true;
          continue;
        }
        if(offer?.tags && offer.until>Date.now() && !tried.has("copy"+index)){
          if(!matches.has(offer)){
            const tag=await digest("altnet-replica-v1:"+offer.salt+":"+cid);
            valid();scope();
            matches.set(offer,offer.tags.has(tag));
          }
          if(offers.get(index)!==offer){waiting=true;continue;}
          if(matches.get(offer)){
            if(!candidate || cost(candidate)>=cost(r)){candidate=r;replica=true;}
            break;
          }
          if(!stripes.has(offer))stripes.set(offer,await stripeGroup(offer,cid));
          valid();scope();
          const group=stripes.get(offer);
          if(offers.get(index)!==offer){waiting=true;continue;}
          if(group!==undefined && !pairs.has(group))pairs.set(group,r);
        }
        if(!candidate && sources.get(index)?.includes(cid) && !tried.has("site"+index))candidate=r;
        if(snapshot?.replicaScope && !offers.has(index))waiting=true;
      }
      // Одна удалённая пара может дополнить собственные части. Передаём
      // только адреса из подтверждённых в этом сеансе карточек с меткой CID.
      if(!replica && pairs.size && child && child===proc && reads.size<2){
        const parts=Array.from(pairs,([group,r])=>[r.index,group]);
        const key="parts"+JSON.stringify(parts);
        if(!tried.has(key)){
          tried.add(key);
          const check=()=>{
            scope();
            for(const r of pairs.values()){
              if(!sources.has(r.index)||r.expires<=Date.now()/1000||!(offers.get(r.index)?.until>Date.now()))throw Error();
            }
          };
          try{
            for(const {index} of Array.from(pairs.values()).slice(0,2))recentReads.set(index,++turn);
            const car=await download(child,pairs.values().next().value,cid,check,deadline,true,undefined,undefined,parts);
            check();valid();
            await box.verifyMirror(car,cid);
            check();valid();
            return car;
          }catch{ /* Если частей не хватило, проверяем автора и новые объявления. */ }
        }
      }
      if(!candidate){
        // Сначала пробуем другие источники. Один повтор на всё открытие,
        // в том же сеансе и только после новой проверки объявления CID.
        if(pendingRetry && Date.now()<=deadline-18000){
          const retry=pendingRetry;
          pendingRetry=null;
          retried=true;
          await new Promise(resolve=>after(resolve,750));
          if(proc!==retry.child)throw Error();
          tried.delete(retry.key);
          continue;
        }
        // Участник может получить ссылку до того, как обновится уже известный
        // список копий. Ждём обычного объявления, не передавая CID другим пирам.
        // После попытки чтения действуют только прежние правила повтора и отзыва.
        const fresh=waitForPublication && snapshot?.replicaScope && !tried.size &&
          Date.now()<publicationDeadline && order.some(r=>r.showcase && r.expires>Date.now()/1000);
        if((!waiting && !fresh) || Date.now()>deadline-18000)break;
        // Если объявление так и не пришло, разрешён один повтор через 30 с.
        // В команду не попадают ни CID, ни название, ни выбор профиля.
        if(fresh && refreshInventory && inventoryRounds<2 && child && child===proc &&
           phase==="listening" && Date.now()>=nextInventoryRefresh){
          // До первой карточки можно разбудить уже разрешённый опрос пары.
          // Подтверждённая карточка по-прежнему обязательна для передачи CID.
          const indexes=order.filter(r=>r.showcase && r.host && r.expires>Date.now()/1000)
            .sort((a,b)=>Number(sources.has(b.index))-Number(sources.has(a.index)))
            .slice(0,2).map(r=>r.index);
          if(indexes.length){
            valid();scope();
            inventoryRounds++;
            nextInventoryRefresh=Date.now()+30000;
            transfers.inventoryRequests=(transfers.inventoryRequests??0)+1;
            await child.stdin.write(JSON.stringify({refreshOffers:indexes})+"\n");
          }
        }
        await waitForOffers();
        continue;
      }
      if(!child || child!==proc || reads.size>=2)break;
      if(!compared && replica && select==="start" && waitForPublication && refreshInventory &&
         snapshot?.replicaScope && order.length>1 && !tried.size && !voicePriority &&
         !reads.size && Date.now()<publicationDeadline && !ready(candidate)){
        compared=true;
        const chosen=await chooseKeeper(order,child,cid,scope,matches,deadline);
        valid();scope();
        if(child!==proc)throw Error();
        // При таймауте или отзыве возвращаемся к полному актуальному списку.
        if(!chosen || reads.size>=2 || !usable(chosen,offers.get(chosen.index),Date.now()) ||
           !matches.get(offers.get(chosen.index)))continue;
        candidate=chosen;
      }
      let choice;
      if(replica && blocks && !voicePriority && !tried.size){
        choice=await blockKeeper(order,candidate,cid,scope,matches,tried);
        valid();scope();
        if(child!==proc || reads.size>=2)throw Error();
        if(choice){
          if(!usable(choice.r,offers.get(choice.r.index),Date.now()))continue;
          candidate=choice.r;
        }
      }
      const {index,expires}=candidate;
      const key=(replica?"copy":"site")+index;
      tried.add(key);
      if(expires<=Date.now()/1000 || !(replica?sources.has(index)&&offers.get(index)?.until>Date.now()&&
          matches.get(offers.get(index)):sources.get(index)?.includes(cid)))continue;
      try{
        recentReads.set(index,++turn);
        // A silent source must not consume the entire opening deadline. Only
        // switch if another authenticated peer really advertises this CID.
        const first=(select==="start" || (blocks && replica)) && tried.size===1 && order.length>1 ? {} : null;
        let timer;
        if(first)timer=after(async()=>{
          try{
            for(const r of order){
              scope();valid();
              if(child!==proc || !first.empty?.())return;
              const i=r.index,offer=offers.get(i);
              if(i===index || !r.showcase || !sources.has(i) || cost(r) || r.expires<=Date.now()/1000)continue;
              const matching=offer?.tags && offer.until>Date.now() &&
                offer.tags.has(await digest("altnet-replica-v1:"+offer.salt+":"+cid));
              scope();valid();
              if(child!==proc || !sources.has(i) || r.expires<=Date.now()/1000)continue;
              if(sources.get(i)?.includes(cid) || (matching && offers.get(i)===offer && offer.until>Date.now())){
                first.cancelIfEmpty?.(retryRead);
                return;
              }
            }
          }catch{ /* the normal lease and timeout checks stay in force */ }
        },6000);
        // Смена соли не должна отменять чтение, отзыв именно этого CID должен.
        const page=replica && (select==="start" || blocks) ? {r:candidate,offer:offers.get(index),cid} : null;
        if(page){
          activeVolumes.add(page);
          if(!blocks)countTransfer("keeperPageRequests");
        }
        const checkPage=()=>{
          scope();
          if(page && (offers.get(index)!==page.offer || page.offer.until<=Date.now()))throw Error();
        };
        const started=Date.now();
        let car;
        try{
          car=await download(child,candidate,cid,checkPage,deadline,replica,undefined,undefined,undefined,undefined,false,select,first);
          const elapsed=Date.now()-started;
          checkPage();valid();
          if(blocks){
            if(verifyPart)await verifyPart(new Uint8Array(car),cid,select);
            else await box.verifyAttachment(car,cid,select);
            checkPage();valid();
            if(replica){
              measured(index,car.byteLength,elapsed);
              if(choice?.fast)selectedRate(choice.fast,choice.slow);
            }
          }
        }finally{
          if(timer!==undefined)cancel(timer);
          if(page)activeVolumes.delete(page);
        }
        cooldown.delete(index);
        if(select)warm={index,cid,until:Date.now()+10000};
        return car;
      }catch(error){
        if(error===retryRead){
          cooldown.set(index,Date.now()+90000);
          if(!retried && !pendingRetry)pendingRetry={child,key};
        }
      }
    }
    throw Error("У проверенных контактов Tor нет доступной копии");
  }
  function download(child,{index,expires},cid,scope,deadline,replica,mirror,assignment,parts,repair,via=false,select,target){
    return new Promise((resolve,reject)=>{
      const lookup=++request;
      let watch,lastProgress;
      const job={index,offset:0,mirror,replica,assignment,repair,select,attachment:target?.attachment,partsOnly:target?.partsOnly,check(){
        valid();scope();
        if(proc!==child || Date.now()>=deadline || expires<=Date.now()/1000 ||
           (!target?.attachment && !(replica?sources.has(index)&&offers.get(index)?.tags:sources.get(index)?.includes(cid))))throw Error();
      },finish(ok,reserved=false,error){
        if(!reads.delete(lookup))return;
        if(queuedCopies.size)Promise.resolve().then(nextCopy);
        cancel(watch);
        if(ok)resolve(reserved?null:job.bytes.buffer);
        else {job.bytes?.fill(0);reject(error??Error());}
      },abort(reason){
        job.finish(false,false,reason);
        void child.stdin.write(JSON.stringify({lookup,cancel:true})+"\n").catch(()=>{});
      }};
      function checkScope(){
        try{
          job.check();
          if(lastProgress!==undefined && Date.now()-lastProgress>=10000)throw Error();
          watch=after(checkScope,500);
        }catch{job.abort();}
      }
      reads.set(lookup,job);
      if(target){
        const empty=()=>reads.get(lookup)===job && job.offset===0;
        target.empty=empty;
        target.cancelIfEmpty=reason=>{if(empty())job.abort(reason);};
        if(job.partsOnly)job.progress=size=>{
          target.received=size;
          lastProgress=Date.now();
        };
      }
      watch=after(checkScope,500);
      void child.stdin.write(JSON.stringify({lookup,index,cid,mirror,parts,repair,select,attachment:target?.attachment,...(target?.partsOnly?{partsOnly:true}:{}),...(via?{via:true}:{}),...(assignment?{striped:true}:{}),...(replica?{replica:true}:{})})+"\n").catch(()=>job.finish(false));
    });
  }
  const schedule=ms=>{
    if(!closed)timer=after(()=>{
      running=connect().catch(()=>{if(!closed)phase="retry";}).finally(()=>{
        if(!closed){
          schedule(delay);
          delay=Math.min(60000,delay*2);
        }
      });
    },ms);
  };
  async function connect(){
    transport=null;
    valid();
    snapshot=await box.routes(valid);
    valid();
    const routes=snapshot.routes;
    const sent=new Map(),confirmed=new Map();
    peers=displayPeers(snapshot);
    if(!routes.length){phase="idle";delay=60000;return;}
    phase="starting";
    // У всех разрешённых пар одна и та же публичная карточка владельца.
    let shared=false;
    const groups=new Map();
    const payload=JSON.stringify(routes.map(({knownItems,...r})=>{
      if(!r.showcase)return r;
      // Транспорту достаточно номера группы, идентификатор личности не нужен.
      const issuer=snapshot.peers[r.index].issuer;
      if(!groups.has(issuer))groups.set(issuer,groups.size);
      r.group=groups.get(issuer);
      if(shared)return {...r,showcase:true};
      shared=true;
      return {...r,showcase:{...r.showcase,scope:snapshot.replicaScope}};
    }))+"\n";
    if(payload.length>4*1024*1024)throw Error();
    const child=await spawn("serve");
    proc=child;
    delete transfers.resources;
    let sequence=0,announced=false,ended=false;
    try{
      valid();
      await child.stdin.write(payload);
      if(voicePriority)await child.stdin.write('{"voicePriority":true}\n');
      await lines(child,routes.some(r=>r.deviceSync||r.showcase)?4195328:65536,async event=>{
        // Пока владелец подтверждает правку, можно отложить только пустой
        // опрос своего устройства. Данные и квитанции не буферизуются.
        if(held && !closed && event.type==="device" && event.token===null && event.receipt===null &&
           routes.some(r=>r.deviceSync && r.index===event.index)){
          await new Promise(resolve=>{resumeIdle=resolve;});
          resumeIdle=undefined;
        }
        if(syncing)await syncing.catch(()=>{});
        processing=true;
        try{
          await consume(event);
        }finally{processing=false;}
      });
      async function consume(event){
        valid();
        if(event.type==="closed"){ended=true;transport=null;return;}
        if(event.type==="policy"){ended=true;transport=null;phase="policy";delay=10000;return;}
        if(ended)throw Error();
        if(event.type==="bridge"){
          if(phase!=="starting"||announced)throw Error();
          phase="bridge";return;
        }
        if(event.type==="listening"){
          const known=["obfs4","webtunnel","snowflake"].includes(event.transport);
          if(announced || (phase==="bridge")!==known || (!known&&event.transport!=null))throw Error();
          announced=true;
          transport=event.transport??null;
          phase="listening";delay=3000;return;
        }
        if(!announced)throw Error();
        if(event.type==="resources"){
          if(!snapshot.replicaScope || !event.data || typeof event.data!=="object")throw Error();
          transfers.resources=event.data;
          return;
        }
        if(event.type==="traffic"){
          for(const key of ["incoming","outgoing"]){
            const n=event[key];
            if(!Number.isSafeInteger(n)||n<0||n>2**32)throw Error();
            transfers[key+"Bytes"]=(transfers[key+"Bytes"]??0)+n;
          }
          return;
        }
        if(event.type==="site"){sitePart(event);return;}
        if(event.type==="demand"){
          if(!Number.isInteger(event.seconds) || event.seconds<0 || event.seconds>300 ||
             !routes.some(r=>r.showcase?.items.includes(event.cid)))throw Error();
          demand={cid:event.cid,until:Date.now()+event.seconds*1000};
          return;
        }
        if(event.type==="seed"){
          // Не блокировать чтение stdout, по нему же придут части сайта.
          void mirrorSite(event,child).catch(()=>{}); // Повтор при следующем опросе.
          return;
        }
        if(event.type==="replicas"){
          const {index,offer}=event;
          if(!sources.has(index) || !routes.some(r=>r.index===index&&r.showcase&&r.expires>Date.now()/1000))return;
          // Любой новый ответ автора отменяет прошлое разрешение. Продлить
          // его может только новый прямой ответ на запрос о размещении.
          standby.delete(index);
          const author=routes.some(r=>r.index===index&&r.showcase?.items?.length);
          if(offer===null){
            const held=offers.get(index);
            offers.set(index,null);rates.delete(index);wakeLookups();
            if(held&&author)copiesChanged?.();
            return;
          }
          if(("relief" in offer && offer.relief!==true) || typeof offer?.salt!=="string" || !/^[0-9a-f]{32}$/.test(offer.salt) ||
             !Array.isArray(offer.tags) || !offer.tags.length || offer.tags.length>256 ||
             !offer.tags.every(t=>typeof t==="string"&&/^[0-9a-f]{64}$/.test(t)))throw Error();
          // Соль меняется при каждом опросе. Сохраняем разрешение на идущую
          // загрузку только при повторной проверке того же CID и размера.
          const tags=new Set(offer.tags);
          let permit;
          if(event.recommendation){
            const {cid,bytes}=event.recommendation;
            if(typeof cid!=="string" || !/^b[a-z2-7]{58}$/.test(cid) ||
               !Number.isSafeInteger(bytes) || bytes<=0 || bytes>72*1024*1024)throw Error();
            const tag=await digest("altnet-replica-v1:"+offer.salt+":"+cid);
            valid();
            if(child!==proc || !sources.has(index))return;
            if(tags.has(tag)){
              const previous=offers.get(index);
              permit=previous?.until>Date.now() && previous.permit?.cid===cid && previous.permit.bytes===bytes
                ?previous.permit:{cid,bytes};
            }
          }
          const previous=offers.get(index);
          const next={salt:offer.salt,tags,permit,selective:event.selective===true,until:Date.now()+150000,repair:event.repair,
                      sequence:++offerSequence,readyUntil:Date.now()+3000,
                      relief:offer.relief===true,indirect:event.indirect};
          // Опрос меняет соль даже у неизменившейся копии. Продлеваем только
          // непрерывное разрешение от того же владельца на тот же том.
          if(previous?.until>Date.now() && !next.relief){
            const renewed=[];
            for(const target of activeVolumes){
              if(target.r.index!==index || target.offer!==previous)continue;
              const tag=await digest("altnet-replica-v1:"+next.salt+":"+target.cid);
              valid();
              if(child!==proc || !sources.has(index) || offers.get(index)!==previous)return;
              if(tags.has(tag))renewed.push(target);
            }
            if(previous.until>Date.now())for(const target of renewed)target.offer=next;
          }
          offers.set(index,next);
          if(event.committed===true)countTransfer("commitReceipts");
          if(author)copiesChanged?.();
          wakeLookups();
          void repair(child).catch(()=>{});
          return;
        }
        if(event.type==="showcase"){
          const route=routes.find(r=>r.index===event.index && r.host && r.showcase);
          if(!route || event.seq!==++sequence || route.expires<=Date.now()/1000)throw Error();
          let ok=false;
          try{
            const result=await box.apply(event,valid,failedRollback);
            valid();
            if(result.changed)changed(result.revoked===true);
            if(result.restart){clearCatalog();await child.stdin.write('{"stop":true}\n');return;}
            const issuer=snapshot.peers[route.index].issuer;
            for(const r of snapshot.routes)if(r.showcase && snapshot.peers[r.index].issuer===issuer){
              r.knownItems=result.cids;
              if(r.index===route.index || sources.has(r.index))sources.set(r.index,result.cids);
            }
            ok=true;
          }catch{sources.delete(route.index);offers.delete(route.index);}
          valid();
          await child.stdin.write(JSON.stringify({seq:sequence,ok,...(ok?{verified:sources.get(route.index)}:{})})+"\n");
          return;
        }
        if(event.type==="deviceProbe"){
          const route=routes.find(r=>r.index===event.index && r.deviceSync);
          if(!route?.meet?.startup || route.meet.listen!==true || route.expires<=Math.floor(Date.now()/1000))throw Error();
          const peer=peers.find(x=>x.own && x.device===snapshot.peers[route.index].device);
          if(!peer || ![1,2].includes(event.attempt) || event.attempt!==(peer.probes??0)+1)throw Error();
          peer.probes=event.attempt;
          return;
        }
        if(event.type==="device"){
          const {index,token,receipt}=event;
          const route=routes.find(r=>r.index===index && r.deviceSync);
          if(!route || event.seq!==++sequence || route.expires<=Math.floor(Date.now()/1000) ||
             (event.startup!==undefined && (typeof event.startup!=="boolean" ||
               (event.startup && !route.meet?.startup))) ||
             (token!==null && (typeof token!=="string"||token.length>4194304||!/^alt-device-sync-v2\.[\w.-]+$/.test(token))))throw Error();
          const peer=peers.find(x=>x.own && x.device===snapshot.peers[index].device);
          let answer={seq:sequence,ok:false};
          try{
            if(receipt!==null){
              const prior=sent.get(index);
              if(!prior || receipt!==prior.hash)throw Error();
              confirmed.set(index,prior.version);sent.delete(index);
            }
            const result=await box.device(index,token,confirmed.get(index)??null,valid,failedRollback);
            valid();
            if(result.changed)changed();
            if(result.rejected){
              peer.state="error";peer.review=1;
              await child.stdin.write(JSON.stringify({...answer,restart:true})+"\n");
              return;
            }
            const packet=result.packet;
            if(packet){
              const hash=await digest(packet);
              valid();
              sent.set(index,{hash,version:result.version});
            }
            peer.state=packet?"sending":"synced";
            if(event.startup!==undefined)peer.startup=event.startup;
            peer.review=result.review;
            peer.lastSeen=Math.floor(Date.now()/1000);
            answer={seq:sequence,ok:true,packet,restart:!!result.restart};
          }catch{peer.state="error";}
          valid();
          await child.stdin.write(JSON.stringify(answer)+"\n");
          return;
        }
        if(event.type==="active"){
          const route=routes.find(r=>r.index===event.index&&r.host);
          if(!route)throw Error();
          const p=snapshot.peers[route.index];
          const peer=peers.find(x=>x.issuer===p.issuer&&x.device===p.device);
          peer.expires=route.expires;
          peer.state="paired";
          return;
        }
        if(event.type==="retry"){
          const route=routes.find(r=>r.index===event.index&&r.host);
          const p=snapshot.peers[route?.index];
          const job=peers.find(x=>x.issuer===p?.issuer&&x.device===p.device)?.jobs.find(j=>j.hash===event.hash);
          if(!job || job.saved || !["route","secure","receipt","local"].includes(event.reason))throw Error();
          job.reason=event.reason;
          phase="retry";return;
        }
        const linking=event.type==="intro"||event.type==="introAck";
        if((!linking && !["incoming","saved"].includes(event.type))||event.seq!==++sequence||
           !routes.some(r=>!r.deviceSync && r.index===event.index && (linking?r.meet:r.host) && r.expires>Math.floor(Date.now()/1000)))throw Error();
        let ok=false,linked=false;
        try{
          const update=await box.apply(event,valid,failedRollback);
          valid();
          // Получение документа или квитанции по парному маршруту тоже
          // завершает встречу. Синхронизируем снимок только после записи.
          if(!linking){
            const route=routes.find(r=>r.index===event.index);
            if(route.meet?.listen===true)delete route.meet;
          }
          if(update?.letters){
            const p=snapshot.peers[event.index];
            const item=peers.find(x=>x.issuer===p.issuer&&x.device===p.device&&x.cards);
            if(item)item.letters=update.letters;
          }
          if(update===true)changed();
          linked=update==="linked";
          if(event.type==="saved"){
            const p=snapshot.peers[event.index];
            const item=peers.find(x=>p.issuer===x.issuer&&p.device===x.device)?.jobs.find(j=>j.hash===event.hash);
            if(item){
              item.saved=true;
              delete item.reason;
              item.timing=deliveryTiming(event.timing);
              if(event.reused===true)item.reused=true;
              if(event.refreshed===true)item.recovery={
                descriptor:event.descriptor===true,parallel:event.parallel===true,
                recovered:event.parallel===true && event.recovered===true,
              };
            }
          }
          ok=true;phase="listening";
        }catch{ /* Без фиксации нет подтверждения. */ }
        valid();
        const answer={seq:sequence,ok,linked};
        if(linked && event.type==="intro"){
          // Перечитать зафиксированную пару после CAS. Не затрагивать
          // остальные службы и не передавать временные ключи повторно.
          const fresh=await box.routes(valid);
          valid();
          const r=fresh.routes.find(x=>x.index===event.index&&x.host);
          const peer=snapshot.peers[event.index],next=fresh.peers[event.index];
          if(!r || r.jobs.length || peer.issuer!==next.issuer || peer.device!==next.device)throw Error();
          routes[routes.findIndex(x=>x.index===event.index)]=r;
          answer.route={index:r.index,host:r.host,local:r.local,auth:r.auth,cert:r.cert,expires:r.expires,jobs:[]};
        }else if(linked && event.type==="introAck"){
          // Получатель сохраняет meet до фиксации ответной квитанции.
          // Без этой очистки первая отправка после привязки перезапускает Tor.
          const route=routes.find(r=>r.index===event.index);
          if(!route?.host || route.meet?.listen!==true)throw Error();
          delete route.meet;
        }
        await child.stdin.write(JSON.stringify(answer)+"\n");
      }
      if(phase!=="policy")phase="retry";
    }finally{
      clearCatalog();
      snapshot=null;
      transport=null;
      await child.stdin.close().catch(()=>{});
      const deadline=after(()=>child.kill(0),10000);
      try{
        const result=await child.wait();
        if(closed && result.exitCode!==0)failedRollback();
      }finally{cancel(deadline);proc=undefined;}
    }
  }
  schedule(500);
  return {
    lookup,lookupVolume,setVoicePriority,
    standbyCount(){valid();pruneStandby();return standby.size;},
    cancelStandby(){standby.clear();},
    cancelRepair,
    transfers(){valid();return {...transfers};},
    copyHealth,
    async copyReport(cid,striped=false){
      const health=await copyHealth(cid);
      return health?(striped?health.groups.filter(Boolean).length:health.full):null;
    },
    // Удерживается только свободный обработчик. Входящий документ во
    // время ввода пароля закрывает его без выдачи квитанции.
    async attachment(issuer,device,query,guard){
      valid();guard();
      if(!snapshot||!proc||phase!=="listening"||voicePriority)throw Error();
      const route=snapshot.routes.find(r=>{
        const p=snapshot.peers[r.index];
        return r.showcase&&r.host&&p.cards&&p.issuer===issuer&&p.device===device;
      });
      if(!route)throw Error();
      const check=()=>{
        guard();
        if(!snapshot?.routes.includes(route)||voicePriority||!snapshot.peers[route.index]?.cards)throw Error();
      };
      // Проверка копии и получение частей не должны обгонять запрос списка
      // на том же канале. Свободный второй поток остаётся для другого адресата.
      const child=proc,until=Date.now()+75000;
      while(reads.size>=2||Array.from(reads.values()).some(j=>j.attachment&&j.index===route.index)){
        await new Promise(resolve=>after(resolve,100));
        valid();check();
        if(child!==proc||phase!=="listening"||Date.now()>=until)throw Error();
      }
      try{
        return await download(child,route,undefined,check,until,false,undefined,undefined,undefined,undefined,false,undefined,{attachment:query});
      }catch(error){
        valid();check();
        if(error===retryRead && child===proc && phase==="listening" && query.part!==undefined &&
           (!query.mode || query.mode==="forward"))return "attachment-interrupted";
        throw error;
      }
    },
    async channel(issuer,device,token){
      valid();
      if(syncing||processing||!snapshot||!proc||!["listening","retry"].includes(phase)||
         typeof token!=="string"||token.length>60000||!token.startsWith("alt://community/v1/"))return false;
      const child=proc;
      const index=snapshot.peers.findIndex(p=>p.cards&&p.issuer===issuer&&p.device===device);
      const peer=peers.find(p=>p.cards&&p.issuer===issuer&&p.device===device&&p.state==="paired");
      if(index<0||!peer||!snapshot.routes.some(r=>r.index===index&&r.host&&r.expires>Date.now()/1000))return false;
      const check=()=>{valid();if(proc!==child)throw Error();};
      syncing=(async()=>{
        const hash=await digest(token);
        check();
        const result=await box.apply({type:"channel",index,token,hash},check,failedRollback);
        check();
        if(result!=="channel")return result==="duplicate";
        // Успех возвращаем только после фиксации в зашифрованной очереди.
        const fresh=await box.routes(check);
        check();
        const job=fresh.peers[index].jobs.find(j=>j.hash===hash&&j.kind==="community");
        const item=peer.jobs.find(j=>j.kind==="community"&&j.id===job?.id);
        if(!item||!job)throw Error();
        Object.assign(item,{hash,saved:false,outdated:false});
        delete item.reason;
        try{await child.stdin.write(JSON.stringify({index,enqueue:{hash,token}})+"\n");}
        catch{await child.stdin.close().catch(()=>{});}
        return true;
      })();
      try{return await syncing;}finally{syncing=undefined;}
    },
    hold(){
      if(syncing||closed||held||processing||mirroring||reads.size||!proc||phase!=="listening"||!snapshot ||
         snapshot.routes.some(r=>!r.deviceSync && (!r.host||r.meet)) ||
         peers.some(p=>p.own && (p.state!=="synced"||p.review||!p.lastSeen||
           Math.abs(Date.now()/1000-p.lastSeen)>35)) ||
         peers.some(p=>p.jobs.some(j=>!j.saved&&!j.outdated)))return false;
      valid();
      held=true;
      holdTimer=after(()=>{if(held)void (closing??=shutdown()).catch(failedRollback);},30000);
      return true;
    },
    attach(nextBox,fresh,runtime,action){
      if(!held||closed||processing||!snapshot||!proc||phase!=="listening"||
         !sameDestinations(snapshot,fresh))return false;
      const pending=fresh.routes.flatMap(r=>r.jobs.map(job=>({index:r.index,enqueue:job})));
      const command=pending[0];
      if(action.op==="queue"){
        if(pending.length!==1 || fresh.routes.some(r=>r.deviceSync))return false;
        const peer=fresh.peers[command.index];
        if(peer.issuer!==action.issuer||peer.device!==action.device||
           !peer.jobs.some(j=>!j.saved&&j.hash===command.enqueue.hash&&j.kind===action.kind&&j.id===action.id))return false;
      }else if(action.op!=="mark"||action.kind!=="content"||pending.length)return false;
      // В процессе транспорта остались первоначальные ключи и срок.
      // Снимаем отметку синхронизации до подтверждения актуальной версии.
      fresh={...fresh,routes:fresh.routes.map((r,i)=>r.deviceSync?snapshot.routes[i]:r)};
      peers=displayPeers(fresh);
      snapshot=fresh;
      box=nextBox;
      ({guard,changed,copiesChanged,failedRollback,saveMirror}=runtime);
      cancel(holdTimer);
      held=false;
      Promise.resolve().then(nextCopy);
      if(resumeIdle)after(resumeIdle,0);
      if(command){
        const child=proc;
        after(async()=>{
          if(closed||proc!==child)return;
          try{
            valid();
            await child.stdin.write(JSON.stringify(command)+"\n");
          }catch{
            // Очередь уже записана. При сбое канала перечитать её с диска.
            await child.stdin.close().catch(()=>{});
          }
        },0);
      }
      return true;
    },
    status:()=>({phase,transport,peers:peers.map(p=>({...p,
      ...(p.cards?{cardReady:!!snapshot?.routes.some(r=>sources.has(r.index)&&snapshot.peers[r.index].device===p.device&&snapshot.peers[r.index].issuer===p.issuer)}:{}),
      ...(p.jobs.some(j=>j.kind==="community")?{roomJobs:p.jobs.filter(j=>j.kind==="community")
        .map(({id,hash,saved,outdated})=>({tag:id,hash,saved,outdated}))}:{}),
      jobs:p.jobs.filter(j=>j.kind!=="community").map(({kind,id,saved,outdated,reason,reused,recovery,timing})=>({
      kind,id,saved,outdated,reason,...(reused?{reused:true}:{}),...(recovery?{recovery:{...recovery}}:{}),
      ...(timing?{timing:{...timing}}:{})
    }))}))}),
    close(){return closing??=shutdown();},
  };
  async function shutdown(){
      closed=true;cancel(timer);
      clearCatalog();
      if(held)cancel(holdTimer);
      resumeIdle?.();
      const child=proc;
      if(child){
        const deadline=after(()=>child.kill(0),10000);
        try{
          await child.stdin.write('{"stop":true}\n').catch(()=>{});
          // И EOF, и команда означают отзыв разрешения. В Windows поток
          // чтения распознаёт EOF независимо от ожидания ответа сети.
          await child.stdin.close().catch(()=>{});
          await running;
        }finally{cancel(deadline);}
      }else await running;
      return true;
  }
}
