import {describe,expect,it} from "vitest";
import {changeAccountPassword,createAccount,lockAccount,recoverAccount,renameAccount,sealAccountData,unlockAccount} from "./account";
import {lockOf,open,random,seal} from "./accountCrypto";
import {verifyOrdinaryAccountTransition as verify} from "../../../../../browser/tor-browser/native/AccountTransitionVerifier.experimental";

const password="тестовый пароль для изолированной проверки 42";
const options={password,name:"Тест",callsign:"Линия",deviceName:"Устройство"};

describe("Непрерывность учётной записи при обычном сохранении (только QA)",()=>{
  it("принимает обычное изменение и смену пароля, отклоняет откат и расходящиеся истории",async()=>{
    const made=await createAccount(options);
    const book=await sealAccountData(made.session,JSON.stringify({anon:[],fast:[]}));
    const old={revision:1,vault:made.vault,book};
    const renamed=await renameAccount(made.session,{profile:"anon",name:"Новая",callsign:"Линия-2"});
    const fork=await renameAccount(made.session,{profile:"anon",name:"Другая",callsign:"Линия-3"});
    const changed=await changeAccountPassword(renamed.session,renamed.vault,password,password+"2");
    try {
      const current={revision:2,vault:renamed.vault,book};
      expect(await verify(old,current,password,password)).toBe(true);
      expect(await verify(current,{revision:3,vault:changed.vault,book},password,password+"2")).toBe(true);
      expect(await verify(current,{revision:3,vault:made.vault,book},password,password)).toBe(false);
      expect(await verify(current,{revision:3,vault:fork.vault,book},password,password)).toBe(false);
      expect(await verify(old,current,password+"!",password)).toBe(false);
      expect(await verify(old,{...current,revision:3},password,password)).toBe(false);
    } finally {for(const s of [made.session,renamed.session,fork.session,changed.session])lockAccount(s);}
  },60000);

  it("отклоняет чужую учётную запись, восстановление и подмену ключа адресной книги",async()=>{
    const made=await createAccount(options),other=await createAccount(options);
    const restored=await recoverAccount({backup:made.backup,recoveryCode:made.recoveryCode,password,deviceName:"Восстановленное"});
    const book=await sealAccountData(made.session,JSON.stringify({anon:[],fast:[]}));
    const old={revision:1,vault:made.vault,book};
    const oldLock=await lockOf("altnet-account-v1+jwe",made.vault,password);
    const local=JSON.parse(await open("altnet-account-v1+jwe",made.vault,oldLock.key,true));
    local.storageKey=random();
    const replacedVault=await seal("altnet-account-v1+jwe",JSON.stringify(local),oldLock.key,oldLock.salt);
    const replacement=await unlockAccount(replacedVault,password);
    const replacedBook=await sealAccountData(replacement,JSON.stringify({anon:[],fast:[]}));
    try {
      expect(await verify(old,{revision:2,vault:other.vault,book},password,password)).toBe(false);
      expect(await verify(old,{revision:2,vault:restored.vault,book},password,password)).toBe(false);
      expect(await verify(old,{revision:2,vault:replacedVault,book:replacedBook},password,password)).toBe(false);
      expect(await verify(old,{revision:2,vault:made.vault,book:"broken"},password,password)).toBe(false);
    } finally {for(const s of [made.session,other.session,restored.session,replacement])lockAccount(s);}
  },60000);
});
