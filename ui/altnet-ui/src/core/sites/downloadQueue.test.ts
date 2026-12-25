import {afterEach,expect,it,vi} from "vitest";
import {CarReader,CarWriter} from "@ipld/car";
import {CID} from "multiformats/cid";
import {createSitePackage,SITE_CHUNK_BYTES} from "./ipfsSitePackage";
import {readCachedSite} from "./ipfsSiteCache";
import {DownloadQueue,TrafficGate,allowsWarmup} from "./downloadQueue";

const {batch}=vi.hoisted(()=>({batch:vi.fn()}));
vi.mock("../nativeWorkspaceRecords",()=>({workspaceRecords:()=>({linuxSites:true,batch})}));
afterEach(()=>{vi.useRealTimers();batch.mockReset();});
async function archive(roots: CID[], blocks: { cid: CID; bytes: Uint8Array }[]) {
  const { writer, out } = CarWriter.create(roots);
  const reading = (async () => {
    const pieces: Uint8Array[] = [];
    let size = 0;
    for await (const p of out) { pieces.push(p); size += p.length; }
    const result = new Uint8Array(size);
    let offset = 0;
    for (const p of pieces) { result.set(p, offset); offset += p.length; }
    return result;
  })();
  for (const block of blocks) await writer.put(block);
  await writer.close();
  return reading;
}


const item=(root:string)=>({stage:"a".repeat(32),root,title:"",count:0,total:0,done:0,present:0,paused:false});
const state=(root:string)=>({profile:"anon",ticket:1,items:[item(root)],limit:0,paused:false});
const fixture=()=>createSitePackage("Архив",[{path:"index.html",title:"Главная",
  html:"a".repeat(SITE_CHUNK_BYTES)+"b".repeat(SITE_CHUNK_BYTES)+"конец"}]);

it("не переносит накопленный за простой кредит, учитывает новый лимит и прерывает ожидание",async()=>{
  vi.useFakeTimers();
  let rate=256;
  const gate=new TrafficGate(()=>rate);
  const c=new AbortController();
  await vi.advanceTimersByTimeAsync(5000);
  await gate.charge(SITE_CHUNK_BYTES,c.signal);
  const finished=vi.fn();
  const waiting=gate.charge(SITE_CHUNK_BYTES,c.signal).then(finished);
  await vi.advanceTimersByTimeAsync(999);
  expect(finished).not.toHaveBeenCalled();
  await vi.advanceTimersByTimeAsync(1);
  await waiting;
  rate=0;
  await gate.charge(SITE_CHUNK_BYTES,c.signal);
  rate=64;
  const cancelled=gate.charge(SITE_CHUNK_BYTES,c.signal);
  c.abort();
  await expect(cancelled).rejects.toMatchObject({name:"AbortError"});
  expect(vi.getTimerCount()).toBe(0);
});

it("не запускает очередь другого профиля, повторяющиеся или переполненные задания",async()=>{
  const {root}=await fixture();
  for(const payload of [{...state(root),profile:"fast"},{...state(root),items:[item(root),item(root)]},
      {...state(root),items:[{...item(root),done:1}]},{...state(root),limit:-1}]){
    batch.mockResolvedValue([payload]);
    const q=new DownloadQueue("anon"),stop=q.start();
    await q.reload();
    expect(q.snapshot().online).toBe(false);
    expect(q.snapshot().items).toHaveLength(0);
    stop();
  }
  expect(batch.mock.calls.every(([bucket])=>bucket==="media-storage")).toBe(true);
});

