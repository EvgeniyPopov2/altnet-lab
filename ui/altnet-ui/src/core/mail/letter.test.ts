import {openMail} from "./mailbox";
import {afterEach,describe,expect,it,vi} from "vitest";
import {address,recipient,packLetter,unpackLetter} from "./letter";
import {accountService} from "../identity/accountService";
import {attachmentCrypto} from "../identity/attachmentCrypto";
import {keypair} from "../identity/accountCrypto";
import {device,type Persona} from "../identity/accountRoster";
import {fileTransfer} from "../identity/fileTransfer";
import * as bridge from "../nativeWorkspaceRecords";

const check=()=>{};
const id="a".repeat(64);
async function user(){
  const secret=await keypair();
  const d=await device(secret.x,"Тест");
  const person:Persona={name:"Я",profile:"anon",callsign:"Я",fingerprint:d.id,id:d.id,revision:1,devices:[d]};
  return {secret,person,device:d.id};
}
afterEach(()=>vi.restoreAllMocks());

describe("Почта профиля",()=>{
  it("отделяет адрес профиля от обычной почты, других профилей и сокращённых отпечатков",()=>{
    for(const p of ["fast","anon"] as const)expect(recipient(p,address(p,id))).toBe(id);
    for(const value of ["a@example.org",id+"@fast.alt",id+"@anon.alt.ru",id.slice(0,16)+"@anon.alt",id+"@anоn.alt"])
      expect(()=>recipient("anon",value)).toThrow();
  });
  it("не выполняет разметку и не принимает ложные границы и управляющие символы",async()=>{
    const text='Текст\n<img src="invalid">';
    const {data,letter}=await packLetter("Тема",text,[],check);
    expect((await unpackLetter(data,check)).letter).toEqual(letter);
    await expect(unpackLetter(data.subarray(0,data.length-1),check)).rejects.toThrow();
    await expect(unpackLetter(new Uint8Array([...data,1]),check)).rejects.toThrow();
    await expect(unpackLetter(data,check,0)).rejects.toThrow();
    await expect(packLetter("Тема\nКому","x",[],check)).rejects.toThrow();
    await expect(packLetter("Тема","x\u202e",[],check)).rejects.toThrow();
    await expect(packLetter("Тема","x".repeat(24001),[],check)).rejects.toThrow();
    await expect(packLetter("Тема","",[],check)).rejects.toThrow();
  });
  it("вкладывает только очищенные файлы и блокирует выдачу без повторной проверки",async()=>{
    const read=new TextEncoder();
    const scan=vi.fn().mockResolvedValueOnce([read.encode("проверено").buffer]).mockResolvedValueOnce(["blocked"])
      .mockResolvedValueOnce([read.encode("выдано").buffer]);
    vi.spyOn(bridge,"workspaceRecords").mockReturnValue({linuxSites:true,batch:scan});
    vi.spyOn(accountService,"uploadSignal").mockReturnValue(new AbortController().signal);
    const file=new File(["лишние данные"],"секретное-имя.txt",{type:"text/plain"});
    const {data}=await packLetter("Книга","",[file],check);
    const raw=new TextDecoder().decode(data);
    expect(raw).not.toContain("лишние");
    expect(raw).not.toContain("секретное");
    expect(raw).toContain("проверено");
    expect((await unpackLetter(data,check)).file).toBeUndefined();
    await expect(unpackLetter(data,check,0)).rejects.toThrow("не выдан");
    expect(await (await unpackLetter(data,check,0)).file?.text()).toBe("выдано");
    await expect(packLetter("Тема","",Array(5).fill(file),check)).rejects.toThrow();
    expect(scan).toHaveBeenCalledTimes(3);
  });
  it("связывает письмо с устройством, направлением и разделом, отбрасывает испорченное тело",async()=>{
    const [a,b,c]=await Promise.all([user(),user(),user()]);
    const from=attachmentCrypto(a.secret,a,b,check),to=attachmentCrypto(b.secret,b,a,check);
    const {data}=await packLetter("Письмо","Привет",[],check);
    const scope={scope:"mail",caption:"v1",note:false};
    await expect(from.encode(data,"txt",scope)).rejects.toThrow();
    await expect(from.encode(data,"mail")).rejects.toThrow();
    const msg=await from.encode(data,"mail",scope);
    const meta=await to.inspect(msg.id,msg.header,false);
    await expect(to.inspect(msg.id,msg.header,true)).rejects.toThrow();
    await expect(attachmentCrypto(c.secret,c,a,check).inspect(msg.id,msg.header,false)).rejects.toThrow();
    const read=await to.reader(meta);
    expect(await read(0,msg.bytes)).toEqual(data);
    new Uint8Array(msg.bytes)[0]^=1;
    await expect(read(0,msg.bytes)).rejects.toThrow();
    const signal=new AbortController().signal;
    vi.spyOn(accountService,"fileContact").mockReturnValue({box:to,check,owner:b.device,signal});
    const rows=[{id:msg.id,header:msg.header,count:0}];
    const batch=vi.fn(async()=>[new TextEncoder().encode(JSON.stringify(rows)).buffer]);
    vi.spyOn(bridge,"workspaceRecords").mockReturnValue({linuxSites:true,batch});
    expect(await fileTransfer("anon",a.device,a.device,signal).list("inbox")).toEqual([]);
    const mailbox=fileTransfer("anon",a.device,a.device,signal,"mail");
    expect(await mailbox.list("inbox")).toHaveLength(1);
    const before=batch.mock.calls.length;
    expect(await mailbox.list("list","keepers")).toEqual([]);
    expect(batch.mock.calls.length).toBe(before);
  });
  it.each(["anon","fast"] as const)("получает напрямую без хранителей, удаление не оживляет письмо (%s)",async profile=>{
    const a=await user(),b=await user();
    a.person.profile=b.person.profile=profile;
    const sender=attachmentCrypto(a.secret,a,b,check),receiver=attachmentCrypto(b.secret,b,a,check);
    const {data}=await packLetter("Встреча","Через полчаса",[],check);
    const msg=await sender.encode(data,"mail",{scope:"mail",caption:"v1",note:false});
    const ctrl=new AbortController();
    const card={id:a.device,callsign:"Контакт",devices:[{id:a.device,label:"ПК",revoked:false}]};
    vi.spyOn(accountService,"getSnapshot").mockReturnValue({status:"unlocked",profiles:{[profile]:{
      id:b.device,deviceId:b.device,contacts:[card]}}} as unknown as ReturnType<typeof accountService.getSnapshot>);
    vi.spyOn(accountService,"fileContact").mockReturnValue({box:receiver,check,owner:b.device,signal:ctrl.signal});
    let record:string|null=null;
    vi.spyOn(accountService,"mailArchive").mockImplementation(async()=>({data:record,check,save:async s=>{record=s;}}));
    const calls:string[]=[];
    const ok=(v:string)=>[new TextEncoder().encode(v).buffer];
    const batch=async(_s:string,[{key,value}]:{key:string;value:{profile:string;issuer:string;device:string}}[])=>{
      expect(value).toMatchObject({profile,issuer:a.device,device:a.device});
      calls.push(key);
      if(key==="list")return ok(JSON.stringify([{id:msg.id,header:msg.header}]));
      if(key==="inbox"||key==="outbox")return ok("[]");
      if(key==="pull")return [msg.bytes];
      if(["start","append","forget"].includes(key))return ok("ok");
      throw Error();
    };
    vi.spyOn(bridge,"workspaceRecords").mockReturnValue({linuxSites:true,batch} as unknown as ReturnType<typeof bridge.workspaceRecords>);
    const open=()=>openMail(profile,b.device,b.device,ctrl.signal,check);
    const api=await open();
    expect(await api.poll(a.device,a.device)).toEqual({added:1,direct:true,failed:0});
    expect(api.snapshot().rows[0]).toMatchObject({id:msg.id,issuer:a.device,text:"Через полчаса",sent:false});
    await api.remove(api.snapshot().rows[0]);
    const next=await open();
    expect((await next.poll(a.device,a.device)).added).toBe(0);
    expect(next.snapshot().rows).toHaveLength(0);
    expect(calls.filter(k=>k==="pull")).toHaveLength(1);
    expect(calls).not.toContain("index");
    expect(calls).toContain("forget");
  });
});
