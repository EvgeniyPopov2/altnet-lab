import {captureCinema,cinemaPage,cinemaView} from "./deviceCinema";
import {base64url} from "jose";
import {blankSlide} from "./storySeries";
import {prepareMessage,transcribe} from "../security/cdr";
import {enqueue,setPrefs,packet} from "./dialog";
import {captureChannels,captureFile,captureLink,chunk} from "./deviceContent";
import * as nativeRecords from "../nativeWorkspaceRecords";
import {fileDigest} from "./attachmentCrypto";
import {afterEach,beforeEach,describe,expect,it,vi} from "vitest";
import {packLetter} from "../mail/letter";
import {accountService,AccountService,type Profile} from "./accountService";
import type {AccountStore,StoredAccount} from "./accountStore";
import {accept,captureChat,captureLook,collectMail,mergeMail,page,type Space} from "./deviceSpace";
import {defaults,checkStorage,uid} from "../mail/organizer";
import type {MailBook} from "../mail/mailbox";

const password="local-test-password-550";
const opts={name:"Профиль",fastName:"Север",fastCallsign:"N",callsign:"Z",deviceName:"Станция",password};
const fake=new Map<string,string>();
// Четыре символа OggS могут случайно встретиться внутри длинного шифротекста.
// Ищем сигнатуру вместе с частью тестового звука до и после кодирования.
function expectProtectedAudio(raw:Uint8Array,...labels:string[]){
  const stored=JSON.stringify([...fake]);
  for(const sample of [raw.subarray(0,30),raw.subarray(-30)]){
    for(const text of [new TextDecoder().decode(sample),base64url.encode(sample)]){
      expect(stored.includes(text),"В хранилище обнаружен фрагмент тестового аудио").toBe(false);
    }
  }
  for(const label of labels)expect(stored.includes(label),"В хранилище открытые подписи").toBe(false);
}
let current:Profile;
beforeEach(()=>{
  fake.clear();current="fast";
  vi.stubGlobal("window",Object.assign(new EventTarget(),{location:{protocol:"https:"},localStorage:{
    getItem:(k:string)=>fake.get(k)??null,setItem:(k:string,v:string)=>fake.set(k,v),removeItem:(k:string)=>fake.delete(k)}}));
  vi.stubGlobal("BroadcastChannel",undefined);
});
afterEach(()=>{vi.restoreAllMocks();vi.unstubAllGlobals();});
function client(){
  let stored:StoredAccount|null=null;
  const store:AccountStore={read:async()=>structuredClone(stored),write:async(rev,next,signal)=>{
    signal?.throwIfAborted();if(rev!==(stored?.revision??0))throw Error("CAS");stored=structuredClone(next);
  }};
  return new AccountService(store,undefined,()=>current);
}
const me=(s:AccountService)=>s.getSnapshot().profiles![current];
const id=(s:AccountService)=>me(s).deviceId;
async function join(a:AccountService,b:AccountService){
  const q=await b.createEnrollment({deviceName:"Личный",password});
  const response=await a.approveEnrollment(q.request,q.pairingCode);
  await b.finishEnrollment(q.pending,password,response,me(a).id);
  expect(id(b)).not.toBe(id(a));
  expect(me(b).id).toBe(me(a).id);
}
const enable=(a:AccountService)=>a.deviceSpace(current,s=>{s.login=Date.now();s.enabled=true;});
async function send(a:AccountService,b:AccountService){
  const token=await a.prepareOwnDevicePacket(current,id(b));
  await b.receiveOwnDevicePacket(current,id(a),token);return token;
}
const contact="2".repeat(64),expires=Date.now()+86400000;
function empty():MailBook{
  return {v:1,owner:contact,device:contact,routes:[],searches:[],pins:[],settings:defaults(),drafts:[],plans:[],answered:{},rows:[],deleted:{}};
}
describe("личные устройства",()=>{
  it("скрывает оценки после отзыва, исключает другой профиль и не принимает отложенную правку",async()=>{
    const a=client(),b=client();
    await a.register(opts);await join(a,b);
    const owner=me(a).id;
    const film={source:contact,title:"Два берега",cid:"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq"};
    await enable(a);await enable(b);
    await a.setJournalSync(owner,true);await b.setJournalSync(owner,true);
    const rate=(stars:number)=>b.movieShelf(current,owner,{op:"opinion",film,value:{stars,text:"Личный текст",spoiler:true}});
    await rate(5);await send(a,b);
    const packet=await send(b,a);
    expect(packet).not.toContain("Два берега");
    expect(JSON.stringify([...fake])).not.toContain("Личный текст");
    expect((await a.movieShelf(current,owner)).reviews).toEqual([{...film,stars:5,text:"",spoiler:false}]);
    current="anon";
    await expect(a.setJournalSync(owner,true)).rejects.toThrow();
    expect((await a.movieShelf(current,me(a).id)).reviews).toBeUndefined();
    current="fast";
    await b.setJournalSync(owner,false);await send(b,a);
    expect((await a.movieShelf(current,owner)).reviews).toEqual([]);
    expect((await b.movieShelf(current,owner)).reviews?.[0].text).toBe("Личный текст");
    await b.setJournalSync(owner,true);await send(b,a);await send(a,b);await send(b,a);
    expect((await a.movieShelf(current,owner)).reviews?.[0].stars).toBe(5);
    await rate(1);
    const stale=await b.prepareOwnDevicePacket(current,id(a));
    await a.revokePair(current,id(b));
    await expect(a.receiveOwnDevicePacket(current,id(b),stale)).rejects.toThrow();
    expect((await a.movieShelf(current,owner)).reviews).toEqual([]);
  });
  it("переносит позицию фильма между связанными устройствами только после взаимного согласия",async()=>{
    const a=client(),b=client(),c=client();
    await a.register(opts);await join(a,b);await join(a,c);
    for(const x of [a,b,c])await enable(x);
    const cid="bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq";
    const watch=(x:AccountService,at:number)=>x.deviceSpace(current,(s,by)=>captureCinema(s,by,
      {op:"watch",clip:{cid,title:"Скрытое название",kind:"film",duration:900,at}}));
    const sync=(x:AccountService,on=true)=>x.deviceSpace(current,s=>{s.videoSync=on;});
    await sync(a);await watch(a,47);
    await send(a,b);await send(b,a);await send(a,b);
    expect((await b.deviceSpace(current)).remote).toEqual([]);
    await sync(b);await send(b,a);
    const token=await send(a,b);
    expect(token).not.toContain(cid);
    expect(JSON.stringify([...fake])).not.toContain("Скрытое название");
    expect((await b.deviceSpace(current)).remote[0]?.at).toBe(47);
    await expect(c.receiveOwnDevicePacket(current,id(a),token)).rejects.toThrow();
    await send(a,c);await send(c,a);await send(a,c);
    expect((await c.deviceSpace(current)).remote).toEqual([]);
    await watch(b,201);await send(b,a);
    expect((await a.deviceSpace(current)).remote[0]?.at).toBe(201);
    await watch(a,12);await send(a,b);
    expect((await b.deviceSpace(current)).remote[0]?.at).toBe(12);
    await b.deviceSpace(current,(s,by)=>captureCinema(s,by,{op:"forget",cid}));
    await send(b,a);
    expect((await a.deviceSpace(current)).remote).toEqual([]);
    expect((await a.deviceSpace(current)).replaced).toEqual([cid]);
    await watch(b,98);await send(b,a);await send(a,b);
    // Both toggles happen offline. A never receives the disabled packet.
    await sync(b,false);await sync(b);await send(b,a);await send(a,b);
    expect((await a.deviceSpace(current)).remote).toEqual([]);
    await watch(b,113);await send(b,a);
    expect((await a.deviceSpace(current)).remote[0]?.at).toBe(113);
    await sync(b,false);await send(b,a);
    expect((await a.deviceSpace(current)).remote).toEqual([]);
    current="anon";
    expect((await sync(a)).videoSync).toBe(false);
  });
  it("не отправляет лишнее при паузе, недостатке места или повторе квитанции",()=>{
    const s:Space={v:1,epoch:"b".repeat(43),enabled:true,videoSync:true,rev:1,login:1,clock:0,records:{},peers:{}};
    const by="1".repeat(64),other="2".repeat(64);
    const cid="bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq";
    const clip={cid,title:"Путь",kind:"film" as const,at:444,duration:900};
    captureCinema(s,by,{op:"watch",clip:{...clip,kind:"short"}});
    expect(s.videoCues).toBeUndefined();
    captureCinema(s,by,{op:"watch",clip});
    expect(cinemaPage(s,other,"fast",1000)?.copy).toBeUndefined();
    const update={...page(s,by,other),epoch:"c".repeat(43),forEpoch:s.epoch,forRev:s.rev,cinema:{ack:0}};
    accept(s,other,update,"fast");
    expect(cinemaPage(s,other,"anon",1000)).toBeUndefined();
    expect(cinemaPage(s,other,"fast",100)?.copy).toBeUndefined();
    s.paused=[by];
    expect(cinemaPage(s,other,"fast",1000)?.copy).toBeUndefined();
    delete s.paused;
    expect(cinemaPage(s,other,"fast",1000)?.copy?.rows).toHaveLength(1);
    accept(s,other,{...update,cinema:{ack:1}},"fast");
    expect(cinemaPage(s,other,"fast",1000)?.copy).toBeUndefined();
    const copy={version:2,rows:[{n:2,cid,value:{title:clip.title,at:999,duration:900}}]};
    expect(()=>accept(s,other,{...update,cinema:{ack:1,copy}},"fast")).toThrow();
    copy.rows[0].value.at=101;
    accept(s,other,{...update,cinema:{ack:1,copy}},"fast");
    expect(cinemaView(s,by).remote[0]?.at).toBe(101);
    expect(cinemaView(s,by,()=>false).remote).toEqual([]);
    captureCinema(s,by,{op:"forget",cid});
    accept(s,other,{...update,cinema:{ack:1,copy}},"fast");
    expect(cinemaView(s,by).remote).toEqual([]);
    expect(cinemaPage(s,other,"fast",1000)?.copy?.rows[0].value).toBeNull();
  });
  it("три устройства, один пароль, адресные пакеты, согласие, вход, отзыв двух карточек",async()=>{
    const a=client(),b=client(),c=client();
    await a.register(opts);await join(a,b);await join(a,c);
    await enable(a);
    await a.deviceSpace(current,(s,d)=>{
      enqueue(s,d,{contact,device:contact},{kind:"text",text:"Северный диалог",target:""});
      setPrefs(s,d,contact,{folder:"Северный архив",archive:true});
      captureLook(s,d,{appearance:"folio",accent:"blue"});
      captureChat(s,d,[{id:contact,contact,device:contact,expires,note:true,sent:false,text:"Северный ветер"}]);
    });
    await send(a,b);await send(b,a);
    expect((await b.deviceSpace(current)).lines).toEqual([]);
    await enable(b);await enable(c);
    await send(b,a);await send(c,a);
    const token=await send(a,b);
    expect(token).not.toContain("Северный");
    await expect(c.receiveOwnDevicePacket(current,id(a),token)).rejects.toThrow();
    await b.receiveOwnDevicePacket(current,id(a),token);
    await expect(b.receiveOwnDevicePacket(current,id(a),token.slice(0,-5)+"abcde")).rejects.toThrow();
    expect((await b.deviceSpace(current)).lines).toHaveLength(1);
    const replica=await b.deviceSpace(current);
    expect(replica.messages.map(r=>r.event.text)).toEqual(["Северный диалог"]);
    expect(replica.preferences[contact].archive).toBe(true);
    expect(packet(replica.messages,id(b),{contact,device:contact})).toBeUndefined();
    expect((await b.deviceSpace(current)).look?.appearance).toBe("folio");
    expect((await a.deviceSpace(current)).peers[id(b)].login).toBeGreaterThan(0);
    expect(Array.from(fake.values()).join()).not.toContain("Северный");
    current="anon";expect((await b.deviceSpace(current)).count).toBe(0);
    const anon=id(c);current="fast";
    const stale=await c.prepareOwnDevicePacket(current,id(a));
    a.lock();await a.unlock(password);await a.revokePair(current,id(c));
    await expect(a.receiveOwnDevicePacket(current,id(c),stale)).rejects.toThrow();
    await expect(a.prepareOwnDevicePacket(current,id(c))).rejects.toThrow();
    await send(a,b);
    await expect(b.prepareOwnDevicePacket(current,id(c))).rejects.toThrow();
    current="anon";await expect(a.prepareOwnDevicePacket(current,anon)).rejects.toThrow();
    await send(a,b);await expect(b.prepareOwnDevicePacket(current,anon)).rejects.toThrow();
  },30000);
  it("порции и квитанции, черновики, локальные правила и безвозвратное удаление",async()=>{
    const a=client(),b=client();
    await a.register(opts);await join(a,b);
    await enable(a);await enable(b);
    const src=empty(),dst=empty();
    src.settings.acceptSearch=true;src.settings.snippets=false;
    src.rows=Array.from({length:6},(_,i)=>({id:String(i+1).repeat(64),issuer:contact,device:contact,read:false,
      expires,sent:false,subject:"Встреча",files:[],text:"б".repeat(23000)}));
    src.drafts=[{key:uid(),address:"",device:"",updated:Date.now(),subject:"Ответ",text:"В пятницу"}];
    await a.deviceSpace(current,(s,d)=>collectMail(s,d,src));
    await send(b,a);
    const first=await send(a,b);
    expect((await b.deviceSpace(current)).count).toBe(2);
    for(let i=0;i<3;i++){await send(b,a);await send(a,b);}
    let result=dst;
    await b.deviceSpace(current,s=>{result=mergeMail(s,dst);});
    checkStorage(result);
    expect(result.rows).toHaveLength(6);expect(result.copies).toHaveLength(6);
    expect(result.drafts).toEqual(src.drafts);expect(result.settings.acceptSearch).toBe(false);
    expect(result.settings.snippets).toBe(false);
    await b.deviceSpace(current,(s,d)=>collectMail(s,d,{...result,rows:[],drafts:[]},result));
    await b.receiveOwnDevicePacket(current,id(a),first);
    await send(b,a);
    await a.deviceSpace(current,s=>{result=mergeMail(s,src);});
    expect(result.rows).toEqual([]);expect(result.drafts).toEqual([]);
  },30000);
  it("изменения при паузе не перезаписываются при включении",()=>{
    const s:Space={v:1,epoch:"a".repeat(43),enabled:true,rev:1,login:1,clock:0,records:{},peers:{}};
    const original=empty(),by="3".repeat(64);
    original.drafts=[{key:uid(),updated:Date.now(),subject:"Ответ",text:"Старый",address:"",device:""}];
    collectMail(s,by,original);
    s.enabled=false;
    const edited={...original,drafts:[{...original.drafts[0],text:"Изменено в паузе"}]};
    collectMail(s,by,edited,original);
    expect(JSON.stringify(s)).not.toContain("Изменено в паузе");
    s.enabled=true;collectMail(s,by,edited);
    expect(mergeMail(s,edited).drafts[0].text).toBe("Изменено в паузе");
  });
  it("экран, таймер, пароль, паника и пять ошибок",async()=>{
    const a=client();
    await a.register(opts);
    const identity=id(a);
    await expect(a.configureQuick(password+"!", "127203")).rejects.toThrow();
    await expect(a.configureQuick(password,"123")).rejects.toThrow();
    expect(a.quickStatus().until).toBe(0);
    await a.configureQuick(password,"127203");
    a.lockScreen();
    expect(a.getSnapshot().profiles).toBeUndefined();
    await expect(a.unlock("999998","pin")).rejects.toThrow();
    await a.unlock("127203","pin");
    expect(id(a)).toBe(identity);
    a.lockScreen();
    for(let i=0;i<5;i++)await expect(a.unlock("999998","pin")).rejects.toThrow();
    await expect(a.unlock("127203","pin")).rejects.toThrow();
    await a.unlock(password);await a.configureQuick(password,"127203");a.lockScreen();
    const clock=vi.spyOn(Date,"now").mockReturnValue(Date.now()+16*60000);
    try{await expect(a.unlock("127203","pin")).rejects.toThrow();}finally{clock.mockRestore();}
    await a.unlock(password);await a.configureQuick(password,"127203");a.lockScreen();
    window.dispatchEvent(new Event("altnet:security-error"));
    await expect(a.unlock("127203","pin")).rejects.toThrow();
    await a.unlock(password);await a.configureQuick(password,"127203");a.lock();
    await expect(a.unlock("127203","pin")).rejects.toThrow();
    await a.unlock(password);expect(id(a)).toBe(identity);
  },30000);
  it("копии по согласию, докачка, удаление, проверка и изоляция отозванного устройства",async()=>{
    const a=client(),b=client();
    await a.register(opts);await join(a,b);
    await enable(a);await enable(b);
    const data=new Uint8Array(chunk+12).fill(65),cid=await fileDigest(data);
    const root=me(a).id,source=id(a);
    const room={tag:"c0123456789abcde",seq:2,members:[],channels:[{id:1,name:"Альфа",min:"reader" as const}],
      posts:[{id:1,channel:1,author:"Я",text:"План на завтра"}]};
    await a.deviceSpace(current,(s,d)=>{
      s.media=true;
      captureChannels(s,d,{hosted:[room],inbox:[],sent:0},root,()=>"Станция");
      captureFile(s,d,{id:contact,kind:"txt",size:data.length,contact,device:contact,scope:"dm",sent:true,caption:"Тест",expires,cid},data);
    });
    await send(b,a);await send(a,b);
    expect((await b.deviceSpace(current)).files).toEqual([]);
    await b.deviceSpace(current,s=>{s.media=true;});
    await send(b,a);
    const first=await send(a,b);
    expect((await b.deviceSpace(current)).files[0].parts).toBe(1);
    expect((await b.deviceSpace(current)).channels[0].posts).toEqual(room.posts);
    await b.receiveOwnDevicePacket(current,source,first);
    await expect(b.deviceAttachment(current,source,contact)).rejects.toThrow();
    b.lock();await b.unlock(password);
    await send(b,a);await send(a,b);
    expect((await b.deviceSpace(current)).files[0].parts).toBe(2);
    expect(Array.from(fake.values()).join()).not.toContain("План на завтра");
    const api=vi.fn().mockResolvedValue(["blocked"]);
    const bridge=vi.spyOn(nativeRecords,"workspaceRecords").mockReturnValue({linuxSites:true,batch:api});
    await expect(b.deviceAttachment(current,source,contact)).rejects.toThrow("не пройдена");
    api.mockResolvedValue([data.buffer]);
    expect((await b.deviceAttachment(current,source,contact)).size).toBe(data.length);
    bridge.mockRestore();
    current="anon";expect((await b.deviceSpace(current)).files).toEqual([]);current="fast";
    await a.deviceSpace(current,(s,d)=>captureChannels(s,d,{hosted:[],inbox:[],sent:0},root,()=>"Станция"));
    await send(b,a);await send(a,b);
    expect((await b.deviceSpace(current)).channels).toEqual([]);
    const names=[...fake.keys()].filter(k=>k.startsWith("altnet.device-part."));
    expect(names).toHaveLength(4);
    fake.set(names[3],fake.get(names[1])!);
    await expect(b.deviceAttachment(current,source,contact)).rejects.toThrow();
    await a.revokePair(current,id(b));
    await expect(a.prepareOwnDevicePacket(current,id(b))).rejects.toThrow();
  },30000);
  it("письмо с очищенным файлом, повторная проверка и удаление на обоих устройствах",async()=>{
    const a=client(),b=client();
    await a.register(opts);await join(a,b);
    for(const device of [a,b])await device.deviceSpace(current,s=>{s.enabled=true;s.media=true;});
    const scan=vi.fn().mockResolvedValueOnce([new TextEncoder().encode("safe").buffer]).mockResolvedValueOnce(["blocked"])
      .mockResolvedValueOnce([new TextEncoder().encode("rechecked").buffer]);
    vi.spyOn(nativeRecords,"workspaceRecords").mockReturnValue({linuxSites:true,batch:scan});
    vi.spyOn(accountService,"uploadSignal").mockReturnValue(new AbortController().signal);
    const {letter,data}=await packLetter("Файл","Текст",[new File(["secret"],"hidden.txt",{type:"text/plain"})],()=>{});
    const src=empty(),cid=await fileDigest(data);
    src.rows.push({id:contact,issuer:contact,device:contact,sent:false,read:false,expires,...letter});
    await a.deviceSpace(current,(s,d)=>{
      captureFile(s,d,{id:contact,kind:"mail",contact,device:contact,scope:"mail",sent:false,
        cid,caption:"v1",size:data.length,expires},data);
      collectMail(s,d,src);
    });
    data.fill(0);
    await send(b,a);await send(a,b);
    const file=()=>b.deviceAttachment(current,id(a),contact,0);
    await expect(file()).rejects.toThrow("не выдан");
    expect(await (await file()).text()).toBe("rechecked");
    expect(scan).toHaveBeenCalledTimes(3);
    await a.deviceSpace(current,(s,d)=>collectMail(s,d,empty(),src));await send(a,b);
    expect((await b.deviceSpace(current)).files).toEqual([]);
    await expect(file()).rejects.toThrow();
    expect([...fake.keys()].filter(k=>k.includes("device-part"))).toHaveLength(0);
  },30000);
  it("ссылки на 3 ГиБ не занимают квоту копий и скрывают секреты от интерфейса",async()=>{
    const a=client(),b=client();
    await a.register(opts);await join(a,b);
    await enable(a);await enable(b);
    const secret="A".repeat(43),desc={id:contact,kind:"film" as const,contact,device:contact,scope:"dm",
      size:3*1024**3,sent:false,cid:"cidv1-sha256-"+contact,expires,caption:"Архив записи"};
    await a.deviceSpace(current,(s,d)=>{
      s.media=true;
      captureLink(s,d,desc,secret,[contact]);
      captureLink(s,d,desc,secret,[contact]);
      expect(Object.keys(s.links!)).toHaveLength(1);
      expect(()=>captureLink(s,d,{...desc,id:"4".repeat(64),size:desc.size+1},secret)).toThrow();
      expect(()=>captureLink(s,d,{...desc,id:"5".repeat(64),scope:"mail"},secret)).toThrow();
    });
    await send(b,a);await send(a,b);
    expect((await b.deviceSpace(current)).files).toEqual([]);
    await b.deviceSpace(current,s=>{s.media=true;});
    await send(b,a);
    const token=await send(a,b);
    expect(token.length).toBeLessThan(220000);
    expect(token).not.toContain(secret);
    const received=(await b.deviceSpace(current)).files;
    expect(received).toHaveLength(1);
    expect(received[0]).toMatchObject({...desc,parts:0,linked:true});
    expect(received[0]).not.toHaveProperty("grant");
    expect(received[0]).not.toHaveProperty("contentKey");
    expect(received[0]).not.toHaveProperty("holders");
    expect([...fake.keys()].filter(k=>k.includes("device-part"))).toHaveLength(0);
    expect([...fake.values()].join(" ")).not.toContain(secret);
    expect([...fake.values()].join(" ")).not.toContain(desc.caption);
    await expect(b.deviceAttachment(current,id(a),contact)).rejects.toThrow();
    b.lock();await b.unlock(password);
    await b.receiveOwnDevicePacket(current,id(a),token);
    expect((await b.deviceSpace(current)).files).toHaveLength(1);
    await b.deviceSpace(current,s=>{s.media=false;});
    expect((await b.deviceSpace(current)).files).toHaveLength(0);
  },30000);
  it("открывает связанный файл только в проверенной паре и прекращает чтение при отключении",async()=>{
    const a=client(),b=client(),peer=client();
    await a.register(opts);await join(a,b);await peer.register({...opts,name:"Почта"});
    const contact=me(peer).id,device=id(peer);
    for(const c of [a,b]){
      await c.trustContact(current,await peer.exportCard(current),contact);
      await c.deviceSpace(current,s=>{s.enabled=s.media=true;});
    }
    const body=new TextEncoder().encode("single encrypted object");
    const box=a.fileContact(current,contact,device).box;
    const w=await box.writer(body.length,await fileDigest(body),"webm");
    const bytes=await w.encrypt(body);
    const {meta,contentKey}=await box.link(w.id,w.header,true);
    await a.deviceSpace(current,(s,d)=>captureLink(s,d,{...meta,scope:"dm",sent:true,contact,device,caption:""},contentKey,[contact]));
    await send(b,a);await send(a,b);
    const open=()=>b.linkedRead(current,id(a),meta.id,contact,device,"dm");
    const reader=await open();
    expect(await reader.decrypt(0,bytes)).toEqual(body);
    await b.deviceSpace(current,s=>{s.login=Date.now();});
    await reader.refresh();
    await expect(b.linkedRead(current,id(a),meta.id,contact,device,"mail")).rejects.toThrow();
    await b.deviceSpace(current,s=>{s.media=false;});
    await expect(reader.refresh()).rejects.toThrow();
    await expect(open()).rejects.toThrow();
    await b.deviceSpace(current,s=>{s.media=true;});
    const resumed=await open();
    await b.removeContact(current,contact);
    await expect(resumed.refresh()).rejects.toThrow();
    await expect(open()).rejects.toThrow();
  },30000);
  it("старое согласие и чужой автор не проходят проверку",()=>{
    const s:Space={v:1,epoch:"a".repeat(43),enabled:true,rev:1,login:1,clock:0,records:{},peers:{}};
    const t={...s,epoch:"b".repeat(43),peers:{},records:{}};
    const other="3".repeat(64);
    const yes=page(t,other,contact);
    accept(s,other,yes);accept(s,other,{...yes,enabled:false,rev:2});accept(s,other,yes);
    expect(s.peers[other].want).toBe(false);
    expect(()=>accept(s,other,{...yes,rev:3,forRev:s.rev,forEpoch:s.epoch,changes:[{by:contact,n:1,k:"look",value:{appearance:"pulse",accent:"mint"}}]})).toThrow();
  });
});

