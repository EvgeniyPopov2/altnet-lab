import {afterEach,describe,expect,it,vi} from "vitest";
import {AccountService} from "./accountService";
import {approveEnrollment,createAccount,createEnrollment,finishEnrollment,invitation,ownDeviceSyncKey,revokeDevice,signOwnDeviceSyncEvent,signOwnDeviceSyncPacket,signReputationStatement,signReputationV2,type AccountSession} from "./account";
import type {AccountStore,StoredAccount} from "./accountStore";
import {digest} from "./accountCrypto";
import {reputationGraphBundle} from "./reputationGraph";
import {evaluateDeviceSync,makeDeviceSyncEvent} from "./deviceSync";
import {sealDeviceSyncPacket} from "./deviceSyncPacket";

const state=vi.hoisted(()=>({profile:"anon" as "anon"|"fast",item:null as null|{id:string;sender:string;device:string;token:string}}));
vi.mock("../settings/profile",()=>({getPrivacyProfile:()=>state.profile}));
vi.mock("../rtc/contactAir",()=>({airRequest:(op:string)=>Promise.resolve(op==="airReputationNext"?state.item:{})}));
afterEach(()=>{state.profile="anon";state.item=null;});

const password="Device sync test password 24";
const options={password,name:"Аноним",callsign:"След",fastName:"Маяк",fastCallsign:"Волна",deviceName:"Основное"};
function memory():AccountStore {
  let value:StoredAccount|null=null;
  return {async read(){return structuredClone(value);},async write(expected,next,signal){
    signal?.throwIfAborted();if((value?.revision??0)!==expected)throw Error("конфликт");value=structuredClone(next);
  }};
}
async function setup() {
  const first=new AccountService(memory()),second=new AccountService(memory());
  await first.register(options);
  const req=await second.createEnrollment({password,deviceName:"Второе"});
  const answer=await first.approveEnrollment(req.request,req.pairingCode);
  await second.finishEnrollment(req.pending,password,answer,first.getSnapshot().profiles!.fast.id);
  return {first,second,firstId:first.getSnapshot().profiles!.anon.deviceId,secondId:second.getSnapshot().profiles!.anon.deviceId};
}

