import {DownloadWindow,InterruptedRead,type RangeSample} from "./downloadWindow";
import {stripeWidth,threshold,type Provider} from "./stripes";

type Fragment=[number,Uint8Array];
type Range={
  part:number;span:number;sample:RangeSample;
  done:Map<number,{peer:Provider;bytes:Uint8Array}>;
  pending:Set<number>;tried:Set<Provider>;retry:Set<Provider>;
};
type Result={peer:Provider;range:Range;data?:ArrayBuffer;error?:unknown};
type Read=(p:Provider,part:number,span:number)=>Promise<ArrayBuffer>;
export type ReadSlots=()=>0|1|2;
// Занятость у получателя известна без запроса состояния чужой машины.
// В одном сеансе параллельные загрузки видят объём работы друг друга.
// После ответа счётчик освобождается, между профилями сведения не переходят.
const workloads=new WeakMap<AbortSignal,Map<string,number>>();
export function routeLoad(session:AbortSignal,profile:"fast"|"anon"){
  let counters=workloads.get(session);
  if(!counters){
    counters=new Map();
    workloads.set(session,counters);
  }
  const bytes=counters;
  const key=(p:Provider)=>profile+":"+p.id+":"+p.device;
  return {
    pending:(p:Provider)=>bytes.get(key(p))??0,
    async run(p:Provider,size:number,read:()=>Promise<ArrayBuffer>){
      const k=key(p);
      bytes.set(k,(bytes.get(k)??0)+size);
      try{return await read();}
      finally{
        const rest=(bytes.get(k)??0)-size;
        if(rest>0)bytes.set(k,rest);
        else bytes.delete(k);
      }
    }
  };
}

type Config={
  peers:Provider[];lanes:3|6;from:number;total:number;window:DownloadWindow;
  extend?:()=>Promise<Provider[]>;
  read:Read;slots?:ReadSlots;check:()=>void;load?:ReturnType<typeof routeLoad>;
};

// До двух соседних диапазонов шифротекста и двух запросов на весь файл.
// Получатель возобновляет генератор только после проверки и записи порции.
export async function* readRanges({peers,lanes,from,total,window,read,extend,slots=()=>2,check,load}:Config){
  if(!Number.isSafeInteger(from)||from<0||!Number.isSafeInteger(total)||total>16384||from>total||
     (lanes!==3&&lanes!==6))throw Error("Некорректный диапазон.");
  const need=threshold(lanes),width=stripeWidth(lanes);
  const eligible=(p:Provider)=>(p.lanes??3)===lanes&&Number.isInteger(p.lane)&&p.lane!>=0&&p.lane!<lanes;
  const candidates=peers.filter(eligible);
  const failed=new Set<Provider>();
  const active=new Map<Provider,Promise<Result>>();
  const ranges:Range[]=[];
  let cursor=from;
  function open(){
    const span=window.span(total-cursor);
    const range:Range={part:cursor,span,sample:{slowest:Infinity,stalled:false},
      done:new Map(),pending:new Set(),tried:new Set(),retry:new Set()};
    cursor+=span;
    ranges.push(range);
    return range;
  }
  function next(range:Range){
    if(range.done.size+range.pending.size>=need)return;
    const occupied=[...active.keys()];
    // Не ставим второй запрос в очередь того же устройства. У разных
    // устройств одного владельца по возможности не занимаем оба места.
    const options=candidates.filter(p=>!failed.has(p)&&!range.tried.has(p)&&
      !range.done.has(p.lane!)&&!range.pending.has(p.lane!)&&
      !occupied.some(b=>b.device===p.device));
    const ordered=window.order(options,p=>load?.pending(p)??0,width*range.span);
    const free=ordered.filter(p=>!occupied.some(b=>b.id===p.id));
    const distinct=new Map<number,Provider>();
    for(const peer of [...free,...ordered]){
      if(!distinct.has(peer.lane!))distinct.set(peer.lane!,peer);
      if(distinct.size+range.done.size+range.pending.size===need)break;
    }
    const group=[...distinct.values()];
    // В выбранной по скорости группе сначала используем соединение,
    // которому грозит закрытие за 12 с простоя. Транспорт сам решает,
    // можно ли повторно использовать поток. Для остальных начинаем
    // долгие чтения текущей порции раньше, следующую берём по скорости.
    const now=performance.now();
    const cost=(p:Provider)=>window.times.get(p)?.duration??0;
    const reserve=Math.max(3000,11000-Math.max(...group.map(cost)));
    const urgent=(p:Provider)=>{
      const age=now-(window.times.get(p)?.finished??-Infinity);
      return age>=reserve&&age<12000?age:0;
    };
    group.sort((a,b)=>urgent(b)-urgent(a)||(range===ranges[0]?cost(b)-cost(a):0));
    return group[0];
  }
  function start(range:Range,peer:Provider){
    check();
    const {part,span}=range;
    range.tried.add(peer);
    range.pending.add(peer.lane!);
    const started=performance.now();
    // Отказ сохраняется как результат. После отмены или ошибки GCM
    // уже запущенное чтение не создаёт новых запросов и не пишет на диск.
    const request=()=>read(peer,part,span);
    active.set(peer,window.measure(peer,width*span,()=>load?load.run(peer,width*span,request):request(),range.sample).then(data=>{
      const finished=performance.now(),duration=finished-started;
      window.times.set(peer,{finished,duration:(duration+(window.times.get(peer)?.duration??duration))/2});
      return {peer,range,data};
    },error=>({peer,range,error})));
  }
  while(cursor<total||ranges.length){
    check();
    const capacity=slots();
    if(!capacity)throw Error("Получение приостановлено.");
    const head=ranges[0]??open();
    if(head.done.size===need){
      const pair:Fragment[]=Array.from(head.done,([lane,r])=>[lane,r.bytes]);
      yield {part:head.part,span:head.span,pair,sources:[...head.done.values()].map(v=>v.peer)};
      ranges.shift();
      window.advance(width,head.sample);
      continue;
    }
    while(active.size<capacity){
      const primary=next(head);
      if(primary){start(head,primary);continue;}
      // Никогда не опережаем незакрытую брешь или паузу после сбоя.
      if(capacity<2||head.pending.size+head.done.size!==need||!head.pending.size)break;
      const tail=ranges[1]??(cursor<total?open():undefined);
      if(!tail)break;
      const peer=next(tail);
      if(!peer)break;
      start(tail,peer);
    }
    if(!active.size){
      // После раннего старта опрашиваем резерв до повтора пропавшего
      // маршрута. Все чтения завершены, уже полученные доли остаются у нас.
      if(extend){
        const others=await extend();
        check();
        extend=undefined;
        for(const p of others){
          if(eligible(p)&&!candidates.some(q=>q.id===p.id&&q.device===p.device))candidates.push(p);
        }
        continue;
      }
      const retry=[...head.retry].filter(p=>!failed.has(p)&&!head.done.has(p.lane!));
      if(new Set(retry.map(p=>p.lane)).size+head.done.size<need)return;
      await window.retry();
      for(const peer of retry)head.tried.delete(peer);
      head.retry.clear();
      continue;
    }
    const {peer,range,data,error}=await Promise.race(active.values());
    active.delete(peer);
    range.pending.delete(peer.lane!);
    check();
    if(data)range.done.set(peer.lane!,{peer,bytes:new Uint8Array(data)});
    else if(error instanceof InterruptedRead)range.retry.add(peer);
    else failed.add(peer);
  }
}
