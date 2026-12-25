import {afterEach,beforeEach,expect,it,vi} from "vitest";
import {filmVolume} from "./film";
import {createSitePackage} from "./ipfsSitePackage";
import {saveVideo,playOfflineVideo,savedVideos,removeVideo} from "./offlineVideo";
import {keyFor,type Op,type Vault} from "./offlineMusic";

const batch=vi.hoisted(()=>vi.fn());
vi.mock("../nativeWorkspaceRecords",()=>({workspaceRecords:()=>({linuxSites:true,batch})}));


const parts=await Promise.all(["a","bb"].map(s=>filmVolume(new Blob([s]),0)));
const [first,second]=parts.map(p=>p.cid.toString());
const rows=parts.map((p,i)=>({height:i?720:360,duration:20,container:"webm" as const,
  size:i+1,parts:[p.cid],chunks:p.chunks}));
const site=await createSitePackage("Запись",[{path:"index.html",title:"Запись",html:'<video src="alt-film:0:"></video>'}],
  new Map([["index.html",rows]]));
const {root,car}=site;
const index=car.slice().buffer;

const saved=new Map<string,unknown>(),network:string[]=[];
const transfer={limited:()=>true,before:vi.fn(),retryBlock:vi.fn(),received:vi.fn(),verified:vi.fn()};
function setup(profile:"anon"|"fast"="anon"){
  const ctrl=new AbortController();
  const v:Vault={profile,scope:"1".repeat(64),signal:ctrl.signal,section:"video",
    check(){ctrl.signal.throwIfAborted();},cipher:async(_mode,text)=>text};
  return {ctrl,v};
}
beforeEach(()=>{
  vi.stubGlobal("navigator",{});
  saved.clear();network.length=0;
  batch.mockReset().mockImplementation(async(bucket,ops)=>{
    if(bucket==="site-transport"){
      const [{volume}]=ops;
      network.push(volume??root);
      if(!volume)return [index];
      return [(await parts[volume===first?0:1].car()).slice().buffer];
    }
    expect(bucket).toBe("altnet-offline-audio");
    expect(ops.length).toBeLessThanOrEqual(12);
    return ops.map(({op,key,value}:Op)=>{
      if(op==="read")return saved.get(key);
      if(op==="delete")return saved.delete(key);
      if(op==="add"&&saved.has(key))throw Error("collision");
      saved.set(key,value);
    });
  });
});
afterEach(()=>vi.unstubAllGlobals());
it("сохраняет обе версии, изолирует профили, не читает сеть при воспроизведении",async()=>{
  const {v,ctrl}=setup();
  await saveVideo(v,root,ctrl.signal,transfer,()=>512);
  expect(await savedVideos(setup("fast").v)).toEqual([]);
  await expect(savedVideos({...v,section:"music"})).rejects.toThrow();
  const rows=await savedVideos(v);
  expect(rows[0]).toMatchObject({height:720,done:2,parts:2});
  expect(rows[0]).not.toHaveProperty("secret");
  const player=await playOfflineVideo(v,root,ctrl.signal);
  expect(player.levels).toEqual([360,720]);
  const file=player.loadMedia.film!.file(1,()=>true);
  expect(await file.read(0,2)).toEqual(new Uint8Array([98,98]));
  expect(network).toEqual([root,first,second]);
  await removeVideo(v,root);
  expect(await savedVideos(v)).toEqual([]);
  expect(saved.size).toBe(1);
});
it("после остановки продолжает со второго тома и не выдаёт неполный файл",async()=>{
  const {v,ctrl}=setup();
  await expect(saveVideo(v,root,ctrl.signal,{...transfer,verified:f=>{if(f===.5)ctrl.abort();}},()=>null)).rejects.toThrow();
  const next=setup();
  await expect(playOfflineVideo(next.v,root,next.ctrl.signal)).rejects.toThrow();
  expect((await savedVideos(next.v))[0].done).toBe(1);
  await saveVideo(next.v,root,next.ctrl.signal,transfer,()=>null);
  expect(network).toEqual([root,first,root,second]);
});
it("отклоняет подменённый том без попытки получить материал из сети",async()=>{
  const {v,ctrl}=setup();
  await saveVideo(v,root,ctrl.signal,transfer,()=>null);
  saved.set(await keyFor(v,root,1),saved.get(await keyFor(v,root,2)));
  const player=await playOfflineVideo(v,root,ctrl.signal);
  await expect(player.loadMedia.film!.file(0,()=>true).read(0,1)).rejects.toThrow();
  expect(network).toEqual([root,first,second]);
});
it("проверяет остаток в МиБ до получения данных видео",async()=>{
  const {v,ctrl}=setup();
  await expect(saveVideo(v,root,ctrl.signal,transfer,()=>67)).rejects.toThrow(/Мало места/);
  expect(network).toEqual([root]);
  expect(saved.size).toBe(0);
});
it("повторяет только потерянный запрос и не дублирует готовую запись",async()=>{
  const {v,ctrl}=setup();
  const normal=batch.getMockImplementation()!;
  const retry=vi.fn();
  let failed=false;
  batch.mockImplementation(async(bucket,ops)=>{
    if(bucket==="site-transport"&&ops[0].volume===second&&!failed){
      failed=true;
      throw Error("offline");
    }
    return normal(bucket,ops);
  });
  await saveVideo(v,root,ctrl.signal,{...transfer,retryBlock:retry},()=>512);
  expect(retry).toHaveBeenCalledExactlyOnceWith(0);
  await saveVideo(v,root,ctrl.signal,transfer,()=>512);
  expect(await savedVideos(v)).toHaveLength(1);
  expect(network).toEqual([root,first,second]);
});
it("не воскрешает копию при удалении между томами",async()=>{
  const {v,ctrl}=setup();
  const normal=batch.getMockImplementation()!;
  batch.mockImplementation(async(bucket,ops)=>{
    if(bucket==="site-transport"&&ops[0].volume===second)await removeVideo(v,root);
    return normal(bucket,ops);
  });
  await expect(saveVideo(v,root,ctrl.signal,transfer,()=>512)).rejects.toThrow();
  expect(await savedVideos(v)).toEqual([]);
  expect(saved.size).toBe(1);
});
it("отказывает при неверном CID без повторов и позволяет удалить остаток",async()=>{
  const {v,ctrl}=setup();
  const normal=batch.getMockImplementation()!;
  const retry=vi.fn();
  batch.mockImplementation(async(bucket,ops)=>{
    if(bucket==="site-transport"&&ops[0].volume===second)return [(await parts[0].car()).slice().buffer];
    return normal(bucket,ops);
  });
  await expect(saveVideo(v,root,ctrl.signal,{...transfer,retryBlock:retry},()=>512)).rejects.toThrow();
  expect(retry).not.toHaveBeenCalled();
  expect((await savedVideos(v))[0].done).toBe(1);
  await removeVideo(v,root);
  expect(await savedVideos(v)).toEqual([]);
});
