import {describe,expect,it} from "vitest";
import {createAccount,invitation,lockAccount,renameAccount,sealAccountData,sealReputationData,unlockAccount} from "./account";
import {lockOf,open,passwordLock,random,seal} from "./accountCrypto";
import {verifyNativeVault} from "../../../../../browser/tor-browser/native/AccountVaultVerifier.experimental.mjs";
import {identifyFullNativeAccount,verifyFullNativeAccount,verifyNativeRecordIntegrity} from "../../../../../browser/tor-browser/native/AccountFullVerifier.experimental";

const password="синтетический-пароль-только-для-теста-42";
async function fixture() {
  const made=await createAccount({password,name:"Тест",callsign:"Линия",deviceName:"Устройство"});
  lockAccount(made.session);return made.vault;
}
async function existing(vault:string,pass:string) {
  try {const session=await unlockAccount(vault,pass);lockAccount(session);return true;}catch{return false;}
}

describe("Изолированная native-проверка всей учётной записи",()=>{
  it("проверяет шифрование и структуру адресной книги и отдельной книги оценок",async()=>{
    const made=await createAccount({password,name:"Тест",callsign:"Линия",deviceName:"Устройство"});
    try {
      const book=await sealAccountData(made.session,JSON.stringify({anon:[],fast:[]}));
      const reputation=await sealReputationData(made.session,JSON.stringify({reputation:{anon:[],fast:[]}}));
      const row={revision:1,vault:made.vault,book,reputation};
      expect(await verifyNativeRecordIntegrity(row,password)).toBe(true);
      expect(await verifyNativeRecordIntegrity(row,password+"!wrong")).toBe(false);
      const badBook=await sealAccountData(made.session,JSON.stringify({anon:[],fast:[],unexpected:true}));
      expect(await verifyNativeRecordIntegrity({...row,book:badBook},password)).toBe(false);
      const badReputation=await sealReputationData(made.session,JSON.stringify({reputation:{anon:"bad",fast:[]}}));
      expect(await verifyNativeRecordIntegrity({...row,reputation:badReputation},password)).toBe(false);
      const badContact=await sealAccountData(made.session,JSON.stringify({anon:[{token:"not-a-signed-card",removed:false}],fast:[]}));
      expect(await verifyNativeRecordIntegrity({...row,book:badContact},password)).toBe(false);
      const peer=await createAccount({password,name:"Контакт",callsign:"Друг",deviceName:"Другое устройство"});
      try {
        const token=invitation(peer.session,"anon");
        const withContact=await sealAccountData(made.session,JSON.stringify({anon:[{token,removed:false}],fast:[]}));
        expect(await verifyNativeRecordIntegrity({...row,book:withContact},password)).toBe(true);
        const changed=token.slice(0,-2)+(token.at(-2)==="A"?"B":"A")+token.slice(-1);
        const forged=await sealAccountData(made.session,JSON.stringify({anon:[{token:changed,removed:false}],fast:[]}));
        expect(await verifyNativeRecordIntegrity({...row,book:forged},password)).toBe(false);
      } finally {lockAccount(peer.session);}
      const parts=reputation.split("."),cipher=parts[3];
      parts[3]=(cipher[0]==="A"?"B":"A")+cipher.slice(1);const corrupted=parts.join(".");
      expect(await verifyNativeRecordIntegrity({...row,reputation:corrupted},password)).toBe(false);
    } finally {lockAccount(made.session);}
  },30000);
  it("возвращает только проверенную пару идентичностей и сохраняет её при переименовании",async()=>{
    const vault=await fixture(),identity=await identifyFullNativeAccount(vault,password);
    expect(identity).toBeTruthy();expect(await identifyFullNativeAccount(vault,password+"!wrong")).toBeNull();
    const session=await unlockAccount(vault,password);
    try {
      const renamed=await renameAccount(session,{profile:"anon",name:"Другое имя",callsign:"Другой"});
      try {expect(await identifyFullNativeAccount(renamed.vault,password)).toBe(identity);}
      finally {lockAccount(renamed.session);}
    } finally {lockAccount(session);}
  },30000);
  it("совпадает с текущей разблокировкой для действующей записи и неверного пароля",async()=>{
    const vault=await fixture();
    for(const pass of [password,password+"!wrong"])expect(await verifyFullNativeAccount(vault,pass)).toBe(await existing(vault,pass));
  },30000);
  it("не принимает правильный GCM-тег, если структура учётной записи неверна",async()=>{
    const lock=await passwordLock(password);
    const vault=await seal("altnet-account-v1+jwe",JSON.stringify({bad:true}),lock.key,lock.salt);
    expect(await verifyNativeVault(vault,password)).toBe(true);
    expect(await verifyFullNativeAccount(vault,password)).toBe(false);
    expect(await existing(vault,password)).toBe(false);
  },30000);
  it("проверяет подписи карточек даже при корректно повторно зашифрованном vault",async()=>{
    const vault=await fixture(), lock=await lockOf("altnet-account-v1+jwe",vault,password);
    const local=JSON.parse(await open("altnet-account-v1+jwe",vault,lock.key,true));
    const original:string=local.cards.anon;
    const last=original.at(-1), replacement=last==="A"?"B":"A";
    local.cards.anon=original.slice(0,-1)+replacement;
    const changed=await seal("altnet-account-v1+jwe",JSON.stringify(local),lock.key,lock.salt);
    expect(await verifyNativeVault(changed,password)).toBe(true);
    expect(await verifyFullNativeAccount(changed,password)).toBe(false);
    expect(await existing(changed,password)).toBe(false);
  },30000);
  it("отклоняет несовпадающие закрытые ключи обоих профилей и ключи управления",async()=>{
    const vault=await fixture(), lock=await lockOf("altnet-account-v1+jwe",vault,password);
    const plaintext=await open("altnet-account-v1+jwe",vault,lock.key,true);
    expect(await verifyFullNativeAccount(vault,password)).toBe(true);
    for(const category of ["keys","writers"] as const)for(const profile of ["anon","fast"] as const){
      const local=JSON.parse(plaintext);local[category][profile].d=random();
      const changed=await seal("altnet-account-v1+jwe",JSON.stringify(local),lock.key,lock.salt);
      expect(await verifyNativeVault(changed,password)).toBe(true);
      expect(await verifyFullNativeAccount(changed,password)).toBe(false);
      expect(await existing(changed,password)).toBe(false);
    }
  },30000);
});