describe("Локальная медиатека",()=>{
  it("закрывает исходники, сохраняет только проверенный GIF и разделяет профили",async()=>{
    const a=client();
    await a.register(opts);
    const lock=new AbortController();
    vi.spyOn(accountService,"uploadSignal").mockReturnValue(lock.signal);
    const batch=vi.fn().mockResolvedValueOnce(["blocked"])
      .mockResolvedValueOnce([new TextEncoder().encode("GIF89a-clean").buffer]);
    vi.spyOn(nativeRecords,"workspaceRecords").mockReturnValue({linuxSites:true,batch});
    const raw=new File(["original-data"],"private-title.gif",{type:"image/gif"});
    const add=(file:File)=>a.motionShelf(current,{op:"add",name:"Только мне",kind:"gif",file});
    await expect(add(raw)).rejects.toThrow();
    await expect(prepareMessage(raw,"gif")).rejects.toThrow();
    const clean=await prepareMessage(raw,"gif");
    const [item]=await add(clean);
    expect(await item.file.text()).toBe("GIF89a-clean");
    await expect(add(clean)).rejects.toThrow("уже есть");
    expect(JSON.stringify([...fake])).not.toMatch(/Только мне|GIF89a|private-title|original-data/);
    const [marked]=await a.motionShelf(current,{op:"favorite",id:item.id});
    expect(marked.favorite).toBe(true);
    current="anon";
    expect(await a.motionShelf(current)).toEqual([]);
    await expect(a.motionShelf("fast")).rejects.toThrow();
    current="fast";
    const key=[...fake.keys()].find(k=>k.startsWith("altnet.motion."))!;
    fake.set(key.slice(0,-1)+"1",fake.get(key)!);
    await expect(a.motionShelf(current)).rejects.toThrow();
    fake.delete(key.slice(0,-1)+"1");
    expect(await a.motionShelf(current,{op:"remove",id:item.id})).toEqual([]);
    lock.abort();
    await expect(add(clean)).rejects.toThrow();
  },20000);
  it("не возвращает расшифровку после блокировки или без локального сервиса",async()=>{
    const audio=new Blob(["OggS"]);
    await expect(transcribe(audio)).rejects.toThrow();
    const lock=new AbortController();
    vi.spyOn(accountService,"uploadSignal").mockReturnValue(lock.signal);
    const batch=vi.fn(async()=>{lock.abort();return [new TextEncoder().encode('{"text":"слова"}').buffer];});
    vi.spyOn(nativeRecords,"workspaceRecords").mockReturnValue({linuxSites:true,batch});
    await expect(transcribe(audio)).rejects.toThrow();
    expect(batch).toHaveBeenCalledOnce();
  });
});

