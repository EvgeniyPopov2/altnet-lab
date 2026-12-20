import {validMailName} from "../identity/mailClaim";
import type {Profile} from "../identity/accountService";
import {MAIL_LIMIT,kinds} from "../identity/attachmentCrypto";
import {prepareAttachment,requireCleanAttachment} from "../security/cdr";
import {workspaceRecords} from "../nativeWorkspaceRecords";

export const MAIL_FILES=4, MAIL_BYTES=10*1024*1024;
type Kind="png"|"pdf"|"txt"|"zip";
export type Routing={from:string;to:string;reply:string;auto:boolean};
export type Letter={via?:Routing;subject:string;text:string;files:{kind:Kind;size:number}[]};
export type Draft={boundId?:string;from?:string;reply?:string;address:string;device:string;subject:string;text:string};
const supported:Kind[]=["png","pdf","txt","zip"];
const encoder=new TextEncoder();
const decoder=new TextDecoder("utf-8",{fatal:true});
export const validId=(s:unknown):s is string=>typeof s==="string"&&/^[a-f0-9]{64}$/.test(s);
export const validBox=(s:unknown):s is string=>typeof s==="string"&&/^[a-z][a-z0-9_-]{0,23}$/.test(s);
export function address(profile:Profile,id:string,box=""){
  if(!validId(id)||(profile!=="anon"&&profile!=="fast"))throw Error("Некорректный адрес профиля.");
  if(box!==""&&!validBox(box))throw Error("Некорректное имя ящика.");
  return (box?box+"+":"")+id+"@mail.alt";
}
function normalize(value:string){
  if(typeof value!=="string"||value.length>120||/[^\x20-\x7e]/.test(value))throw Error("Используйте латинские буквы в адресе.");
  return value.trim().toLowerCase();
}
export function shortAddress(name:string,box=""){
  if(!validMailName(name)||(box!==""&&!validBox(box)))throw Error("Проверьте короткое имя почты.");
  return (box?box+"+":"")+name+"@mail.alt";
}
export function shortDestination(value:string){
  const email=normalize(value);
  const match=/^(?:([a-z][a-z0-9_-]{0,23})\+)?([a-z][a-z0-9_-]{2,31})@mail\.alt$/.exec(email);
  return match?{name:match[2],box:match[1]??""}:undefined;
}
export function destination(profile:Profile,value:string){
  const email=normalize(value);
  const [box,id]=email.includes("+")?[email.split("+")[0],email.split("+")[1].slice(0,64)]:["",email.slice(0,64)];
  if(!validId(id)||(address(profile,id,box)!==email&&email!==id+"@"+profile+".alt"))
    throw Error("Выберите контакт текущего профиля. Обычная почта не подключена.");
  return {id,box};
}
export function recipient(profile:Profile,value:string){
  return destination(profile,value).id;
}
function requireLetter(ok:unknown):asserts ok {
  if(!ok)throw Error("Письмо повреждено или имеет неизвестный формат.");
}
function strings(subject:unknown,text:unknown){
  if(typeof subject!=="string"||!subject.trim()||subject.length>160||/[\p{Cc}\p{Cf}\p{Zl}\p{Zp}]/u.test(subject))
    throw Error("Укажите тему до 160 знаков без управляющих символов.");
  if(typeof text!=="string"||text.length>24000||/[\p{Cc}\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/u.test(text.replace(/[\n\t]/g,"")))
    throw Error("Проверьте текст письма. Максимум 24 000 знаков.");
}
export function checkLetter(l:Letter){
  strings(l.subject,l.text);
  const v=l.via;
  if(v!==undefined)requireLetter(v&&Object.keys(v).length===4&&typeof v.auto==="boolean"&&
    (v.from===""||validBox(v.from))&&(v.to===""||validBox(v.to))&&(v.reply===""||validId(v.reply)));
  requireLetter(Array.isArray(l.files)&&l.files.length<=MAIL_FILES&&l.files.every(f=>f&&
    Object.keys(f).length===2&&supported.includes(f.kind)&&Number.isSafeInteger(f.size)&&f.size>0));
  const size=l.files.reduce((n,f)=>n+f.size,0);
  requireLetter(size<=MAIL_BYTES&&(size>0||l.text.trim()));
  return size;
}

// Весь конверт подписан и зашифрован как единое целое. Имена, пути и даты файлов не отправляются.
export async function packLetter(subject:string,text:string,files:File[],check:()=>void,via?:Routing){
  subject=subject.trim();
  text=text.replace(/\r\n?/g,"\n");
  strings(subject,text);
  if(!text.trim()&&!files.length)throw Error("Напишите текст или добавьте вложение.");
  if(files.length>MAIL_FILES||files.reduce((sum,file)=>sum+file.size,0)>MAIL_BYTES)
    throw Error("До четырёх вложений, вместе до 10 МиБ.");
  const clean:File[]=[];
  const letter:Letter={subject,text,files:[]};
  // Новые поля находятся только внутри шифрованного конверта.
  if(via&&(via.from||via.to||via.reply||via.auto))letter.via=via;
  for(const file of files){
    check();
    const result=(await prepareAttachment(file)).file;
    check();
    requireCleanAttachment(result);
    const kind=supported.find(k=>kinds[k]===result.type);
    if(!kind)throw Error("Недопустимый формат вложения.");
    clean.push(result);
    letter.files.push({kind,size:result.size});
    checkLetter(letter);
  }
  const header=encoder.encode(JSON.stringify({v:letter.via?2:1,...letter}));
  if(header.length>65532)throw Error("Сократите текст письма до 63 КиБ.");
  const data=new Uint8Array(4+header.length+checkLetter(letter));
  try{
    new DataView(data.buffer).setUint32(0,header.length);
    data.set(header,4);
    let offset=4+header.length;
    for(const file of clean){
      const bytes=new Uint8Array(await file.arrayBuffer());
      try{check();requireCleanAttachment(file);data.set(bytes,offset);offset+=bytes.length;}
      finally{bytes.fill(0);}
    }
    check();
    return {data,letter};
  }catch(e){data.fill(0);throw e;}
  finally{header.fill(0);}
}

// В архив попадают только текст и описание. Для выдачи каждого файла нужна новая локальная проверка.
export async function unpackLetter(data:Uint8Array<ArrayBuffer>,check:()=>void,index?:number){
  check();
  requireLetter(data.length>=5&&data.length<=MAIL_LIMIT);
  const end=4+new DataView(data.buffer,data.byteOffset).getUint32(0);
  requireLetter(end<=65536&&end<=data.length);
  const value=JSON.parse(decoder.decode(data.subarray(4,end)));
  requireLetter((value?.v===1&&Object.keys(value).length===4)||
    (value?.v===2&&!!value.via&&Object.keys(value).length===5));
  const letter:Letter={subject:value.subject,text:value.text,files:value.files};
  if(value.v===2)letter.via=value.via;
  requireLetter(end+checkLetter(letter)===data.length);
  if(index===undefined)return {letter};
  requireLetter(Number.isSafeInteger(index)&&index>=0&&index<letter.files.length);
  const start=end+letter.files.slice(0,index).reduce((s,f)=>s+f.size,0);
  const {kind,size}=letter.files[index];
  const api=workspaceRecords();
  if(!api?.linuxSites)throw Error("Недоступна локальная проверка.");
  const bytes=data.slice(start,start+size);
  try{
    const [safe]=await api.batch("document-cdr",[{op:"sanitize",key:kind,value:bytes.buffer}]);
    check();
    if(!(safe instanceof ArrayBuffer)||!safe.byteLength||safe.byteLength>MAIL_BYTES)
      throw Error("Не удалось подтвердить безопасность вложения. Файл не выдан.");
    return {letter,file:new File([safe],"altnet-"+(index+1)+"."+kind,{type:kinds[kind],lastModified:0})};
  }finally{if(bytes.byteLength)bytes.fill(0);}
}
