import {base64url,decodeProtectedHeader} from "jose";
import type {Scan} from "./invitationQr";

export type PairingStep="request"|"response";
const prefix={request:"alt-enroll-v2.",response:"alt-approved-v2."};
const block=1024, limit=96;
async function tagOf(text:string) {
  return base64url.encode(new Uint8Array(await crypto.subtle.digest("SHA-256",new TextEncoder().encode(text))));
}

// QR is only a transport for the compact encrypted envelope. Approval and
// fingerprint verification stay in AccountService, outside the scanner.
function check(value:string,step:PairingStep) {
  const token=value.slice(prefix[step].length);
  if(!value.startsWith(prefix[step]) || value.length>block*limit ||
      !/^[\w-]{1,384}\.\.[\w-]{16}\.[\w-]+\.[\w-]{22}$/.test(token))
    throw Error("Нужен зашифрованный документ подключения. Для большой книги используйте файл.");
  const h=decodeProtectedHeader(token);
  if(h.alg!=="dir" || h.enc!=="A256GCM" || h.typ!=="altnet-enrollment-"+step+"-v2+jwe" || Object.keys(h).length!==3)
    throw Error("Неверный тип документа подключения.");
}
export async function deviceQrParts(value:string,step:PairingStep) {
  check(value,step);
  const tag=await tagOf(value),count=Math.ceil(value.length/block);
  return Array.from({length:count},(_,i)=>["ALTNET-DEVICE1",step,tag,i+1,count,value.slice(i*block,(i+1)*block)].join(":"));
}
export async function readDevicePart(text:string,scan:Scan|null,step:PairingStep) {
  const match=/^ALTNET-DEVICE1:(request|response):([\w-]{43}):([1-9]\d?):([1-9]\d?):([\w.-]{1,1024})$/.exec(text);
  if(!match || match[1]!==step)throw Error(step==="request"?"Нужен QR-код запроса нового устройства.":"Нужен QR-код ответа основного устройства.");
  const [, ,tag,part,total,chunk]=match,count=Number(total),index=Number(part);
  if(index>count || count>limit || (index<count && chunk.length!==block))throw Error("Повреждён номер части QR-кода.");
  if(scan && (scan.tag!==tag || scan.count!==count))throw Error("Это часть другого подключения.");
  const chunks=new Map(scan?.chunks);
  if(chunks.has(index) && chunks.get(index)!==chunk)throw Error("Части QR-кода не совпадают.");
  chunks.set(index,chunk);
  if(chunks.size<count)return {scan:{tag,count,chunks},value:null};
  const value=Array.from({length:count},(_,i)=>chunks.get(i+1)).join("");
  if(await tagOf(value)!==tag)throw Error("Набор QR-кодов повреждён.");
  check(value,step);
  return {scan:null,value};
}
