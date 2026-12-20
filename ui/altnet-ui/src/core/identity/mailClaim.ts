import {fields,readUnverified,requireValue,sign,verify,type SecretKey} from "./accountCrypto";
import {showcase,type Showcase} from "./profileShowcase";
import type {Profile} from "./accountRoster";

const TYPE="altnet-profile-mail-v1+jws";
export const MAIL_PREFIX="mail-v1.";
type Binding={head:string;profile:Profile;owner:string};

export function validMailName(name:unknown):name is string {
  return typeof name==="string" && /^[a-z][a-z0-9_-]{2,31}$/.test(name);
}

// The name travels only on a full card. A bare roster cannot assert an alias.
export async function signMailClaim(binding:Binding,mailName:string,view:Showcase|undefined,writer:SecretKey){
  requireValue(validMailName(mailName),"Проверьте короткое имя почты.");
  return MAIL_PREFIX+await sign(TYPE,{...binding,mailName,view:view?showcase(view):null},writer);
}
export async function verifyMailClaim(token:string,binding:Binding,writer:string){
  requireValue(token.startsWith(MAIL_PREFIX)&&token.length<=9216);
  const signed=token.slice(MAIL_PREFIX.length);
  readUnverified(signed);
  const value=await verify(TYPE,signed,writer);
  fields(value,["head","profile","owner","mailName","view"]);
  requireValue(value.head===binding.head && value.profile===binding.profile &&
    value.owner===binding.owner && validMailName(value.mailName),"Имя почты не соответствует карточке.");
  return {mailName:value.mailName,view:value.view===null?undefined:showcase(value.view)};
}
