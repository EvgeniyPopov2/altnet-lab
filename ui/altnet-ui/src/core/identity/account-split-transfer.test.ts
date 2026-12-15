import {describe,expect,it,vi} from "vitest";
import {AccountService} from "./accountService";
import {createAccount,invitation,sealAccountData} from "./account";
import {digest} from "./accountCrypto";
import type {AccountStore,StoredAccount} from "./accountStore";

const mailbox=vi.hoisted(()=>({item:null as null|{id:string;sender:string;device:string;token:string}}));
vi.mock("../settings/profile",()=>({getPrivacyProfile:()=>"fast"}));
vi.mock("../rtc/contactAir",()=>({airRequest:async (op:string)=>op==="airReputationNext"?mailbox.item:{}}));
const password="secure-fixture-password-42";
const options={password,name:"Аноним",callsign:"След",fastName:"Маяк",fastCallsign:"Волна",deviceName:"Станция"};
function memory() {
  let value:StoredAccount|null=null, fail=false;
  const store:AccountStore={
    async read(){return structuredClone(value);},
    async write(expected,next,signal){
      signal?.throwIfAborted();
      if(fail){fail=false;throw Error("injected atomic write failure");}
      if((value?.revision??0)!==expected)throw Error("конфликт");
      value=structuredClone(next);
    },
  };
  return {store, failNext(){fail=true;}};
}

describe("Раздельное хранение и перенос контактов и оценок",()=>{
  it("читает старую объединённую книгу и переносит все данные при миграции и восстановлении",async()=>{
    const db=memory(),source=await createAccount(options), contact=await createAccount(options);
    const contactId=contact.session.personas.fast.id;
    const oldBook={anon:[],fast:[{token:invitation(contact.session,"fast"),removed:false}],
      reputation:{anon:[],fast:[{kind:"person",id:contactId,mark:"trusted",label:"Ранее"}]}};
    await db.store.write(0,{revision:1,vault:source.vault,book:await sealAccountData(source.session,JSON.stringify(oldBook))});
    const service=new AccountService(db.store); await service.unlock(password);
    expect(service.getSnapshot().profiles!.fast.contacts[0].id).toBe(contactId);
    expect(service.getSnapshot().reputation!.fast[0].label).toBe("Ранее");
    await service.setReputation("anon","person","a".repeat(64),"caution","Новая");
    const row=await db.store.read();
    expect(row).toHaveProperty("reputation");
    const backup=await service.exportBackup(source.recoveryCode);
    const recovered=new AccountService(memory().store);
    await recovered.recover({backup,recoveryCode:source.recoveryCode,password,deviceName:"Восстановлено"});
    recovered.lock();await recovered.unlock(password);
    expect(recovered.getSnapshot().profiles!.fast.contacts[0].id).toBe(contactId);
    expect(recovered.getSnapshot().reputation!.fast[0].label).toBe("Ранее");
    expect(recovered.getSnapshot().reputation!.anon[0].label).toBe("Новая");
  },30000);

  it("после параллельных изменений переносит контакты, личные и полученные оценки в копии и сопряжении",async()=>{
    const db=memory(), reader=new AccountService(db.store),author=new AccountService(memory().store);
    const registration=await reader.register(options);await author.register(options);
    const sender=author.getSnapshot().profiles!.fast;
    const card=await author.exportCard("fast");
    await Promise.all([
      reader.trustContact("fast",card,sender.id),
      reader.setReputation("anon","person","a".repeat(64),"trusted","Анонимно"),
    ]);
    const beforeMark=await db.store.read();
    await reader.setReputation("fast","person","b".repeat(64),"caution","Лично");
    const afterMark=await db.store.read();
    expect(afterMark!.book).toBe(beforeMark!.book);
    expect(afterMark!.vault).toBe(beforeMark!.vault);
    expect(afterMark!.reputation).not.toBe(beforeMark!.reputation);
    await author.setReputation("fast","person","b".repeat(64),"trusted","Автор");
    const token=await author.exportReputation("fast","person","b".repeat(64));
    mailbox.item={id:await digest(token),sender:sender.id,device:sender.deviceId,token};
    expect(await reader.receiveFastReputation()).toBe("accepted");
    const snapshot=reader.getSnapshot(),summary=await reader.getReputationSummary("fast","person","b".repeat(64));
    const backup=await reader.exportBackup(registration.recoveryCode);
    const newDevice=new AccountService(memory().store);
    const req=await newDevice.createEnrollment({password,deviceName:"Новое"});
    const response=await reader.approveEnrollment(req.request,req.pairingCode);
    await newDevice.finishEnrollment(req.pending,password,response,snapshot.profiles!.fast.id);
    const restored=new AccountService(memory().store);
    await restored.recover({backup,recoveryCode:registration.recoveryCode,password,deviceName:"Копия"});
    for(const device of [newDevice,restored]){
      device.lock();await device.unlock(password);
      expect(device.getSnapshot().profiles!.fast.contacts[0].id).toBe(sender.id);
      expect(device.getSnapshot().reputation).toEqual(snapshot.reputation);
      expect(device.getSnapshot().receivedReputationCount!.fast).toBe(1);
      expect(await device.getReputationSummary("fast","person","b".repeat(64))).toEqual(summary);
    }
  },30000);

  it("одобрение ждёт уже начатую запись оценки и переносит именно актуальную книгу",async()=>{
    const source=new AccountService(memory().store),target=new AccountService(memory().store);
    await source.register(options);
    const req=await target.createEnrollment({password,deviceName:"Новое"});
    const identity=source.getSnapshot().profiles!.fast.id;
    const [_,response]=await Promise.all([
      source.setReputation("fast","person","c".repeat(64),"trusted","Перед одобрением"),
      source.approveEnrollment(req.request,req.pairingCode),
    ]);
    await target.finishEnrollment(req.pending,password,response,identity);
    expect(target.getSnapshot().reputation!.fast[0].label).toBe("Перед одобрением");
  },30000);

  it("ошибка единой записи не оставляет частично обновлённые поля",async()=>{
    const db=memory(),service=new AccountService(db.store);await service.register(options);
    await service.setReputation("fast","person","a".repeat(64),"trusted","До ошибки");
    const before=await db.store.read();
    db.failNext();
    await expect(service.setReputation("fast","person","b".repeat(64),"blocked","Ошибка")).rejects.toThrow();
    expect(await db.store.read()).toEqual(before);
    const reopened=new AccountService(db.store);await reopened.unlock(password);
    expect(reopened.getSnapshot().reputation!.fast.map(x=>x.label)).toEqual(["До ошибки"]);
  },30000);
});
