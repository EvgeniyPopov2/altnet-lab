import {describe,expect,it} from "vitest";
import {createAccount,lockAccount,sealAccountData} from "./account";
import {lockOf,open,seal} from "./accountCrypto";
import {verifyOrdinaryAccountTransition as verify} from "../../../../../browser/tor-browser/native/AccountTransitionVerifier.experimental";

describe("Непрерывность полномочий локального профиля (только QA)",()=>{
  it("обычное сохранение не удаляет основные ключи и капсулу восстановления",async()=>{
    const password="синтетический пароль проверки 42";
    const made=await createAccount({password,name:"Тест",callsign:"Линия",deviceName:"Устройство"});
    try {
      const book=await sealAccountData(made.session,JSON.stringify({anon:[],fast:[]}));
      const old={revision:1,vault:made.vault,book};
      const lock=await lockOf("altnet-account-v1+jwe",made.vault,password);
      const local=JSON.parse(await open("altnet-account-v1+jwe",made.vault,lock.key,true));
      expect(local.writers).toBeTruthy();expect(local.capsule).toBeTruthy();
      for(const mutate of [(row:typeof local)=>{row.writers=null;row.capsule=null;},
        (row:typeof local)=>{row.capsule="synthetic corrupted capsule";},
        (row:typeof local)=>{row.writers=null;}]) {
        const candidate=structuredClone(local);mutate(candidate);
        const damaged=await seal("altnet-account-v1+jwe",JSON.stringify(candidate),lock.key,lock.salt);
        expect(await verify(old,{revision:2,vault:damaged,book},password,password)).toBe(false);
      }
    } finally {lockAccount(made.session);}
  },60000);
});
