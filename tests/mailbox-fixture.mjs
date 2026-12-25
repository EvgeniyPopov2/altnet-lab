// Генерация разовых аккаунтов по месту. Приватные ключи остаются в гостевой ОС.
import {createAccount,invitation,lockAccount,sealAccountData,sealReputationData} from "../ui/altnet-ui/src/core/identity/account.ts";
const password="mailbox-only-fixture-81";
let own;
export async function begin(passphrase=password){
  own=await createAccount({password:passphrase,name:"Север",callsign:"Полюс",deviceName:"Стенд"});
  return {token:invitation(own.session,"anon"),issuer:own.session.personas.anon.id,device:own.session.deviceIds.anon};
}
export async function finish(peers,material=null){
  try{
    const contacts={anon:peers.map(p=>({token:p.token,removed:false})),fast:[]};
    const subject=material?{kind:"content",id:material}:{kind:"person",id:"a".repeat(64)};
    const marks={reputation:{anon:[{...subject,mark:"trusted",label:"Личная подпись"}],fast:[]}};
    return {revision:1,vault:own.vault,book:await sealAccountData(own.session,JSON.stringify(contacts)),
      reputation:await sealReputationData(own.session,JSON.stringify(marks))};
  }finally{lockAccount(own.session);own=null;}
}
