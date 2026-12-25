import {album,type Album} from "./album";
import {base64url} from "multiformats/bases/base64";
import {boundedText,bytes,fields,fromBytes,requireValue} from "../identity/accountCrypto";
import type {Selection} from "../identity/profileShowcase";
import type {Clip,Playlist} from "../sites/movieShelf";
import {parseSiteRoot} from "../sites/siteCid";

export const genres={
  rock:"Рок",pop:"Поп",electro:"Электроника",rap:"Рэп",jazz:"Джаз",classic:"Классика",
  metal:"Метал",ambient:"Эмбиент",indie:"Инди",folk:"Фолк",blues:"Блюз",lofi:"Лоуфай",
  house:"Хаус",techno:"Техно",soundtrack:"Саундтреки",podcast:"Подкасты"
};
export const videoGenres={comedy:"Комедия",drama:"Драма",science:"Наука",games:"Игры",travel:"Путешествия",
  sport:"Спорт",documentary:"Документальное",animation:"Анимация",music:"Музыка",fantasy:"Фантастика"};
export type WaveList=Album & {name:string;genre:string;tracks:[string,string][]};
export function checkedGenre(raw:string){
  return typeof raw==="string"&&(raw===""||Object.hasOwn(genres,raw));
}
function text(value:unknown,limit:number):string{
  boundedText(value,limit,"Название");
  requireValue(!/(?:https?|file|javascript|data):|\.onion\b|◈1|[\uD800-\uDFFF]/iu.test(value));
  return value;
}
// Only the reviewed snapshot travels. Never serialize a shelf, a QueueClip or a profile.
export function readWave(value:unknown,limit=12):WaveList{
  requireValue(value!==null&&typeof value==="object");
  fields(value,["name","genre","tracks",...["mood","cover"].filter(k=>Object.hasOwn(value,k))]);
  requireValue(typeof value.genre==="string"&&checkedGenre(value.genre)&&Array.isArray(value.tracks)&&
    value.tracks.length>0&&value.tracks.length<=limit);
  const tracks=value.tracks.map((entry):[string,string]=>{
    requireValue(Array.isArray(entry)&&entry.length===2);
    return [parseSiteRoot(entry[0]).toString(),text(entry[1],limit===12?60:120)];
  });
  requireValue(new Set(tracks.map(([cid])=>cid)).size===tracks.length);
  return {name:text(value.name,48),genre:value.genre,tracks,...album(value as Album)};
}
export function snapshot(list:Playlist,genre:string,limit=12){
  requireValue(list.items.every(c=>c.kind==="music"));
  return readWave({name:list.name,genre,...album(list),tracks:list.items.map(c=>[c.cid,c.title])},limit);
}
export function waveItems(mix?:WaveList):Selection[]{
  return mix?.tracks.map(([cid,title])=>({cid,title:"▶ ♫ "+(mix.genre?"#"+mix.genre+" ":"")+title}))??[];
}
export function waveTracks(mix:WaveList):Clip[]{
  return mix.tracks.map(([cid,title])=>({cid,title,kind:"music"}));
}
const prefix="altwave:1.";
export function shareWave(list:Playlist){
  return prefix+base64url.encode(bytes(JSON.stringify(snapshot(list,"",40))));
}
export function readShare(link:string):Playlist{
  requireValue(link.startsWith(prefix)&&link.length<=32768);
  const encoded=link.slice(prefix.length),raw=base64url.decode(encoded);
  requireValue(base64url.encode(raw)===encoded);
  const mix=readWave(JSON.parse(fromBytes(raw)),40);
  return {name:mix.name,items:waveTracks(mix),...album(mix)};
}

export function albumCover(cid:string,lists:Playlist[]|undefined,sources:{wave?:WaveList}[]){
  return lists?.find(l=>l.cover&&l.items.some(t=>t.cid===cid))?.cover??
    sources.find(s=>s.wave?.cover&&s.wave.tracks.some(t=>t[0]===cid))?.wave?.cover;
}
