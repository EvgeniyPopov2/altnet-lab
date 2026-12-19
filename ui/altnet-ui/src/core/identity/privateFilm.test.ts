import {describe,expect,it,vi} from "vitest";
import {movieIndex,privateFilm} from "./privateFilm";
import {PART} from "./attachmentCrypto";

vi.mock("../sites/videoReader",()=>({videoReader:async(file:{read:(a:number,b:number)=>Promise<Uint8Array>})=>{
  const [height]=await file.read(0,1);
  return {height,duration:8,part:async()=>({bytes:new Uint8Array([height])}),dispose(){}};
}}));

function fixture(){
  const raw=new Uint8Array(20*PART);
  const levels=[{height:120,sizes:Array(6).fill(PART)},{height:240,sizes:Array(6).fill(2*PART)}];
  const info=new TextEncoder().encode(JSON.stringify({ms:48000,levels}));
  raw.set(new TextEncoder().encode("ALTVOD1\n"));
  new DataView(raw.buffer).setUint32(8,info.length);
  raw.set(info,12);
  let pos=12+info.length;
  for(const l of levels)for(const n of l.sizes){raw[pos]=l.height;pos+=n;}
  return raw;
}

describe("Защищённое видео",()=>{
  it("не принимает повреждённое оглавление и пересечение с концом файла",()=>{
    const raw=fixture();
    const idx=movieIndex(raw,raw.length);
    expect(idx.levels.map(l=>l.height)).toEqual([120,240]);
    expect(()=>movieIndex(raw,idx.original)).toThrow();
    expect(()=>movieIndex(raw.subarray(0,24),raw.length)).toThrow();
    raw[3]^=1;
    expect(()=>movieIndex(raw,raw.length)).toThrow();
    raw[3]^=1;
    new DataView(raw.buffer).setUint32(8,65537);
    expect(()=>movieIndex(raw,raw.length)).toThrow();
  });
  it("не скачивает промежуток при перемотке, меняет разрешение и затирает временные данные",async()=>{
    const raw=fixture(),requests:number[][]=[],scratch:Uint8Array[]=[];
    const closed=vi.fn();
    const player=privateFilm(raw.length,async(i,n)=>{
      requests.push([i,n]);
      return raw.slice(i*PART,n*PART).buffer;
    },async data=>{scratch.push(data);return data.slice();},()=>{},closed);
    const auto={reserve:14,rate:1,stalled:false};
    expect((await player.part(0)).quality).toBe(0);
    expect(requests).toEqual([[0,1],[1,2]]);
    expect((await player.part(40.4)).start).toBe(40);
    expect(requests.at(-1)).toEqual([5,7]);
    await player.part(0);
    await player.part(8.001,-1,auto);
    expect((await player.part(16.001,-1,auto)).quality).toBe(1);
    expect((await player.part(24.001,-1,{...auto,stalled:true})).quality).toBe(0);
    expect((await player.part(0,1)).quality).toBe(1);
    expect(scratch.every(b=>b.every(x=>!x))).toBe(true);
    player.dispose();player.dispose();
    expect(closed).toHaveBeenCalledOnce();
    await expect(player.part(0)).rejects.toThrow();
  });
  it("не отдаёт кадры после снятия доступа или отказа сканера",async()=>{
    const raw=fixture();
    for(const revoke of [true,false]){
      let active=true;
      const check=()=>{if(!active)throw Error("revoked");};
      const player=privateFilm(raw.length,async(i,n)=>raw.slice(i*PART,n*PART).buffer,
        async data=>{if(!revoke)throw Error("blocked");active=false;return data.slice();},check,()=>{});
      await expect(player.part(0)).rejects.toThrow(revoke?"revoked":"blocked");
      player.dispose();
    }
  });
});
