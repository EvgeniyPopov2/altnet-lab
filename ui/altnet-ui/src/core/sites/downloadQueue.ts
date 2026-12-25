import type {PrivacyProfile} from "../policy/types";
import {workspaceRecords} from "../nativeWorkspaceRecords";
import {type Activity,type Budget,budgetFrom,type Resources,type Schedule,effectiveLimit,resourceFrom,resourcePause,anytime,inWindow,noActivity,observe,scheduleFrom} from "./networkPlan";
import {isRecord} from "../records";
import {parseSiteRoot} from "./ipfsSitePackage";
import {storeMovie,type MoviePlan,type MovieTransfer} from "./movieLibrary";

export const rates=[0,64,128,256,512,1024,2048,4096,8192];
export type QueueAction="site"|"run"|"pause"|"first"|"remove"|"pause-all"|"run-all"|"limit";
export type Download={stage?:string;root:string;title:string;paused:boolean;damaged?:boolean;present:number;count:number;total:number;done:number};
type Saved={budget:Budget|null;resources:Resources|null;call:boolean;schedule:Schedule;items:Download[];limit:number;paused:boolean;ticket:number};
type Active={title:string;count:number;total:number;root:string;done:number;present:number;speed:number;received:number};
type Receipt=Download & {skipped:number;received:number;speed:number};
type State=Saved & {activity:Activity;outside:boolean;online:boolean;busy:boolean;error:string;active?:Active;finished:Receipt[];
  retries:Record<string,{attempt:number;at:number}>;traffic:number};
export function allowsWarmup(s:State|undefined){
  const r=s?.resources;
  return !!(s?.online&&!s.call&&!s.busy&&!s.active&&!s.paused&&!s.outside&&!s.error&&!s.limit&&
    !s.budget?.blocked&&!s.budget?.limitMiB&&!s.budget?.receiveMiB&&s.budget?.mode!=="eco"&&
    r&&!r.budget?.blocked&&!r.budget?.limitMiB&&!r.budget?.receiveMiB&&r.budget?.mode!=="eco"&&
    r.link==="stable"&&!r.flags.length&&!r.hold&&!r.full&&!r.limit&&!r.weak&&
    r.draining!==true&&(r.battery===null||r.battery>=35));
}

const initial=():State=>({activity:noActivity(),budget:null,resources:null,outside:false,call:false,schedule:{...anytime},items:[],paused:false,limit:0,ticket:0,online:false,busy:false,error:"",
  finished:[],retries:{},traffic:0});

function decode(value:unknown,profile:PrivacyProfile):Saved{
  if(!isRecord(value)||value.profile!==profile||typeof value.ticket!=="number"||
    !Number.isSafeInteger(value.ticket)||value.ticket<=0||typeof value.paused!=="boolean"||
    typeof value.limit!=="number"||!rates.includes(value.limit)||!Array.isArray(value.items)||value.items.length>8)
    throw Error("Очередь недоступна");
  const seen=new Set<string>();
  const items=value.items.map((row):Download=>{
    if(!isRecord(row)||typeof row.root!=="string"||seen.has(row.root)||typeof row.paused!=="boolean"||
      typeof row.title!=="string"||row.title.length>120)throw Error();
    const root=parseSiteRoot(row.root).toString();
    seen.add(root);
    const {present,count,done,total,stage}=row;
    if(stage!==undefined&&(typeof stage!=="string"||!/^[a-f0-9]{32}$/.test(stage)))throw Error();
    if(typeof present!=="number"||typeof count!=="number"||typeof done!=="number"||typeof total!=="number"||
      ![present,count,done,total].every(Number.isSafeInteger)||present<0||present>count||count>130||
      done<0||done>total||total>2**30||(!stage&&!row.damaged&&(!count||!total)))throw Error();
    return {stage,root,title:row.title,present,count,done,total,paused:row.paused,damaged:row.damaged===true};
  });
  return {items,budget:budgetFrom(value.budget),resources:resourceFrom(value.resources),limit:value.limit,paused:value.paused,ticket:value.ticket,call:value.call===true,schedule:scheduleFrom(value.schedule)};
}

