import {describe, expect, it} from "vitest";
import {AccountService} from "./accountService";
import {approveEnrollment,createAccount,inspectEnrollment} from "./account";
import {digest,lockOf,open,seal} from "./accountCrypto";
import {decodeProtectedHeader} from "jose";
import type {AccountStore,StoredAccount} from "./accountStore";

const password="fixture-transfer-password";
const options={password,name:"Аноним",callsign:"След",fastName:"Маяк",fastCallsign:"Волна",deviceName:"Станция"};
const prefix="alt-approved-v2.";

function memory():AccountStore {
  let row:StoredAccount|null=null;
  return {
    async read(){return structuredClone(row);},
    async write(expected,next,signal){
      signal?.throwIfAborted();
      if ((row?.revision ?? 0)!==expected) throw Error("конфликт");
      row=structuredClone(next);
    },
  };
}

describe("Защищённый перенос профиля",()=>{
  it("не записывает восстановление при ошибке кода или изменении свежей копии",async()=>{
    const source=new AccountService(memory()), store=memory(), target=new AccountService(store);
    const registration=await source.register(options);
    await source.setReputation("fast","person","b".repeat(64),"trusted","Отметка");
    const backup=await source.exportBackup(registration.recoveryCode);
    const parts=backup.split(".");
    parts[3]=(parts[3].startsWith("A")?"B":"A")+parts[3].slice(1);
    const changed=parts.join(".");
    await expect(target.recover({backup,recoveryCode:"ALT-R1-"+"A".repeat(43),password,deviceName:"Копия"})).rejects.toThrow();
    expect(await store.read()).toBeNull();
    await expect(target.recover({backup:changed,recoveryCode:registration.recoveryCode,password,deviceName:"Копия"})).rejects.toThrow();
    expect(await store.read()).toBeNull();
    await target.recover({backup,recoveryCode:registration.recoveryCode,password,deviceName:"Копия"});
    expect(target.getSnapshot().reputation?.fast[0].label).toBe("Отметка");
  },30000);

  it("отклоняет подмену ответа и чужой запрос без записи устройства",async()=>{
    const source=new AccountService(memory()), store=memory(), target=new AccountService(store);
    await source.register(options);
    await source.setReputation("anon","person","a".repeat(64),"caution","Частная отметка");
    const identity=source.getSnapshot().profiles!;
    const request=await target.createEnrollment({deviceName:"Второе",password});
    const other=await target.createEnrollment({deviceName:"Другое",password});
    expect(request.request.startsWith("alt-enroll-v2.")).toBe(true);
    expect(request.pairingCode).toMatch(/^[a-f0-9]{64}$/);
    expect(request.request).not.toContain(request.pairingCode);
    await expect(inspectEnrollment(request.request,"00".repeat(32))).rejects.toThrow();
    const requestParts=request.request.split(".");
    requestParts[requestParts.length-2]=(requestParts[requestParts.length-2].startsWith("A")?"B":"A")+requestParts[requestParts.length-2].slice(1);
    await expect(inspectEnrollment(requestParts.join("."),request.pairingCode)).rejects.toThrow();
    const response=await source.approveEnrollment(request.request,request.pairingCode);
    await expect(target.finishEnrollment(request.pending,password,"alt-approved-v1.e30",identity.fast.id)).rejects.toThrow(/защищённый/);
    expect(response.startsWith(prefix)).toBe(true);
    expect(decodeProtectedHeader(response.slice(prefix.length))).toEqual({alg:"dir",enc:"A256GCM",typ:"altnet-enrollment-response-v2+jwe"});
    expect(response).not.toContain("Частная отметка");
    const parts=response.split(".");
    parts[parts.length-2]=(parts[parts.length-2].startsWith("A")?"B":"A")+parts[parts.length-2].slice(1);
    await expect(target.finishEnrollment(request.pending,password,parts.join("."),identity.fast.id)).rejects.toThrow();
    expect(await store.read()).toBeNull();
    await expect(target.finishEnrollment(request.pending,password,response,"a".repeat(64))).rejects.toThrow();
    expect(await store.read()).toBeNull();
    await expect(target.finishEnrollment(other.pending,password,response,identity.fast.id)).rejects.toThrow();
    expect(await store.read()).toBeNull();
    await target.finishEnrollment(request.pending,password,response,identity.fast.id);
    expect(target.getSnapshot().reputation?.anon[0].label).toBe("Частная отметка");
  },30000);

  it("принимает старые открытые запросы и ответы v1",async()=>{
    const source=await createAccount(options), target=new AccountService(memory());
    const req=await target.createEnrollment({deviceName:"Старое",password});
    const lock=await lockOf("altnet-enrollment-pending-v1+jwe",req.pending,password);
    const pending=JSON.parse(await open("altnet-enrollment-pending-v1+jwe",req.pending,lock.key,true));
    const oldPending=await seal("altnet-enrollment-pending-v1+jwe",JSON.stringify({keys:pending.keys,request:pending.inner}),lock.key,lock.salt);
    const response=await approveEnrollment(source.session,pending.inner,await digest(pending.inner));
    expect(response.response.startsWith("alt-approved-v1.")).toBe(true);
    await target.finishEnrollment(oldPending,password,response.response,source.session.personas.fast.id);
    expect(target.getSnapshot().profiles?.anon.id).toBe(source.session.personas.anon.id);
  },30000);

  it("проверяет перенесённую книгу целиком до первой записи",async()=>{
    const source=await createAccount(options), store=memory(), target=new AccountService(store);
    const req=await target.createEnrollment({deviceName:"Второе",password});
    const response=await approveEnrollment(source.session,req.request,req.pairingCode,JSON.stringify({anon:[],fast:[],reputation:"invalid"}));
    await expect(target.finishEnrollment(req.pending,password,response.response,source.session.personas.fast.id)).rejects.toThrow();
    expect(await store.read()).toBeNull();
    expect(target.getSnapshot().profiles).toBeUndefined();
  },30000);
});
