/** Сверка локальной книги с причинным журналом; вызывающий атомарно сохраняет оба. */
import {digest,requireValue} from "./accountCrypto";
import {evaluateDeviceSync,inspectDeviceSyncEvent,makeDeviceSyncEvent,type DeviceSyncEvent,type DeviceSyncKey,type DeviceSyncValue} from "./deviceSync";
import {validateDeviceSyncJournal} from "./deviceSyncJournal";
import type {Profile} from "./accountRoster";

export type LocalSyncEntry=DeviceSyncKey & {value:DeviceSyncValue};
function name(e:DeviceSyncKey) {return e.kind+":"+e.target;}
function normalized(value:DeviceSyncValue) {
  if(value===null)return null;
  if("sender" in value)return {sender:value.sender,token:value.token};
  return "token" in value?{token:value.token,trustedSince:value.trustedSince}:{mark:value.mark,label:value.label};
}

/**
 * Превращает только фактические изменения текущей книги в подписанные события.
 * Несведённая/неполная история блокирует отправку вместо выбора победителя.
 * При отсутствии локальной карточки известный журналом контакт не удаляется.
 */
export async function reconcileLocalDeviceSync(profile:Profile,card:string,device:string,local:readonly LocalSyncEntry[],
  documents:readonly string[],signer:(event:DeviceSyncEvent)=>Promise<string>,signal?:AbortSignal,allowConflicts=false) {
  requireValue(Array.isArray(local) && local.length<=1768);
  const desired=new Map<string,LocalSyncEntry>();
  for(const entry of local) {
    requireValue(entry && !desired.has(name(entry)),"Повтор записи локальной книги.");
    desired.set(name(entry),entry);
  }
  const prior=await evaluateDeviceSync(profile,card,documents,signal);
  const known=new Map(prior.map(entry=>[name(entry),entry]));
  requireValue(prior.every(entry=>entry.state!=="incomplete"),"Есть неполная история устройств. Сначала восстановите её.");
  const conflicts=prior.filter(entry=>entry.state==="conflict");
  requireValue(allowConflicts || conflicts.length===0,"Есть конфликт устройств. Сначала разрешите его.");
  if(conflicts.length) {
    const heads=new Map<string,DeviceSyncValue>();
    for(const token of documents) {
      const {event,hash}=await inspectDeviceSyncEvent(token,profile,card);
      if(conflicts.some(entry=>entry.heads.includes(hash)))heads.set(hash,event.value);
    }
    for(const entry of conflicts) {
      const value=desired.get(name(entry))?.value??null;
      requireValue(entry.heads.some(h=>heads.has(h) && JSON.stringify(normalized(heads.get(h)!))===JSON.stringify(normalized(value))),
        "Локальная запись изменилась после конфликта. Сначала разрешите его.");
      desired.delete(name(entry));
    }
  }
  for(const entry of prior) {
    if(entry.state==="conflict")continue;
    if(desired.has(name(entry)))continue;
    if(entry.kind==="contact")throw Error("Контакт отсутствует в локальной книге; автоматическое удаление запрещено.");
    desired.set(name(entry),{kind:entry.kind,target:entry.target,value:null});
  }
  const additions:string[]=[];
  for(const [id,entry] of desired) {
    signal?.throwIfAborted();
    const previous=known.get(id);
    if(previous && JSON.stringify(normalized(previous.value))===JSON.stringify(normalized(entry.value)))continue;
    const token=await makeDeviceSyncEvent(card,device,entry,normalized(entry.value),previous?.heads??[],signer);
    additions.push(token);
  }
  const next=validateDeviceSyncJournal(profile==="anon"?{anon:[...documents,...additions],fast:[]}:{anon:[],fast:[...documents,...additions]})[profile];
  const entries=await evaluateDeviceSync(profile,card,next,signal);
  // Never publish an event whose exact signed bytes were not included.
  for(const token of additions) {
    const hash=await digest(token);
    requireValue(entries.some(entry=>entry.heads.includes(hash)));
  }
  return {documents:next,entries,changed:additions.length>0};
}
