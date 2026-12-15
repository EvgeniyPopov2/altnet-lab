/** Изолированный контракт журнала: не является работающей доставкой. */
import {envelope,fields,requireValue,unpack} from "./accountCrypto";

const PREFIX="alt://device-sync/event/v1/", MAX_DOCS=1024, MAX_DOC=250000, MAX_BYTES=4*1024*1024;
export type DeviceSyncJournal={anon:string[];fast:string[]};

/**
 * Только структурная проверка хранилища. НЕ означает проверку подписи или
 * доверия: старые события от отозванного устройства сохраняются для анализа,
 * а применение/отправка до разрешения истории закрыты.
 */
export function validateDeviceSyncJournal(value:unknown):DeviceSyncJournal {
  fields(value,["anon","fast"]);
  const result={} as DeviceSyncJournal; let total=0;
  for(const p of ["anon","fast"] as const) {
    const docs=value[p]; requireValue(Array.isArray(docs) && docs.length<=MAX_DOCS);
    const unique=new Set<string>();
    for(const token of docs) {
      requireValue(typeof token==="string" && token.length<=MAX_DOC && !unique.has(token));
      total+=token.length;requireValue(total<=MAX_BYTES);
      const wrapper=unpack(PREFIX,token); fields(wrapper,["card","signature"]);
      requireValue(typeof wrapper.card==="string" && typeof wrapper.signature==="string" &&
        envelope(PREFIX,{card:wrapper.card,signature:wrapper.signature})===token);
      unique.add(token);
    }
    result[p]=[...unique].sort();
  }
  return result;
}