function sleep(ms:number,signal:AbortSignal){
  return new Promise<void>((resolve,reject)=>{
    signal.throwIfAborted();
    const abort=()=>{clearTimeout(timer);reject(signal.reason);};
    const timer=setTimeout(()=>{signal.removeEventListener("abort",abort);resolve();},ms);
    signal.addEventListener("abort",abort,{once:true});
  });
}

// Время ожидания входит в скорость. После долгого простоя нет запаса на скачок
// в несколько томов. Единица учёта — полезные байты, без заголовков транспорта.
export class TrafficGate{
  private last=performance.now();
  private readonly rate:()=>number;
  constructor(rate:()=>number){this.rate=rate;}
  async charge(bytes:number,signal:AbortSignal){
    signal.throwIfAborted();
    const limit=this.rate()*1024;
    if(limit){
      const wait=1000*bytes/limit-(performance.now()-this.last);
      if(wait>0)await sleep(Math.ceil(wait),signal);
    }
    signal.throwIfAborted();
    this.last=performance.now();
  }
}

type Request={op:"budget"|"schedule"|"traffic"|"queue"|"control"|"enqueue"|"forget";key:string;value?:unknown};
async function request(change:Request){
  const api=workspaceRecords();
  if(!api?.linuxSites)throw Error();
  const [row]=await api.batch("media-storage",[change]);
  return row;
}

