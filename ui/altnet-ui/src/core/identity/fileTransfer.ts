import {captureFile,captureLink} from "./deviceContent";
import {packLetter,unpackLetter,type Routing} from "../mail/letter";
import {keeperAvailability,parseKeeperIndex,type IndexRow} from "./keeperAvailability";
import {readRanges,routeLoad,type ReadSlots} from "./rangeReader";
import {DownloadWindow,InterruptedRead} from "./downloadWindow";
import {STRIPE_MIN,stripeWidth,threshold,assemble,validPlan,collectPair,recoverLane,type Provider,type Plan} from "./stripes";
import {replacement} from "./reserve";
import {placement,spread} from "./placement";
import {distinctSample,observation,trusted,type Candidate} from "./custodians";
import {streamFile,largeFile} from "./largeTransfer";
import { workspaceRecords } from "../nativeWorkspaceRecords";
import {checkMedia,extension,isMedia,type MediaKind} from "./messageMedia";
import { checkedStory,storyPicture,prepareMessage,prepareAttachment, requireCleanAttachment } from "../security/cdr";
import { accountService, type Profile } from "./accountService";
import { bytes, digest, fromBytes } from "./accountCrypto";
import { FIND_LIMIT } from "./mailIntroduction";
import type { Peer } from "../communities/rooms";
import { MAX_FILE, STREAM_LIMIT, fileDigest, kinds, PART, type Descriptor, type FileKind } from "./attachmentCrypto";

export type ContactDevice=Peer&{label:string};
export function helperDevices(profile:Profile,exclude:string[]):ContactDevice[]{
  const account=accountService.getSnapshot();
  return account.profiles?.[profile].contacts.flatMap(c=>
    exclude.includes(c.id)||account.reputation?.[profile].some(m=>m.kind==="person"&&m.id===c.id&&m.mark==="blocked")?
      []:c.devices.filter(d=>!d.revoked).map(d=>({id:c.id,device:d.id,label:c.callsign+" · "+d.label+" · "+d.id.slice(0,6)})))??[];
}

export type Offer = Descriptor & {header:string; count:number; saved:boolean; paused:boolean; sent:boolean;partial?:boolean;helpers?:string[];hashes?:string[];sources?:Provider[];helper?:string;proof?:string};
type Action = "send"|"inbox"|"outbox"|"list"|"pull"|"append"|"start"|"resume"|"pause"|"forget"|"read"|"reread"|"offers"|"proof"|"pick"|"keep"|"held"|"drop"|"seal"|"capacity"|"index"|"primeIndex"|"begin"|"stage"|"commit"|"allow"|"reserveCapacity"|"sixCapacity"|"stripeCapacity"|"share"|"probe";
export type Deposit={plan?:Plan;automatic?:boolean;id:string;size:number;target:string;header:string;until:number;digest:string};
export type Held={lane?:number;lanes?:number;repair?:Deposit;id:string;size:number;until:number;complete:boolean;count:number};
const hash=(v:unknown)=>typeof v==="string"&&/^[a-f0-9]{64}$/.test(v);
export const peerTag=(p:Peer)=>digest("AltNet attachment peer v1:"+p.id+":"+p.device);
const unit=PART+16;
export type Stage = "prepare"|"encrypt"|"check"|"receive"|"restore";
export type Progress = (stage:Stage,current?:number,total?:number)=>void;
const kindsByType = (type:string) => (Object.keys(kinds) as FileKind[]).find(k=>!isMedia(k)&&kinds[k]===type);
const decoder=new TextDecoder("utf-8",{fatal:true});