it("после обрыва использует проверенные блоки и не открывает незавершённый сайт",async()=>{
  const site=await fixture(),cid=CID.parse(site.root);
  const reader=await CarReader.fromBytes(site.car);
  const data=[];
  for await(const b of reader.blocks())if(!b.cid.equals(cid))data.push(b);
  expect(data).toHaveLength(3);
  const proof=(await reader.get(cid))!;
  const start=await archive([cid],[proof,data[0]]);
  const rest=await archive([cid],[proof,...data.slice(1)]);
  const store=new Map<string,ArrayBuffer>();
  const requested:unknown[]=[];
  let completed=false;
  batch.mockImplementation(async(bucket,changes)=>{
    if(bucket==="altnet-ipfs-site-cache")return changes.map(({op,key,value}:{op:string;key:string;value:ArrayBuffer})=>{
      if(op==="put")store.set(key,value);
      if(op==="delete")store.delete(key);
      return store.get(key);
    });
    const [arg]=changes;
    if(bucket==="media-storage"){
      if(arg.op==="site-done"){
        expect(arg.value.stage).toBe(item(site.root).stage);
        completed=true;
        return [true];
      }
      return [{...state(site.root),items:completed?[]:[item(site.root)]}];
    }
    expect(bucket).toBe("site-transport");
    expect(arg.profile).toBe("anon");
    expect(arg.offlineTicket).toBe(1);
    requested.push(arg.select);
    if(requested.length===2)throw Error("offline");
    return [arg.select==="start"?start.buffer:rest.buffer];
  });
  const first=new DownloadQueue("anon");
  const stop=first.start();
  try{
    await vi.waitFor(()=>expect(first.snapshot().retries[site.root]?.attempt).toBe(1));
    expect(await readCachedSite(site.root,"anon")).toBeNull();
    expect([...store.keys()].every(k=>k.startsWith("partial:"))).toBe(true);
  }finally{stop();}
  const second=new DownloadQueue("anon");
  const end=second.start();
  try{
    await vi.waitFor(()=>expect(second.snapshot().finished[0]?.skipped).toBe(1));
    expect(requested).toEqual(["start",data.slice(1).map(b=>b.cid.toString()),requested[1]]);
    expect([...store.keys()].some(k=>k.startsWith("partial:"))).toBe(false);
    expect((await readCachedSite(site.root,"anon"))?.root).toBe(site.root);
    expect(await readCachedSite(site.root,"fast")).toBeNull();
    expect(second.snapshot().traffic).toBe(data[1].bytes.length+data[2].bytes.length);
  }finally{end();}
  expect(second.snapshot().traffic).toBe(0);
});

it("не блокирует следующие задания при отказе источника и учитывает паузу",async()=>{
  const {root}=await fixture();
  const other=(await createSitePackage("Другое",[{path:"index.html",title:"Другое",html:"x"}])).root;
  const saved={...state(root),items:[item(root),{...item(other),stage:"b".repeat(32)}],paused:true};
  const calls:string[]=[];
  batch.mockImplementation(async(bucket,[arg])=>{
    if(bucket==="media-storage"){
      if(arg.value?.action==="run-all")saved.paused=false;
      if(arg.value?.action==="first")saved.items.reverse();
      if(arg.value?.action==="pause-all")saved.paused=true;
      return [saved];
    }
    if(bucket==="altnet-ipfs-site-cache")return [null];
    calls.push(arg.cid);
    throw Error("offline");
  });
  const q=new DownloadQueue("anon"),stop=q.start();
  try{
    await q.reload();
    expect(calls).toEqual([]);
    expect(await q.control("first",other)).toBe(true);
    expect(await q.control("run-all")).toBe(true);
    await vi.waitFor(()=>expect(calls).toEqual([other,root]));
    expect(await q.control("pause-all")).toBe(true);
    expect(q.snapshot().paused).toBe(true);
    expect(q.snapshot().traffic).toBe(0);
  }finally{stop();}
});


it("продолжает по расписанию, уступает звонку и сохраняет ручную паузу",async()=>{
  const {root}=await fixture();
  const api=await import("./offlineQueue");
  const signals:AbortSignal[]=[];
  const mock=vi.spyOn(api,"offlineCopy").mockImplementation((_cid,_stage,_profile,signal)=>{
    signals.push(signal);
    return new Promise<number>((_,reject)=>signal.addEventListener("abort",()=>reject(signal.reason),{once:true}));
  });
  const saved={...state(root),call:false,schedule:{enabled:true,days:1,start:120,end:121,sharingPaused:false}};
  batch.mockImplementation(async()=>[{...saved,incoming:100,outgoing:20}]);
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-12-14T01:59:59Z"));
  const q=new DownloadQueue("anon"),stop=q.start();
  try{
    await q.reload();
    expect(q.snapshot().outside).toBe(true);
    expect(signals).toHaveLength(0);
    await vi.advanceTimersByTimeAsync(1100);
    await vi.waitFor(()=>expect(signals).toHaveLength(1));
    saved.call=true;
    await q.sample();
    await vi.waitFor(()=>expect(signals[0].aborted).toBe(true));
    expect(q.snapshot().retries).toEqual({});
    saved.paused=true;
    saved.call=false;
    await q.reload();
    expect(signals).toHaveLength(1);
    saved.paused=false;
    await q.reload();
    await vi.waitFor(()=>expect(signals).toHaveLength(2));
    await vi.advanceTimersByTimeAsync(60000);
    expect(signals[1].aborted).toBe(true);
    expect(q.snapshot().outside).toBe(true);
    expect(q.snapshot().retries).toEqual({});
  }finally{stop();mock.mockRestore();}
  expect(vi.getTimerCount()).toBe(0);
});


