import {afterEach,beforeEach,describe,expect,it,vi} from "vitest";
import {AccountService,type Profile} from "./accountService";
import type {AccountStore,StoredAccount} from "./accountStore";
import {accept,captureChat,captureLook,collectMail,mergeMail,page,type Space} from "./deviceSpace";
import {defaults,checkStorage,uid} from "../mail/organizer";
import type {MailBook} from "../mail/mailbox";

const password="local-test-password-550";
const opts={name:"Профиль",fastName:"Север",fastCallsign:"N",callsign:"Z",deviceName:"Станция",password};
const fake=new Map<string,string>();
let current:Profile;
beforeEach(()=>{
  fake.clear();current="fast";
  vi.stubGlobal("window",Object.assign(new EventTarget(),{location:{protocol:"https:"},localStorage:{
    getItem:(k:string)=>fake.get(k)??null,setItem:(k:string,v:string)=>fake.set(k,v),removeItem:(k:string)=>fake.delete(k)}}));
  vi.stubGlobal("BroadcastChannel",undefined);
});
afterEach(()=>{vi.unstubAllGlobals();});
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
  it("три устройства, один пароль, адресные пакеты, согласие, вход, отзыв двух карточек",async()=>{
    const a=client(),b=client(),c=client();
    await a.register(opts);await join(a,b);await join(a,c);
    await enable(a);
    await a.deviceSpace(current,(s,d)=>{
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
