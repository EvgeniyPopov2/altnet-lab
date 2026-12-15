import {describe,expect,it,vi} from "vitest";
import {AccountService} from "./accountService";
import {digest} from "./accountCrypto";
import type {AccountStore,StoredAccount} from "./accountStore";

const state=vi.hoisted(()=>({item:null as null | {id:string;sender:string;device:string;token:string},sent:""}));
vi.mock("../settings/profile",()=>({getPrivacyProfile:()=>"fast"}));
vi.mock("../rtc/contactAir",()=>({airRequest:async (op:string,arg:{token?:string})=>{
  if(op==="airReputationSend") state.sent=arg.token!;
  return op==="airReputationNext" ? state.item : {id:"queued"};
}}));
const password="fixture-received-transfer-password";
const options={password,name:"Аноним",callsign:"След",fastName:"Маяк",fastCallsign:"Волна",deviceName:"Станция"};

function memory():AccountStore {
  let value:StoredAccount|null=null;
  return {
    async read(){return structuredClone(value);},
    async write(expected,next,signal){
      signal?.throwIfAborted();
      if((value?.revision??0)!==expected) throw Error("конфликт");
      value=structuredClone(next);
    },
  };
}

describe("Перенос полученных подписанных оценок",()=>{
  it("переносит собственную историю и подтверждённый отзыв без воскрешения v1",async()=>{
    const author=new AccountService(memory()),reader=new AccountService(memory());
    await author.register(options);const initial=await reader.register(options);
    const sender=author.getSnapshot().profiles!.fast,recipient=reader.getSnapshot().profiles!.fast;
    await reader.trustContact("fast",await author.exportCard("fast"),sender.id);
    await author.trustContact("fast",await reader.exportCard("fast"),recipient.id);
    const subject="a".repeat(64);
    await author.setReputation("fast","person",subject,"trusted","");
    const old=await author.exportReputation("fast","person",subject);
    state.item={id:await digest(old),sender:sender.id,device:sender.deviceId,token:old};
    await reader.receiveFastReputation();
    async function send(withdraw=false) {
      await author.prepareFastReputation(recipient.id,"person",subject,withdraw);
      await author.sendPreparedFastReputation();
      state.item={id:await digest(state.sent),sender:sender.id,device:sender.deviceId,token:state.sent};
      await reader.receiveFastReputation();
    }
    await send();await send(true);
    const backup=await reader.exportBackup(initial.recoveryCode),target=new AccountService(memory());
    await target.recover({backup,recoveryCode:initial.recoveryCode,password,deviceName:"Копия"});
    target.lock();await target.unlock(password);
    expect((await target.getReputationSummary("fast","person",subject)).counts.trusted).toBe(0);
    state.item={id:await digest(old),sender:sender.id,device:sender.deviceId,token:old};
    await target.receiveFastReputation();
    expect((await target.getReputationSummary("fast","person",subject)).counts.trusted).toBe(0);
  },60000);
  it("не отправляет неподтверждённую историю оценки с подключённого устройства",async()=>{
    const root=new AccountService(memory()),reader=new AccountService(memory()),secondary=new AccountService(memory());
    await root.register(options);await reader.register(options);
    const peer=reader.getSnapshot().profiles!.fast.id;
    await root.trustContact("fast",await reader.exportCard("fast"),peer);
    await root.setReputation("fast","person","a".repeat(64),"trusted","");
    const request=await secondary.createEnrollment({password,deviceName:"Другое"});
    const response=await root.approveEnrollment(request.request,request.pairingCode);
    await secondary.finishEnrollment(request.pending,password,response,root.getSnapshot().profiles!.fast.id);
    await secondary.setReputation("fast","person","a".repeat(64),"caution","");
    await expect(secondary.prepareFastReputation(peer,"person","a".repeat(64))).rejects.toThrow(/основное устройство/);
  },60000);
  it("сохраняет подтверждённую оценку и контакт при подключении и восстановлении",async()=>{
    const author=new AccountService(memory()),reader=new AccountService(memory());
    await author.register(options);
    const initial=await reader.register(options);
    const sender=author.getSnapshot().profiles!.fast;
    await reader.trustContact("fast",await author.exportCard("fast"),sender.id);
    await author.setReputation("fast","person","a".repeat(64),"caution","Личная заметка автора");
    const token=await author.exportReputation("fast","person","a".repeat(64));
    state.item={id:await digest(token),sender:sender.id,device:sender.deviceId,token};
    expect(await reader.receiveFastReputation()).toBe("accepted");
    const before=await reader.getReputationSummary("fast","person","a".repeat(64));
    expect(reader.getSnapshot().receivedReputationCount?.fast).toBe(1);
    const currentBackup=await reader.exportBackup(initial.recoveryCode);
    const target=new AccountService(memory());
    const request=await target.createEnrollment({deviceName:"Новое",password});
    const own=reader.getSnapshot().profiles!.fast.id;
    const response=await reader.approveEnrollment(request.request,request.pairingCode);
    expect(response).not.toContain(token);
    await target.finishEnrollment(request.pending,password,response,own);
    target.lock(); await target.unlock(password);
    expect(target.getSnapshot().receivedReputationCount?.fast).toBe(1);
    expect(target.getSnapshot().profiles!.fast.contacts[0].id).toBe(sender.id);
    expect(await target.getReputationSummary("fast","person","a".repeat(64))).toEqual(before);
    const recovered=new AccountService(memory());
    await recovered.recover({backup:currentBackup,recoveryCode:initial.recoveryCode,password,deviceName:"Восстановлено"});
    recovered.lock(); await recovered.unlock(password);
    expect(recovered.getSnapshot().receivedReputationCount?.fast).toBe(1);
    expect(await recovered.getReputationSummary("fast","person","a".repeat(64))).toEqual(before);
    const old=new AccountService(memory());
    await old.recover({backup:initial.backup,recoveryCode:initial.recoveryCode,password,deviceName:"Из старой копии"});
    expect(old.getSnapshot().receivedReputationCount?.fast ?? 0).toBe(0);
    expect(old.getSnapshot().profiles!.fast.contacts).toEqual([]);
  },30000);
});
