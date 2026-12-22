import { afterEach, describe, expect, it, vi } from "vitest";
import { keypair } from "./accountCrypto";
import { device, type Persona } from "./accountRoster";
import { attachmentCrypto, fileDigest, linkedReader, MAX_FILE, PART } from "./attachmentCrypto";
import {clearKeeperAvailability,keeperAvailability,prioritizeViewing,refreshKeeperAvailability} from "./keeperAvailability";
import { accountService } from "./accountService";
import { fileTransfer,peerTag,type Held } from "./fileTransfer";
import * as records from "../nativeWorkspaceRecords";
import {joinLanes,WIDTH,xorLanes} from "./stripes";

async function identity(name:string) {
  const secret=await keypair();
  const local=await device(secret.x,name);
  const person:Persona={name,profile:"anon",callsign:name,fingerprint:local.id,id:local.id,revision:1,devices:[local]};
  return {secret,person,device:local.id};
}
async function pair(){
  const [a,b,c]=await Promise.all(["a","b","c"].map(identity));
  const guard=vi.fn();
  const sender=attachmentCrypto(a.secret,a,b,guard);
  const receiver=attachmentCrypto(b.secret,b,a,guard);
  return {a,b,c,sender,receiver,guard};
}
afterEach(()=>vi.restoreAllMocks());