describe("Пакеты своих устройств в AccountService (без сети)",()=>{
  it("после отзыва обновляет только локально принятые ветви, сохраняет удаления и отвергает запоздалый пакет",async()=>{
    state.profile="fast";
    const {first:a,second:b}=await setup(),c=new AccountService(memory());
    const req=await c.createEnrollment({password,deviceName:"Третье"});
    await c.finishEnrollment(req.pending,password,await a.approveEnrollment(req.request,req.pairingCode),a.getSnapshot().profiles!.fast.id);
    const [aid,bid,cid]=[a,b,c].map(s=>s.getSnapshot().profiles!.fast.deviceId);
    await b.receiveOwnDevicePacket("fast",aid,await a.prepareOwnDevicePacket("fast",bid));
    const x="a".repeat(64),y="b".repeat(64);
    await c.setReputation("fast","person",x,"trusted","Известная отметка");
    await c.setReputation("fast","person",y,"trusted","К удалению");
    await a.receiveOwnDevicePacket("fast",cid,await c.prepareOwnDevicePacket("fast",aid));
    await b.receiveOwnDevicePacket("fast",cid,await c.prepareOwnDevicePacket("fast",bid));
    await c.setReputation("fast","person",x,"blocked","Не доставлять");
    const late=await c.prepareOwnDevicePacket("fast",bid);
    await a.setReputation("fast","person",y,null);
    await b.receiveOwnDevicePacket("fast",aid,await a.prepareOwnDevicePacket("fast",bid));
    await a.revokeDevice("fast",cid);
    a.lock();await a.unlock(password);
    const after=await a.prepareOwnDevicePacket("fast",bid);
    expect((await b.receiveOwnDevicePacket("fast",aid,after)).conflicts).toEqual([]);
    b.lock();await b.unlock(password);
    expect(b.getSnapshot().profiles!.fast.devices.find(d=>d.id===cid)?.revoked).toBe(true);
    await expect(b.receiveOwnDevicePacket("fast",cid,late)).rejects.toThrow();
    await expect(a.prepareOwnDevicePacket("fast",cid)).rejects.toThrow();
    expect(b.getSnapshot().reputation!.fast.map(m=>m.label)).toEqual(["Известная отметка"]);
    await b.setReputation("fast","person",x,"caution","Обновление после отзыва");
    expect((await a.receiveOwnDevicePacket("fast",bid,await b.prepareOwnDevicePacket("fast",aid))).conflicts).toEqual([]);
    expect(a.getSnapshot().reputation!.fast.map(m=>m.label)).toEqual(["Обновление после отзыва"]);
  },60000);
  it("без потери локальных изменений принимает расширение собственного roster и сохраняет после рестарта",async()=>{
    state.profile="fast";
    const {first,second}=await setup(),firstId=first.getSnapshot().profiles!.fast.deviceId,secondId=second.getSnapshot().profiles!.fast.deviceId;
    const originalAnonRevision=second.getSnapshot().profiles!.anon.revision;
    await second.setReputation("fast","person","a".repeat(64),"caution","Только на втором");
    const third=new AccountService(memory()),req=await third.createEnrollment({password,deviceName:"Третье"});
    const answer=await first.approveEnrollment(req.request,req.pairingCode);
    await third.finishEnrollment(req.pending,password,answer,first.getSnapshot().profiles!.fast.id);
    const thirdId=third.getSnapshot().profiles!.fast.deviceId;
    expect(second.getSnapshot().profiles!.fast.devices.some(d=>d.id===thirdId)).toBe(false);
    const packet=await first.prepareOwnDevicePacket("fast",secondId);
    await second.receiveOwnDevicePacket("fast",firstId,packet);
    expect(second.getSnapshot().profiles!.fast.devices.some(d=>d.id===thirdId && !d.revoked)).toBe(true);
    expect(second.getSnapshot().profiles!.anon.revision).toBe(originalAnonRevision);
    expect(second.getSnapshot().reputation!.fast).toMatchObject([{id:"a".repeat(64),mark:"caution"}]);
    second.lock();await second.unlock(password);
    expect(second.getSnapshot().profiles!.fast.devices.some(d=>d.id===thirdId && !d.revoked)).toBe(true);
    expect(second.getSnapshot().reputation!.fast).toMatchObject([{id:"a".repeat(64),mark:"caution"}]);
  },60000);
  it("две одинаковые исходные книги после подключения не создают ложный конфликт",async()=>{
    const first=new AccountService(memory()),second=new AccountService(memory()),id="a".repeat(64);
    await first.register(options);await first.setReputation("anon","person",id,"trusted","Одинаково");
    const req=await second.createEnrollment({password,deviceName:"Второе"});
    const answer=await first.approveEnrollment(req.request,req.pairingCode);
    await second.finishEnrollment(req.pending,password,answer,first.getSnapshot().profiles!.fast.id);
    const firstId=first.getSnapshot().profiles!.anon.deviceId,secondId=second.getSnapshot().profiles!.anon.deviceId;
    const left=await first.prepareOwnDevicePacket("anon",secondId),right=await second.prepareOwnDevicePacket("anon",firstId);
    expect((await first.receiveOwnDevicePacket("anon",secondId,right)).conflicts).toEqual([]);
    expect((await second.receiveOwnDevicePacket("anon",firstId,left)).conflicts).toEqual([]);
    expect(first.getSnapshot().reputation!.anon[0].mark).toBe("trusted");
    expect(second.getSnapshot().reputation!.anon[0].mark).toBe("trusted");
    await first.setReputation("anon","person",id,"caution","Изменено");
    const update=await first.prepareOwnDevicePacket("anon",secondId);
    expect((await second.receiveOwnDevicePacket("anon",firstId,update)).conflicts).toEqual([]);
    expect(second.getSnapshot().reputation!.anon[0].mark).toBe("caution");
  },60000);
  it("переносит контакт и отметку, обновляет и сохраняет удаление после повтора и перезапуска",async()=>{
    const {first,second,firstId,secondId}=await setup(),contact=await createAccount(options);
    const id=contact.session.personas.anon.id;
    await first.trustContact("anon",invitation(contact.session,"anon"),id);
    await first.setReputation("anon","person",id,"trusted","Контакт");
    const initial=await first.prepareOwnDevicePacket("anon",secondId);
    const receipt=await second.receiveOwnDevicePacket("anon",firstId,initial);
    expect(receipt.conflicts).toEqual([]);expect(receipt.incomplete).toEqual([]);
    expect(second.getSnapshot().profiles!.anon.contacts.map(c=>c.id)).toEqual([id]);
    expect(second.getSnapshot().reputation!.anon[0]).toMatchObject({id,mark:"trusted"});
    await second.setReputation("anon","person",id,"caution","Обновлено");
    const reply=await second.prepareOwnDevicePacket("anon",firstId);
    await first.receiveOwnDevicePacket("anon",secondId,reply);
    expect(first.getSnapshot().reputation!.anon[0]).toMatchObject({id,mark:"caution"});
    await first.setReputation("anon","person",id,null,"");
    await first.removeContact("anon",id);
    const removed=await first.prepareOwnDevicePacket("anon",secondId);
    await second.receiveOwnDevicePacket("anon",firstId,removed);
    expect(second.getSnapshot().profiles!.anon.contacts).toEqual([]);
    expect(second.getSnapshot().reputation!.anon).toEqual([]);
    await second.receiveOwnDevicePacket("anon",firstId,initial);
    expect(second.getSnapshot().profiles!.anon.contacts).toEqual([]);
    expect(second.getSnapshot().reputation!.anon).toEqual([]);
    second.lock();await second.unlock(password);
    expect(second.getSnapshot().profiles!.anon.contacts).toEqual([]);
    expect(second.getSnapshot().reputation!.anon).toEqual([]);
  },60000);

  it("сохраняет независимые изменения как конфликт и применяет только явно выбранный вариант",async()=>{
    const {first,second,firstId,secondId}=await setup(),id="a".repeat(64);
    await first.setReputation("anon","person",id,"trusted","Исходная");
    const initial=await first.prepareOwnDevicePacket("anon",secondId);
    await second.receiveOwnDevicePacket("anon",firstId,initial);
    await first.setReputation("anon","person",id,"caution","Первое");
    await second.setReputation("anon","person",id,"blocked","Второе");
    const left=await first.prepareOwnDevicePacket("anon",secondId);
    expect((await second.receiveOwnDevicePacket("anon",firstId,left)).conflicts).toHaveLength(1);
    // Увидевший конфликт передаёт обе проверенные ветви назад без выбора.
    const right=await second.prepareOwnDevicePacket("anon",firstId);
    expect((await first.receiveOwnDevicePacket("anon",secondId,right)).conflicts).toHaveLength(1);
    expect(first.getSnapshot().reputation!.anon[0].mark).toBe("caution");
    expect(second.getSnapshot().reputation!.anon[0].mark).toBe("blocked");
    await first.resolveOwnDeviceConflict("anon","person",id);
    const resolved=await first.prepareOwnDevicePacket("anon",secondId);
    expect((await second.receiveOwnDevicePacket("anon",firstId,resolved)).conflicts).toEqual([]);
    expect(second.getSnapshot().reputation!.anon[0].mark).toBe("caution");
  },60000);

  it("переносит проверенные входящие оценки и собственную подписанную историю, не воскрешая удалённое",async()=>{
    state.profile="fast";
    const {first,second}=await setup(),firstId=first.getSnapshot().profiles!.fast.deviceId,secondId=second.getSnapshot().profiles!.fast.deviceId;
    const author=await createAccount(options),id=author.session.personas.fast.id,target="b".repeat(64);
    await first.trustContact("fast",invitation(author.session,"fast"),id);
    const event=await signReputationV2(author.session,"fast",{kind:"person",id:target},"trusted",[]),token=reputationGraphBundle([event]);
    state.item={id:await digest(token),sender:id,device:author.session.deviceIds.fast,token};
    expect(await first.receiveFastReputation()).toBe("accepted");
    await first.setReputation("fast","person",target,"caution","Личная");
    await first.prepareFastReputation(id,"person",target);
    const packet=await first.prepareOwnDevicePacket("fast",secondId);
    const result=await second.receiveOwnDevicePacket("fast",firstId,packet);
    expect(result.conflicts).toEqual([]);
    expect(second.getSnapshot().receivedReputationCount!.fast).toBe(1);
    expect(second.getSnapshot().sharedReputation!.fast).toContainEqual({kind:"person",id:target});
    expect((await second.getReputationSummary("fast","person",target)).counts.trusted).toBe(1);
    second.lock();await second.unlock(password);
    expect(second.getSnapshot().receivedReputationCount!.fast).toBe(1);
    expect(second.getSnapshot().sharedReputation!.fast).toContainEqual({kind:"person",id:target});
    await second.receiveOwnDevicePacket("fast",firstId,packet);
    expect(second.getSnapshot().receivedReputationCount!.fast).toBe(1);
  },60000);

  it("не принимает перенесённую оценку, если устройство автора уже отозвано в проверенной карточке",async()=>{
    state.profile="fast";
    const {first,second}=await setup(),firstId=first.getSnapshot().profiles!.fast.deviceId,secondId=second.getSnapshot().profiles!.fast.deviceId;
    const author=await createAccount(options),request=await createEnrollment({password,deviceName:"Автор 2"});
    const approved=await approveEnrollment(author.session,request.request,request.pairingCode);
    const device=await finishEnrollment(request.pending,password,approved.response,author.session.personas.fast.id);
    const contact=approved.session.personas.fast.id,card=invitation(approved.session,"fast");
    await first.trustContact("fast",card,contact);await second.trustContact("fast",card,contact);
    const event=await signReputationV2(device.session,"fast",{kind:"person",id:"c".repeat(64)},"trusted",[]),token=reputationGraphBundle([event]);
    state.item={id:await digest(token),sender:contact,device:device.session.deviceIds.fast,token};
    expect(await first.receiveFastReputation()).toBe("accepted");
    const revoked=await revokeDevice(approved.session,"fast",device.session.deviceIds.fast);
    await second.updateContact("fast",invitation(revoked.session,"fast"));
    const packet=await first.prepareOwnDevicePacket("fast",secondId);
    const before=second.getSnapshot().accountRevision;
    await expect(second.receiveOwnDevicePacket("fast",firstId,packet)).rejects.toThrow();
    expect(second.getSnapshot().accountRevision).toBe(before);
    expect(second.getSnapshot().receivedReputationCount!.fast).toBe(0);
  },60000);

  it("передаёт удаление входящей оценки и не возвращает её повтором прежнего пакета",async()=>{
    state.profile="fast";
    const {first,second}=await setup(),firstId=first.getSnapshot().profiles!.fast.deviceId,secondId=second.getSnapshot().profiles!.fast.deviceId;
    const author=await createAccount(options),sender=author.session.personas.fast.id;
    await first.trustContact("fast",invitation(author.session,"fast"),sender);
    const token=await signReputationStatement(author.session,"fast",{kind:"person",id:"d".repeat(64),mark:"trusted",label:""});
    const id=await digest(token);state.item={id,sender,device:author.session.deviceIds.fast,token};
    expect(await first.receiveFastReputation()).toBe("accepted");
    const old=await first.prepareOwnDevicePacket("fast",secondId);
    await second.receiveOwnDevicePacket("fast",firstId,old);
    expect(second.getSnapshot().receivedReputationCount!.fast).toBe(1);
    await first.removeReceivedReputation("fast",id);
    const removed=await first.prepareOwnDevicePacket("fast",secondId);
    await second.receiveOwnDevicePacket("fast",firstId,removed);
    expect(second.getSnapshot().receivedReputationCount!.fast).toBe(0);
    await second.receiveOwnDevicePacket("fast",firstId,old);
    expect(second.getSnapshot().receivedReputationCount!.fast).toBe(0);
  },60000);

  it("не удаляет защитную v2-историю синхронизацией и не воскрешает старую v1-оценку",async()=>{
    state.profile="fast";
    const {first,second}=await setup(),firstId=first.getSnapshot().profiles!.fast.deviceId,secondId=second.getSnapshot().profiles!.fast.deviceId;
    const author=await createAccount(options),sender=author.session.personas.fast.id,target="e".repeat(64);
    await first.trustContact("fast",invitation(author.session,"fast"),sender);
    const old=await signReputationStatement(author.session,"fast",{kind:"person",id:target,mark:"trusted",label:""});
    state.item={id:await digest(old),sender,device:author.session.deviceIds.fast,token:old};
    await first.receiveFastReputation();
    const withdrawal=await signReputationV2(author.session,"fast",{kind:"person",id:target},null,[]),graph=reputationGraphBundle([withdrawal]);
    state.item={id:await digest(graph),sender,device:author.session.deviceIds.fast,token:graph};
    await first.receiveFastReputation();
    const safe=await first.prepareOwnDevicePacket("fast",secondId);
    await second.receiveOwnDevicePacket("fast",firstId,safe);
    expect((await second.getReputationSummary("fast","person",target)).counts.trusted).toBe(0);
    const hidden=Reflect.get(first,"live") as {session:AccountSession;book:{deviceSync:{fast:string[]};ownReputationV2?:{fast:string[]}}};
    const card=invitation(hidden.session,"fast"),documents=hidden.book.deviceSync.fast;
    const targetId=await digest(withdrawal),entries=await evaluateDeviceSync("fast",card,documents);
    const entry=entries.find(e=>e.kind==="received" && e.target===targetId)!;
    const tombstone=await makeDeviceSyncEvent(card,firstId,{kind:"received",target:targetId},null,entry.heads,
      e=>signOwnDeviceSyncEvent(hidden.session,"fast",e));
    const key=await ownDeviceSyncKey(hidden.session,"fast",secondId);
    const malicious=await sealDeviceSyncPacket("fast",card,firstId,secondId,[...documents,tombstone],key,
      c=>signOwnDeviceSyncPacket(hidden.session,"fast",c),hidden.book.ownReputationV2?.fast??[]);
    key.fill(0);
    const before=second.getSnapshot().accountRevision;
    await expect(second.receiveOwnDevicePacket("fast",firstId,malicious)).rejects.toThrow(/историю/i);
    expect(second.getSnapshot().accountRevision).toBe(before);
    expect((await second.getReputationSummary("fast","person",target)).counts.trusted).toBe(0);
  },60000);

  it("не подтверждает пакет, где незнакомая v2-история сразу удаляется",async()=>{
    state.profile="fast";
    const {first,second}=await setup(),firstId=first.getSnapshot().profiles!.fast.deviceId,secondId=second.getSnapshot().profiles!.fast.deviceId;
    const author=await createAccount(options),sender=author.session.personas.fast.id,target="f".repeat(64);
    await first.trustContact("fast",invitation(author.session,"fast"),sender);
    const old=await signReputationStatement(author.session,"fast",{kind:"person",id:target,mark:"trusted",label:""});
    state.item={id:await digest(old),sender,device:author.session.deviceIds.fast,token:old};await first.receiveFastReputation();
    const oldPacket=await first.prepareOwnDevicePacket("fast",secondId);await second.receiveOwnDevicePacket("fast",firstId,oldPacket);
    expect((await second.getReputationSummary("fast","person",target)).counts.trusted).toBe(1);
    const withdrawal=await signReputationV2(author.session,"fast",{kind:"person",id:target},null,[]),graph=reputationGraphBundle([withdrawal]);
    state.item={id:await digest(graph),sender,device:author.session.deviceIds.fast,token:graph};await first.receiveFastReputation();
    await first.prepareOwnDevicePacket("fast",secondId);
    const hidden=Reflect.get(first,"live") as {session:AccountSession;book:{deviceSync:{fast:string[]};ownReputationV2?:{fast:string[]}}};
    const card=invitation(hidden.session,"fast"),documents=hidden.book.deviceSync.fast,targetId=await digest(withdrawal);
    const entry=(await evaluateDeviceSync("fast",card,documents)).find(e=>e.kind==="received" && e.target===targetId)!;
    const tombstone=await makeDeviceSyncEvent(card,firstId,{kind:"received",target:targetId},null,entry.heads,
      e=>signOwnDeviceSyncEvent(hidden.session,"fast",e));
    const key=await ownDeviceSyncKey(hidden.session,"fast",secondId);
    const packet=await sealDeviceSyncPacket("fast",card,firstId,secondId,[...documents,tombstone],key,
      c=>signOwnDeviceSyncPacket(hidden.session,"fast",c),hidden.book.ownReputationV2?.fast??[]);key.fill(0);
    const before=second.getSnapshot().accountRevision;
    await expect(second.receiveOwnDevicePacket("fast",firstId,packet)).rejects.toThrow(/историю/i);
    expect(second.getSnapshot().accountRevision).toBe(before);
    expect(second.getSnapshot().receivedReputationCount!.fast).toBe(1);
  },60000);
});
