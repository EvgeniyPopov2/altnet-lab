import {describe,expect,it} from "vitest";
import {AccountService} from "./accountService";
import {createAccount,invitation} from "./account";
import type {AccountStore,StoredAccount} from "./accountStore";

const password="independent-device-test-password";
const options={password,name:"Аноним",callsign:"След",fastName:"Маяк",fastCallsign:"Волна",deviceName:"Основное"};
function memory():AccountStore {
  let value:StoredAccount|null=null;
  return {async read(){return structuredClone(value);},async write(expected,next,signal){
    signal?.throwIfAborted();if((value?.revision??0)!==expected)throw Error("конфликт");value=structuredClone(next);
  }};
}

describe("Независимые изменения после переноса",()=>{
  it("не подменяет данные устройствами и не выдаёт старую копию за синхронизацию",async()=>{
    const primary=new AccountService(memory()),secondary=new AccountService(memory());
    const {recoveryCode}=await primary.register(options);
    const req=await secondary.createEnrollment({password,deviceName:"Второе"});
    const response=await primary.approveEnrollment(req.request,req.pairingCode);
    await secondary.finishEnrollment(req.pending,password,response,primary.getSnapshot().profiles!.fast.id);
    const contact=await createAccount(options);
    await Promise.all([
      primary.setReputation("fast","person","a".repeat(64),"trusted","Только основное"),
      secondary.setReputation("anon","person","b".repeat(64),"caution","Только второе"),
      secondary.trustContact("fast",invitation(contact.session,"fast"),contact.session.personas.fast.id),
    ]);
    primary.lock();secondary.lock();
    await Promise.all([primary.unlock(password),secondary.unlock(password)]);
    expect(primary.getSnapshot().reputation!.fast.map(x=>x.label)).toEqual(["Только основное"]);
    expect(primary.getSnapshot().reputation!.anon).toEqual([]);
    expect(primary.getSnapshot().profiles!.fast.contacts).toEqual([]);
    expect(secondary.getSnapshot().reputation!.anon.map(x=>x.label)).toEqual(["Только второе"]);
    expect(secondary.getSnapshot().reputation!.fast).toEqual([]);
    expect(secondary.getSnapshot().profiles!.fast.contacts[0].id).toBe(contact.session.personas.fast.id);
    await expect(secondary.exportBackup(recoveryCode)).rejects.toThrow(/основном устройстве/);
    const backup=await primary.exportBackup(recoveryCode);
    const recovered=new AccountService(memory());
    await recovered.recover({backup,recoveryCode,password,deviceName:"Копия"});
    expect(recovered.getSnapshot().reputation!.fast.map(x=>x.label)).toEqual(["Только основное"]);
    expect(recovered.getSnapshot().reputation!.anon).toEqual([]);
    expect(recovered.getSnapshot().profiles!.fast.contacts).toEqual([]);
    expect(secondary.getSnapshot().reputation!.anon.map(x=>x.label)).toEqual(["Только второе"]);
  },30000);
});
