import { describe, expect, it, vi } from "vitest";
import { AccountService } from "./accountService";
import { createAccount, invitation } from "./account";
import type { AccountStore, StoredAccount } from "./accountStore";
import { reputationId, validateReputation } from "./reputation";

vi.mock("../settings/profile", () => ({ getPrivacyProfile: () => "fast" }));
const password = "test-strong-passphrase-2026";
const input = {password,name:"Луна",callsign:"Луна",fastName:"Маяк",fastCallsign:"Маяк",deviceName:"Станция"};
const content = "bafybeigdyrzt5sfp7udm7hu76uh7y26nf3uyhfiikvcdp63prcxm26fwh4";
function memory(): AccountStore {
  let value: StoredAccount | null = null;
  return {
    async read() { return value && structuredClone(value); },
    async write(expected, next, signal) {
      signal?.throwIfAborted();
      if ((value?.revision ?? 0) !== expected) throw new Error("CAS conflict");
      value = structuredClone(next);
    },
  };
}

describe("личные отметки", () => {
  it("шифрует и сохраняет раздельные отметки при изменении профиля и пароля", async () => {
    const store = memory();
    const service = new AccountService(store);
    await service.register(input);
    const other = await createAccount(input);
    const person = other.session.personas.fast.id;
    await service.trustContact("fast",invitation(other.session,"fast"),person);
    await Promise.all([
      service.setReputation("fast","person",person,"trusted","Контакт"),
      service.setReputation("anon","content",content,"caution","Материал"),
      service.rename("fast",{name:"Новое имя",callsign:"Новый позывной"}),
    ]);
    expect(service.getSnapshot().reputation?.fast).toMatchObject([{id:person,mark:"trusted"}]);
    expect(service.getSnapshot().reputation?.anon).toMatchObject([{id:content,mark:"caution"}]);
    const encrypted = await store.read();
    expect(JSON.stringify(encrypted)).not.toContain(person);
    expect(JSON.stringify(encrypted)).not.toContain(content);
    expect(JSON.stringify(encrypted)).not.toContain("Контакт");
    await service.changePassword(password,"new-strong-passphrase-2026");
    service.lock();
    expect(service.getSnapshot().reputation).toBeUndefined();
    await expect(service.unlock(password)).rejects.toThrow();
    await service.unlock("new-strong-passphrase-2026");
    expect(service.getSnapshot().reputation?.fast[0].id).toBe(person);
    expect(service.getSnapshot().reputation?.anon[0].id).toBe(content);
    await service.setReputation("fast","person",person,null);
    expect(service.getSnapshot().reputation?.fast).toEqual([]);
    expect(service.getSnapshot().reputation?.anon).toHaveLength(1);
  });

  it("проверяет идентификаторы, старый формат и повреждённые записи", async () => {
    const service = new AccountService(memory());
    await service.register(input);
    expect(service.getSnapshot().reputation).toEqual({anon:[],fast:[]});
    await expect(service.setReputation("fast","content","https://example.com","trusted")).rejects.toThrow();
    await expect(service.setReputation("fast","person",service.getSnapshot().profiles!.fast.id,"trusted")).rejects.toThrow();
    expect(() => validateReputation({anon:[],fast:[{kind:"person",id:"a".repeat(64),mark:"trusted",label:""},{kind:"person",id:"a".repeat(64),mark:"blocked",label:""}]})).toThrow();
    expect(reputationId("content",content)).toBe(content);
  });
});