export function fileTransfer(profile:Profile,issuer:string,device:string,signal:AbortSignal,scope="dm",helper?:Peer,automatic=false,slots?:ReadSlots) {
  const {owner,check,box,signal:session}=accountService.fileContact(profile,issuer,device);
  const history=observation(session,profile);
  if(helper?.id===issuer)throw Error("Хранитель должен быть другим участником.");
  const backup=helper&&accountService.fileContact(profile,helper.id,helper.device);
  const api=workspaceRecords();
  if(!api?.linuxSites)throw Error("Для передачи нужен установленный клиент Ubuntu.");
  const guard=()=>{signal.throwIfAborted();check();backup?.check();};
  async function mirror(source:Descriptor|{id:string;header:string},data:Uint8Array<ArrayBuffer>,sent:boolean){
    if(!data.length||scope==="dm-story")return;
    try{
      guard();
      const meta="header" in source?await box.inspect(source.id,source.header,true):source;
      if(meta.delivery?.note||meta.kind==="film"||meta.kind==="webm")return;
      await accountService.deviceSpace(profile,(s,by)=>{
        guard();
        captureFile(s,by,{id:meta.id,contact:issuer,device,scope,kind:meta.kind,size:meta.size,cid:meta.cid,
          sent,caption:meta.delivery?.caption??"",expires:meta.expires},data);
      });
    }catch{
      // The transport commit already succeeded. Never re-send because a local copy could not be cached.
      if(typeof window!=="undefined"&&window.dispatchEvent)window.dispatchEvent(new Event("altnet:copy-paused"));
    }
  }
  type Linked=Awaited<ReturnType<typeof accountService.linkedRead>>;
  async function rememberLink(id:string,header:string,sent:boolean,holders:string[]){
    try{
      guard();
      const state=await accountService.deviceSpace(profile);
      if(!state.enabled||!state.media)return;
      const {meta,contentKey}=await box.link(id,header,sent);
      if((meta.delivery?.scope??"dm")!==scope)return;
      await accountService.deviceSpace(profile,(s,by)=>{
        guard();
        captureLink(s,by,{id,contact:issuer,device,scope,kind:meta.kind,size:meta.size,cid:meta.cid,
          sent,caption:meta.delivery?.caption??"",expires:meta.expires},contentKey,holders);
      });
    }catch{
      if(signal.aborted||session.aborted)return;
      if(typeof window!=="undefined"&&window.dispatchEvent)window.dispatchEvent(new Event("altnet:copy-paused"));
    }
  }
  async function linkOffers(items:Offer[]){
    for(const f of items)if(f.kind==="film"||f.kind==="webm"||f.size>MAX_FILE){
      const peers=f.sources??(helper&&!f.sent&&!f.saved?[helper]:[]);
      await rememberLink(f.id,f.header,f.sent,f.helpers??await Promise.all(peers.map(peerTag)));
    }
    return items;
  }
  function network(){
    if((scope==="dm-story"||scope==="dm-sync"||scope==="mail"||scope==="mail-registry"||scope==="mail-find"||scope==="mail-route")&&slots?.()===0)throw Error("Сетевой центр приостановил передачу.");
  }
  async function call(action:Action,details:Record<string,unknown>={},via=false){
    guard();
    if(["pull","list","proof"].includes(action))network();
    const address=via?helper:{id:issuer,device};
    if(!address)throw Error("Не выбран хранитель.");
    const [result]=await api!.batch("contact-attachments",[{op:"attachment",key:action,
      value:{...details,profile,issuer:address.id,device:address.device}}]);
    guard();
    if(action==="pull"&&result==="attachment-interrupted")throw new InterruptedRead();
    if(!(result instanceof ArrayBuffer)||result.byteLength>unit*Number(details.span??1)||!result.byteLength)throw Error("Неверный ответ.");
    return result;
  }
  async function update(action:Action,details:Record<string,unknown>){
    if(decoder.decode(await call(action,details))!=="ok")throw Error("Не удалось сохранить часть.");
  }
  // Пакет по Tor использует один поток. Каждая часть по-прежнему проверяется отдельно.
  const pool=()=>helperDevices(profile,[issuer]).filter(p=>trusted(profile,p));
  async function remote(peer:Peer,action:Action,details:Record<string,unknown>={}){
    network();
    const auth=accountService.fileContact(profile,peer.id,peer.device);
    const valid=()=>{guard();auth.check();if(!trusted(profile,peer)&&action!=="share"&&action!=="probe")throw Error();};
    valid();
    if(profile==="fast"&&["capacity","stripeCapacity","sixCapacity","reserveCapacity"].includes(action)){
      details={...details,target:await peerTag({id:issuer,device})};valid();
    }
    const [result]=await api!.batch("contact-attachments",[{op:"attachment",key:action,
      value:{...details,profile,issuer:peer.id,device:peer.device}}]);
    valid();
    if(action==="pull"&&result==="attachment-interrupted")throw new InterruptedRead();
    if(!(result instanceof ArrayBuffer)||result.byteLength>unit*Number(details.span??1)||!result.byteLength)throw Error();
    return result;
  }
  async function assign(size:number,id:string){
    if(helper)return {job:{helpers:[await peerTag(helper)]}};
    if(!automatic)return {job:{}};
    const groups=await accountService.keeperGroups(profile,owner);
    guard();
    const candidates:Candidate[]=[],up:string[]=[],down:string[]=[];
    const all=pool();
    const shortlist=spread(distinctSample(all,id,all.length),groups).slice(0,size>=STRIPE_MIN?12:6);
    const six=size>=STRIPE_MIN&&new Set(shortlist.map(p=>p.id)).size>=6;
    const reserve=six&&new Set(shortlist.map(p=>p.id)).size>6;
    const striped=size>=STRIPE_MIN&&new Set(shortlist.map(p=>p.id)).size>=3;
    for(let i=0;i<shortlist.length;i+=2){
      await Promise.all(shortlist.slice(i,i+2).map(async p=>{
        try{
          const start=performance.now();
          let capable=six;
          let resilient=reserve||profile==="fast",permanent=false,autonomous=false,refill=false,dynamic=false;
          let host:string|undefined,pin:string|undefined,rateKiB:number|undefined,spare3:number|undefined,spare6:number|undefined;
          let reply:ArrayBuffer|undefined;
          if(resilient){
            try{reply=await remote(p,"reserveCapacity");}
            catch{guard();resilient=false;}
          }
          if(!reply)try{reply=await remote(p,six?"sixCapacity":striped?"stripeCapacity":"capacity");}
          catch{
            guard();
            if(!six)return;
            capable=false;
            reply=await remote(p,"stripeCapacity");
          }
          up.push(p.device);
          const raw=decoder.decode(reply);
          let cap=Number(raw);
          if(resilient||profile==="fast"){
            const status=JSON.parse(raw);
            if(!status||typeof status.permanent!=="boolean")return;
            cap=status.room;permanent=status.permanent;autonomous=status.autonomous===true;
            if(profile==="fast"){
              if(!hash(status.localHost)||!hash(status.localPin))return;
              host=status.localHost;pin=status.localPin;
              if(autonomous){
                if(Number.isInteger(status.localKiB)&&status.localKiB>0&&status.localKiB<=1048576)rateKiB=status.localKiB;
                const available=(n:unknown)=>typeof n==="number"&&Number.isInteger(n)&&n>=0&&n<=cap?n*1048576:undefined;
                spare3=available(status.spare3);spare6=available(status.spare6);
                dynamic=status.pool===true;
                refill=status.refill===true&&spare3!==undefined&&spare6!==undefined;
              }
            }
          }
          history.note(p,Number.isInteger(cap)&&cap>0&&cap<=4096);
          if(Number.isInteger(cap)&&cap>0&&cap<=4096){
            const candidate={...p,resilient,permanent,autonomous,refill,pool:dynamic,host,pin,rateKiB,spare3,spare6,six:capable,stability:history.score(p),capacity:cap*1048576,latency:performance.now()-start};
            candidates.push(candidate);
          }
        }catch{guard();history.note(p,false);if(!up.includes(p.device))down.push(p.device);}
      }));
    }
    guard();
    history.outages.record(up,down);
    const {team,count}=placement(candidates.filter(p=>trusted(profile,p)),size,groups,history.outages);
    if(groups.strict&&team.length<(size>=STRIPE_MIN?3:2))
      throw Error("Недостаточно хранителей в разных отмеченных сетях. Проверьте раздел «Помощь друзьям».");
    const helpers=await Promise.all(team.map(peerTag));
    guard();
    if(team.some(p=>!trusted(profile,p)))throw Error("Список доверенных хранителей изменился.");
    const extended=count===3&&team.length>5||count===6&&team.length>10;
    return {job:{automatic:true,...(count>=3?{stripe:true}:{}),...(extended?{poolLanes:count}:{}),helpers},record:()=>history.outages.commit(team,count,size)};
  }
  type Entry={id:string;header:string;source:Provider};
  // Только для уже открытой переписки. Идентификатор видео и запрос списка
  // здесь не нужны. Не храним ключи/адреса между экранами и профилями.
  const availability=keeperAvailability(session,profile);
  const routeCandidates=()=>availability.rank(history.lookup(pool(),issuer+device+Math.floor(Date.now()/60000)));
  const entries=(p:Provider,rows:IndexRow[]):Entry[]=>rows.map(({id,header,lane,lanes})=>
    ({id,header,source:{...p,lane,lanes}}));
  function preparedEntries(){
    if(!automatic||scope!=="dm"||helper||slots?.()===0)return [];
    return routeCandidates().flatMap(p=>entries(p,availability.fresh(p)?.rows??[]));
  }
  function hasPreparedIndex(){
    guard();
    return preparedEntries().length>0;
  }
  const pendingRoutes=new Map<string,Promise<boolean>>();
  // Одна волна только для оглавлений личной переписки. Чтение частей
  // остаётся в своей очереди, даже если нашлись четыре независимых источника.
  function coldIndexBatch(peers=routeCandidates()){
    if(profile!=="fast"||!automatic||helper||scope!=="dm"||session.aborted||
       pendingRoutes.size||availability.busy()||(slots?.()??2)<2||
       typeof document!=="undefined"&&document.hidden)return false;
    const first=peers.slice(0,4);
    return new Set(first.map(p=>p.id)).size===4&&new Set(first.map(p=>p.device)).size===4&&
      first.every(p=>trusted(profile,p)&&!availability.fresh(p));
  }
  function prepareVideoRoutes(){
    guard();
    if(profile!=="fast"||!automatic||helper||scope!=="dm"||(slots?.()??2)<2||
       session.aborted||typeof document!=="undefined"&&document.hidden)return Promise.resolve([]);
    if(hasPreparedIndex()||coldIndexBatch())return Promise.resolve([]);
    if(!pendingRoutes.size){
      for(const p of routeCandidates().slice(0,2)){
        if(availability.pending(p))continue;
        pendingRoutes.set(p.device,remote(p,"primeIndex").then(v=>decoder.decode(v)==="1",()=>false));
      }
    }
    return Promise.all(pendingRoutes.values());
  }
  async function directory(early?:(rows:Entry[])=>Promise<boolean>,known:Provider[]=[]){
    const queue=routeCandidates().filter(p=>!known.some(q=>q.id===p.id&&q.device===p.device));
    if(pendingRoutes.size){
      queue.sort((a,b)=>Number(pendingRoutes.has(b.device))-Number(pendingRoutes.has(a.device)));
      // Не занимаем дополнительные места, если контакт был отозван во время подготовки.
      await Promise.all([...pendingRoutes].filter(([key])=>!queue.some(p=>p.device===key)).map(([,job])=>job));
    }
    const groups=queue.map(()=>[] as Entry[]);
    // Медленный ответ не задерживает опрос остальных. Приоритет в списке
    // зависит от истории доверенных устройств, а не от порядка ответов.
    let index=0;
    async function lookup(end:number){
      while(index<end){
        guard();
        const j=index++,p=queue[j],rows=groups[j];
        try{
          const connecting=pendingRoutes.get(p.device);
          if(connecting){
            await connecting;
            pendingRoutes.delete(p.device);
            guard();
          }
          if(slots?.()===0)return;
          const pending=availability.pending(p);
          const items=pending?await pending:parseKeeperIndex(await remote(p,"index"));
          guard();
          if(!trusted(profile,p))continue;
          if(!pending)history.note(p,true,items.length>0);
          rows.push(...entries(p,items));
        }catch{guard();availability.forget(p);history.note(p,false,false);}
      }
    }
    async function batch(end:number,width=2){
      const size=profile==="fast"&&(slots?.()??2)>1?width:1;
      const jobs=Array.from({length:size},()=>lookup(end));
      const results=await Promise.allSettled(jobs);
      for(const row of results)if(row.status==="rejected")throw row.reason;
      guard();
    }
    // Не ждём все ответы, если подписанное видео уже можно собрать.
    // Остальные источники опрашиваем при продолжении просмотра списка.
    if(early&&profile==="fast"&&queue.length>=4){
      await batch(4,coldIndexBatch(queue)?4:2);
      if(await early(groups.flat()))return groups.flat();
    }else if(early&&profile==="anon"&&scope==="dm"){
      // В Tor сохраняем один запрос за раз. Как только можно проверить
      // полную копию или набор долей, показываем ролик без ожидания остальных.
      for(let end=1;end<=queue.length;end++){
        await batch(end);
        if(groups[end-1].length&&await early(groups.flat()))return groups.flat();
      }
    }
    await batch(queue.length);
    guard();
    return groups.flat();
  }
  async function linkedSources(link:Linked){
    await link.refresh();
    // Never broadcast an object ID. Probe only known holders still trusted here.
    const candidates=pool();
    const tags=await Promise.all(candidates.map(peerTag));
    const selected=candidates.filter((_,i)=>link.holders.includes(tags[i]));
    const hits:Provider[]=[];
    for(let i=0;i<selected.length;){
      const width=slots?.()??2;
      if(!width)throw Error("Передача приостановлена.");
      const jobs=selected.slice(i,i+width).map(async p=>{
        try{
          const reply=await remote(p,"list",{id:link.meta.id,grant:link.grant,keeper:true});
          if(reply.byteLength>80)return;
          const hint=JSON.parse(decoder.decode(reply));
          if(!hint||Array.isArray(hint)||typeof hint!=="object")return;
          if(!Object.keys(hint).length)hits.push(p);
          else if([3,6].includes(hint.lanes)&&Number.isInteger(hint.lane)&&hint.lane>=0&&hint.lane<hint.lanes)
            hits.push({...p,lane:hint.lane,lanes:hint.lanes});
        }catch{guard();}
      });
      await Promise.all(jobs);
      await link.refresh();
      i+=width;
    }
    return hits;
  }
  async function* blocks(id:string,from:number,total:number,wire:number,sources:Provider[]=[],window=new DownloadWindow(guard,[session,signal]),more?:()=>Promise<Provider[]>,link?:Linked):AsyncGenerator<{data:ArrayBuffer;part:number;span:number}>{
    const origin=await peerTag({id:issuer,device});
    async function pull(p:Peer|undefined,part:number,span:number){
      const req={id,part,...(span>1?{span}:{})};
      if(link){
        guard();
        if(slots?.()===0)throw Error("Передача приостановлена.");
        await link.refresh();
        if(!p&&link.sent)throw Error("Нужны доступные хранители отправленного файла.");
        const auth={...req,grant:link.grant,keeper:!!p};
        const data=p?await remote(p,"pull",auth):await call("pull",auth);
        await link.refresh();
        return data;
      }
      return p?remote(p,"pull",{...req,origin}):call("pull",{...req,...(helper?{origin}:{})},!!helper);
    }
    let options=sources.slice();
    let findFull=more&&options.length&&options.every(p=>p.lane===undefined)?more:undefined;
    const direct=helper??{id:issuer,device};
    if(automatic&&wire>=STRIPE_MIN&&options.some(p=>p.lane!==undefined)){
      const lanes=options.some(p=>p.lane!==undefined&&p.lanes===6)?6:3;
      const reads=readRanges({peers:options,lanes,from,total,window,slots,extend:more,check:guard,load:routeLoad(session,profile),
        read:(p,part,span)=>pull(p,part,span)});
      for await(const {part,span,pair,sources} of reads){
        guard();
        if(part!==from||sources.some(p=>!trusted(profile,p)))throw Error("Изменились права на получение.");
        const data=assemble(pair,Math.min(span*unit,wire-part*unit),lanes);
        yield {part,span,data};
        from+=span;
      }
      // При нехватке ролей продолжаем только с первой несобранной порции.
      options=options.filter(p=>p.lane===undefined);
    }
    for(let part=from;part<total;){
      const span=profile==="anon"||total>342||options.some(p=>p.lane!==undefined)?window.span(total-part):1;
      let data:ArrayBuffer;
      const length=Math.min(span*unit,wire-part*unit);
      let perBlock=unit;
      if(automatic&&options.some(p=>p.lane!==undefined)){
        const lanes=options.some(p=>p.lane!==undefined&&p.lanes===6)?6:3;
        const {pair,failed}=await collectPair(options,span,p=>pull(p,part,span),lanes,profile==="fast"?2:1,window.times,window);
        guard();
        for(const p of failed)history.note(p,false,false);
        options=options.filter(p=>!failed.has(p));
        if(pair.length!==threshold(lanes)){
          options=options.filter(p=>p.lane===undefined);
          continue;
        }
        perBlock=stripeWidth(lanes);
        data=assemble(pair,length,lanes);
      }else{
        const pending=automatic?window.order(options):[];
        const retry:Provider[]=[];
        for(;;){
          if(!pending.length&&findFull){
            const extra=(await findFull()).filter(p=>p.lane===undefined);
            findFull=undefined;
            options.push(...extra);
            pending.push(...window.order(extra));
          }
          const p=pending.shift();
          if(!p&&retry.length){
            await window.retry();
            pending.push(...retry.splice(0));
            continue;
          }
          try{
            data=await window.measure(p??direct,length,()=>pull(p,part,span));
            break;
          }catch(error){
            guard();
            if(error instanceof InterruptedRead){
              if(p)retry.push(p);
              else await window.retry();
            }else if(p)options=options.filter(candidate=>candidate!==p);
            else throw error;
          }
        }
      }
      if(data.byteLength!==length)throw Error("Неполный ответ.");
      guard();
      yield {data,span,part};
      window.advance(perBlock);
      part+=span;
    }
  }
  async function list(action:"inbox"|"outbox"|"list",direct:boolean|"keepers"=false,
                      early?:(films:Offer[])=>Promise<boolean>,includeFind=false):Promise<Offer[]>{
    const via=action==="list"&&!!helper;
    let selected:Offer[]|undefined;
    let offered=false;
    const first=early?async(rows:Entry[],cached=false)=>{
      if(offered)return false;
      const films:Offer[]=[];
      for(const {id,header,source} of rows){
        const lanes=source.lanes;
        const full=scope==="dm"&&source.lane===undefined;
        if(!full&&(!lanes||source.lane===undefined)||films.some(x=>x.id===id))continue;
        const sources=rows.filter(r=>r.id===id&&r.header===header&&r.source.lanes===lanes&&
          (r.source.lane===undefined)===full&&trusted(profile,r.source)).map(r=>r.source);
        if(!sources.length||!full&&(new Set(sources.map(p=>p.lane)).size<threshold(lanes!)||
           new Set(sources.map(p=>p.device)).size<threshold(lanes!)))continue;
        try{
          const meta=await box.inspect(id,header,false);
          guard();
          if(sources.some(p=>!trusted(profile,p)||cached&&!availability.fresh(p)))continue;
          if(meta.kind==="film"&&(full||meta.size>=STRIPE_MIN)&&!meta.delivery?.note&&
             (meta.delivery?.scope??"dm")===scope)
            films.push({...meta,header,sources,count:0,paused:false,saved:false,sent:false,partial:true});
        }catch{guard();}
      }
      if(!films.length)return false;
      offered=true;
      if(!await early(films))return false;
      if(cached){
        // До выдачи первого блока обновлённые права будут проверены ещё раз.
        // Подсказка расходуется один раз, повторный вход всегда может опросить сеть.
        for(const film of films)for(const p of film.sources??[])availability.forget(p);
      }
      selected=films;
      return true;
    }:undefined;
    if(!direct&&automatic&&action==="list"&&first){
      const cached=preparedEntries();
      if(cached.length&&await first(cached,true))return linkOffers(selected!);
      guard();
    }
    const index=direct!==true&&automatic&&action==="list"?await directory(first):[];
    guard();
    if(selected)return linkOffers(selected);
    if(direct==="keepers"&&!index.length)return [];
    const rows:unknown=index.length?index:JSON.parse(decoder.decode(await call(action,via?{origin:await peerTag({id:issuer,device})}:{},via)));
    if(!Array.isArray(rows)||rows.length>(index.length?384:16))throw Error("Неверный список.");
    const items:Offer[]=[];
    for(const row of rows){
      try{
        const {id,header}=row;
        if((via&&row.lane!==undefined)||typeof id!=="string"||items.some(x=>x.id===id))continue;
        const meta=await box.inspect(id,header,action==="outbox");
        if((meta.delivery?.scope??"dm")!==scope&&!(includeFind&&scope==="mail"&&action==="list"&&
          direct===true&&(meta.delivery?.scope==="mail-find"||meta.delivery?.scope==="mail-route"||meta.delivery?.scope==="mail-registry")))continue;
        const saved=action!=="list",count=saved?row.count:0;
        if(!Number.isSafeInteger(count)||count<0||count>Math.ceil(meta.size/PART))continue;
        const outgoing=action==="outbox";
        const job=outgoing&&hash(row.helper)&&hash(row.digest)?{helper:row.helper,proof:row.digest,
          helpers:Array.isArray(row.helpers)?row.helpers.filter(hash).slice(0,12):[row.helper],
          hashes:Array.isArray(row.hashes)&&[3,6].includes(row.hashes.length)&&row.hashes.every(hash)?row.hashes:undefined}:{};
        const sources=index.filter(r=>r.id===id&&r.header===header).map(r=>r.source);
        items.push({...meta,header,...(sources.length?{sources}:{}),saved,count,paused:saved&&row.paused===true,sent:outgoing,...job});
      }catch{guard();} // Просроченный или поддельный конверт не скрывает остальные.
    }
    guard();
    if(!direct&&index.length&&!items.length)return list(action,true);
    return linkOffers(items);
  }
  const source={id:issuer,device};
  function permitted(){
    guard();
    if(!trusted(profile,source))throw Error("Отправитель больше не отмечен доверенным.");
  }
  async function keep(r:Deposit,progress:Progress,auto=false,repair?:{pair:Provider[];lane:number}){
    const {id,header,digest,target,until,size,plan}=r;
    if(auto)permitted();
    if(plan){
      const me=accountService.getSnapshot().profiles?.[profile];
      if(!auto||!me||plan.members[plan.lane]!==await peerTag({id:me.id,device:me.deviceId}))throw Error();
    }
    const position=decoder.decode(await call("keep",{id,header,digest,target,until,size,automatic:auto,
      plan,replacement:plan&&plan.lane>=plan.hashes.length?repair?.lane:undefined}));
    if(position==="standby")return;
    const origin=await peerTag(source),width=plan?stripeWidth(plan.hashes.length):unit;
    let part=Number(position);
    const total=Math.ceil(size/width);
    if(!Number.isInteger(part)||part<0||part>total)throw Error("Неверное смещение.");
    while(part<total){
      progress("receive",part,total);
      if(auto)permitted();
      const span=Math.min(profile==="anon"||total>342||plan?8:1,total-part);
      const req={id,part,...(span>1?{span}:{})};
      let bytes:ArrayBuffer;
      if(repair){
        if(!plan)throw Error();
        const lanes=plan.hashes.length;
        const {pair}=await collectPair(repair.pair,span,async p=>{
          await update("allow",{id,automatic:true,size:span*width});
          permitted();
          return remote(p,"share",{...req,origin});
        },lanes,profile==="fast"?2:1);
        bytes=recoverLane(pair,repair.lane,lanes).buffer;
      }else{
        if(auto)await update("allow",{id,automatic:true,size:Math.min(span*width,size-part*width)});
        bytes=await call("pick",req);
      }
      if(bytes.byteLength!==Math.min(span*width,size-part*width))throw Error();
      if(auto)permitted();
      const saved=decoder.decode(await call("seal",{id,part,bytes,automatic:auto}));
      if(saved==="done"){progress("receive",total,total);return;}
      if(saved!=="ok")throw Error("Контрольная сумма фрагмента не совпала.");
      part+=span;
    }
    progress("receive",part,total);
  }
  async function heal(h:Held,contacts:Map<string,ContactDevice>,misses:Map<string,number>){
    const r=h.repair;
    if(!r?.plan||h.lane===undefined||h.complete||!contacts.has(r.target)||r.until*1000<=Date.now())return false;
    permitted();
    const origin=await peerTag(source);
    const available=new Map<number,Provider>();
    const lanes=r.plan.hashes.length;
    if(h.lane>=lanes&&lanes===6&&r.plan.members.slice(0,lanes).some(t=>!contacts.has(t)))return false;
    let copying=false;
    for(const tag of r.plan.members){
      const peer=contacts.get(tag);
      if(!peer)continue;
      try{
        const result=decoder.decode(await remote(peer,"probe",{id:r.id,origin}));
        if(result==="working"){copying=true;continue;}
        const n=Number(result),seat=r.plan.members.indexOf(tag);
        if(/^[0-5]$/.test(result)&&n<lanes&&(seat===n||seat>=lanes)&&!available.has(n))available.set(n,{...peer,lane:n,lanes});
      }catch{permitted();}
    }
    let lane=h.lane;
    if(lane>=lanes){
      const chosen=replacement(r.id,lane,lanes,new Set(available.keys()),misses,Date.now(),copying);
      if(chosen===undefined)return false;
      lane=chosen;
    }
    available.delete(lane);
    if(available.size<threshold(lanes))return false;
    await keep(r,()=>{},true,{pair:Array.from(available.values()),lane});
    return true;
  }
  async function retrieve(offer:Offer,progress:Progress,index?:number,cacheOnly=false){
    guard();
    const {id,header}=offer;
    const own=offer.sent===true;
    const meta=await box.inspect(id,header,own);
    if(cacheOnly&&(scope!=="dm-story"||own||helper||automatic||meta.size>10*1048576))throw Error();
    if(own&&scope!=="dm-story"&&(!isMedia(meta.kind)||scope!=="dm"))throw Error();
    if((meta.delivery?.scope??"dm")!==scope||meta.delivery?.note)throw Error("Другая переписка.");
    if(meta.kind==="circle"&&profile!=="fast")throw Error();
    const decrypt=await box.reader(meta,own);
    const total=Math.ceil(meta.size/PART);
    const known=own?total:offer.count;
    if(!own){
      if(offer.saved)await update("resume",{id});
      else await update("start",{id,header});
    }
    const streaming=meta.size>MAX_FILE||meta.kind==="webm"||meta.kind==="film";
    const stream=streaming?streamFile(profile,{id:issuer,device},guard):null;
    const data=new Uint8Array(stream?0:meta.size);
    let keep=false;
    try{
      if(stream)await stream.start(meta);
      const sources=automatic&&known<total?((offer.partial?undefined:offer.sources)??(await directory()).filter(r=>r.id===id&&r.header===header).map(r=>r.source)):[];
      const network=blocks(id,known,total,meta.size+16*total,sources);
      for(let part=0;part<total;){
        const cached=part<known;
        progress(cached?"restore":"receive",part,total);
        const span=cached?Math.min(stream?8:1,known-part):0;
        const batch=cached?{data:await call(own?"reread":"read",{id,part,...(own||span>1?{span}:{})}),span}: (await network.next()).value;
        if(!batch)throw Error("Не хватает частей.");
        const decoded=new Uint8Array(Math.min(batch.span*PART,meta.size-part*PART));
        try{
          for(let i=0;i<batch.span;i++){
            const plain=await decrypt(part+i,batch.data.slice(i*unit,(i+1)*unit));
            try{decoded.set(plain,i*PART);}finally{plain.fill(0);}
          }
          guard();
          if(!cached)await update("append",{id,part,bytes:batch.data});
          if(stream)await stream.write(decoded.buffer);
          else data.set(decoded,part*PART);
        }finally{if(decoded.byteLength)decoded.fill(0);}
        part+=batch.span;
        progress(cached?"restore":"receive",part,total);
      }
      if(stream){
        progress("check");
        const result=await stream.finish();
        guard();
        keep=true;
        return result;
      }
      if(await fileDigest(data)!==meta.cid)throw Error("Контрольная сумма вложения не совпадает.");
      guard();
      // A cache fill yields no bytes. Playback still requires the full local scan.
      if(cacheOnly)return {cached:true};
      if(meta.kind==="mail"){
        const message=await unpackLetter(data,guard,index);
        if(message.letter.files.length)await mirror(meta,data,false);
        guard();return message;
      }
      progress("check",total,total);
      // Входящий файл никогда не становится ссылкой на скачивание до локальной
      // проверки. Сканирование и пересборка выполняются даже при полном кэше.
      const [clean]=await api!.batch("document-cdr",[{op:meta.size>10*1024*1024?"sanitize-transfer":"sanitize",key:meta.kind,value:data.buffer}]);
      guard();
      if(clean==="blocked")throw Error("Проверка отклонила вложение. Файл не выдан.");
      if(!(clean instanceof ArrayBuffer)||!clean.byteLength||clean.byteLength>MAX_FILE)
        throw Error("Нет подтверждения локальной проверки. Проверьте базы ClamAV.");
      if(isMedia(meta.kind))checkMedia(meta.kind,clean);
      if(!own)await mirror(meta,data,false);
      guard();
      return new File([clean],"altnet-"+id.slice(0,8)+"."+extension(meta.kind),{type:kinds[meta.kind],lastModified:0});
    }finally{if(stream&&!keep)await stream.close();if(data.byteLength)data.fill(0);}
  }
  return {
    list,keep,heal,prepareVideoRoutes,hasPreparedIndex,coldIndexBatch,
    pause:(id:string)=>update("pause",{id}),
    forget:(id:string)=>update("forget",{id}),
    async remember(offer:Offer){
      const {id,header}=offer;
      const meta=await box.inspect(id,header,false);
      if(meta.delivery?.note&&scope==="dm")await update("start",{id,header});
    },
    async offers(){
      const rows:Deposit[]=JSON.parse(decoder.decode(await call("offers")));
      if(!Array.isArray(rows)||rows.length>16||rows.some(r=>!r||!hash(r.id)||!hash(r.digest)||!hash(r.target)||
        typeof r.header!=="string"||!/^[A-Za-z0-9._-]{64,4096}$/.test(r.header)||!Number.isSafeInteger(r.until)||
        !Number.isSafeInteger(r.size)||r.size<=16||r.size>STREAM_LIMIT+16384*16||
        (r.plan!==undefined&&(!r.automatic||!validPlan(r.plan,r.size,r.digest)))))throw Error("Неверное поручение.");
      return rows;
    },
    async held(announce=false):Promise<Held[]>{
      return JSON.parse(decoder.decode(await call("held",{automatic:announce&&trusted(profile,{id:issuer,device})})));
    },
    drop:(id:string)=>update("drop",{id}),
    async proofs(offer:Offer,onReserve?:(count:number)=>void){
      const unique=new Set<string>();
      let reserves=0;
      for(const p of pool()){
        const tag=await peerTag(p);
        if(!offer.helpers?.includes(tag))continue;
        try{
          const proof=decoder.decode(await remote(p,"proof",{id:offer.id}));
          const seat=offer.helpers.indexOf(tag);
          if(offer.hashes&&seat>=offer.hashes.length&&proof==="standby"){reserves++;continue;}
          if(offer.hashes?.length===6&&seat<6&&offer.hashes[seat]!==proof)continue;
          if(offer.hashes?offer.hashes.includes(proof):proof===offer.proof)unique.add(offer.hashes?proof:tag);
        }catch{guard();}
      }
      onReserve?.(reserves);
      return unique.size;
    },
    async confirmed(offer:Offer){
      if(!helper||!offer.sent||!offer.proof||!offer.helpers?.includes(await peerTag(helper)))return false;
      const proof=decoder.decode(await call("proof",{id:offer.id},true));
      return offer.hashes?offer.hashes.includes(proof):proof===offer.proof;
    },
    // Срок подписан отправителем. Повторная выдача создаёт новую передачу
    // этому же устройству без продления прав по старому поручению.
    async renew(offer:Offer,progress:Progress){
      guard();
      if(!offer.sent||scope!=="dm")throw Error();
      const meta=await box.inspect(offer.id,offer.header,true);
      if(meta.delivery?.note||(meta.delivery?.scope??"dm")!==scope)throw Error();
      const decrypt=await box.reader(meta,true);
      const total=Math.ceil(meta.size/PART),wire=meta.size+16*total;
      const writer=await box.writer(meta.size,meta.cid,meta.kind,meta.delivery);
      const {id,header}=writer;
      const {job,record}=await assign(wire,id);
      await update("begin",{id,header,size:wire});
      let committed=false;
      try{
        for(let part=0;part<total;part+=8){
          progress("encrypt",part,total);
          const span=Math.min(8,total-part);
          const bytes=await call("reread",{id:meta.id,part,span});
          const raw=new Uint8Array(Math.min(span*PART,meta.size-part*PART));
          try{
            for(let j=0;j<span;j++){
              const piece=await decrypt(part+j,bytes.slice(j*unit,(j+1)*unit));
              try{raw.set(piece,j*PART);}finally{piece.fill(0);}
            }
            await update("stage",{id,part,bytes:await writer.encrypt(raw)});
          }finally{raw.fill(0);}
        }
        await update("commit",{id,...job});
        record?.();
        committed=true;
        return id;
      }finally{
        if(!committed)try{await update("forget",{id});}catch{/* Черновик ограничен по времени. */}
      }
    },
    async postStory<K extends "png"|"circle"|"voice">(file:File,kind:K,prepared=false,pinned=false){
      guard();
      if(scope!=="dm-story"||automatic||helper||kind==="circle"&&profile!=="fast")throw Error();
      const clean=prepared&&checkedStory(file)?file:kind==="png"?await storyPicture(file):await prepareMessage(file,kind);
      if(clean.type!==(kind==="png"?"image/png":kind==="voice"?"audio/ogg":"video/webm"))throw Error();
      guard();requireCleanAttachment(clean);
      const raw=new Uint8Array(await clean.arrayBuffer());
      try{
        const sealed=await box.encode(raw,kind,{scope,caption:(pinned?"pin-":"")+(kind==="voice"?"music-v1":"v1"),note:false});
        guard();await update("send",sealed);
        return {id:sealed.id,kind};
      }finally{raw.fill(0);}
    },
    async send(file:File|undefined,progress:Progress,caption="",prepared?:File,vod=false,media?:MediaKind){
      guard();
      if(scope==="dm-pack"||scope==="dm-sync"||scope==="mail"||scope==="mail-registry"||scope==="mail-find"||scope==="mail-route"||scope==="mail-receipt")throw Error();
      if(scope==="dm-story"||scope==="dm-pack")throw Error();
      if(!file&&!caption.trim())throw Error("Пустое сообщение.");
      progress("prepare");
      if(media&&(!isMedia(media)||!file||prepared||vod||scope!=="dm"||media==="circle"&&profile!=="fast"))throw Error();
      const delivery=media||scope!=="dm"||caption?{scope,caption,note:!file}:undefined;
      if(file&&!media&&largeFile(file)){
        const flow=streamFile(profile,{id:issuer,device},guard);
        let draft="";
        try{
          const clean=await flow.prepare(file,progress,vod);
          if(vod&&clean.kind!=="film")throw Error("Обновите клиент для потоковой отправки.");
          const {size,kind,cid}=clean;
          const writer=await box.writer(size,cid,kind,delivery);
          const {id,header}=writer;
          const total=Math.ceil(size/PART),wire=size+16*total;
          const {job,record}=await assign(wire,id);
          await update("begin",{id,header,size:wire});
          draft=id;
          for(let part=0;part<total;part+=8){
            progress("encrypt",part,total);
            const bytes=await flow.read();
            try{await update("stage",{id,part,bytes:await writer.encrypt(bytes)});}
            finally{bytes.fill(0);}
          }
          await update("commit",{id,...job});
          record?.();
          draft="";
          await rememberLink(id,header,true,"helpers" in job?job.helpers??[]:[]);
          return id;
        }finally{
          await flow.close();
          if(draft)try{await update("forget",{id:draft});}catch{/* Временная запись истечёт сама. */}
        }
      }
      const copy=media&&file?await prepareMessage(file,media):file?(prepared??(await prepareAttachment(file,true)).file):undefined;
      guard();
      if(copy)requireCleanAttachment(copy);
      const kind=media??(copy?kindsByType(copy.type):"txt");
      if(!kind)throw Error("Тип файла не поддерживается.");
      progress("encrypt");
      const raw=copy?new Uint8Array(await copy.arrayBuffer()):new Uint8Array([0]);
      try{
        const encrypted=await box.encode(raw,kind,delivery);
        const {job,record}=await assign(encrypted.bytes.byteLength,encrypted.id);
        await update("send",{...encrypted,...job});
        record?.();
        if(copy)await mirror(encrypted,raw,true);
        return encrypted.id;
      }finally{raw.fill(0);}
    },
    async saveLinked(by:string,id:string,progress:Progress){
      if(!automatic||helper)throw Error();
      const link=await accountService.linkedRead(profile,by,id,issuer,device,scope);
      const {meta,decrypt}=link;
      const total=Math.ceil(meta.size/PART);
      const verify=()=>{
        guard();
        if(meta.expires<=Date.now()||slots?.()===0)throw Error("Загрузка приостановлена.");
      };
      verify();
      const stream=streamFile(profile,{id:issuer,device},verify);
      try{
        const sources=await linkedSources(link);
        await stream.start(meta);
        const window=new DownloadWindow(verify,[session,signal]);
        let cursor=0;
        for await(const row of blocks(id,0,total,meta.size+16*total,sources,window,undefined,link)){
          if(row.part!==cursor)throw Error();
          const bytes=new Uint8Array(Math.min(row.span*PART,meta.size-cursor*PART));
          try{
            for(let i=0;i<row.span;i++){
              const part=await decrypt(cursor++,row.data.slice(i*unit,(i+1)*unit));
              try{bytes.set(part,i*PART);}finally{part.fill(0);}
            }
            await stream.write(bytes.buffer);
          }finally{if(bytes.byteLength)bytes.fill(0);}
          progress("receive",cursor,total);
        }
        if(cursor!==total)throw Error();
        progress("check");
        // Finish only after the native CID, AV and reconstruction checks. Never append to the local inbox.
        const checked=await stream.finish();
        await link.refresh();
        return await checked.save();
      }finally{await stream.close();}
    },
    async watch(input:Offer|{by:string;id:string}){
      guard();
      const link="by" in input?await accountService.linkedRead(profile,input.by,input.id,issuer,device,scope):undefined;
      if(link&&(!automatic||helper))throw Error();
      const offer:Offer="by" in input?{...link!.meta,saved:false,count:0,paused:false,sent:false,header:""}:input;
      const {id,header}=offer;
      const meta=link?.meta??await box.inspect(id,header,false);
      if(offer.sent||meta.kind!=="film"||(meta.delivery?.scope??"dm")!==scope||meta.delivery?.note)throw Error();
      const total=Math.ceil(meta.size/PART),wire=meta.size+16*total;
      const decrypt=link?.decrypt??await box.reader(meta);
      const verify=()=>{
        guard();
        if(meta.expires<=Date.now()||slots?.()===0)throw Error("Просмотр приостановлен.");
      };
      verify();
      const flow=streamFile(profile,{id:issuer,device},verify);
      const window=new DownloadWindow(verify,[session,signal]);
      let sources=offer.sources;
      let partial=automatic&&(!!offer.partial||profile==="fast"&&!!sources?.some(p=>p.lane!==undefined&&
        sources!.filter(q=>q.lanes===p.lanes&&q.lane!==undefined).length<(p.lanes??3)));
      const refresh=async()=>{
        verify();
        if(link){
          sources=await linkedSources(link);
          partial=false;
          return sources;
        }
        const known=sources??[];
        const all=await directory(undefined,known);
        verify();
        partial=false;
        const extra=all.filter(r=>r.id===id&&r.header===header&&trusted(profile,r.source)).map(r=>r.source);
        sources=[...known,...extra].filter(p=>trusted(profile,p));
        return extra;
      };
      const {privateFilm,previewSession}=await import("./privateFilm");
      const scanner=previewSession(flow);
      const close=scanner.dispose;
      try{
        verify();
        const reader=privateFilm(meta.size,async(first,until)=>{
          verify();
          const buffer=new Uint8Array(Math.min(meta.size,until*PART)-first*PART);
          let cursor=first;
          async function consume(data:ArrayBuffer,span:number){
            for(let j=0;j<span;j++){
              verify();
              const plain=await decrypt(cursor,data.slice(j*unit,(j+1)*unit));
              try{buffer.set(plain,(cursor-first)*PART);}finally{plain.fill(0);}
              cursor++;
            }
          }
          try{
            if(offer.saved&&cursor<offer.count){
              const span=Math.min(until,offer.count)-cursor;
              await consume(await call("read",{id,part:cursor,span}),span);
            }
            if(cursor<until){
              if(automatic&&!sources)await refresh();
              for await(const row of blocks(id,cursor,until,wire,sources,window,partial?refresh:undefined,link)){
                if(row.part!==cursor)throw Error();
                await consume(row.data,row.span);
              }
            }
            verify();
            if(cursor!==until)throw Error();
            return buffer.buffer;
          }catch(error){buffer.fill(0);throw error;}
        },async (raw,text)=>{
          await link?.refresh();
          const clean=await flow.preview(raw,text);
          try{await link?.refresh();return clean;}catch(error){clean.fill(0);throw error;}
        },verify,close);
        signal.addEventListener("abort",reader.dispose,{once:true});
        session.addEventListener("abort",reader.dispose,{once:true});
        return {suspend:scanner.suspend,part:(...args:Parameters<typeof reader.part>)=>
          scanner.run(async()=>{
            await link?.refresh();
            const fragment=await reader.part(...args);
            await link?.refresh();
            return fragment;
          }),dispose(){
          signal.removeEventListener("abort",reader.dispose);
          session.removeEventListener("abort",reader.dispose);
          reader.dispose();
        }};
      }catch(error){close();throw error;}
    },
    // Служебные пакеты доступны только соседу. Никогда не попадают в почтовые вложения и к хранителям.
    // Посредник снимает только внешнюю обёртку. Внутренний конверт остаётся зашифрованным.
    async postPack(data:Uint8Array<ArrayBuffer>){
      if(scope!=="dm-pack"||helper||automatic)throw Error();
      const sealed=await box.encode(data,"txt",{scope,caption:"v1",note:false});
      guard();network();
      await update("send",sealed);
      return sealed.id;
    },
    async postDialog(data:Uint8Array<ArrayBuffer>){
      if(scope!=="dm-sync"||helper||automatic)throw Error();
      const sealed=await box.encode(data,"txt",{scope,caption:"v1",note:false});
      guard();network();
      await update("send",sealed);
    },
    async postRoute(data:Uint8Array<ArrayBuffer>,caption:string,verify:()=>void){
      if(scope!=="mail-route")throw Error();
      const encrypted=await box.encode(data,"txt",{scope,caption,note:false});
      guard();network();verify();
      await update("send",encrypted);
      return encrypted.id;
    },
    async routeBytes(offer:Offer,verify:()=>void){
      if((scope!=="mail-route"&&scope!=="dm-sync"&&scope!=="dm-pack")||offer.saved&&!offer.sent)throw Error();
      const meta=await box.inspect(offer.id,offer.header,offer.sent);
      if(meta.delivery?.scope!==scope)throw Error();
      const decrypt=await box.reader(meta,offer.sent);
      const data=new Uint8Array(meta.size);
      try{
        for(let i=0;i*PART<data.length;){
          guard();network();verify();
          const span=Math.min(slots?.()===1?1:4,Math.ceil(data.length/PART)-i);
          const raw=await call(offer.sent?"reread":"pull",{id:meta.id,part:i,span});
          if(raw.byteLength!==Math.min(span*unit,meta.size+16*Math.ceil(meta.size/PART)-i*unit))throw Error();
          for(let j=0;j<span;j++){
            const chunk=await decrypt(i+j,raw.slice(j*unit,(j+1)*unit));
            try{data.set(chunk,(i+j)*PART);}finally{chunk.fill(0);}
          }
          i+=span;
        }
        if(await fileDigest(data)!==meta.cid)throw Error();
        guard();verify();
        return data;
      }catch(e){data.fill(0);throw e;}
    },
    async sealedLetter(offer:Offer){
      if(scope!=="mail"||!offer.sent||offer.kind!=="mail")throw Error();
      const meta=await box.inspect(offer.id,offer.header,true);
      if(meta.delivery?.scope!==scope)throw Error();
      const count=Math.ceil(meta.size/PART);
      const body=new Uint8Array(meta.size+count*16);
      for(let part=0;part<count;part+=4){
        network();
        const span=Math.min(count-part,4);
        const block=await call("reread",{id:meta.id,part,span});
        if(block.byteLength!==Math.min(body.length-part*unit,span*unit))throw Error();
        body.set(new Uint8Array(block),part*unit);
      }
      return {id:offer.id,header:offer.header,bytes:body.buffer};
    },
    async receiveSealed(id:string,header:string,body:ArrayBuffer,verify:()=>void){
      if(scope!=="mail")throw Error();
      const meta=await box.inspect(id,header,false);
      const count=Math.ceil(meta.size/PART);
      if(meta.kind!=="mail"||meta.delivery?.scope!==scope||body.byteLength!==meta.size+16*count)throw Error();
      // Проверяем содержимое целиком до записи, иначе подмена последней части испортит докачку.
      const decrypt=await box.reader(meta);
      const data=new Uint8Array(meta.size);
      try{
        for(let i=0;i<count;i++){
          guard();network();verify();
          const piece=await decrypt(i,body.slice(i*unit,(i+1)*unit));
          try{data.set(piece,i*PART);}finally{piece.fill(0);}
        }
        if(await fileDigest(data)!==meta.cid)throw Error();
        const {letter}=await unpackLetter(data,guard);
        const old=(await list("inbox")).find(o=>o.id===id);
        guard();verify();
        if(old&&(old.paused||old.header!==header))throw Error();
        if(!old)await update("start",{id,header});
        for(let i=old?.count??0;i<count;i+=4){
          guard();network();verify();
          await update("append",{id,part:i,bytes:body.slice(i*unit,(i+4)*unit)});
        }
        guard();verify();
        if(letter.files.length)await mirror(meta,data,false);
        guard();verify();
        return {letter,meta};
      }finally{data.fill(0);}
    },
    async makeReceipt(id:string,header:string){
      if(scope!=="mail")throw Error();
      const meta=await box.inspect(id,header,false);
      if(meta.kind!=="mail")throw Error();
      return box.encode(bytes(await digest("altnet-mail-stored-v1|"+id+"|"+meta.cid+"|"+header)),"txt",
        {scope:"mail-receipt",caption:"stored-v1",note:false});
    },
    async verifyReceipt(offer:Offer,id:string,header:string,body:ArrayBuffer){
      if(scope!=="mail"||!offer.sent||offer.kind!=="mail")throw Error();
      const letter=await box.inspect(offer.id,offer.header,true);
      const meta=await box.inspect(id,header,false);
      if(meta.delivery?.scope!=="mail-receipt")throw Error();
      const data=await (await box.reader(meta))(0,body);
      try{
        if(await fileDigest(data)!==meta.cid||
          fromBytes(data)!==await digest("altnet-mail-stored-v1|"+offer.id+"|"+letter.cid+"|"+offer.header))throw Error();
      }finally{data.fill(0);}
      guard();
    },
    async postIntroduction(proof:string,until:number,verify:()=>void,slot?:"q"|"r"){
      if((slot?scope!=="mail-registry":scope!=="mail-find")||!proof||proof.length>(slot?12288:FIND_LIMIT))throw Error();
      const raw=bytes(proof);
      try{
        const prefix=slot?"names-"+slot+":":"find:";
        const caption=prefix+until+":"+await digest(proof);
        let pending=0;
        for(const row of await list("outbox")){
          if(row.delivery!.caption===caption)return;
          if(Number(row.delivery!.caption.split(":")[1])<=Date.now()||slot&&row.delivery!.caption.startsWith(prefix)){
            guard();network();verify();
            await update("forget",{id:row.id});
          }
          else pending++;
        }
        if(pending>=4)throw Error("У этого посредника уже четыре активных запроса. Повторите позже.");
        const encrypted=await box.encode(raw,"txt",{scope,caption,note:false});
        guard();network();verify();
        if(until<=Date.now())throw Error("Запрос уже истёк.");
        await update("send",encrypted);
      }finally{raw.fill(0);}
    },
    async readIntroduction(offer:Offer){
      if((scope!=="mail-find"&&scope!=="mail-registry")||offer.sent||offer.saved)throw Error();
      const {id,header}=offer;
      const meta=await box.inspect(id,header,false);
      if(meta.delivery?.scope!==scope||meta.size>FIND_LIMIT)throw Error();
      const read=await box.reader(meta);
      const raw=await read(0,await call("pull",{id,part:0}));
      try{
        const proof=fromBytes(raw);
        if(await fileDigest(raw)!==meta.cid||meta.delivery.caption.split(":")[2]!==await digest(proof))throw Error();
        guard();
        return proof;
      }finally{raw.fill(0);}
    },
    async sendLetter(subject:string,text:string,files:File[],via?:Routing,verifyDestination?:()=>void){
      if(scope!=="mail")throw Error();
      guard();
      verifyDestination?.();
      const {data,letter}=await packLetter(subject,text,files,guard,via);
      try{
        verifyDestination?.();
        const encrypted=await box.encode(data,"mail",{scope,caption:"v1",note:false});
        const {job,record}=await assign(encrypted.bytes.byteLength,encrypted.id);
        network();
        verifyDestination?.();
        await update("send",{...encrypted,...job});
        record?.();
        if(letter.files.length)await mirror(encrypted,data,true);
        return {id:encrypted.id,letter};
      }finally{data.fill(0);}
    },
    async sentLetter(offer:Offer){
      guard();
      if(scope!=="mail"||!offer.sent)throw Error();
      const meta=await box.inspect(offer.id,offer.header,true);
      if(meta.kind!=="mail")throw Error();
      const data=new Uint8Array(meta.size);
      try{
        const decrypt=await box.reader(meta,true);
        for(let part=0;part*PART<meta.size;part++){
          const block=await decrypt(part,await call("reread",{id:meta.id,part,span:1}));
          try{data.set(block,part*PART);}finally{block.fill(0);}
        }
        if(await fileDigest(data)!==meta.cid)throw Error();
        const {letter}=await unpackLetter(data,guard);
        if(letter.files.length)await mirror(meta,data,true);
        guard();return letter;
      }finally{data.fill(0);}
    },
    async readLetter(offer:Offer,index?:number){
      if(scope!=="mail"||offer.sent||offer.kind!=="mail")throw Error();
      const result=await retrieve(offer,()=>{},index);
      if(!("letter" in result))throw Error();
      return result;
    },
    async cacheStory(offer:Offer){
      await retrieve(offer,()=>{},undefined,true);
    },
    async receive(offer:Offer,progress:Progress){
      if(scope==="dm-pack"||scope==="dm-sync"||scope==="mail"||scope==="mail-registry"||scope==="mail-find"||scope==="mail-route"||scope==="mail-receipt")throw Error();
      const result=await retrieve(offer,progress);
      if("letter" in result||"cached" in result)throw Error();
      return result;
    }
  };
}
