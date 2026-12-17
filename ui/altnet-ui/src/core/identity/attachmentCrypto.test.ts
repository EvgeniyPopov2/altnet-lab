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
  it("отвергает неверный размер и просроченную отправку",async()=>{
    const {sender,receiver}=await pair();
    await expect(sender.encode(new Uint8Array(),"png")).rejects.toThrow();
    await expect(sender.encode(new Uint8Array(MAX_FILE+1),"pdf")).rejects.toThrow();
    const {id,header}=await sender.encode(new Uint8Array(1),"zip");
    vi.spyOn(Date,"now").mockReturnValue(Date.now()+8*86400000);
    await expect(receiver.inspect(id,header,false)).rejects.toThrow();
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
