/* Synthetic-only bundle entry for privileged Gecko QA; never product code. */
import {createAccount,invitation,lockAccount,sealAccountData,sealReputationData,signReputationStatement,unlockAccount} from '../ui/altnet-ui/src/core/identity/account';
import {digest} from '../ui/altnet-ui/src/core/identity/accountCrypto';
import {prepareAnonymousReputationMerge} from '../ui/altnet-ui/src/core/identity/anonymousReputationMerge.experimental';
import type {StoredAccount} from '../ui/altnet-ui/src/core/identity/accountStore';
import type {AnonymousReputationMessage} from '../ui/altnet-ui/src/core/identity/anonymousReputationReceiver.experimental';
import {identifyFullNativeAccount,verifyNativeRecordIntegrity} from '../browser/tor-browser/native/AccountFullVerifier.experimental';
import {verifyOrdinaryAccountTransition} from '../browser/tor-browser/native/AccountTransitionVerifier.experimental';

export async function makeFixture(password:string) {
  const made=await createAccount({password,name:'Тест',callsign:'Линия',deviceName:'Устройство'});
  const peer=await createAccount({password,name:'Контакт',callsign:'Друг',deviceName:'Второе устройство'});
  try {
    const token=await signReputationStatement(peer.session,'anon',{kind:'person',id:'a'.repeat(64),mark:'caution',label:''});
    return {record:{revision:1,vault:made.vault,
      book:await sealAccountData(made.session,JSON.stringify({anon:[{token:invitation(peer.session,'anon'),removed:false}],fast:[]})),
      reputation:await sealReputationData(made.session,JSON.stringify({reputation:{anon:[],fast:[]}}))},
      message:{id:await digest(token),sender:peer.session.personas.anon.id,device:peer.session.deviceIds.anon,token}};
  } finally {lockAccount(made.session);lockAccount(peer.session);}
}
export async function prepareNativeMerge(row:StoredAccount,password:string,message:AnonymousReputationMessage,signal:AbortSignal){
  const session=await unlockAccount(row.vault,password);
  try{return await prepareAnonymousReputationMerge(session,row,message,signal);}finally{lockAccount(session);}
}
export {identifyFullNativeAccount,verifyNativeRecordIntegrity,verifyOrdinaryAccountTransition};
