/** Test-only preparation of an incoming Tor reputation update.
 * This function does not commit or authorize an ACK. A trusted native owner
 * must read the row itself, keep the session private, recheck the owner, lock,
 * current contact and the exact old row after every await, then commit with
 * atomic CAS before acknowledging. Never accept a candidate row from a page.
 */
import {sealAccountData,sealReputationData,type AccountSession} from "./account";
import {readBook} from "./accountService";
import {validateStored,type StoredAccount} from "./accountStore";
import {sameReputationDocument} from "./reputationStatement";
import {validateReputationInbox} from "./reputationInbox";
import {snapshotAnonymousReputationMessage,verifyAnonymousReputation,type AnonymousReputationMessage} from "./anonymousReputationReceiver.experimental";

export async function prepareAnonymousReputationMerge(session:AccountSession,row:StoredAccount,
  message:AnonymousReputationMessage,signal:AbortSignal):Promise<{next:StoredAccount|null;cardHash:string;wireId:string}> {
  signal.throwIfAborted();
  const snapshot=snapshotAnonymousReputationMessage(message);
  if(!row || typeof row!=="object")throw Error("Недопустимая запись.");
  const descriptors=Object.getOwnPropertyDescriptors(row), keys=Object.keys(descriptors).sort().join(",");
  if(!["book,revision,vault","book,reputation,revision,vault"].includes(keys) ||
     Object.values(descriptors).some(item=>!("value" in item)))throw Error("Недопустимая запись.");
  const copy=validateStored(Object.fromEntries(Object.entries(descriptors).map(([key,item])=>[key,item.value])));
  if(!copy)throw Error("Недопустимая запись.");
  row=copy;
  const live=await readBook(session,row);
  const index=live.cards.anon.findIndex(card=>card.id===snapshot.sender);
  if(index<0 || live.book.anon[index].removed)throw Error("Контакт не подтверждён.");
  const card=live.book.anon[index].token;
  const verified=await verifyAnonymousReputation(snapshot,session.personas.anon.id,card,signal);
  const inbox=live.book.receivedReputation??{anon:[],fast:[]};
  const anon=[...inbox.anon];
  for(const entry of verified.records) {
    const prior=anon.find(item=>item.id===entry.id || sameReputationDocument(item.token,entry.token));
    // Historical records may be structurally readable without having had
    // their author verified. Never ACK such a conflicting attribution.
    if(prior && prior.sender!==entry.sender)throw Error("Конфликт автора сохранённой оценки.");
    if(!prior)anon.push(entry);
  }
  if(anon.length===inbox.anon.length){signal.throwIfAborted();return {next:null,cardHash:verified.cardHash,wireId:verified.id};}
  if(!Number.isSafeInteger(row.revision) || row.revision<1 || row.revision===Number.MAX_SAFE_INTEGER)throw Error("Исчерпана версия записи.");
  const receivedReputation=await validateReputationInbox({anon,fast:inbox.fast});
  const book={...live.book,receivedReputation};
  let next:StoredAccount;
  if(row.reputation===undefined) {
    // Keep the legacy single-book format; no implicit migration while saving.
    next={revision:row.revision+1,vault:row.vault,book:await sealAccountData(session,JSON.stringify(book))};
  } else {
    const marks={...(book.reputation===undefined?{}:{reputation:book.reputation}),receivedReputation,
      ...(book.ownReputationV2===undefined?{}:{ownReputationV2:book.ownReputationV2}),
      ...(book.deviceSync===undefined?{}:{deviceSync:book.deviceSync})};
    next={revision:row.revision+1,vault:row.vault,book:row.book,
      reputation:await sealReputationData(session,JSON.stringify(marks))};
  }
  signal.throwIfAborted();
  await readBook(session,next);
  signal.throwIfAborted();
  return {next,cardHash:verified.cardHash,wireId:verified.id};
}