describe("Вложения для одного устройства",()=>{
  it("выдаёт только ключ файла и сохраняет проверку тега, номера блока и остановки",async()=>{
    const {sender,receiver}=await pair();
    const bytes=new Uint8Array(PART+23).fill(71);
    const writer=await sender.writer(bytes.length,await fileDigest(bytes),"webm");
    const payload=await writer.encrypt(bytes);
    const ref=await receiver.link(writer.id,writer.header,false);
    expect(ref).toEqual(await sender.link(writer.id,writer.header,true));
    const controller=new AbortController();
    const read=await linkedReader(ref.meta,ref.contentKey,()=>controller.signal.throwIfAborted());
    expect(await read(1,payload.slice(PART+16))).toEqual(bytes.slice(PART));
    await expect(read(0,payload.slice(PART+16))).rejects.toThrow();
    new Uint8Array(payload)[0]^=1;
    await expect(read(0,payload.slice(0,PART+16))).rejects.toThrow();
    controller.abort();
    await expect(read(1,payload.slice(PART+16))).rejects.toThrow();
    const small=await sender.encode(bytes,"txt");
    await expect(receiver.link(small.id,small.header,false)).rejects.toThrow();
    await expect(receiver.link(writer.id,small.header,false)).rejects.toThrow();
  });

  it.each(["ok","deny","revoked"] as const)("явное сохранение без второй локальной копии (%s)",async mode=>{
    const {sender,receiver,a,b}=await pair();
    const ctrl=new AbortController();
    const input=new Uint8Array(PART+1234).fill(52);
    const writer=await sender.writer(input.length,await fileDigest(input),"webm");
    const payload=await writer.encrypt(input);
    const {meta,contentKey}=await receiver.link(writer.id,writer.header,false);
    const grant="test-receiver";
    let allowed=true;
    vi.spyOn(accountService,"fileContact").mockReturnValue({box:receiver,check:()=>{},owner:b.device,signal:ctrl.signal});
    vi.spyOn(accountService,"linkedRead").mockResolvedValue({meta,grant,sent:false,holders:[],
      decrypt:await linkedReader(meta,contentKey,()=>{}),refresh:async()=>{if(!allowed)throw Error("denied");}});
    vi.spyOn(accountService,"getSnapshot").mockReturnValue({} as ReturnType<typeof accountService.getSnapshot>);
    const calls:string[]=[];
    const chunks:Uint8Array[]=[];
    const batch=async(bucket:string,[{key,value}]:{key:string;value:{device:string;grant?:string;keeper?:boolean;
      part:number;span?:number;phase:string;bytes:ArrayBuffer}}[])=>{
      expect(bucket).toBe("contact-attachments");
      if(key==="pull"){
        expect(value.device).toBe(a.device);expect(value.keeper).toBe(false);expect(value.grant).toBe(grant);
        return [payload.slice(value.part*(PART+16),(value.part+(value.span??1))*(PART+16))];
      }
      expect(key).toBe("flow");
      calls.push(value.phase);
      if(value.phase==="write")chunks.push(new Uint8Array(value.bytes.slice(0)));
      if(value.phase==="poll"){
        if(mode==="revoked")allowed=false;
        if(mode==="deny")return [{blocked:true}];
        return [{kind:meta.kind,cid:meta.cid,size:meta.size}];
      }
      if(value.phase==="save")return [{name:"altnet-0123456789abcdef.webm"}];
      return [true];
    };
    vi.spyOn(records,"workspaceRecords").mockReturnValue({linuxSites:true,batch} as unknown as ReturnType<typeof records.workspaceRecords>);
    const api=fileTransfer("anon",a.device,a.device,ctrl.signal,"dm",undefined,true);
    const result=api.saveLinked(b.device,writer.id,()=>{});
    if(mode==="ok")expect(await result).toMatch(/webm$/);
    else await expect(result).rejects.toThrow();
    expect(calls.includes("save")).toBe(mode==="ok");
    expect(calls.at(-1)).toBe("close");
    expect(chunks.reduce((n,x)=>n+x.length,0)).toEqual(meta.size);
    expect(chunks.every(x=>x.every(byte=>byte===52))).toBe(true);
    ctrl.abort();
  });

  it("принимает квитанцию только от адресата и только для того же зашифрованного письма",async()=>{
    const {sender,receiver,a,b,c,guard}=await pair();
    const ctrl=new AbortController();
    const native=vi.fn();
    vi.spyOn(records,"workspaceRecords").mockReturnValue({linuxSites:true,batch:native} as unknown as ReturnType<typeof records.workspaceRecords>);
    const auth=vi.spyOn(accountService,"fileContact");
    const api=(box:typeof sender,owner:string,peer:string)=>{
      auth.mockReturnValue({box,check:guard,owner,signal:ctrl.signal});
      return fileTransfer("anon",peer,peer,ctrl.signal,"mail");
    };
    const source=api(sender,a.device,b.device),target=api(receiver,b.device,a.device);
    const sealed=async()=>{
      const raw=await sender.encode(new TextEncoder().encode("Проверка"),"mail",{scope:"mail",caption:"v1",note:false});
      return {...await sender.inspect(raw.id,raw.header,true),header:raw.header,count:1,saved:true,paused:false,sent:true};
    };
    const letter=await sealed(),other=await sealed();
    const ack=await target.makeReceipt(letter.id,letter.header);
    await source.verifyReceipt(letter,ack.id,ack.header,ack.bytes);
    await expect(source.verifyReceipt(other,ack.id,ack.header,ack.bytes)).rejects.toThrow();
    const invalid=ack.bytes.slice(0);
    new Uint8Array(invalid)[0]^=1;
    await expect(source.verifyReceipt(letter,ack.id,ack.header,invalid)).rejects.toThrow();
    const fake=await attachmentCrypto(c.secret,c,a,guard).encode(new Uint8Array(64),"txt",
      {scope:"mail-receipt",caption:"stored-v1",note:false});
    await expect(source.verifyReceipt(letter,fake.id,fake.header,fake.bytes)).rejects.toThrow();
    expect(native).not.toHaveBeenCalled();
  });

  it("отвергает повреждённую последнюю часть до создания локальной копии письма",async()=>{
    const {sender,receiver,a,b,guard}=await pair();
    const ctrl=new AbortController(),batch=vi.fn();
    vi.spyOn(records,"workspaceRecords").mockReturnValue({linuxSites:true,batch} as unknown as ReturnType<typeof records.workspaceRecords>);
    vi.spyOn(accountService,"fileContact").mockReturnValue({box:receiver,check:guard,owner:b.device,signal:ctrl.signal});
    const target=fileTransfer("anon",a.device,a.device,ctrl.signal,"mail");
    const raw=await sender.encode(new Uint8Array(PART*4+10),"mail",{scope:"mail",caption:"v1",note:false});
    new Uint8Array(raw.bytes)[raw.bytes.byteLength-1]^=1;
    const verify=vi.fn();
    await expect(target.receiveSealed(raw.id,raw.header,raw.bytes,verify)).rejects.toThrow();
    expect(verify).toHaveBeenCalledTimes(5);
    expect(batch).not.toHaveBeenCalled();
  });

  it("подписывает описание и привязывает ключ к маршруту, сторонам и направлению",async()=>{
    const {a,b,c,sender,receiver,guard}=await pair();
    const raw=new TextEncoder().encode("Только для Б");
    const {id,header,bytes}=await sender.encode(raw,"txt");
    const again=await sender.encode(raw,"txt");
    expect(again.id).not.toBe(id);
    expect(new Uint8Array(again.bytes)).not.toEqual(new Uint8Array(bytes));
    expect(header).not.toContain(await fileDigest(raw));
    const meta=await receiver.inspect(id,header,false);
    expect(meta).toEqual(await sender.inspect(id,header,true));
    expect(meta.cid).toEqual(await fileDigest(raw));
    const decrypt=await receiver.reader(meta);
    expect(await decrypt(0,bytes)).toEqual(raw);
    await expect(receiver.inspect(id,header,true)).rejects.toThrow();
    await expect(receiver.inspect(id,again.header,false)).rejects.toThrow();
    await expect(attachmentCrypto(c.secret,c,a,guard).inspect(id,header,false)).rejects.toThrow();
    expect(()=>attachmentCrypto(a.secret,a,{...b,person:{...b.person,profile:"fast"}},guard)).toThrow();
    a.person.devices[0].revoked=true;
    expect(()=>attachmentCrypto(b.secret,b,a,guard)).toThrow();
  });
  it("повторная выдача меняет ключ и срок, при повреждении удаляется только новый черновик",async()=>{
    const {sender,receiver,a,b}=await pair();
    const ctrl=new AbortController();
    const raw=new Uint8Array(PART*8+27).fill(17);
    const original=await sender.encode(raw,"txt");
    const meta=await sender.inspect(original.id,original.header,true);
    const item={...meta,header:original.header,count:9,saved:true,paused:false,sent:true};
    vi.spyOn(accountService,"fileContact").mockReturnValue({box:sender,check:vi.fn(),owner:a.device,signal:ctrl.signal});
    const chunks:ArrayBuffer[]=[];
    const deleted:string[]=[];
    let header="",commits=0;
    const batch=async(_s:string,[{key,value}]:{key:string;value:{id:string;header:string;part:number;span:number;bytes:ArrayBuffer}}[])=>{
      if(key==="reread")return [original.bytes.slice(value.part*(PART+16),(value.part+value.span)*(PART+16))];
      if(key==="begin")header=value.header;
      else if(key==="stage")chunks.push(value.bytes);
      else if(key==="commit")commits++;
      else if(key==="forget")deleted.push(value.id);
      else throw Error();
      return [new TextEncoder().encode("ok").buffer];
    };
    vi.spyOn(records,"workspaceRecords").mockReturnValue({linuxSites:true,batch} as unknown as ReturnType<typeof records.workspaceRecords>);
    const api=fileTransfer("anon",b.device,b.device,ctrl.signal);
    vi.spyOn(Date,"now").mockReturnValue(Date.now()+3600000);
    const id=await api.renew(item,()=>{});
    expect(id).not.toBe(item.id);
    const next=await receiver.inspect(id,header,false);
    expect(next.expires).toBeGreaterThan(item.expires);
    expect(next.cid).toBe(item.cid);
    const decrypt=await receiver.reader(next);
    expect(await decrypt(8,chunks[1])).toEqual(raw.slice(PART*8));
    await expect(decrypt(8,original.bytes.slice((PART+16)*8))).rejects.toThrow();
    await expect(api.renew({...item,sent:false},()=>{})).rejects.toThrow();
    new Uint8Array(original.bytes)[0]^=1;
    await expect(api.renew(item,()=>{})).rejects.toThrow();
    expect(commits).toBe(1);
    expect(deleted).toHaveLength(1);
    expect(deleted).not.toContain(item.id);
  });
  it("даже собрав весь шифротекст, хранитель не читает подпись и файл",async()=>{
    const {sender,receiver,a,c,guard}=await pair();
    const raw=new Uint8Array(PART).fill(91);
    const caption="Закрытое вложение";
    const {id,header,bytes}=await sender.encode(raw,"txt",{scope:"dm",caption,note:false});
    expect(header).not.toContain(caption);
    const first=new Uint8Array(bytes.slice(0,WIDTH)),second=new Uint8Array(bytes.slice(WIDTH));
    const parity=xorLanes(first,second);
    const rebuilt=joinLanes(1,second,2,parity,bytes.byteLength);
    const meta=await receiver.inspect(id,header,false);
    expect(meta.delivery?.caption).toBe(caption);
    const decrypt=await receiver.reader(meta);
    expect((await decrypt(0,rebuilt)).every(x=>x===91)).toBe(true);
    const keeper=attachmentCrypto(c.secret,c,a,guard);
    await expect(keeper.inspect(id,header,false)).rejects.toThrow();
    await expect((await keeper.reader(meta))(0,rebuilt)).rejects.toThrow();
    parity[1]^=1;
    await expect(decrypt(0,joinLanes(1,second,2,parity,bytes.byteLength))).rejects.toThrow();
  });
  it("резерв ждёт повторной проверки, заменяет выбывшую часть и не запрашивает ключи",async()=>{
    const {receiver}=await pair();
    const ctrl=new AbortController();
    const peers=["1","2","3","4","5","6"].map(x=>({id:x.repeat(64),device:x.repeat(64),label:x}));
    const tags=await Promise.all(peers.map(peerTag));
    const [origin,recipient,,,missing,spare]=peers;
    const contacts=new Map(peers.slice(0,5).map((p,i)=>[tags[i],p]));
    vi.spyOn(accountService,"fileContact").mockReturnValue({box:receiver,check:vi.fn(),owner:spare.id,signal:ctrl.signal});
    vi.spyOn(accountService,"getSnapshot").mockReturnValue({
      profiles:{anon:{id:spare.id,deviceId:spare.device,contacts:[{id:origin.id,devices:[{id:origin.device}]}]}},
      reputation:{anon:[{kind:"person",id:origin.id,mark:"trusted"}]}
    } as unknown as ReturnType<typeof accountService.getSnapshot>);
    const wire=43*WIDTH*2+101;
    const hashes=peers.slice(0,3).map(p=>p.id);
    const offer={id:"f".repeat(64),automatic:true,header:"a".repeat(120),digest:hashes[0],target:await peerTag(recipient),
      size:44*WIDTH,until:Math.ceil(Date.now()/1000)+600,plan:{lane:3,wire,members:tags.slice(2),hashes}};
    const held:Held={...offer,complete:false,count:0,repair:offer,lane:3};
    const seen:number[]=[];
    const batch=vi.fn(async(_store:string,[{key,value}]:{key:string;value:{issuer:string;replacement?:number;part:number;span:number;bytes:ArrayBuffer}}[])=>{
      const lane=peers.findIndex(p=>p.id===value.issuer)-2;
      if(value.issuer===missing.id)throw Error("offline");
      if(key==="probe")return [new TextEncoder().encode(String(lane)).buffer];
      if(key==="share")return [new Uint8Array(WIDTH*value.span).fill(lane+1).buffer];
      if(key==="keep"){
        expect(value.replacement).toBe(2);
        return [new TextEncoder().encode("0").buffer];
      }
      if(key==="allow")return [new TextEncoder().encode("ok").buffer];
      if(key!=="seal")throw Error("unexpected request");
      seen.push(value.part);
      expect(new Uint8Array(value.bytes).every(x=>x===3)).toBe(true);
      return [new TextEncoder().encode(value.part===40?"done":"ok").buffer];
    });
    vi.spyOn(records,"workspaceRecords").mockReturnValue({linuxSites:true,batch} as unknown as ReturnType<typeof records.workspaceRecords>);
    const api=fileTransfer("anon",origin.id,origin.device,ctrl.signal);
    const misses=new Map<string,number>();
    expect(await api.heal(held,contacts,misses)).toBe(false);
    expect(seen).toHaveLength(0);
    vi.spyOn(Date,"now").mockReturnValue(Date.now()+61000);
    expect(await api.heal(held,contacts,misses)).toBe(true);
    expect(seen).toEqual([0,8,16,24,32,40]);
  });
  it("разносит полные копии в анонимном профиле без выдачи меток и без скрытого перехода на прямую отправку",async()=>{
    const {sender,b}=await pair();
    const ctrl=new AbortController();
    const helpers=["1","2","3"].map(k=>({id:k.repeat(64),device:k.repeat(64)}));
    const tags=await Promise.all(helpers.map(peerTag));
    const devices=Object.fromEntries(helpers.map((p,j)=>[p.device,{network:j===2?2:1,machine:0}]));
    vi.spyOn(accountService,"fileContact").mockReturnValue({box:sender,check:vi.fn(),owner:"",signal:ctrl.signal});
    vi.spyOn(accountService,"getSnapshot").mockReturnValue({
      profiles:{anon:{contacts:helpers.map(p=>({id:p.id,devices:[{id:p.device}]}))}},
      reputation:{anon:helpers.map(p=>({id:p.id,kind:"person",mark:"trusted"}))}
    } as unknown as ReturnType<typeof accountService.getSnapshot>);
    vi.spyOn(accountService,"keeperGroups").mockResolvedValue({strict:true,devices});
    const sends:string[][]=[],queries:string[][]=[];
    const batch=async(_store:string,[{key,value}]:{key:string;value:{helpers:string[];profile:string}}[])=>{
      expect(value.profile).toBe("anon");
      if(key==="capacity")queries.push(Object.keys(value).sort());
      else if(key==="send"){
        for(const field of ["network","machine","strict","localHost","localPin"])expect(value).not.toHaveProperty(field);
        sends.push(value.helpers);
      }else throw Error("Непредвиденный запрос");
      return [new TextEncoder().encode(key==="capacity"?"1":"ok").buffer];
    };
    vi.spyOn(records,"workspaceRecords").mockReturnValue({linuxSites:true,batch} as unknown as ReturnType<typeof records.workspaceRecords>);
    const api=fileTransfer("anon",b.person.id,b.device,ctrl.signal,"dm",undefined,true);
    await api.send(undefined,()=>{},"проверка");
    expect(sends[0]).toHaveLength(2);
    expect(sends[0]).toContain(tags[2]);
    devices[helpers[2].device].network=1;
    await expect(api.send(undefined,()=>{},"повтор")).rejects.toThrow("Недостаточно хранителей");
    expect(sends).toHaveLength(1);
    expect(queries).toEqual(Array(6).fill(["device","issuer","profile"]));
  });
  it("выбирает шесть независимых владельцев и считает только их собственные подтверждения",async()=>{
    const {sender,b}=await pair();
    const c=new AbortController();
    const helpers=["1","2","3","4","5","6"].map(k=>({id:k.repeat(64),device:k.repeat(64)}));
    const tags=await Promise.all(helpers.map(peerTag));
    vi.spyOn(accountService,"fileContact").mockReturnValue({box:sender,check:vi.fn(),owner:"",signal:c.signal});
    vi.spyOn(accountService,"getSnapshot").mockReturnValue({
      profiles:{anon:{contacts:helpers.map(p=>({id:p.id,devices:[{id:p.device}]}))}},
      reputation:{anon:helpers.map(p=>({id:p.id,kind:"person",mark:"trusted"}))}
    } as unknown as ReturnType<typeof accountService.getSnapshot>);
    vi.spyOn(accountService,"keeperGroups").mockResolvedValue({strict:false,devices:{}});
    const content=new Uint8Array(8*1024**2+1);
    const cid=await fileDigest(content);
    const replies=helpers.map(p=>p.id);
    let offset=0,job:string[]=[];
    const reply=(s:string)=>[new TextEncoder().encode(s).buffer];
    const batch=async(_store:string,[{key,value}]:{key:string;value:{issuer:string;phase:string;helpers:string[];stripe:boolean}}[])=>{
      if(key==="sixCapacity")return reply("4");
      if(key==="flow"){
        if(value.phase==="poll")return [{size:content.length,cid,kind:"webm"}];
        if(value.phase==="read"){
          const r=content.slice(offset,offset+PART*8);
          offset+=r.length;
          return [r.buffer];
        }
        return [true];
      }
      if(key==="commit"){expect(value.stripe).toBe(true);job=value.helpers;}
      if(key==="proof")return reply(replies[helpers.findIndex(h=>h.id===value.issuer)]);
      return reply("ok");
    };
    vi.spyOn(records,"workspaceRecords").mockReturnValue({linuxSites:true,batch} as unknown as ReturnType<typeof records.workspaceRecords>);
    const api=fileTransfer("anon",b.person.id,b.device,c.signal,"dm",undefined,true);
    const id=await api.send(new File([content],"test.webm",{type:"video/webm"}),()=>{});
    expect([...job].sort()).toEqual([...tags].sort());
    const offer={id,header:"",kind:"webm" as const,cid,expires:Date.now()+1000,size:content.length,count:0,
      saved:true,sent:true,paused:false,helpers:job,hashes:job.map(t=>replies[tags.indexOf(t)])};
    expect(await api.proofs(offer)).toBe(6);
    [replies[0],replies[1]]=[replies[1],replies[0]];
    expect(await api.proofs(offer)).toBe(4);
  });
  it("отвергает порчу, подмену позиции, усечение и блокировку профиля",async()=>{
    const {sender,receiver,guard}=await pair();
    const {id,header,bytes}=await sender.encode(new Uint8Array(2*PART),"pdf");
    const meta=await receiver.inspect(id,header,false);
    const decrypt=await receiver.reader(meta);
    const first=bytes.slice(0,PART+16);
    await expect(decrypt(1,first)).rejects.toThrow();
    await expect(decrypt(0,first.slice(1))).rejects.toThrow();
    new Uint8Array(first)[99]^=1;
    await expect(decrypt(0,first)).rejects.toThrow();
    guard.mockImplementation(()=>{throw Error("locked");});
    await expect(decrypt(1,bytes.slice(PART+16))).rejects.toThrow("locked");
  });
  it("восстанавливает все 342 части файла предельного размера, включая неполную последнюю",async()=>{
    const {sender,receiver}=await pair();
    const raw=new Uint8Array(MAX_FILE);
    for(let i=0;i<raw.length;i+=PART)raw[i]=(i/PART)%251;
    raw[raw.length-1]=211;
    const {id,header,bytes}=await sender.encode(raw,"txt");
    const meta=await receiver.inspect(id,header,false);
    const decrypt=await receiver.reader(meta);
    const count=Math.ceil(MAX_FILE/PART);
    expect(count).toBe(342);
    expect(bytes.byteLength).toBe(MAX_FILE+count*16);
    raw.fill(0);
    for(let i=0;i<count;i++){
      const part=await decrypt(i,bytes.slice(i*(PART+16),(i+1)*(PART+16)));
      raw.set(part,i*PART);
    }
    expect(await fileDigest(raw)).toBe(meta.cid);
  },30000);
  it("шифрует 3 ГиБ в окнах до 1,5 МиБ и проверяет каждую часть без выделения всего файла",async()=>{
    const {sender,receiver}=await pair();
    const length=3*1024**3;
    const block=new Uint8Array(PART*8);
    const sha=await import("@noble/hashes/sha2.js");
    const hash=sha.sha256.create();
    for(let i=0;i<length/block.length;i++){
      new DataView(block.buffer).setUint32(0,i);
      hash.update(block);
    }
    const cid="cidv1-sha256-"+Array.from(hash.digest(),x=>x.toString(16).padStart(2,"0")).join("");
    const writer=await sender.writer(length,cid,"txt");
    const read=await receiver.reader(await receiver.inspect(writer.id,writer.header,false));
    const received=sha.sha256.create();
    const unit=PART+16;
    for(let i=0;i<length/block.length;i++){
      new DataView(block.buffer).setUint32(0,i);
      const packet=await writer.encrypt(block);
      for(let j=0;j<8;j++)received.update(await read(i*8+j,packet.slice(j*unit,(j+1)*unit)));
    }
    expect("cidv1-sha256-"+Array.from(received.digest(),x=>x.toString(16).padStart(2,"0")).join("")).toBe(cid);
    await expect(writer.encrypt(block)).rejects.toThrow();
    await expect(sender.writer(length+1,cid,"txt")).rejects.toThrow();
  },300000);
  it("отвергает неверный размер и просроченную отправку",async()=>{
    const {sender,receiver}=await pair();
    await expect(sender.encode(new Uint8Array(),"png")).rejects.toThrow();
    await expect(sender.encode(new Uint8Array(MAX_FILE+1),"pdf")).rejects.toThrow();
    const {id,header}=await sender.encode(new Uint8Array(1),"zip");
    vi.spyOn(Date,"now").mockReturnValue(Date.now()+8*86400000);
    await expect(receiver.inspect(id,header,false)).rejects.toThrow();
  });
  it("оставляет подпись к файлу внутри конверта и не смешивает канал с личным диалогом",async()=>{
    const {a,sender,receiver}=await pair();
    const scope=["c123456789012345",a.person.id,a.device,1,1,2].join(":");
    const delivery={caption:"Тестовый текст",note:false,scope};
    const {id,header}=await sender.encode(new Uint8Array([33]),"txt",delivery);
    expect(header).not.toContain(delivery.caption);
    expect((await receiver.inspect(id,header,false)).delivery).toEqual(delivery);
    await expect(sender.encode(new Uint8Array(1),"txt",{...delivery,note:true})).rejects.toThrow();
    await expect(sender.encode(new Uint8Array(1),"txt",{...delivery,scope:"public"})).rejects.toThrow();
    const c=new AbortController();
    vi.spyOn(accountService,"fileContact").mockReturnValue({box:receiver,check:vi.fn(),owner:"",signal:c.signal});
    const batch=async()=>[new TextEncoder().encode(JSON.stringify([{id,header}])).buffer];
    vi.spyOn(records,"workspaceRecords").mockReturnValue({linuxSites:true,batch} as unknown as ReturnType<typeof records.workspaceRecords>);
    expect(await fileTransfer("fast",a.person.id,a.device,c.signal).list("list")).toEqual([]);
    expect(await fileTransfer("fast",a.person.id,a.device,c.signal,scope).list("list")).toHaveLength(1);
  });
  it.each(["ready","denied","revoked","blocked","cooldown","expired","mixed","anon","duplicate","off","hidden","stop","activity","pending","invalid","clear"] as const)(
    "каталог видео в памяти сеанса (%s)",async mode=>{
      const {sender,receiver,a,b}=await pair();
      const p=mode==="anon"?"anon":"fast";
      const controller=new AbortController(),session=controller.signal;
      const agent=new AbortController();
      const {id,header}=await sender.writer(48*PART,"cidv1-sha256-"+"a".repeat(64),"film");
      const peers=Array.from("123456",digit=>({id:digit.repeat(64),devices:[{id:digit.repeat(64),revoked:false}]}));
      const trust=peers.map(q=>({id:q.id,kind:"person",mark:"trusted"}));
      const contacts=peers.map(q=>({id:q.id,device:q.id}));
      const check=vi.fn(()=>{session.throwIfAborted();});
      vi.spyOn(accountService,"fileContact").mockReturnValue({box:receiver,check,owner:b.person.id,signal:session});
      vi.spyOn(accountService,"getSnapshot").mockReturnValue({
        profiles:{[p]:{contacts:peers}},reputation:{[p]:trust}
      } as unknown as ReturnType<typeof accountService.getSnapshot>);
      let clock=500,requests=0,active=0,peak=0,direct=0;
      vi.spyOn(performance,"now").mockImplementation(()=>clock);
      let resume:()=>void=()=>{};
      const gate=new Promise<void>(resolve=>{resume=resolve;});
      const batch=async(bucket:string,[{key,value}]:{key:string;value:{device:string}}[])=>{
        expect(bucket).toBe("contact-attachments");
        if(mode==="invalid"&&key==="list"){
          expect(value.device).toBe(a.device);direct++;
          return [new TextEncoder().encode("[]").buffer];
        }
        expect(key).toBe("index");
        expect(Object.keys(value).sort()).toEqual(["device","issuer","profile"]);
        requests++;
        peak=Math.max(peak,++active);
        await gate;
        active--;
        if(mode==="cooldown")throw Error();
        const lane=mode==="duplicate"?0:contacts.findIndex(q=>q.device===value.device);
        const row={id,header:mode==="invalid"?"broken":header,...(p==="fast"?{lane,lanes:6}:{})};
        return [new TextEncoder().encode(JSON.stringify([row])).buffer];
      };
      vi.spyOn(records,"workspaceRecords").mockReturnValue({linuxSites:true,batch} as unknown as ReturnType<typeof records.workspaceRecords>);
      const api=fileTransfer(p,a.person.id,a.device,session,"dm",undefined,true);
      const release=mode==="activity"?prioritizeViewing(p):()=>{};
      if(mode==="denied")trust.forEach(t=>{t.mark="caution";});
      if(mode==="off")agent.abort();
      const fresh=()=>refreshKeeperAvailability(p,contacts,agent.signal,()=>mode!=="hidden");
      const pending=fresh();
      if(mode==="pending")expect(await fresh()).toBe(0);
      if(mode==="stop")agent.abort();
      resume();
      await pending;
      release();
      try{
        if(["off","hidden","activity","denied"].includes(mode)){expect(requests).toBe(0);return;}
        expect(peak).toBe(p==="anon"?1:2);
        if(mode==="stop"){expect(api.hasPreparedIndex()).toBe(false);return;}
        await fresh();
        if(mode==="cooldown"){
          await fresh();await fresh();
          expect(requests).toBe(6);
          expect(api.hasPreparedIndex()).toBe(false);
          clock+=91000;await fresh();expect(requests).toBe(8);return;
        }
        expect(requests).toBe(p==="anon"?2:4);
        expect(api.hasPreparedIndex()).toBe(true);
        if(mode==="revoked")peers.forEach(q=>{q.devices[0].revoked=true;});
        if(mode==="blocked")trust.forEach(t=>{t.mark="blocked";});
        if(mode==="expired")clock+=60001;
        if(mode==="clear")clearKeeperAvailability(session,p);
        if(["revoked","blocked","expired","clear"].includes(mode)){
          expect(api.hasPreparedIndex()).toBe(false);return;
        }
        if(mode==="mixed"){
          expect(keeperAvailability(session,"anon").fresh(contacts[0])).toBeUndefined();
          expect(keeperAvailability(new AbortController().signal,p).fresh(contacts[0])).toBeUndefined();
          return;
        }
        const before=requests;
        expect(await api.prepareVideoRoutes()).toEqual([]);
        const select=vi.fn(async()=>true);
        const items=await api.list("list",false,select);
        if(mode==="duplicate"||mode==="invalid"){
          expect(select).not.toHaveBeenCalled();expect(requests).toBeGreaterThan(before);
          expect(direct).toBe(mode==="invalid"?1:0);
          if(mode==="invalid")expect(items).toEqual([]);
          return;
        }
        expect(items[0].id).toBe(id);
        expect(items[0].sources).toHaveLength(before);
        expect(select).toHaveBeenCalledOnce();
        expect(requests).toBe(before);
        expect(api.hasPreparedIndex()).toBe(false);
      }finally{controller.abort();}
    });
  it.each(["ready","limited","busy","anon","scope","revoked"] as const)(
    "подготовка открывает только проверенные пути без чтения контента (%s)",async mode=>{
      const {receiver,a,b}=await pair();
      const profile=mode==="anon"?"anon":"fast";
      const controller=new AbortController();
      const peers=Array.from("12345",digit=>({id:digit.repeat(64),devices:[{id:digit.repeat(64),revoked:digit==="2"}]}));
      vi.spyOn(accountService,"fileContact").mockReturnValue({box:receiver,check:vi.fn(),owner:b.person.id,signal:controller.signal});
      vi.spyOn(accountService,"getSnapshot").mockReturnValue({
        profiles:{[profile]:{contacts:peers}},
        reputation:{[profile]:peers.map(p=>({id:p.id,kind:"person",mark:p.id.startsWith("1")?"blocked":"trusted"}))}
      } as unknown as ReturnType<typeof accountService.getSnapshot>);
      const batch=vi.fn(async()=>[new TextEncoder().encode("1").buffer]);
      vi.spyOn(records,"workspaceRecords").mockReturnValue({linuxSites:true,batch} as unknown as ReturnType<typeof records.workspaceRecords>);
      const api=fileTransfer(profile,a.person.id,a.device,controller.signal,mode==="scope"?"group":"dm",undefined,true,
        ()=>mode==="limited"?1:mode==="busy"?0:2);
      if(mode==="revoked"){
        controller.abort();
        expect(()=>api.prepareVideoRoutes()).toThrow();
      }else{
        const expected=mode==="ready"?[true,true]:[];
        expect(await api.prepareVideoRoutes()).toEqual(expected);
        expect(await api.prepareVideoRoutes()).toEqual(expected);
      }
      expect(batch).toHaveBeenCalledTimes(mode==="ready"?2:0);
      for(const [,rows] of batch.mock.calls as unknown as [string,{key:string;value:Record<string,string>}[]][]){
        expect(rows[0].key).toBe("primeIndex");
        expect(Object.keys(rows[0].value).sort()).toEqual(["device","issuer","profile"]);
        expect(rows[0].value.device).toMatch(/^[345]/);
      }
    });
  it.each(["ready","duplicate","scope","bad","continue","anon","fullTor","limited","fullTorContinue","revoked"] as const)(
    "ранняя выдача только для подписанного видео и разных долей (%s)",async mode=>{
      const {sender,receiver,a,b}=await pair();
      const full=mode==="fullTor"||mode==="fullTorContinue";
      const profile=mode==="anon"||full?"anon":"fast";
      const controller=new AbortController();
      const {id,header}=await sender.writer(48*PART,"cidv1-sha256-"+"a".repeat(64),"film");
      const peers=Array.from("123456",digit=>({id:digit.repeat(64),devices:[{id:digit.repeat(64)}]}));
      vi.spyOn(accountService,"fileContact").mockReturnValue({box:receiver,check:vi.fn(),owner:b.person.id,signal:controller.signal});
      vi.spyOn(accountService,"getSnapshot").mockReturnValue({
        profiles:{[profile]:{contacts:peers}},
        reputation:{[profile]:peers.map(p=>({id:p.id,kind:"person",mark:"trusted"}))}
      } as unknown as ReturnType<typeof accountService.getSnapshot>);
      let calls=0,active=0,peak=0;
      const batch=async(_bucket:string,[{key,value}]:{key:string;value:{device:string}}[])=>{
        if(key==="list")return [new TextEncoder().encode("[]").buffer];
        if(key!=="index")throw Error("unexpected");
        calls++;
        peak=Math.max(peak,++active);
        await Promise.resolve();
        active--;
        if(mode==="revoked")controller.abort();
        const lane=mode==="duplicate"?0:peers.findIndex(p=>p.id===value.device);
        const row={id,header:mode==="bad"?"invalid":header,...(full?{}:{lane,lanes:6})};
        return [new TextEncoder().encode(JSON.stringify([row])).buffer];
      };
      vi.spyOn(records,"workspaceRecords").mockReturnValue({linuxSites:true,batch} as unknown as ReturnType<typeof records.workspaceRecords>);
      const api=fileTransfer(profile,a.person.id,a.device,controller.signal,mode==="scope"?"different":"dm",undefined,true,
        ()=>mode==="limited"?1:2);
      const accept=mode!=="continue"&&mode!=="fullTorContinue";
      const select=vi.fn(async()=>accept);
      if(mode==="revoked"){
        await expect(api.list("list",false,select)).rejects.toThrow();
        expect(select).not.toHaveBeenCalled();return;
      }
      if(mode!=="limited")expect(await api.prepareVideoRoutes()).toEqual([]);
      const items=await api.list("list",false,select);
      expect(peak).toBe(profile==="anon"||mode==="limited"?1:mode==="scope"?2:4);
      const valid=mode!=="bad"&&mode!=="scope"&&mode!=="duplicate";
      expect(select).toHaveBeenCalledTimes(valid?1:0);
      expect(calls).toBe(valid&&accept?(full?1:4):6);
      if(mode==="scope"||mode==="bad")expect(items).toHaveLength(0);
      else{
        expect(items[0].partial===true).toBe(valid&&accept);
        expect(items[0].sources).toHaveLength(calls);
      }
    });
  it.each([
    {profile:"fast",large:false},{profile:"anon",large:false},
    {profile:"fast",large:true},{profile:"anon",large:true}
  ] as const)("получает файл от четырёх хранителей, профиль $profile, крупный файл $large",async({profile,large})=>{
    const {sender,receiver,a,b}=await pair();
    const ctrl=new AbortController();
    const raw=new Uint8Array((large?48:8)*PART+17).fill(81);
    const {id,header,bytes}=await sender.encode(raw,"txt");
    const peers=["1","2","3","4","5","6"].map(k=>({id:k.repeat(64),devices:[{id:k.repeat(64),revoked:k==="5"}]}));
    vi.spyOn(accountService,"fileContact").mockReturnValue({box:receiver,check:vi.fn(),owner:b.person.id,signal:ctrl.signal});
    vi.spyOn(accountService,"getSnapshot").mockReturnValue({
      profiles:{[profile]:{contacts:peers}},
      reputation:{[profile]:peers.map((p,j)=>({id:p.id,kind:"person",mark:j===5?"blocked":"trusted"}))}
    } as unknown as ReturnType<typeof accountService.getSnapshot>);
    const reached:string[]=[],reads:number[]=[],saved:number[]=[];
    let active=0,peak=0,scans=0;
    const batch=async(bucket:string,[{key,value}]:{key:string;value:{device:string;part:number;span?:number;bytes:ArrayBuffer}}[])=>{
      if(bucket==="document-cdr"){
        scans++;
        const data=new Uint8Array(value as unknown as ArrayBuffer);
        expect(data.length).toBe(raw.length);
        expect(data.every((v,j)=>v===raw[j])).toBe(true);
        return [new Uint8Array([81]).buffer];
      }
      if(key==="index"||key==="pull"){
        const lane=peers.findIndex(p=>p.id===value.device);
        if(key==="index")reached.push(value.device);
        else reads.push(lane);
        peak=Math.max(peak,++active);
        await new Promise(resolve=>setTimeout(resolve,lane===0?6:1));
        active--;
        if(key==="index")return [new TextEncoder().encode(JSON.stringify([{id,header,lane,lanes:6}])).buffer];
        const width=WIDTH/2,span=value.span??1;
        const out=new Uint8Array(width*span);
        for(let j=0;j<span;j++){
          const start=(value.part+j)*(PART+16)+lane*width;
          out.set(new Uint8Array(bytes.slice(start,start+width)),j*width);
        }
        return [out.buffer];
      }
      if(key==="append"){
        saved.push(value.part);
        const original=new Uint8Array(bytes);
        expect(new Uint8Array(value.bytes).every((v,j)=>v===original[value.part*(PART+16)+j])).toBe(true);
      }else expect(key).toBe("start");
      return [new TextEncoder().encode("ok").buffer];
    };
    vi.spyOn(records,"workspaceRecords").mockReturnValue({linuxSites:true,batch} as unknown as ReturnType<typeof records.workspaceRecords>);
    const api=fileTransfer(profile,a.person.id,a.device,ctrl.signal,"dm",undefined,true);
    const [offer]=await api.list("list");
    expect(reached.slice().sort()).toEqual(peers.slice(0,4).map(p=>p.id));
    expect(offer.sources?.map(p=>p.device)).toEqual(reached);
    expect(peak).toBe(profile==="fast"?2:1);
    peak=0;
    const file=await api.receive(offer,()=>{});
    expect(file.size).toBe(1);
    expect(scans).toBe(1);
    const parts=large?[0,8,16,24,32,40,48]:[0,8];
    expect(saved).toEqual(parts);
    expect(reads.sort()).toEqual([0,1,2,3].flatMap(i=>parts.map(()=>i)));
    expect(peak).toBe(large||profile==="fast"?2:1);
  });
  it.each(["blocked","unavailable","clean","tamper","lock","disconnect"])("докачка и локальная выдача, сценарий %s",async(mode)=>{
    const {a,b,receiver,sender}=await pair();
    const ctrl=new AbortController();
    const raw=new Uint8Array(PART+17).fill(65);
    const {id,header,bytes}=await sender.encode(raw,"txt");
    const meta=await receiver.inspect(id,header,false);
    const check=vi.fn();
    vi.spyOn(accountService,"fileContact").mockReturnValue({box:receiver,check,owner:b.person.id,signal:ctrl.signal});
    const seen:string[]=[];
    const batch=async(bucket:string,changes:{key:string;value:unknown}[])=>{
      const {key,value}=changes[0];
      if(bucket==="document-cdr"){
        seen.push("scan");
        expect(new Uint8Array(value as ArrayBuffer)).toEqual(raw);
        if(mode==="lock")ctrl.abort();
        return [mode==="blocked"?"blocked":mode==="unavailable"?null:new Uint8Array([65]).buffer];
      }
      seen.push(key);
      if(key==="read")return [bytes.slice(0,PART+16)];
      if(key==="pull"){
        expect(value).toMatchObject({part:1,id});
        if(mode==="disconnect"&&seen.length===3)return ["attachment-interrupted"];
        if(mode==="tamper")new Uint8Array(bytes)[PART+16]^=1;
        return [bytes.slice(PART+16)];
      }
      return [new TextEncoder().encode("ok").buffer];
    };
    vi.spyOn(records,"workspaceRecords").mockReturnValue({linuxSites:true,batch} as unknown as ReturnType<typeof records.workspaceRecords>);
    const op=fileTransfer("anon",a.person.id,a.device,ctrl.signal).receive(
      {...meta,header,saved:true,paused:true,count:1,sent:false},()=>{});
    if(mode==="clean"||mode==="disconnect"){
      const file=await op;
      expect(file.size).toBe(1);
      expect(file.name).toMatch(/^altnet-[0-9a-f]{8}\.txt$/);
    }else await expect(op).rejects.toThrow();
    expect(seen).toEqual(["resume","read","pull",...mode==="disconnect"?["pull"]:[],...mode==="tamper"?[]:["append","scan"]]);
  });
});

