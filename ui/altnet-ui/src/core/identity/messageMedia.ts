// Только для проверенных личных диалогов. Тип защищён заголовком вложения.
export const mediaTypes = {
  voice: "audio/ogg", circle: "video/webm", gif: "image/gif", animated: "image/gif"
} as const;
export type MediaKind = keyof typeof mediaTypes;
export type MotionKind = "gif" | "animated";
export const mediaNames = {
  voice:"Голосовое сообщение", circle:"Кружок", gif:"GIF", animated:"Анимированный стикер"
};
export const isMedia = (kind:string):kind is MediaKind=>Object.hasOwn(mediaTypes,kind);
export const mediaLimit = (kind:MediaKind)=>({voice:10,circle:10,gif:4,animated:1}[kind])*1024*1024;
export const extension = (kind:string)=>kind==="voice"?"ogg":kind==="circle"?"webm":kind==="animated"?"gif":kind;
export function checkMedia(kind:MediaKind,bytes:ArrayBuffer){
  if(!bytes.byteLength||bytes.byteLength>mediaLimit(kind))throw Error();
  const data=new Uint8Array(bytes);
  const magic=kind==="voice"?[79,103,103,83]:kind==="circle"?[26,69,223,163]:[71,73,70,56];
  if(!magic.every((n,i)=>data[i]===n))throw Error();
}

export function clock(value:number){
  const n=Number.isFinite(value)?Math.max(0,Math.floor(value)):0;
  return Math.floor(n/60)+":"+String(n%60).padStart(2,"0");
}
