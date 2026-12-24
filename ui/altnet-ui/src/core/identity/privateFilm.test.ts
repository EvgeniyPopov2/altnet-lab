import {afterEach,describe,expect,it,vi} from "vitest";
import {movieIndex,privateFilm,previewSession} from "./privateFilm";
import {PART,linkedReader,attachmentCrypto,fileDigest} from "./attachmentCrypto";
import {keypair} from "./accountCrypto";
import {device} from "./accountRoster";
import {fileTransfer,peerTag} from "./fileTransfer";
import {accountService} from "./accountService";
import * as bridge from "../nativeWorkspaceRecords";
afterEach(()=>vi.restoreAllMocks());

vi.mock("../sites/videoReader",()=>({videoReader:async(file:{read:(a:number,b:number)=>Promise<Uint8Array>})=>{
  const [height]=await file.read(0,1);
  return {height,duration:8,part:async()=>({bytes:new Uint8Array([height])}),dispose(){}};
}}));

function fixture(three=false){
  const raw=new Uint8Array(20*PART);
  const levels=[{height:120,sizes:Array(6).fill(PART)},{height:240,sizes:Array(6).fill(2*PART)}];
  if(three)levels.splice(1,0,{height:180,sizes:Array(6).fill(PART/4)});
  const info=new TextEncoder().encode(JSON.stringify({ms:48000,levels}));
  raw.set(new TextEncoder().encode("ALTVOD1\n"));
  new DataView(raw.buffer).setUint32(8,info.length);
  raw.set(info,12);
  let pos=12+info.length;
  for(const l of levels)for(const n of l.sizes){raw[pos]=l.height;pos+=n;}
  return raw;
}