it("в закрытом центре отменяет фоновый запрос при нехватке места и продолжает после восстановления",async()=>{
  const {root}=await fixture();
  const api=await import("./offlineQueue");
  const signals:AbortSignal[]=[];
  const mock=vi.spyOn(api,"offlineCopy").mockImplementation((_cid,_stage,_profile,signal)=>{
    signals.push(signal);
    return new Promise<number>((_,reject)=>signal.addEventListener("abort",()=>reject(signal.reason),{once:true}));
  });
  const saved={...state(root),limit:2048,call:false,resources:{cpu:25,battery:19,draining:true,free:2000,
    link:"unknown",flags:["battery"],limit:512,hold:false,full:false}};
  batch.mockImplementation(async()=>[structuredClone({...saved,incoming:100,outgoing:20})]);
  vi.useFakeTimers();
  const q=new DownloadQueue("anon"),stop=q.start();
  try{
    await vi.waitFor(()=>expect(signals).toHaveLength(1));
    expect(q.snapshot().resources?.limit).toBe(512);
    expect(q.snapshot().limit).toBe(2048);
    saved.resources.full=true;
    await vi.advanceTimersByTimeAsync(5100);
    expect(signals[0].aborted).toBe(true);
    expect(q.snapshot().retries).toEqual({});
    saved.resources.full=false;
    saved.resources.hold=true;
    await vi.advanceTimersByTimeAsync(5100);
    expect(signals).toHaveLength(1);
    saved.resources.hold=false;
    await vi.advanceTimersByTimeAsync(5100);
    await vi.waitFor(()=>expect(signals).toHaveLength(2));
    expect(q.snapshot().limit).toBe(2048);
    expect(q.snapshot().activity.points).toHaveLength(0);
  }finally{stop();mock.mockRestore();}
  expect(vi.getTimerCount()).toBe(0);
});


it("сбрасывает задержку после сохранения новой части и ограничивает повтор одним томом",async()=>{
  const {root}=await fixture();
  const api=await import("./offlineQueue");
  const limited:boolean[]=[];
  let runs=0;
  const mock=vi.spyOn(api,"offlineCopy").mockImplementation(async(_cid,_stage,_profile,_signal,tx)=>{
    tx.verified(512);
    limited.push(tx.limited());
    if(++runs===3){
      tx.verified(1024);
      limited.push(tx.limited());
    }
    throw Error("Нет связи");
  });
  batch.mockImplementation(async()=>[state(root)]);
  vi.useFakeTimers();
  const q=new DownloadQueue("anon"),stop=q.start();
  try{
    await vi.waitFor(()=>expect(q.snapshot().retries[root]?.attempt).toBe(1));
    await vi.advanceTimersByTimeAsync(5100);
    expect(q.snapshot().retries[root].attempt).toBe(2);
    await vi.advanceTimersByTimeAsync(10100);
    expect(q.snapshot().retries[root].attempt).toBe(1);
    expect(limited).toEqual([false,true,true,false]);
  }finally{stop();mock.mockRestore();}
});

