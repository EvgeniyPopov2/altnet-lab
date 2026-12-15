/**
 * Экспериментальная проверка входящего сообщения; не подключена к клиенту.
 * Один этот модуль не даёт разрешения посылать ACK: нативный владелец должен
 * атомарно проверить активную сессию и карточку контакта, сохранить результат
 * и только после фиксации разрешить ответ в рамках той же активной сессии.
 */
import {digest,requireValue} from "./accountCrypto";
import {history} from "./accountRoster";
import {inspectReputationGraph,GRAPH_PREFIX} from "./reputationGraph";
import {canonicalReputationStatement,inspectReputationStatement} from "./reputationStatement";

const hex=/^[a-f0-9]{64}$/;
export type AnonymousReputationMessage={id:string;sender:string;device:string;token:string};
export type VerifiedAnonymousReputation={id:string;sender:string;device:string;cardHash:string;
  recipient:string;records:{id:string;sender:string;token:string}[]};

/** Freeze untrusted fields before the first asynchronous operation. */
export function snapshotAnonymousReputationMessage(message:unknown):AnonymousReputationMessage {
  requireValue(message && typeof message==="object" && Object.keys(message).sort().join(",")==="device,id,sender,token");
  const descriptors=Object.getOwnPropertyDescriptors(message);
  requireValue(["id","sender","device","token"].every(key=>descriptors[key] && "value" in descriptors[key]));
  const {id,sender,device,token}=Object.fromEntries(
    ["id","sender","device","token"].map(key=>[key,descriptors[key].value])) as AnonymousReputationMessage;
  requireValue(typeof id==="string" && hex.test(id) && typeof sender==="string" && hex.test(sender) &&
    typeof device==="string" && hex.test(device) && typeof token==="string" &&
    token.length<=60000);
  return Object.freeze({id,sender,device,token});
}

/** Не доверяет сетевым именам, идентификаторам и упакованному графу. */
export async function verifyAnonymousReputation(message:AnonymousReputationMessage,recipient:string,
  verifiedContactCard:string,signal:AbortSignal):Promise<VerifiedAnonymousReputation> {
  signal.throwIfAborted();
  const {id,sender,device,token}=snapshotAnonymousReputationMessage(message);
  requireValue(typeof recipient==="string" && hex.test(recipient) && sender!==recipient && typeof verifiedContactCard==="string");
  requireValue(await digest(token)===id,"Идентификатор оценки не совпадает.");
  const contact=await history(verifiedContactCard,"anon");
  requireValue(contact.persona.id===sender && contact.roster.devices.some(d=>d.id===device && !d.revoked),
    "Анонимный контакт или устройство не подтверждены.");
  const checked=token.startsWith(GRAPH_PREFIX)
    ? await inspectReputationGraph(token,"anon",verifiedContactCard)
    : await inspectReputationStatement(token,"anon",verifiedContactCard);
  requireValue(checked.issuer===sender,"Автор подписи не совпадает с контактом.");
  // Keep the wire ID for ACK but save a canonical V1 envelope, so the same
  // signed content cannot consume the inbox quota by reordering JSON keys.
  const tokens="events" in checked ? checked.events : [canonicalReputationStatement(token)];
  const records=await Promise.all(tokens.map(async item=>({id:await digest(item),sender,token:item})));
  const cardHash=await digest(verifiedContactCard);
  signal.throwIfAborted();
  return {id,sender,device,cardHash,recipient,records};
}
