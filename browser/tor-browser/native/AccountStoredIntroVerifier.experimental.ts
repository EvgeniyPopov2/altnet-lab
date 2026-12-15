/** Поиск intro внутри привилегированного сеанса или изолированной проверки.
 * Запись и selector должны быть получены привилегированным владельцем; этот
 * модуль сам выбирает текущую карточку из аккаунта и не выдаёт clientAuth.
 * Он проверяет сохранённый floor, но не обеспечивает атомарность его записи
 * и не предотвращает совместный rollback всей базы с локальным якорем.
 */
import {inspectAnonymousIntroForNativeQa,lockAccount,unlockAccount} from '../../../ui/altnet-ui/src/core/identity/account';
import type {AccountSession} from '../../../ui/altnet-ui/src/core/identity/account';
import {readBook} from '../../../ui/altnet-ui/src/core/identity/accountService';
import {validateStored} from '../../../ui/altnet-ui/src/core/identity/accountStore';
import {fields,requireValue} from '../../../ui/altnet-ui/src/core/identity/accountCrypto';

type Entry={issuer:string;device:string;token:string;generation:number;signatureHash:string};
const hex=/^[a-f0-9]{64}$/;
export async function inspectStoredIntroForNativeQa(rowInput:unknown,password:string,secret:Uint8Array,
  issuer:string,device:string,now:number,signal:AbortSignal) {
  let session:AccountSession|undefined;
  try {
    signal.throwIfAborted();
    const row=validateStored(rowInput);requireValue(row);
    session=await unlockAccount(row.vault,password);
    return await inspectSessionIntro(row,session,secret,issuer,device,now,signal);
  }
  catch {throw new Error('Проверка сохранённого маршрута не пройдена.');}
  finally {if(session)lockAccount(session);}
}
export async function inspectSessionIntro(rowInput:unknown,session:AccountSession,secret:Uint8Array,
  issuer:string,device:string,now:number,signal:AbortSignal) {
  signal.throwIfAborted();requireValue(hex.test(issuer)&&hex.test(device)&&Number.isSafeInteger(now)&&now>=0);
  const row=validateStored(rowInput);requireValue(row&&secret.byteLength>0&&secret.byteLength<=65536);
  const value:unknown=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(secret));fields(value,['v','entries']);
  const blob=value as {v:unknown;entries:unknown};requireValue(blob.v===1&&Array.isArray(blob.entries)&&blob.entries.length<=64);
  const entries:Entry[]=blob.entries;
  for(const entry of entries){fields(entry,['issuer','device','token','generation','signatureHash']);
    requireValue(hex.test(entry.issuer)&&hex.test(entry.device)&&typeof entry.token==='string'&&entry.token.length<=65536&&
      Number.isSafeInteger(entry.generation)&&entry.generation>0&&hex.test(entry.signatureHash));}
  const found=entries.filter(item=>item.issuer===issuer&&item.device===device);requireValue(found.length===1);
  const loaded=await readBook(session,row);signal.throwIfAborted();
  const index=loaded.cards.anon.findIndex(card=>card.id===issuer);
  requireValue(index>=0&&!loaded.book.anon[index].removed,'Контакт не подтверждён.');
  const checked=await inspectAnonymousIntroForNativeQa(session,found[0].token,loaded.book.anon[index].token,device,now);
  signal.throwIfAborted();
  requireValue(checked.issuer===issuer&&checked.device===device&&checked.generation===found[0].generation&&
    checked.signatureHash===found[0].signatureHash,'Сохранённое состояние intro не совпадает.');
  return checked;
}
