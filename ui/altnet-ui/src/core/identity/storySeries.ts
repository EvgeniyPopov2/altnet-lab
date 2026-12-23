import {fields,requireValue} from "./accountCrypto";
import {catalog} from "./stickerCatalog";
import {validId} from "../mail/letter";

export type Picture={id:string;kind:"png"|"circle"};
export type Song={id:string;kind:"voice"};
export type Asset=Picture|Song;
export type Design={text:string;theme:number;seconds:number;sticker:string;x:number;y:number;tx:number;ty:number;size:number;scale:number};
export type Reel<T=Picture,A=Song>={slides:(Design&{asset?:T})[];track?:A;melody:number;volume:number};
export type Draft=Reel<File,File>;
export const blankSlide=():Design=>({text:"",theme:0,seconds:6,sticker:"",x:50,y:35,tx:50,ty:72,size:8,scale:49});
export const themes=["Север","Орбита","Рассвет","Глубина","Графит"];
export const melodies=["Без музыки","Полярный свет","После дождя","На орбите"];
const within=(n:number,min:number,max:number)=>Number.isInteger(n)&&n>=min&&n<=max;
export type Cover={title:string;theme:number;icon:number};
export function checkCover(cover:Cover){
  fields(cover,["title","theme","icon"]);
  requireValue(typeof cover.title==="string"&&cover.title.length<=30&&
    !/[\p{Cc}\u202a-\u202e\u2066-\u2069]/u.test(cover.title)&&
    within(cover.theme,0,themes.length-1)&&within(cover.icon,0,7));
}
export function checkDesign(s:Design){
  requireValue(typeof s.text==="string"&&s.text.length<=500&&!/[\p{Cc}\u202a-\u202e\u2066-\u2069]/u.test(s.text)&&
    typeof s.sticker==="string"&&(!s.sticker||Object.hasOwn(catalog,s.sticker))&&within(s.theme,0,themes.length-1)&&
    within(s.seconds,2,60)&&within(s.size,5,14)&&within(s.scale,12,65)&&[s.x,s.y,s.tx,s.ty].every(n=>within(n,0,100)));
}
export function checkSeries(s:Reel){
  fields(s,["slides","melody","volume",...("track" in s?["track"]:[])]);
  requireValue(Array.isArray(s.slides)&&s.slides.length>=1&&s.slides.length<=8&&within(s.volume,0,100)&&within(s.melody,0,3));
  const ids=new Set<string>();
  function asset(v:Asset,audio:boolean){
    fields(v,["id","kind"]);
    requireValue(validId(v.id)&&!ids.has(v.id)&&(audio?v.kind==="voice":v.kind==="png"||v.kind==="circle"));
    ids.add(v.id);
  }
  if("track" in s){requireValue(s.melody===0);asset(s.track!,true);}
  for(const row of s.slides){
    fields(row,[...Object.keys(blankSlide()),...("asset" in row?["asset"]:[])]);
    checkDesign(row);
    if("asset" in row)asset(row.asset!,false);
    requireValue(!!(row.text.trim()||row.asset||row.sticker));
  }
}
export function assets(m?:{asset?:Picture;series?:Reel}):Asset[]{
  if(m?.asset)return [m.asset];
  if(!m?.series)return [];
  return [...m.series.slides.flatMap(s=>s.asset?[s.asset]:[]),...(m.series.track?[m.series.track]:[])];
}