// Один писатель на открытую панель. Смена раздела не меняет время жизни
// очереди, а блокировка и смена профиля завершают контекст целиком.
export class DownloadQueue{
  private state=initial();
  private listeners=new Set<()=>void>();
  private monitor?:ReturnType<typeof setInterval>;
  private sampling=false;
  private timeCheck?:ReturnType<typeof setTimeout>;
  private timer?:ReturnType<typeof setTimeout>;
  private generation=0;
  private running=false;
  private controller?:AbortController;
  private revision=0;
  private failures=0;
  readonly profile:PrivacyProfile;
  constructor(profile:PrivacyProfile){this.profile=profile;}
  snapshot=()=>this.state;
  subscribe=(notify:()=>void)=>{this.listeners.add(notify);return ()=>{this.listeners.delete(notify);};};
  private set(patch:Partial<State>){
    this.state={...this.state,...patch};
    this.listeners.forEach(fn=>fn());
  }
  start(){
    this.running=true;
    void this.reload();
    return ()=>{
      this.running=false;
      ++this.generation;
      ++this.revision;
      clearTimeout(this.timer);
      clearInterval(this.monitor);
      this.monitor=undefined;
      clearTimeout(this.timeCheck);
      this.controller?.abort();
      this.controller=undefined;
      this.state=initial();
    };
  }
  private wake(ms:number){
    clearTimeout(this.timer);
    if(this.running)this.timer=setTimeout(()=>void this.reload(),ms);
  }
  private policy(data:Saved){
    const outside=!inWindow(data.schedule,new Date());
    const changed=this.state.ticket!==data.ticket;
    const reset=this.state.budget?.blocked&&!data.budget?.blocked;
    this.set({...data,outside,...(changed?{activity:noActivity()}:{}),...(changed||reset?{retries:{}}:{})});
    if(changed||outside||data.call||data.paused||data.budget?.blocked||resourcePause(data.resources))this.controller?.abort();
    // Пока есть работа, проверяем защиту и при закрытом окне. Без заданий таймер не нужен.
    if(!data.paused&&data.items.some(it=>!it.paused&&!it.damaged)){
      this.monitor??=setInterval(()=>void this.sample(false),5000);
    }else{
      clearInterval(this.monitor);
      this.monitor=undefined;
    }
    clearTimeout(this.timeCheck);
    if(data.schedule.enabled){
      const tick=()=>{
        if(!this.running)return;
        const outside=!inWindow(this.state.schedule,new Date());
        if(outside!==this.state.outside){
          this.set({outside});
          if(outside)this.controller?.abort();
          else void this.reload();
        }
        this.timeCheck=setTimeout(tick,60030-Date.now()%60000);
      };
      this.timeCheck=setTimeout(tick,60030-Date.now()%60000);
    }
  }
  async sample(graph=true){
    const {ticket,online}=this.state;
    const generation=this.generation;
    if(!this.running||!online||this.sampling)return;
    this.sampling=true;
    const seq=this.revision;
    try{
      const data=await request({op:"traffic",key:"",value:{ticket}});
      if(!this.running||generation!==this.generation||ticket!==this.state.ticket||!isRecord(data)||
        data.profile!==this.profile||data.ticket!==ticket||typeof data.call!=="boolean")return;
      const {incoming,outgoing}=data;
      if(typeof incoming!=="number"||typeof outgoing!=="number"||
        ![incoming,outgoing].every(n=>Number.isSafeInteger(n)&&n>=0))return;
      if(graph)this.set({activity:observe(this.state.activity,{time:performance.now(),incoming,outgoing})});
      if(seq!==this.revision||this.state.busy)return;
      const resources=resourceFrom(data.resources);
      const wasPaused=resourcePause(this.state.resources);
      const budget=resources?.budget;
      if(resources)this.set({resources});
      if(budget&&budget.serial>(this.state.budget?.serial??-1)){
        if(this.state.budget?.blocked&&!budget.blocked){void this.reload();return;}
        this.set({budget});
      }
      if(resourcePause(resources)||data.call)this.controller?.abort();
      if(data.call!==this.state.call||(resources&&wasPaused&&!resourcePause(resources))){void this.reload();return;}
      return !!resources;
    }catch{ /* При закрытии сеанса счётчики не читаются. */ }
    finally{this.sampling=false;}
  }
  budget=(budget:Pick<Budget,"limitMiB"|"mode"|"receiveMiB"|"sendMiB">)=>this.change({op:"budget",key:"",value:{ticket:this.state.ticket,budget}});
  schedule=(schedule:Schedule)=>this.change({op:"schedule",key:"",value:{ticket:this.state.ticket,schedule}});
  reload=async()=>{
    if(!this.running||this.state.busy)return;
    const seq=++this.revision;
    try{
      const data=decode(await request({op:"queue",key:""}),this.profile);
      if(seq!==this.revision)return;
      this.failures=0;
      this.policy(data);
      this.set({online:true});
      this.pump();
    }catch{
      if(seq!==this.revision)return;
      this.set({online:false});
      this.wake(Math.min(30000,1000*2**Math.min(5,this.failures++)));
    }
  };
  enqueue=(plan:MoviePlan)=>{
    if(!plan.remote||!this.state.online)return Promise.resolve(false);
    return this.change({op:"enqueue",key:plan.root,value:{ticket:this.state.ticket,index:plan.car.slice().buffer}});
  };
  control=(action:QueueAction,root="",limit?:number)=>{
    if(action==="remove"){
      if(this.state.active?.root===root)return Promise.resolve(false);
      const stage=this.state.items.find(j=>j.root===root)?.stage;
      return this.change({op:"forget",key:root}).then(async ok=>{
        if(ok&&stage){
          const {clearPartial}=await import("./offlineQueue");
          await clearPartial(stage).catch(()=>{});
        }
        return ok;
      });
    }
    return this.change({op:"control",key:root,value:{ticket:this.state.ticket,action,limit}},action);
  };
  private async change(change:Request,action?:QueueAction){
    if(!this.running||!this.state.online||this.state.busy)return false;
    const epoch=this.generation;
    ++this.revision;
    this.set({busy:true,error:""});
    try{
      // До первого await нужно отправить событие настоящего нажатия кнопки.
      const row=await request(change);
      if(epoch!==this.generation)return false;
      const data=decode(change.op==="forget"?await request({op:"queue",key:""}):row,this.profile);
      if(epoch!==this.generation||data.ticket!==this.state.ticket)return false;
      this.policy(data);
      const retries={...this.state.retries};
      if(change.key)delete retries[change.key];
      const finished=change.op==="enqueue"||action==="site"?this.state.finished.filter(j=>j.root!==change.key):this.state.finished;
      this.set({retries,finished});
      if(action==="pause-all"||(action==="pause"&&change.key===this.state.active?.root))this.controller?.abort();
      return true;
    }catch{
      if(epoch===this.generation)this.set({error:change.op==="enqueue"?
        "Проверьте свободное место и список заданий. В профиле доступно до восьми загрузок.":
        "Не удалось изменить очередь. Проверьте подключение профиля."});
      return false;
    }finally{
      if(epoch===this.generation){
        this.set({busy:false});
        if(this.state.error)void this.reload();else this.pump();
      }
    }
  }
  private pump(){
    const s=this.state;
    if(!this.running||!s.online||s.busy||this.controller||s.paused||s.call||s.outside||s.budget?.blocked||resourcePause(s.resources))return;
    clearTimeout(this.timer);
    let next=Infinity;
    for(const job of s.items){
      if(job.paused||job.damaged)continue;
      const at=s.retries[job.root]?.at??0;
      if(at>Date.now()){next=Math.min(next,at);continue;}
      void this.run(job);
      return;
    }
    if(Number.isFinite(next))this.wake(Math.max(1,next-Date.now()));
  }
  private async run(job:Download){
    const c=this.controller=new AbortController();
    const current=()=>this.controller===c;
    const active:Active={title:job.title,count:job.count,total:job.total,root:job.root,done:job.done,present:job.present,received:0,speed:0};
    this.set({active:{...active}});
    const started=performance.now();
    const rate=()=>effectiveLimit(this.state.limit,this.state.resources);
    const gate=new TrafficGate(rate);
    let verified=job.done;
    let measured=false,advanced=false;
    const transfer:MovieTransfer={
      ticket:this.state.ticket,
      // После сбоя дочитываем первый незавершённый том блоками. Следующий
      // том снова может идти целиком, если это разрешают текущие ограничения.
      limited:()=>!!rate()||!!this.state.budget?.limitMiB||!!this.state.budget?.receiveMiB||(!advanced&&!!this.state.retries[job.root]),
      before:bytes=>gate.charge(bytes,c.signal),
      retryBlock:async attempt=>{
        c.signal.throwIfAborted();
        await sleep(350*2**attempt,c.signal);
        const state=this.state;
        if(!state.online||state.busy||state.budget?.blocked||state.call||state.outside||
           state.paused||resourcePause(state.resources))throw Error("Пауза");
      },
      received:(bytes,position)=>{
        if(!current()||c.signal.aborted)return;
        active.received+=bytes;
        active.speed=Math.round(active.received*1000/Math.max(1,performance.now()-started));
        active.done=verified+position;
        this.set({active:{...active},traffic:this.state.traffic+bytes});
      },
      verified:bytes=>{
        if(measured&&bytes>verified)advanced=true;
        measured=true;
        verified=bytes;
        active.done=bytes;
      },
    };
    try{
      let skipped:number, plan:MoviePlan|undefined;
      if(job.stage){
        const {offlineCopy}=await import("./offlineQueue");
        skipped=await offlineCopy(job.root,job.stage,this.profile,c.signal,transfer,(present,count,done,total,title)=>{
          if(!current())return;
          Object.assign(active,{present,count,done,total,title});
          this.set({active:{...active}});
        });
      }else ({plan,skipped}=await storeMovie(job.root,n=>{
        if(!current())return;
        active.present=Math.min(n,job.count);
        this.set({active:{...active}});
      },c.signal,this.profile,transfer));
      if(!current())return;
      const retries={...this.state.retries};
      delete retries[job.root];
      const receipt={...job,...active,skipped};
      this.set({finished:[receipt,...this.state.finished].slice(0,8),retries,
        items:this.state.items.filter(j=>j.root!==job.root)});
      try{
        if(!plan)return;
        const {cacheVerifiedSite}=await import("./ipfsSiteCache");
        if(current())await cacheVerifiedSite(plan.car,plan.root,this.profile,c.signal);
      }catch{ /* Копия уже закреплена. Кэш браузера можно заполнить при открытии. */ }
    }catch{
      if(current()&&!c.signal.aborted){
        // Увеличиваем интервал только для последовательных сбоев без прогресса.
        const attempt=advanced?1:(this.state.retries[job.root]?.attempt??0)+1;
        const at=Date.now()+Math.min(300000,5000*2**Math.min(6,attempt-1));
        this.set({retries:{...this.state.retries,[job.root]:{attempt,at}}});
      }
    }finally{
      if(current()){
        this.controller=undefined;
        this.set({active:undefined});
        void this.reload();
      }
    }
  }
}
