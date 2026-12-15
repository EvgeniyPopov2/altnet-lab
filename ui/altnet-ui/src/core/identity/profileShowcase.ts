import {boundedText,fields,readUnverified,requireValue,sign,verify,type SecretKey} from "./accountCrypto";
import {reputationId} from "./reputation";
import type {CallSign} from "../../design/callSigns";
import {glyphLabels,colorLabels} from "../../design/signLabels";

export const glyphs=Object.freeze(Object.keys(glyphLabels) as CallSign["glyph"][]);
export const colors=Object.freeze(Object.keys(colorLabels) as CallSign["palette"][]);
export type Selection={cid:string;title:string};
export type Showcase=CallSign & {bio:string;items:Selection[]};
export const SHOWCASE_PREFIX="showcase-v1.";
const TYPE="altnet-profile-showcase-v1+jws";
export function defaultSign(id:string):CallSign {
  return {glyph:glyphs[parseInt(id.slice(0,4),16)%glyphs.length]??glyphs[0],
    palette:colors[parseInt(id.slice(4,8),16)%colors.length]??colors[0]};
}

// Открытая часть не содержит ссылок на внешние ресурсы, кода или личных отметок.
export function showcase(value:unknown):Showcase {
  fields(value,["glyph","palette","bio","items"]);
  const glyph=glyphs.find(k=>k===value.glyph),palette=colors.find(k=>k===value.palette);
  requireValue(glyph && palette && typeof value.bio==="string" && Array.isArray(value.items) && value.items.length<=3);
  if(value.bio)boundedText(value.bio,140,"О себе");
  const items=value.items.map(item=>{
    fields(item,["title","cid"]);
    boundedText(item.title,60,"Название материала");
    requireValue(typeof item.cid==="string" && reputationId("content",item.cid)===item.cid,"Проверьте CID материала.");
    return {title:item.title,cid:item.cid};
  });
  requireValue(new Set(items.map(item=>item.cid)).size===items.length,"В подборке уже есть этот материал.");
  return {glyph,palette,bio:value.bio,items};
}
export function parseShowcase(text:string):Showcase|null {
  requireValue(typeof text==="string" && text.length<=4096);
  if(text==="null")return null;
  const parsed=showcase(JSON.parse(text));
  requireValue(JSON.stringify(parsed)===text);
  return parsed;
}

// Подпись привязана к последней подписанной версии карточки, включая профиль и корень.
// При следующей правке старое описание не копируется в цепочку устройств.
export async function signShowcase(value:Showcase,head:string,writer:SecretKey) {
  return SHOWCASE_PREFIX+await sign(TYPE,{head,view:showcase(value)},writer);
}
export async function verifyShowcase(token:string,head:string,writer:string) {
  requireValue(token.startsWith(SHOWCASE_PREFIX) && token.length<=8192);
  const signed=token.slice(SHOWCASE_PREFIX.length);
  readUnverified(signed);
  const claims=await verify(TYPE,signed,writer);
  fields(claims,["head","view"]);
  requireValue(claims.head===head,"Оформление относится к другой версии карточки.");
  return showcase(claims.view);
}