it("короткие записи требуют заголовок личного диалога и отдельный лимит",async()=>{
  const {sender,receiver}=await pair();
  const raw=new Uint8Array([79,103,103,83]);
  const dm={scope:"dm",caption:"",note:false};
  for(const kind of ["gif","animated","voice","circle"] as const){
    await expect(sender.encode(raw,kind)).rejects.toThrow();
    await expect(sender.encode(raw,kind,{...dm,note:true})).rejects.toThrow();
    await expect(sender.writer(10*1024*1024+1,await fileDigest(raw),kind,dm)).rejects.toThrow();
  }
  const encrypted=await sender.encode(raw,"voice",dm);
  const meta=await receiver.inspect(encrypted.id,encrypted.header,false);
  const altered=await receiver.reader({...meta,kind:"gif"});
  await expect(altered(0,encrypted.bytes)).rejects.toThrow();
});

describe("Подписанные вложения историй",()=>{
  it("действуют сутки и исключают текст, произвольные подписи и голосовые",async()=>{
    const {sender,receiver}=await pair();
    const delivery={scope:"dm-story",caption:"v1",note:false};
    const bytes=new Uint8Array([0,1,2]),start=Date.now();
    for(const kind of ["circle","png"] as const){
      const f=await sender.encode(bytes,kind,delivery);
      const meta=await receiver.inspect(f.id,f.header,false);
      expect(meta.expires).toBeGreaterThanOrEqual(start+86400000);
      expect(meta.expires).toBeLessThanOrEqual(Date.now()+86400000);
      expect(meta.delivery).toEqual(delivery);
      await expect(receiver.link(f.id,f.header,false)).rejects.toThrow();
    }
    for(const kind of ["circle","png","voice"] as const){
      const f=await sender.encode(bytes,kind,{...delivery,caption:kind==="voice"?"pin-music-v1":"pin-v1"});
      const meta=await receiver.inspect(f.id,f.header,false);
      expect(meta.expires).toBeGreaterThanOrEqual(start+7*86400000);
      expect(meta.expires).toBeLessThanOrEqual(Date.now()+7*86400000);
      await expect(receiver.link(f.id,f.header,false)).rejects.toThrow();
    }
    await expect(sender.encode(bytes,"voice",{...delivery,caption:"pin-v1"})).rejects.toThrow();
    await expect(sender.encode(bytes,"png",{...delivery,caption:"pin-music-v1"})).rejects.toThrow();
    await expect(sender.encode(bytes,"voice",delivery)).rejects.toThrow();
    const music=await sender.encode(bytes,"voice",{...delivery,caption:"music-v1"});
    expect((await receiver.inspect(music.id,music.header,false)).kind).toBe("voice");
    await expect(sender.encode(bytes,"png",{...delivery,caption:"music-v1"})).rejects.toThrow();
    await expect(sender.encode(bytes,"txt",delivery)).rejects.toThrow();
    await expect(sender.encode(bytes,"png",{...delivery,caption:"raw-name"})).rejects.toThrow();
  });
});