it("сразу повторяет запрос после увеличения исчерпанного лимита",async()=>{
  const {root}=await fixture();
  const api=await import("./offlineQueue");
  const saved={...state(root),budget:{month:"2026-12",limitMiB:1,received:900000,sent:0,serial:1,blocked:false,mode:"auto"}};
  const mock=vi.spyOn(api,"offlineCopy").mockImplementation(async()=>{
    saved.budget={...saved.budget,serial:2,blocked:true};
    throw Error("Блок не помещается");
  });
  batch.mockImplementation(async()=>[structuredClone(saved)]);
  vi.useFakeTimers();
  const q=new DownloadQueue("anon"),stop=q.start();
  try{
    await vi.waitFor(()=>expect(q.snapshot().budget?.blocked).toBe(true));
    expect(mock).toHaveBeenCalledTimes(1);
    expect(q.snapshot().retries[root].at).toBeGreaterThan(Date.now());
    saved.budget={...saved.budget,serial:3,limitMiB:2,blocked:false};
    expect(await q.budget({mode:"auto",limitMiB:2})).toBe(true);
    await vi.waitFor(()=>expect(mock).toHaveBeenCalledTimes(2));
  }finally{stop();mock.mockRestore();}
});

it("после исчерпания лимита ждёт следующего месяца, игнорирует устаревшие показания и сохраняет ручную паузу",async()=>{
  const {root}=await fixture();
  const api=await import("./offlineQueue");
  const signals:AbortSignal[]=[];
  const mock=vi.spyOn(api,"offlineCopy").mockImplementation((_cid,_stage,_profile,signal)=>{
    signals.push(signal);
    return new Promise<number>((_,reject)=>signal.addEventListener("abort",()=>reject(signal.reason),{once:true}));
  });
  const budget={month:"2026-12",limitMiB:1,received:1048576,sent:0,serial:5,blocked:true,mode:"auto"};
  const resources={ram:4000,available:2000,temp:59,cores:4,weak:true,cpu:10,battery:null,
    draining:null,free:5000,link:"stable",flags:["eco"],limit:512,hold:false,full:false,budget};
  const saved={...state(root),call:false,budget,resources,incoming:100,outgoing:0};
  batch.mockImplementation(async()=>[structuredClone(saved)]);
  vi.useFakeTimers();
  const q=new DownloadQueue("anon"),stop=q.start();
  try{
    await q.reload();
    expect(signals).toHaveLength(0);
    resources.budget={...budget,serial:4,blocked:false};
    await q.sample();
    expect(q.snapshot().budget?.blocked).toBe(true);
    saved.budget=resources.budget={...budget,month:"2027-01",received:0,serial:6,blocked:false};
    await vi.advanceTimersByTimeAsync(5100);
    await vi.waitFor(()=>expect(signals).toHaveLength(1));
    expect(q.snapshot().budget?.month).toBe("2027-01");
    saved.paused=true;
    saved.budget=resources.budget={...budget,serial:7};
    await q.reload();
    saved.budget=resources.budget={...budget,serial:8,limitMiB:0,blocked:false};
    await q.reload();
    expect(signals[0].aborted).toBe(true);
    expect(signals).toHaveLength(1);
  }finally{stop();mock.mockRestore();}
  expect(vi.getTimerCount()).toBe(0);
});

it("AltWave готовит оглавление только при достаточном запасе ресурсов",()=>{
  const resources={battery:85,draining:false,free:2**30,link:"stable" as const,limit:0,flags:[],cpu:15,hold:false,full:false};
  const normal={...new DownloadQueue("anon").snapshot(),resources,online:true};
  expect(allowsWarmup(normal)).toBe(true);
  for(const partial of [{online:false},{resources:null},{call:true},{paused:true},{outside:true},{busy:true},{limit:64}])
    expect(allowsWarmup({...normal,...partial})).toBe(false);
  for(const partial of [{battery:30},{draining:true},{hold:true},{full:true},{link:"slow" as const},{weak:true},{limit:256}])
    expect(allowsWarmup({...normal,resources:{...resources,...partial}})).toBe(false);
  const base={month:"2026-12",limitMiB:0,mode:"auto" as const,received:0,sent:0,blocked:false,serial:1};
  for(const option of [{mode:"eco" as const},{blocked:true},{limitMiB:1},{receiveMiB:1}]){
    const budget={...base,...option};
    expect(allowsWarmup({...normal,budget})).toBe(false);
    expect(allowsWarmup({...normal,resources:{...resources,budget}})).toBe(false);
  }
});