describe("Защищённое видео",()=>{
  it("запрашивает только нужные блоки по подписанному допуску и повторно проверяет права даже на кэше",async()=>{
    async function endpoint(){
      const key=await keypair(),d=await device(key.x,"Local");
      return {key,person:{id:d.id,name:"Lab",callsign:"T",revision:1,profile:"fast" as const,fingerprint:d.id,devices:[d]},device:d.id};
    }
    const a=await endpoint(),b=await endpoint(),holder=await endpoint();
    const box=attachmentCrypto(a.key,a,b,()=>{});
    const raw=fixture(),writer=await box.writer(raw.length,await fileDigest(raw),"film");
    const parts:ArrayBuffer[]=[];
    for(let i=0;i<raw.length;i+=8*PART){
      const encrypted=await writer.encrypt(raw.slice(i,i+8*PART));
      for(let j=0;j<encrypted.byteLength;j+=PART+16)parts.push(encrypted.slice(j,j+PART+16));
    }
    const {meta,contentKey}=await box.link(writer.id,writer.header,true);
    const ctrl=new AbortController();
    const keeper={id:holder.device,device:holder.device};
    const grant="test-read-only";
    let granted=true,scanned=0,chunk=new Uint8Array();
    const refresh=async()=>{if(!granted)throw Error("revoked");};
    vi.spyOn(accountService,"fileContact").mockReturnValue({box,check:()=>{},owner:a.device,signal:ctrl.signal});
    vi.spyOn(accountService,"linkedRead").mockResolvedValue({meta,grant,refresh,sent:true,
      holders:[await peerTag(keeper)],decrypt:await linkedReader(meta,contentKey,()=>{})});
    vi.spyOn(accountService,"getSnapshot").mockReturnValue({profiles:{fast:{contacts:[holder.person,b.person]}},
      reputation:{fast:[{kind:"person",id:holder.device,mark:"trusted"}]}} as unknown as ReturnType<typeof accountService.getSnapshot>);
    const calls:number[]=[];
    const batch=async(bucket:string,[{key,value}]:{key:string;value:{device:string;grant?:string;keeper?:boolean;
      part:number;span?:number;phase:string;bytes:ArrayBuffer}}[])=>{
      expect(bucket).toBe("contact-attachments");
      if(key==="flow"){
        if(value.phase==="write"){chunk=new Uint8Array(value.bytes);return [true];}
        if(value.phase==="poll"){scanned++;return [{size:chunk.length}];}
        if(value.phase==="read")return [chunk.slice().buffer];
        expect(["open","close"]).toContain(value.phase);
        return [true];
      }
      expect(value.grant).toBe(grant);
      expect(value.keeper).toBe(true);
      expect(value.device).toBe(keeper.device);
      if(key==="list")return [new TextEncoder().encode("{}").buffer];
      expect(key).toBe("pull");
      const out=new Uint8Array((value.span??1)*(PART+16));
      for(let i=0;i<(value.span??1);i++){
        const at=value.part+i;
        calls.push(at);
        out.set(new Uint8Array(parts[at]),i*(PART+16));
      }
      return [out.buffer];
    };
    vi.spyOn(bridge,"workspaceRecords").mockReturnValue({linuxSites:true,batch} as unknown as ReturnType<typeof bridge.workspaceRecords>);
    const api=fileTransfer("fast",b.device,b.device,ctrl.signal,"dm",undefined,true);
    const player=await api.watch({by:a.device,id:meta.id});
    try{
      expect(calls).toEqual([]);
      expect((await player.part(0,0)).end).toBe(8);
      expect((await player.part(40,0)).start).toBe(40);
      expect(calls).toEqual([0,1,5,6]);
      expect(scanned).toBe(2);
      granted=false;
      await expect(player.part(40,0)).rejects.toThrow("revoked");
      expect(scanned).toBe(2);
    }finally{player.dispose();ctrl.abort();}
  });
  it("закрывает сканер в простое и запускает снова до проверки следующего фрагмента",async()=>{
    vi.useFakeTimers();
    const flow={beginPreview:vi.fn(async()=>{}),close:vi.fn(async()=>{})};
    const session=previewSession(flow);
    const read=vi.fn(async()=>({end:8,duration:48}));
    try{
      await session.run(read);
      await vi.advanceTimersByTimeAsync(8000);
      await session.run(read);
      expect(flow.beginPreview).toHaveBeenCalledOnce();
      await vi.advanceTimersByTimeAsync(11000);
      expect(flow.close).toHaveBeenCalledOnce();
      await session.run(read);
      session.suspend();
      expect(flow.close).toHaveBeenCalledTimes(2);
      await session.run(async()=>({end:48,duration:48}));
      expect(flow.close).toHaveBeenCalledTimes(3);
      flow.beginPreview.mockRejectedValueOnce(Error("offline"));
      await expect(session.run(read)).rejects.toThrow("offline");
      expect(read).toHaveBeenCalledTimes(3);
      session.dispose();
      await expect(session.run(read)).rejects.toThrow();
    }finally{vi.useRealTimers();}
  });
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
  it.each([[70,false,1],[70,true,0],[5000,false,0]] as const)(
    "подбирает дорожку при перемотке с задержкой %i и остановкой %s",async(delay,stalled,expected)=>{
      const raw=fixture(true);
      let now=0;
      vi.spyOn(performance,"now").mockImplementation(()=>now);
      const player=privateFilm(raw.length,async(i,n)=>{
        now+=(n-i)*delay;
        return raw.slice(i*PART,n*PART).buffer;
      },async x=>x.slice(),()=>{},()=>{});
      try{
        expect((await player.part(33,2)).quality).toBe(2);
        const back=await player.part(4,-1,{reserve:0,rate:1,stalled});
        expect(back.start).toBe(0);
        expect(back.quality).toBe(expected);
      }finally{player.dispose();}
    });
  it("оставляет низкое качество при медленной сети, повышает его после ускорения и учитывает запас",async()=>{
    const raw=fixture();
    let now=0,delay=6000;
    const clock=vi.spyOn(performance,"now").mockImplementation(()=>now);
    const player=privateFilm(raw.length,async(i,n)=>{
      now+=(n-i)*delay;
      return raw.slice(i*PART,n*PART).buffer;
    },async x=>x.slice(),()=>{},()=>{});
    const auto={reserve:14,rate:1,stalled:false};
    try{
      // При шести секундах на блок даже полный буфер не оправдывает переход.
      for(const at of [0,8,16])expect((await player.part(at,-1,auto)).quality).toBe(0);
      delay=1000;
      expect((await player.part(24,-1,auto)).quality).toBe(0);
      expect((await player.part(32,-1,auto)).quality).toBe(1);
      expect((await player.part(40,-1,{...auto,reserve:1})).quality).toBe(0);
    }finally{
      clock.mockRestore();
      player.dispose();
    }
  });
  it("игнорирует опоздавшие блоки после закрытия и не отправляет их декодеру",async()=>{
    const raw=fixture().slice(0,PART);
    let resolve!:(bytes:ArrayBuffer)=>void;
    const screen=vi.fn();
    const player=privateFilm(20*PART,()=>new Promise(r=>{resolve=r;}),screen,()=>{},()=>{});
    const pending=player.part(0);
    player.dispose();
    resolve(raw.buffer);
    await expect(pending).rejects.toThrow("закрыт");
    expect(screen).not.toHaveBeenCalled();
    expect(raw.every(x=>x===0)).toBe(true);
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
