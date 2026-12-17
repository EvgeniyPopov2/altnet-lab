import {it,expect,vi} from "vitest";
import {BLOCK,VOLUME,filmFile,filmVolume,mergeVolumes} from "./film";
import {createSitePackage,filmIndex,openSitePage} from "./ipfsSitePackage";

it("ограничивает опережение HD восемью блоками и не переходит границу тома",async()=>{
  const data=new Blob(Array.from({length:34},(_,i)=>new Uint8Array(BLOCK).fill(i)));
  const volumes=await Promise.all([0,1].map(n=>filmVolume(data,n)));
  const all=await Promise.all(volumes.map(v=>v.car()));
  const select=vi.fn(async(_ids:string[],{volume}:{volume:string})=>{
    if(_ids.length>2)throw new Error("Слишком много CID в запросе");
    const i=volumes.findIndex(v=>v.cid.toString()===volume);
    return all[i];
  });
  const sample=vi.fn();
  const file=filmFile({container:"webm",duration:20,height:1080,size:data.size,
    parts:volumes.map(v=>v.cid),chunks:volumes.flatMap(v=>v.chunks)},new ArrayBuffer(0),select,()=>true,sample);
  expect(await file.read(0,1)).toEqual(new Uint8Array([0]));
  expect(select.mock.calls[0][0]).toHaveLength(2);
  file.planRead!(100*VOLUME);
  expect(await file.read(2*BLOCK,2*BLOCK+1)).toEqual(new Uint8Array([2]));
  expect(select).toHaveBeenCalledTimes(5);
  expect(select.mock.calls.slice(1).map(([ids])=>ids.length)).toEqual([2,2,2,2]);
  expect(new Set(select.mock.calls.slice(1).flatMap(([ids])=>ids)).size).toBe(8);
  expect(sample.mock.calls.slice(1).map(([size])=>size)).toEqual([2*BLOCK,2*BLOCK,2*BLOCK,2*BLOCK]);
  await file.read(BLOCK*4,BLOCK*4+10);
  expect(sample).toHaveBeenCalledTimes(5);
  expect(await file.read(VOLUME-2*BLOCK,VOLUME-2*BLOCK+1)).toEqual(new Uint8Array([30]));
  expect(select.mock.calls[5][0]).toHaveLength(2);
  expect(select.mock.calls[5][1].volume).toBe(volumes[0].cid.toString());
  expect(await file.read(VOLUME-1,VOLUME+1)).toEqual(new Uint8Array([31,32]));
  expect(select.mock.calls[6][1].volume).toBe(volumes[1].cid.toString());
  file.planRead!(Infinity);
  await file.read(BLOCK*10,BLOCK*10+1);
  expect(select.mock.calls[7][0]).toHaveLength(2);
});

it.each(["повреждение", "закрытие"])("останавливает план HD, если во второй паре произошло %s",async cause=>{
  const data=new Blob(Array.from({length:8},(_,i)=>new Uint8Array(BLOCK).fill(i)));
  const volume=await filmVolume(data,0);
  const car=await volume.car();
  const ids=volume.chunks.map(c=>c.toString());
  let active=true, requests=0;
  const sample=vi.fn();
  const fetchPair=vi.fn(async(keys:string[])=>{
    const bytes=new Uint8Array(await mergeVolumes([car.slice().buffer],volume.cid.toString(),keys));
    if(++requests===2){
      if(cause==="закрытие")active=false;
      else bytes[bytes.length-1]^=1;
    }
    return bytes;
  });
  const file=filmFile({container:"mp4",size:data.size,height:1080,duration:20,
    parts:[volume.cid],chunks:volume.chunks},new ArrayBuffer(0),fetchPair,()=>active,sample);
  file.planRead!(8*BLOCK);
  await expect(file.read(0,1)).rejects.toThrow(cause==="закрытие"?"закрыта":"Повреждено");
  expect(fetchPair.mock.calls.map(([keys])=>keys)).toEqual([ids.slice(0,2),ids.slice(2,4)]);
  expect(sample).toHaveBeenCalledTimes(1);
  if(!active)return;
  // Первая пара проверена. Вторая не попала ни в замеры, ни в кэш.
  file.planRead!(2*BLOCK);
  expect(await file.read(0,1)).toEqual(new Uint8Array([0]));
  expect(await file.read(2*BLOCK,2*BLOCK+1)).toEqual(new Uint8Array([2]));
  expect(fetchPair).toHaveBeenCalledTimes(3);
  expect(fetchPair.mock.calls[2][0]).toEqual(ids.slice(2,4));
  expect(sample).toHaveBeenCalledTimes(2);
});

it.each([
  ["1",[0]], ["2",[0,1]], ["9",[0,3]], ["02",[0,3]], ["https://invalid",[0,3]]
] as const)("ограничивает стартовую подсказку %s и сверяет данные по CID", async(hint,expected)=>{
  const data=new Blob(Array.from({length:4},(_,i)=>new Uint8Array(BLOCK).fill(i+1)));
  const v=await filmVolume(data,0);
  const bytes=await v.car();
  const ids=v.chunks.map(c=>c.toString());
  const track={container:"webm" as const,duration:20,height:360,size:data.size,parts:[v.cid],chunks:v.chunks};
  const html='<video src="alt-film:0:" data-alt-head="'+hint+'"></video>';
  const movie=await createSitePackage("Старт",[{title:"Старт",path:"index.html",html}],new Map([["index.html",[track]]]));
  const index=await filmIndex(movie.car,movie.root);
  expect(index.startBlocks).toBe(hint==="1"?1:hint==="2"?2:0);
  const calls:string[][]=[];
  const page=await openSitePage(movie.root,"index.html",async(select,ctx)=>{
    if(!ctx)return movie.car;
    if(!Array.isArray(select))throw Error();
    expect(ctx.volume).toBe(v.cid.toString());
    calls.push(select);
    return bytes;
  });
  const reader=page.loadMedia!.film!.file(0,()=>true);
  expect(await reader.read(0,1)).toEqual(new Uint8Array([1]));
  expect(calls).toEqual([expected.map(i=>ids[i])]);
  // Ложная подсказка о расположении индекса не препятствует запросу хвоста.
  expect(await reader.read(data.size-1,data.size)).toEqual(new Uint8Array([4]));
  bytes[bytes.length-1]^=1;
  await expect(page.loadMedia!.film!.file(0,()=>true).read(0,1)).rejects.toThrow("Повреждено");
});
