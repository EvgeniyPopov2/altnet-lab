import {describe, expect, it, vi} from "vitest";
import {AccountService} from "./accountService";
import {createAccount, invitation, renameAccount} from "./account";
import type {AccountStore, StoredAccount} from "./accountStore";

vi.mock("../settings/profile", () => ({getPrivacyProfile:()=> "fast"}));
const password="fixture-original-password";
const options={password,name:"Первый",callsign:"Туман",fastName:"Второй",fastCallsign:"Маяк",deviceName:"Станция"};
function memory():AccountStore {
  let current:StoredAccount|null=null;
  return {
    async read() {return structuredClone(current);},
    async write(expected,next,signal) {
      signal?.throwIfAborted();
      if ((current?.revision??0)!==expected) throw Error("конфликт");
      current=structuredClone(next);
    },
  };
}
describe("Совместное хранение профиля и личных отметок",()=>{
  it("не открывает аккаунт при подмене блока оценок между двумя чтениями",async()=>{
    const base=memory(),author=new AccountService(base);await author.register(options);author.lock();
    let reads=0;
    const altered:AccountStore={write:(...args)=>base.write(...args),read:async()=>{
      const row=await base.read();reads++;
      if(row && reads===2) row.reputation=row.reputation+"x";
      return row;
    }};
    const reader=new AccountService(altered);
    await expect(reader.unlock(password)).rejects.toThrow(/изменилось/);
    expect(reader.getSnapshot().status).not.toBe("unlocked");
  },30000);
  it("предъявляет подписанную оценку только после явного запроса и сверяет автора с контактами профиля",async()=>{
    const author=new AccountService(memory()),reader=new AccountService(memory());
    await author.register(options); await reader.register(options);
    const issuer=author.getSnapshot().profiles!.fast.id;
    await author.setReputation("fast","person","a".repeat(64),"caution","Частная заметка");
    const token=await author.exportReputation("fast","person","a".repeat(64));
    await expect(reader.inspectSharedReputation("fast",token)).rejects.toThrow(/проверенным контактом/);
    await reader.trustContact("fast",await author.exportCard("fast"),issuer);
    const seen=await reader.inspectSharedReputation("fast",token);
    expect(seen).toMatchObject({issuer,profile:"fast",mark:"caution",authority:"verified-contact-card"});
    expect(reader.getSnapshot().reputation).toEqual({anon:[],fast:[]});
    await expect(reader.inspectSharedReputation("anon",token)).rejects.toThrow();
    await reader.removeContact("fast",issuer);
    await expect(reader.inspectSharedReputation("fast",token)).rejects.toThrow(/проверенным контактом/);
    author.lock();
    await expect(author.exportReputation("fast","person","a".repeat(64))).rejects.toThrow();
  },30000);
  it("сохраняет отметки при смене пароля и конкурентном обновлении контакта",async()=>{
    const store=memory(), account=new AccountService(store), contact=await createAccount(options);
    await account.register(options);
    const id=contact.session.personas.fast.id;
    await account.trustContact("fast",invitation(contact.session,"fast"),id);
    await account.setReputation("fast","person",id,"trusted","Контакт");
    const changed=await renameAccount(contact.session,{profile:"fast",name:"Имя",callsign:"Волна"});
    await Promise.all([
      account.updateContact("fast",invitation(changed.session,"fast")),
      account.changePassword(password,"fixture-replacement-password"),
    ]);
    account.lock();
    expect(account.getSnapshot().reputation).toBeUndefined();
    await expect(account.unlock(password)).rejects.toThrow();
    await account.unlock("fixture-replacement-password");
    expect(account.getSnapshot().reputation!.fast).toMatchObject([{id,mark:"trusted"}]);
    expect(account.getSnapshot().profiles!.fast.contacts[0].callsign).toBe("Волна");
  },30000);
  it("переносит проверенные контакты и раздельные отметки в зашифрованном ответе и свежей копии",async()=>{
    const source=new AccountService(memory()), target=new AccountService(memory()), restored=new AccountService(memory());
    const backup=await source.register(options);
    const id="a".repeat(64);
    await source.setReputation("anon","person",id,"caution","Проверка");
    await source.setReputation("fast","person",id,"trusted","Проверка");
    const contact=await createAccount(options);
    await source.trustContact("anon",invitation(contact.session,"anon"),contact.session.personas.anon.id);
    await source.trustContact("fast",invitation(contact.session,"fast"),contact.session.personas.fast.id);
    const identity=source.getSnapshot().profiles!;
    const freshBackup=await source.exportBackup(backup.recoveryCode);
    expect(freshBackup).not.toContain("Проверка");
    const request=await target.createEnrollment({deviceName:"Второе устройство",password});
    const response=await source.approveEnrollment(request.request,request.pairingCode);
    expect(response).not.toContain("Проверка");
    expect(response).not.toContain(invitation(contact.session,"fast"));
    await target.finishEnrollment(request.pending,password,response,identity.fast.id);
    expect(target.getSnapshot().profiles!.fast.id).toBe(identity.fast.id);
    expect(target.getSnapshot().reputation).toEqual(source.getSnapshot().reputation);
    expect(target.getSnapshot().profiles!.anon.contacts[0].id).toBe(contact.session.personas.anon.id);
    expect(target.getSnapshot().profiles!.fast.contacts[0].id).toBe(contact.session.personas.fast.id);
    target.lock(); await target.unlock(password);
    expect(target.getSnapshot().reputation).toEqual(source.getSnapshot().reputation);
    await restored.recover({backup:backup.backup,recoveryCode:backup.recoveryCode,password,deviceName:"После восстановления"});
    expect(restored.getSnapshot().profiles!.fast.id).toBe(identity.fast.id);
    expect(restored.getSnapshot().reputation).toEqual({anon:[],fast:[]});
    const fresh=new AccountService(memory());
    const renewed=await fresh.recover({backup:freshBackup,recoveryCode:backup.recoveryCode,password,deviceName:"Свежая копия"});
    expect(fresh.getSnapshot().reputation).toEqual(source.getSnapshot().reputation);
    expect(fresh.getSnapshot().profiles!.fast.contacts[0].id).toBe(contact.session.personas.fast.id);
    const again=new AccountService(memory());
    await again.recover({backup:renewed.backup,recoveryCode:renewed.recoveryCode,password,deviceName:"Повторно"});
    expect(again.getSnapshot().reputation).toEqual(source.getSnapshot().reputation);
    expect(source.getSnapshot().reputation!.fast).toHaveLength(1);
    expect(source.getSnapshot().reputation!.anon).toHaveLength(1);
  },30000);
  it("не перезаписывает оценки из другого окна и не раскрывает их после блокировки",async()=>{
    const store=memory(), a=new AccountService(store), b=new AccountService(store);
    await a.register(options); await b.unlock(password);
    await a.setReputation("fast","person","a".repeat(64),"trusted");
    await expect(b.setReputation("fast","person","b".repeat(64),"blocked")).rejects.toThrow();
    expect(b.getSnapshot().status).toBe("locked");
    await b.unlock(password);
    expect(b.getSnapshot().reputation!.fast).toMatchObject([{id:"a".repeat(64),mark:"trusted"}]);
    b.lock();
    expect(b.getSnapshot().reputation).toBeUndefined();
  },30000);
});
