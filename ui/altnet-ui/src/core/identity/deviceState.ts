import type { MailPeer, MailStatus } from "../security/panelPolicy";

export type DeviceState = "checking" | "off" | "invalid" | "error" | "review" | "bridge" | "waiting" | "sending" | "synced";

// Готовность моста не подтверждает доставку. Только свежая квитанция своей пары
// может дать статус синхронизации, в том числе при повторах для других адресатов.
export function deviceState(status:MailStatus|null|undefined, peer:MailPeer|undefined, now:number):DeviceState {
  if(status===undefined)return "checking";
  if(!status || !peer?.own)return "off";
  if(peer.state==="invalid" || peer.expires<=now)return "invalid";
  if(peer.state==="error")return "error";
  if(peer.review)return "review";
  if(status.phase!=="listening" && !(status.phase==="retry" && status.transport))return "bridge";
  if(!peer.lastSeen || peer.lastSeen>now || now-peer.lastSeen>35)return "waiting";
  return peer.state==="synced"?"synced":peer.state==="sending"?"sending":"waiting";
}

export const deviceLabels:Record<DeviceState,string>={
  checking:"Проверяем состояние…",off:"Выключено",invalid:"Устройство недоступно",
  error:"Пакет отклонён. Повторим автоматически",review:"Нужно сверить изменения",
  bridge:"Ждём подключения Tor",waiting:"Ждём второе устройство",
  sending:"Передаём изменения…",synced:"Синхронизировано",
};