describe("Личная медиатека",()=>{
  it.each(["anon","fast"] as Profile[])("архив по взаимному разрешению, закрепление, музыка, отзыв и удаление копий · %s",async route=>{
    const a=client(),b=client();
    await a.register(opts);await join(a,b);current=route;
    const lock=new AbortController();
    vi.spyOn(accountService,"uploadSignal").mockReturnValue(lock.signal);
    const raw=new TextEncoder().encode("OggS"+"x".repeat(33700));
    const batch=vi.fn().mockImplementation(async()=>[raw.slice().buffer]);
    vi.spyOn(nativeRecords,"workspaceRecords").mockReturnValue({linuxSites:true,batch});
    const track=await prepareMessage(new Blob([raw]),"voice");
    const draft={slides:[{...blankSlide(),text:"Личный кадр"}],track,volume:32,melody:0};
    const added=await a.storyArchive(current,{op:"add",draft,status:"Серия"});
    const key=added.items[0].id;
    const songs=await a.storyArchive(current,{op:"add",draft,status:"Только мелодия"},true);
    expect(songs.items).toHaveLength(1);
    expect((await a.storyArchive(current)).items).toHaveLength(1);
    const settings=(c:AccountService,on:boolean)=>c.deviceSpace(current,s=>{s.enabled=s.media=true;s.albumSync=on;});
    const sync=async(count:number)=>{for(let i=0;i<count;i++){await send(b,a);expect(await send(a,b)).not.toContain("Личный кадр");}};
    const mirror=async()=>(await b.deviceSpace(current)).remoteStories;
    await settings(a,true);await settings(b,false);await sync(2);
    expect(await mirror()).toEqual([]);
    await settings(b,true);await sync(3);
    await expect(b.sharedStory(current,id(a),key)).rejects.toThrow();
    await sync(5);
    expect(await mirror()).toMatchObject([{id:key,ready:true,parts:3,pinned:false}]);
    expect((await b.storyArchive(current)).items).toHaveLength(0);
    expect((await b.storyArchive(current,undefined,true)).items).toHaveLength(0);
    const open=()=>b.sharedStory(current,id(a),key);
    expect((await open()).track?.size).toBe(raw.length);
    batch.mockResolvedValueOnce(["blocked"]);
    await expect(open()).rejects.toThrow();
    const oldVersion=await a.ownDeviceSyncVersion(current);
    await a.storyArchive(current,{op:"pin",id:key,pinned:true});
    expect(await a.ownDeviceSyncVersion(current)).not.toBe(oldVersion);
    await sync(1);
    expect((await mirror())[0].pinned).toBe(true);
    const cover={title:"Походы",theme:1,icon:3};
    await a.storyArchive(current,{op:"pin",id:key,pinned:true,cover});
    await sync(1);
    expect((await mirror())[0]).toMatchObject({cover,ready:true,received:3});
    b.lock();await b.unlock(password);expect((await open()).slides[0].text).toBe("Личный кадр");
    current=route==="fast"?"anon":"fast";expect(await mirror()).toEqual([]);current=route;
    const slots=()=>[...fake.keys()].filter(k=>k.startsWith("altnet.device-part."));
    expect(slots()).toHaveLength(3);
    const [one,two]=slots(),before=fake.get(one)!;
    fake.set(one,fake.get(two)!);await expect(open()).rejects.toThrow();fake.set(one,before);
    expectProtectedAudio(raw,"Личный кадр","Только мелодия");
    await settings(b,false);expect(slots()).toHaveLength(0);await expect(open()).rejects.toThrow();
    await settings(b,true);await sync(7);expect((await mirror())[0].ready).toBe(true);
    await a.storyArchive(current,{op:"remove",id:key});await sync(1);
    expect(await mirror()).toEqual([]);expect(slots()).toHaveLength(0);
    expect((await a.storyArchive(current,undefined,true)).items).toHaveLength(1);
  },60000);

  it.each(["anon","fast"] as Profile[])("автоматическая очередь видит изменения отдельно от переписки · %s",async route=>{
    const a=client(),b=client();
    await a.register(opts);await join(a,b);current=route;
    for(const c of [a,b])await c.deviceSpace(route,s=>{s.login=Date.now();s.enabled=s.media=s.albumSync=true;});
    const accepted=new Map<string,string>();
    async function drain(){
      for(let step=0;step<12;step++){
        let moved=false;
        for(const [src,dst] of [[a,b],[b,a]]){
          const version=await src.ownDeviceSyncVersion(route);
          if(accepted.get(id(src))===version)continue;
          const q=await src.prepareOwnDevicePacketForQueue(route,id(dst));
          await dst.receiveOwnDevicePacket(route,id(src),q.packet);
          accepted.set(id(src),q.version);moved=true;
        }
        if(!moved)return;
      }
      throw Error("Очередь не остановилась");
    }
    await drain();
    if(route==="fast"){
      const cid="bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq";
      for(const src of [a,b])await src.deviceSpace(route,s=>{s.videoSync=true;});
      await drain();
      await a.deviceSpace(route,(s,by)=>captureCinema(s,by,{op:"watch",clip:{cid,title:"Авто",kind:"film",duration:192,at:22}}));
      await drain();
      expect((await b.deviceSpace(route)).remote[0]?.at).toBe(22);
    }
    const draft={slides:[{...blankSlide(),text:"Архив"}],volume:35,melody:1};
    const [item]=(await a.storyArchive(route,{op:"add",draft,status:"Запись"})).items;
    await drain();
    expect((await b.sharedStory(route,id(a),item.id)).melody).toBe(1);
    await a.storyArchive(route,{op:"pin",id:item.id,pinned:true});await drain();
    expect((await b.deviceSpace(route)).remoteStories[0].pinned).toBe(true);
    await a.storyArchive(route,{op:"remove",id:item.id});await drain();
    expect((await b.deviceSpace(route)).remoteStories).toHaveLength(0);
  },30000);
  it("архив отделён от другого профиля, сохраняется после входа и проверяет порядок частей",async()=>{
    const a=client();
    await a.register(opts);
    const lock=new AbortController();
    vi.spyOn(accountService,"uploadSignal").mockReturnValue(lock.signal);
    const raw=new TextEncoder().encode("OggS"+"x".repeat(535000));
    const batch=vi.fn().mockImplementation(async()=>[raw.slice().buffer]);
    vi.spyOn(nativeRecords,"workspaceRecords").mockReturnValue({linuxSites:true,batch});
    const track=await prepareMessage(new Blob([raw]),"voice");
    const draft={slides:[{...blankSlide(),text:"Только у меня"}],track,volume:32,melody:0};
    const stored=await a.storyArchive("fast",{op:"add",draft,status:"Песня"});
    const key=stored.items[0].id;
    const read=()=>a.storyArchive("fast",{op:"read",id:key});
    const slots=[...fake.keys()].filter(k=>k.startsWith("altnet.stories.")&&k.includes(key));
    expect(slots).toHaveLength(2);
    expectProtectedAudio(raw,"Только у меня","Песня");
    const first=fake.get(slots[0])!;
    fake.set(slots[0],fake.get(slots[1])!);
    await expect(read()).rejects.toThrow();
    fake.set(slots[0],first);
    current="anon";
    await expect(read()).rejects.toThrow();
    expect((await a.storyArchive("anon")).items).toHaveLength(0);
    current="fast";a.lock();await expect(read()).rejects.toThrow();
    await a.unlock(password);
    const restored=(await read()).opened!;
    expect(restored.track?.size).toBe(raw.length);
    expect(restored.slides[0].text).toBe("Только у меня");
    await a.storyArchive("fast",{op:"remove",id:key});
    expect(slots.some(k=>fake.has(k))).toBe(false);
    await expect(read()).rejects.toThrow();
    await expect(a.storyArchive("fast",{op:"add",draft:{...draft,track:new File(["OggS"],"raw")},status:""})).rejects.toThrow();
  });
  it.each(["anon","fast"] as Profile[])("два согласия, докачка, отзыв согласия и обновление набора · %s",async route=>{
    const a=client(),b=client();
    await a.register(opts);await join(a,b);
    current=route;
    const lock=new AbortController();
    vi.spyOn(accountService,"uploadSignal").mockReturnValue(lock.signal);
    const raw=new TextEncoder().encode("GIF89a"+"x".repeat(47000));
    const batch=vi.fn().mockImplementation(async()=>[raw.slice().buffer]);
    vi.spyOn(nativeRecords,"workspaceRecords").mockReturnValue({linuxSites:true,batch});
    const clean=await prepareMessage(new Blob([raw]),"animated");
    const [item]=await a.motionShelf(route,{op:"add",name:"Только наше",pack:"Созвездие",kind:"animated",file:clean});
    const on=(service:AccountService,enabled=true)=>service.deviceSpace(route,s=>{
      s.enabled=s.media=true;s.library=enabled;s.login=Date.now();
    });
    await on(a);await on(b,false);
    await send(a,b);await send(b,a);await send(a,b);
    expect((await b.deviceSpace(route)).shared).toEqual([]);
    await on(b);
    await send(b,a);await send(a,b);await send(b,a);
    const first=await send(a,b);
    expect(first).not.toContain("Созвездие");
    await b.receiveOwnDevicePacket(route,id(a),first);
    expect((await b.deviceSpace(route)).shared[0]).toMatchObject({name:"Только наше",pack:"Созвездие",ready:false});
    await expect(b.sharedArtwork(route,id(a),item.id)).rejects.toThrow();
    await send(b,a);await send(a,b);
    expect((await b.deviceSpace(route)).shared[0]?.ready).toBe(true);
    const slots=()=>[...fake.keys()].filter(k=>k.startsWith("altnet.device-part.v1."));
    expect(slots()).toHaveLength(2);
    expect(JSON.stringify([...fake])).not.toMatch(/Созвездие|Только наше|GIF89a/);
    const slot=slots()[0],good=fake.get(slot)!;
    fake.set(slot,fake.get(slots()[1])!);
    await expect(b.sharedArtwork(route,id(a),item.id)).rejects.toThrow();
    fake.set(slot,good);
    batch.mockResolvedValueOnce(["blocked"]);
    await expect(b.sharedArtwork(route,id(a),item.id)).rejects.toThrow();
    expect((await b.sharedArtwork(route,id(a),item.id)).size).toBe(raw.length);
    await a.motionShelf(route,{op:"favorite",id:item.id});
    await a.motionShelf(route,{op:"move",id:item.id,pack:"Другой набор"});
    await send(a,b);
    expect((await b.deviceSpace(route)).shared[0]).toMatchObject({pack:"Другой набор",ready:true,favorite:true});
    expect(fake.get(slot)).toBe(good);
    await on(b,false);
    expect((await b.deviceSpace(route)).shared).toEqual([]);
    expect(slots()).toHaveLength(0);
    await expect(b.sharedArtwork(route,id(a),item.id)).rejects.toThrow();
    expect((await a.motionShelf(route)).length).toBe(1);
    await send(b,a);await on(b);await send(b,a);await send(a,b);
    expect((await b.deviceSpace(route)).shared).toHaveLength(1);
    await a.motionShelf(route,{op:"remove",id:item.id});await send(a,b);
    expect((await b.deviceSpace(route)).shared).toHaveLength(0);
  },60000);
});
