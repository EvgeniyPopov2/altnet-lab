import {accountService} from "./accountService";
import {digest} from "./accountCrypto";
import {autoDeviceSyncEnabled} from "./deviceSyncPreferences";
import {getPrivacyProfile} from "../settings/profile";
import {airRequest} from "../rtc/contactAir";

const MAX_PACKET=220000,pin=/^[a-f0-9]{64}$/;
let running=false,last=0,cursor=0,lastError="",applying=false,startingCall=false,reviewNeeded=false,lastReview:number|undefined;
let anonymousCallActive=false,anonymousCallEpoch=0;
const rosterRetry=new Map<string,number>();
export function ownFastSyncLastError() {return lastError;}
/** Не откладывает пользовательский жест: старт отклоняется, пока идёт запись контактов. */
export function beginOwnSyncCall() {if(applying || startingCall || anonymousCallActive)return false;startingCall=true;return true;}
export function endOwnSyncCall() {startingCall=false;}
export function beginAnonymousCall() {anonymousCallActive=true;return ++anonymousCallEpoch;}
export function finishAnonymousCall(epoch:number) {if(epoch===anonymousCallEpoch)anonymousCallActive=false;}
/** Не менять хранилище во время звонка и не запускать звонок во время записи. */
export async function guardManualDeviceImport<T>(profile:"anon"|"fast",apply:()=>Promise<T>):Promise<T> {
  if(profile==="anon" && anonymousCallActive)throw Error("Завершите звонок в Эфире перед приёмом пакета. Текст остался в поле.");
  if(!beginOwnSyncCall())throw Error("Звонок подключается или данные устройств сохраняются. Повторите позже.");
  try {
    if(profile==="anon" && anonymousCallActive)throw Error("Завершите звонок в Эфире перед приёмом пакета. Текст остался в поле.");
    if(profile==="fast" && typeof window!=="undefined" && window.altNetVoice?.air) {
      const current=await airRequest<{room:string|null}>("airPoll");
      if(!current || !("room" in current))throw Error("Не удалось проверить состояние звонка. Текст пакета остался в поле.");
      if(current.room)throw Error("Завершите звонок в Эфире перед приёмом пакета. Текст остался в поле.");
    }
    return await apply();
  } finally {endOwnSyncCall();}
}
function enabled() {return autoDeviceSyncEnabled() && getPrivacyProfile()==="fast" && accountService.getSnapshot().status==="unlocked";}
function report(message:string) {
  if(message===lastError)return;lastError=message;
  window.dispatchEvent(new CustomEvent("altnet:device-sync-error",{detail:message}));
}

/** Обслуживает очередь только в открытом быстром профиле, максимум раз в 5 с. */
export async function pumpOwnFastSync(inRoom=false) {
  // Even preparing an outgoing packet can migrate an old combined account
  // and change the encrypted contact book, which closes the native room.
  if(inRoom || startingCall || running || !enabled() || Date.now()-last<5000)return;
  // Acquire before the first await: neither incoming apply nor outgoing
  // preparation (which can migrate storage) may race a new call.
  running=true;applying=true;last=Date.now();let error="";
  try {
    const current=await airRequest<{room:string|null}>("airPoll");
    if(!current || !("room" in current))throw Error("Не удалось проверить состояние звонка.");
    if(current.room || startingCall || !enabled())return;
    // Applying a contact update closes the native room by design. Leave the
    // durable packet untouched until the current call has ended.
    const raw=await airRequest<unknown>("airOwnSyncNext");
    if(!enabled())return;
    if(raw!==null) {
      if(!raw || typeof raw!=="object" || Object.keys(raw).sort().join(",")!=="device,id,token")throw Error("Некорректный пакет устройства в очереди.");
      const item=raw as {device:unknown;id:unknown;token:unknown};
      if(typeof item.device!=="string" || !pin.test(item.device) || typeof item.id!=="string" || !pin.test(item.id) ||
          typeof item.token!=="string" || item.token.length>MAX_PACKET || await digest(item.token)!==item.id)
        throw Error("Пакет устройства повреждён; он сохранён в очереди для проверки.");
      try {
        if(item.token.startsWith("alt-device-roster-v1.")) {
          await accountService.receiveOwnRosterPacket("fast",item.device,item.token);
          error="Карточка устройства обновлена; остальные данные этим пакетом не синхронизированы.";
        } else {
          const received=await accountService.receiveOwnDevicePacket("fast",item.device,item.token);
          if(received.conflicts.length || received.incomplete.length)reviewNeeded=true;
        }
        if(!enabled())return;
        await airRequest("airOwnSyncAck",{device:item.device,id:item.id});
      } catch(e) {error=e instanceof Error?e.message:"Не удалось применить пакет устройства.";}
    }
    if(!enabled())return;
    // Re-read durable conflicts on startup and periodically after a reload;
    // the in-memory flag alone would silently hide unresolved work.
    if(reviewNeeded || lastReview===undefined || Date.now()-lastReview>=60000) {
      try {
        const status=await accountService.getOwnDeviceSyncStatus("fast");
        lastReview=Date.now();
        reviewNeeded=!!(status.conflicts.length || status.incomplete.length);
        if(reviewNeeded && !error)error="Изменения сохранены, но некоторые записи требуют проверки в настройках устройств.";
      } catch(e) {reviewNeeded=true;lastReview=Date.now();if(!error)error=e instanceof Error?e.message:"История устройств требует проверки.";}
    }
    const profile=accountService.getSnapshot().profiles?.fast;
    const devices=profile?.devices.filter(d=>!d.revoked && d.id!==profile.deviceId)??[];
    if(devices.length) {
      const device=devices[cursor++%devices.length],status=await airRequest<{device:string;route:string;state:string;version:string|null;kind?:"data"|"roster"|null}>("airOwnSyncStatus",{device:device.id});
      if(!enabled())return;
      const before=await accountService.ownDeviceSyncVersion("fast");
      const rosterWaiting=status.kind==="roster" && status.version===before && status.state!=="none";
      if(rosterWaiting && !error)error=status.state==="accepted" ?
        "Карточка доставлена. История изменений ещё не синхронизирована." : "Карточка в очереди. История изменений ещё не синхронизирована.";
      if((status.version!==before || status.state==="none" || rosterWaiting && Date.now()>=(rosterRetry.get(device.id)??0)) &&
          !(rosterWaiting && status.state==="pending")) {
        let packet:string,version:string;
        try {({packet,version}=await accountService.prepareOwnDevicePacketForQueue("fast",device.id));}
        catch(e) {
          // A revoked device may make causal history unverifiable. Transmit
          // only the separately authenticated roster, never claim data sync.
          packet=await accountService.prepareOwnRosterPacket("fast",device.id);version=before;
          rosterRetry.set(device.id,Date.now()+60000);
          error="Подготовлена только карточка устройств. История изменений требует проверки и не синхронизирована.";
        }
        if(new TextEncoder().encode(packet).length>MAX_PACKET)throw Error("Пакет синхронизации слишком велик для автоматической отправки. Данные сохранены; используйте ручной обмен.");
        if(!enabled())return;
        await airRequest("airOwnSyncSend",{device:device.id,token:packet,version});
      }
    }
    report(error);
  } catch(e) {report(e instanceof Error?e.message:"Синхронизация временно недоступна.");}
  finally {applying=false;running=false;}
}
