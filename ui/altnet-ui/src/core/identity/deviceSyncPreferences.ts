/** Автообмен включается отдельно и только для быстрого профиля. */
const KEY="altnet.devices.fast-sync.v1",EVENT="altnet:device-sync";
export function autoDeviceSyncEnabled() {
  if(typeof window==="undefined")return false;
  try {return window.localStorage.getItem(KEY)==="1";} catch {return false;}
}
export function setAutoDeviceSyncEnabled(enabled:boolean) {
  if(typeof window==="undefined")return;
  try {window.localStorage.setItem(KEY,enabled?"1":"0");} catch {throw Error("Не удалось сохранить настройку синхронизации.");}
  window.dispatchEvent(new CustomEvent(EVENT,{detail:enabled}));
}
export function onAutoDeviceSyncChange(callback:(enabled:boolean)=>void) {
  const handler=()=>callback(autoDeviceSyncEnabled());
  window.addEventListener(EVENT,handler);return ()=>window.removeEventListener(EVENT,handler);
}
