/** Одноразовая общедоступная подпись для изолированного Tor-испытания. */
import {digest,keypair,sign} from "../src/core/identity/accountCrypto";
import {device,signedCard,type Roster} from "../src/core/identity/accountRoster";
import {reputationGraphBundle} from "../src/core/identity/reputationGraph";
import {makeReputationV2Event,REPUTATION_V2_TYPE} from "../src/core/identity/reputationV2";
import {verifyAnonymousReputation} from "../src/core/identity/anonymousReputationReceiver.experimental";

const [root,writer,primary,other]=await Promise.all(Array.from({length:4},()=>keypair()));
const dev=await device(primary.x,"Тестовое устройство");
const row:Roster={v:1,profile:"anon",root:root.x,writer:writer.x,revision:1,prev:null,kind:"create",
  name:"Тестовый участник",callsign:"Тест",devices:[dev]};
const card=await signedCard([],row,root);
const recipient=await digest("одноразовый получатель");
const sender=await digest(JSON.stringify({crv:"Ed25519",kty:"OKP",x:root.x}));
const event=await makeReputationV2Event(card,dev.id,{kind:"person",id:"a".repeat(64)},"trusted",[],
  data=>sign(REPUTATION_V2_TYPE,data,primary));
const forged=await makeReputationV2Event(card,dev.id,{kind:"person",id:"a".repeat(64)},"trusted",[],
  data=>sign(REPUTATION_V2_TYPE,data,other));
const token=reputationGraphBundle([event]);
const invalid=reputationGraphBundle([forged]);
await verifyAnonymousReputation({id:await digest(token),sender,device:dev.id,token},recipient,card,new AbortController().signal);
let rejected=false;
try {await verifyAnonymousReputation({id:await digest(invalid),sender,device:dev.id,token:invalid},recipient,card,new AbortController().signal);}
catch {rejected=true;}
if(!rejected) throw Error("Проверка приняла чужую подпись");
// Приватные ключи никогда не записываются или не передаются в stdout.
console.log(JSON.stringify({token,invalid,devicePublic:primary.x,device:dev.id,sender,recipient,card,validatedByActualReceiver:true}));
