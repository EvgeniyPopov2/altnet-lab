import {afterEach,beforeEach,describe,expect,it,vi} from "vitest";
import {AccountService,type Profile} from "./accountService";
import type {AccountStore,StoredAccount} from "./accountStore";
import * as recoveryParts from "./recoveryParts";
import {recoverAccount,updateInvitation} from "./account";
import {requestHelp,type FinishHelp} from "./recoveryParts";

const password="local-test-password-550";
const phrase="корабль орбита полюс вечер свет волна";
const opts={name:"Профиль",fastName:"Север",fastCallsign:"N",callsign:"Z",deviceName:"Станция",password};
const newer={password:"new-device-password-887",deviceName:"Мобильный"};
const fake=new Map<string,string>();
let current:Profile;
beforeEach(()=>{
  fake.clear();current="fast";
  vi.stubGlobal("window",Object.assign(new EventTarget(),{location:{protocol:"https:"},localStorage:{
    getItem:(k:string)=>fake.get(k)??null,setItem:(k:string,v:string)=>fake.set(k,v),removeItem:(k:string)=>fake.delete(k)}}));
  vi.stubGlobal("BroadcastChannel",undefined);
});
afterEach(()=>{vi.restoreAllMocks();vi.useRealTimers();vi.unstubAllGlobals();});
function client(){
  let stored:StoredAccount|null=null;
  const store:AccountStore={read:async()=>structuredClone(stored),write:async(rev,next,signal)=>{
    signal?.throwIfAborted();if(rev!==(stored?.revision??0))throw Error("CAS");stored=structuredClone(next);
  }};
  return new AccountService(store,undefined,()=>current);
}
const me=(s:AccountService)=>s.getSnapshot().profiles![current];
const helper=(s:AccountService)=>({id:me(s).id,device:me(s).deviceId});
async function trust(s:AccountService,t:AccountService){
  await s.trustContact(current,await t.exportCard(current),me(t).fingerprint);
  await s.setReputation(current,"person",me(t).id,"trusted");
}
async function group(){
  const s=client(),people=[client(),client(),client()];
  const {recoveryCode}=await s.register(opts);
  await s.setMailName(current,"arctic");
  await Promise.all(people.map(g=>g.register(opts)));
  for(const g of people){await trust(s,g);await trust(g,s);}
  const prepare=()=>s.prepareRecovery(current,"contacts",people.map(helper),recoveryCode,phrase,password);
  return {s,people,prepare,recoveryCode};
}
async function assist(c:AccountService,packet:string,q:Awaited<ReturnType<typeof requestHelp>>){
  const entry=await c.storeRecoveryPart(current,packet);
  return c.approveRecovery(current,entry.plan,q.request,q.check,password);
}
describe("Восстановление по заранее выданному разрешению",()=>{
  it("второе устройство помогает после перезапуска, но обычное подключение не передаёт власть",async()=>{
    const s=client(),linked=client(),target=client();
    const kit=await s.register(opts);
    await s.setMailName("fast","arctic");
    const q=await linked.createEnrollment(opts);
    const response=await s.approveEnrollment(q.request,q.pairingCode);
    await linked.finishEnrollment(q.pending,password,response,me(s).fingerprint);
    expect(me(linked).primary).toBe(false);
    expect(me(linked).id).toBe(me(s).id);
    await expect(linked.exportBackup(kit.recoveryCode)).rejects.toThrow();
    expect(await linked.recoveryList("fast")).toEqual([]);
    const plan=(code:string,pw=password)=>s.prepareRecovery("fast","own",[helper(linked)],code,phrase,pw);
    await expect(plan(kit.recoveryCode,"wrong-local-password")).rejects.toThrow();
    await expect(plan("ALT-R1-"+"A".repeat(43))).rejects.toThrow();
    const provision=vi.spyOn(recoveryParts,"provision");
    const [{packet}]=await plan(kit.recoveryCode);
    const [,,,,,,backup,planCode]=provision.mock.calls[0];
    expect(planCode).not.toBe(kit.recoveryCode);
    await expect(recoverAccount({...newer,recoveryCode:kit.recoveryCode,backup})).rejects.toThrow();
    provision.mockRestore();
    const entry=await linked.storeRecoveryPart("fast",packet);
    expect(JSON.stringify([...fake])).not.toContain(packet);
    expect(packet).not.toContain(phrase);
    const previous=await s.exportCard("fast");
    const owner=me(s).id;
    s.lock();linked.lock();
    await linked.unlock(password);
    expect(await linked.recoveryList("fast")).toEqual([entry]);
    const ask=await target.requestRecovery("fast","own",newer.password);
    const help=(pin:string)=>linked.approveRecovery("fast",entry.plan,ask.request,pin,password);
    await expect(help("bad")).rejects.toThrow();
    const answer=await help(ask.check);
    current="anon";
    await expect(help(ask.check)).rejects.toThrow();
    expect(await linked.recoveryList("anon")).toEqual([]);
    current="fast";
    const recipe={...newer,expectedOwner:owner,phrase,pending:ask.pending,responses:[answer]};
    await expect(target.finishRecovery({...recipe,phrase:"другая строка другая секретная фраза"})).rejects.toThrow();
    await expect(linked.finishRecovery(recipe)).rejects.toThrow();
    const result=await target.finishRecovery(recipe);
    expect(result.recoveryCode).not.toBe(kit.recoveryCode);
    const peer=await updateInvitation(previous,await target.exportCard("fast"),"fast");
    expect(peer.id).toBe(owner);expect(peer.mailName).toBe("arctic");
    expect(peer.devices.filter(d=>d.revoked)).toHaveLength(2);
    expect(me(target).primary).toBe(true);
    await linked.forgetRecoveryPart("fast",entry.plan,password);
    await expect(help(ask.check)).rejects.toThrow();
  },30000);

  it("любые двое из трёх возвращают прежний профиль, адрес и отметки, один или два одинаковых ответа отклоняются",async()=>{
    const {s,people,prepare,recoveryCode}=await group();
    const owner=me(s).id,anon=s.getSnapshot().profiles!.anon.id;
    const plans=await prepare();
    const q=await requestHelp("fast","contacts",newer.password);
    const entries=await Promise.all(people.map((p,i)=>p.storeRecoveryPart("fast",plans[i].packet)));
    const replies=await Promise.all(people.map((p,i)=>p.approveRecovery("fast",entries[i].plan,q.request,q.check,password)));
    s.lock();
    expect(JSON.stringify({plans,replies,entries})).not.toContain(anon);
    const input=(responses:string[]):FinishHelp&typeof newer=>({...newer,phrase,expectedOwner:owner,pending:q.pending,responses});
    const clean=client();
    for(const responses of [[],[replies[0]],[replies[0],replies[0]],replies,[replies[0],replies[1].slice(0,-5)]])
      await expect(clean.finishRecovery(input(responses))).rejects.toThrow();
    const restore=input(replies.slice(0,2));
    await expect(clean.finishRecovery({...restore,expectedOwner:anon})).rejects.toThrow();
    const another=await requestHelp("fast","contacts",newer.password);
    await expect(clean.finishRecovery({...restore,pending:another.pending})).rejects.toThrow();
    for(const [a,b] of [[0,1],[1,2],[2,0]]){
      const target=client();
      const saved=await target.finishRecovery(input([replies[a],replies[b]]));
      expect(me(target).id).toBe(owner);
      expect(me(target).mailName).toBe("arctic");
      expect(me(target).contacts).toHaveLength(3);
      expect(target.getSnapshot().reputation?.fast).toHaveLength(3);
      expect(target.getSnapshot().profiles!.anon.id).toBe(anon);
      expect(saved.recoveryCode).not.toBe(recoveryCode);
      const proof=await target.mailControl("fast","a".repeat(64),"arctic",owner,"b".repeat(64),saved.recoveryCode);
      expect(proof.request.chain).toHaveLength(1);
    }
    vi.useFakeTimers();vi.setSystemTime(q.expires+1);
    await expect(clean.finishRecovery(restore)).rejects.toThrow("истёк");
    await expect(people[0].approveRecovery("fast",entries[0].plan,q.request,q.check,password)).rejects.toThrow("истёк");
  },40000);

  it("восстанавливает из анонимного профиля без книги и отвергает подмену свежей карточки",async()=>{
    current="anon";
    const {s,people,recoveryCode}=await group();
    const [a,b]=people;
    const plans=await s.prepareRecovery("anon","contacts",people.map(helper),recoveryCode,phrase,password,false);
    const target=client();
    const q=await target.requestRecovery("anon","contacts",newer.password);
    const [first,second]=await Promise.all([assist(a,plans[0].packet,q),assist(b,plans[1].packet,q)]);
    const expectedOwner=me(s).id;
    const grant={...newer,phrase,expectedOwner,pending:q.pending,responses:[first,second]};
    const wrong=await a.exportCard("anon");
    const correct=await s.exportCard("anon");
    const fast=s.getSnapshot().profiles!.fast.id;
    expect(JSON.stringify({plans,first,second})).not.toContain(fast);
    s.lock();
    await expect(target.finishRecovery({...grant,latestCards:{anon:wrong}})).rejects.toThrow();
    await target.finishRecovery({...grant,latestCards:{anon:correct}});
    target.lock();await target.unlock(newer.password);
    expect(me(target).id).toBe(expectedOwner);
    expect(me(target).mailName).toBe("arctic");
    expect(me(target).contacts).toHaveLength(0);
    expect(target.getSnapshot().profiles!.fast.id).toBe(fast);
    expect(target.getSnapshot().profiles!.fast.mailName).toBeUndefined();
  },30000);

  it("не смешивает комплекты, профили, чужие устройства и отозванное доверие",async()=>{
    current="anon";
    const {s,people,prepare,recoveryCode}=await group();
    const [a,b,c]=people;
    await expect(s.prepareRecovery("anon","contacts",[a,a,b].map(helper),recoveryCode,phrase,password)).rejects.toThrow();
    const x=await prepare(),y=await prepare();
    await expect(c.storeRecoveryPart("anon",x[0].packet)).rejects.toThrow();
    const q=await requestHelp("anon","contacts",newer.password);
    const responses=[await assist(a,x[0].packet,q),await assist(b,y[1].packet,q)];
    await expect(client().finishRecovery({...newer,expectedOwner:me(s).id,phrase,pending:q.pending,responses})).rejects.toThrow("одного комплекта");
    const prev=(await a.recoveryList("anon"))[0];
    await expect(a.storeRecoveryPart("anon",y[0].packet)).rejects.toThrow();
    const entry=await a.storeRecoveryPart("anon",y[0].packet,prev.plan);
    await expect(a.storeRecoveryPart("anon",x[0].packet,entry.plan)).rejects.toThrow();
    await a.setReputation("anon","person",me(s).id,"blocked");
    await expect(a.approveRecovery("anon",entry.plan,q.request,q.check,password)).rejects.toThrow("Доверяю");
    await s.setReputation("anon","person",me(c).id,null);
    await expect(prepare()).rejects.toThrow("Доверяю");
  },30000);
});
