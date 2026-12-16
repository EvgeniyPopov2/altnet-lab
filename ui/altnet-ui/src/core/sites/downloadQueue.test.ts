import {afterEach,expect,it,vi} from "vitest";
import {CarReader,CarWriter} from "@ipld/car";
import {CID} from "multiformats/cid";
import {createSitePackage,SITE_CHUNK_BYTES} from "./ipfsSitePackage";
import {readCachedSite} from "./ipfsSiteCache";
import {DownloadQueue,TrafficGate} from "./downloadQueue";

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
