import { afterEach, describe, expect, it, vi } from "vitest";
import { keypair } from "./accountCrypto";
import { device, type Persona } from "./accountRoster";
import { attachmentCrypto, fileDigest, MAX_FILE, PART } from "./attachmentCrypto";
import { accountService } from "./accountService";
import { fileTransfer } from "./fileTransfer";
import * as records from "../nativeWorkspaceRecords";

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
  it.each(["blocked","unavailable","clean","tamper","lock"])("докачка и локальная выдача, сценарий %s",async(mode)=>{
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
        if(mode==="tamper")new Uint8Array(bytes)[PART+16]^=1;
        return [bytes.slice(PART+16)];
      }
      return [new TextEncoder().encode("ok").buffer];
    };
    vi.spyOn(records,"workspaceRecords").mockReturnValue({linuxSites:true,batch} as unknown as ReturnType<typeof records.workspaceRecords>);
    const op=fileTransfer("anon",a.person.id,a.device,ctrl.signal).receive(
      {...meta,header,saved:true,paused:true,count:1,sent:false},()=>{});
    if(mode==="clean"){
      const file=await op;
      expect(file.size).toBe(1);
      expect(file.name).toMatch(/^altnet-[0-9a-f]{8}\.txt$/);
    }else await expect(op).rejects.toThrow();
    expect(seen).toEqual(["resume","read","pull",...mode==="tamper"?[]:["append","scan"]]);
  });
});
