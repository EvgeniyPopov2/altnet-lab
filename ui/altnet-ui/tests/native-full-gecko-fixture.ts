/** Изолированные синтетические данные для сравнения verifier в chrome Gecko. */
import {createAccount,lockAccount} from "../src/core/identity/account";
import {lockOf,open,passwordLock,random,seal} from "../src/core/identity/accountCrypto";
import {verifyNativeVault} from "../../../browser/tor-browser/native/AccountVaultVerifier.experimental.mjs";
import {verifyFullNativeAccount} from "../../../browser/tor-browser/native/AccountFullVerifier.experimental";

export async function makeAuthorityVault(password:string) {
  const made=await createAccount({password,name:"Тест",callsign:"След",deviceName:"QA"});
  lockAccount(made.session);
  return made.vault;
}
export {verifyFullNativeAccount};

export async function runVectors() {
  const password="Тестовый пароль synthetic 98324!";
  const made=await createAccount({password,name:"Тест",callsign:"След",deviceName:"QA"});
  lockAccount(made.session);
  const valid=await verifyFullNativeAccount(made.vault,password);
  const wrongRejected=!(await verifyFullNativeAccount(made.vault,password+"!"));
  const lock=await passwordLock(password);
  const malformed=await seal("altnet-account-v1+jwe",JSON.stringify({bad:true}),lock.key,lock.salt);
  const gcmAloneAcceptsMalformed=await verifyNativeVault(malformed,password);
  const fullRejectsMalformed=!(await verifyFullNativeAccount(malformed,password));
  const prior=await lockOf("altnet-account-v1+jwe",made.vault,password);
  const local=JSON.parse(await open("altnet-account-v1+jwe",made.vault,prior.key,true));
  local.keys.anon.d=random();
  const mismatched=await seal("altnet-account-v1+jwe",JSON.stringify(local),prior.key,prior.salt);
  const gcmAloneAcceptsWrongKey=await verifyNativeVault(mismatched,password);
  const fullRejectsWrongKey=!(await verifyFullNativeAccount(mismatched,password));
  return {valid,wrongRejected,gcmAloneAcceptsMalformed,fullRejectsMalformed,gcmAloneAcceptsWrongKey,fullRejectsWrongKey};
}
