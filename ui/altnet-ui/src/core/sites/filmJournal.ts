import {boundedText,requireValue} from "../identity/accountCrypto";
import type {VideoRow} from "../communities/videoCatalogue";
import type {Comment} from "../communities/discussion";
import {parseSiteRoot} from "./siteCid";

// Сохраняем только ссылку на конкретный выпуск, без токенов, маршрутов и обложек.
export type FilmRef={source:string;cid:string;title:string};
export type Collection={name:string;items:FilmRef[]};
export type Opinion={stars:number;text:string;spoiler:boolean};
export type Favourite={source:string;name:string;seen:number[]};
export type Journal={collections?:Collection[];reviews?:(Opinion&FilmRef)[];shows?:Favourite[]};
export type JournalChange=
 |{op:"collection";name:string;first?:FilmRef;rename?:string;remove?:boolean}
 |{op:"collect";name:string;film:FilmRef;add:boolean}
 |{op:"opinion";film:FilmRef;value:Opinion|null}
 |{op:"favourite";show:Favourite;on:boolean}
 |{op:"ackEpisodes";shows:Favourite[]};
const fold=(s:string)=>s.normalize("NFC").toLocaleLowerCase("ru");
const author=(s:string)=>requireValue(typeof s==="string"&&/^[a-f0-9]{64}$/.test(s));
export const showKey=({source,name}:Pick<Favourite,"source"|"name">)=>source+":"+fold(name);
export function filmRef(row:VideoRow):FilmRef{
  return {source:row.source,cid:row.clip.cid,title:row.label.slice(0,128).replace(/[\uD800-\uDBFF]$/,"").trim()};
}
function ref({source,cid,title}:FilmRef){
  author(source);
  boundedText(title,128,"Название фильма");
  requireValue(typeof cid==="string"&&parseSiteRoot(cid).toString()===cid);
  return {source,cid,title};
}
export function opinion({stars,text,spoiler}:Opinion){
  requireValue(Number.isInteger(stars)&&stars>=1&&stars<=5&&typeof text==="string"&&typeof spoiler==="boolean");
  if(text)boundedText(text,440,"Рецензия");
  return {stars,text,spoiler:!!text&&spoiler};
}
function favourite({source,name,seen}:Favourite){
  author(source);
  boundedText(name,32,"Сериал");
  requireValue(Array.isArray(seen)&&seen.length<=2000&&seen.every(n=>Number.isInteger(n)&&n>=1001&&n<100000&&n%1000!==0)&&
    new Set(seen).size===seen.length);
  return {source,name,seen:[...seen]};
}
export function readJournal({collections=[],reviews=[],shows=[]}:Journal):Journal{
  requireValue(Array.isArray(collections)&&collections.length<=48&&Array.isArray(reviews)&&reviews.length<=320&&Array.isArray(shows)&&shows.length<=64);
  const out:Journal={};
  if(collections.length){
    let size=0;
    out.collections=collections.map(({name,items})=>{
      boundedText(name,48,"Название коллекции");
      requireValue(Array.isArray(items)&&(size+=items.length)<=600&&new Set(items.map(f=>f.cid)).size===items.length);
      return {name,items:items.map(ref)};
    });
    requireValue(new Set(collections.map(c=>fold(c.name))).size===collections.length);
  }
  if(reviews.length){
    out.reviews=reviews.map(r=>({...ref(r),...opinion(r)}));
    requireValue(new Set(reviews.map(r=>r.cid)).size===reviews.length);
  }
  if(shows.length){
    out.shows=shows.map(favourite);
    requireValue(new Set(shows.map(showKey)).size===shows.length);
  }
  return out;
}
export function editJournal({collections=[],reviews=[],shows=[]}:Journal,a:JournalChange):Journal{
  switch(a.op){
    case "collection":{
      const list=collections.find(c=>c.name===a.name);
      if(a.remove||a.rename!==undefined){
        requireValue(list);
        collections=a.remove?collections.filter(c=>c!==list):collections.map(c=>c===list?{...c,name:a.rename!}:c);
      }else collections=[{name:a.name,items:a.first?[ref(a.first)]:[]},...collections];
      break;
    }
    case "collect":{
      const list=collections.find(c=>c.name===a.name);
      requireValue(list&&typeof a.add==="boolean");
      const items=list.items.filter(f=>f.cid!==a.film.cid);
      if(a.add)items.unshift(ref(a.film));
      collections=collections.map(c=>c===list?{...c,items}:c);
      break;
    }
    case "opinion":
      reviews=reviews.filter(r=>r.cid!==a.film.cid);
      if(a.value)reviews.unshift({...ref(a.film),...opinion(a.value)});
      break;
    case "favourite":{
      const key=showKey(a.show);
      requireValue(typeof a.on==="boolean");
      if(!a.on)shows=shows.filter(s=>showKey(s)!==key);
      else if(!shows.some(s=>showKey(s)===key))shows=[favourite(a.show),...shows];
      break;
    }
    case "ackEpisodes":{
      const updates=new Map(a.shows.map(s=>[showKey(s),favourite(s)]));
      shows=shows.map(s=>{
        const update=updates.get(showKey(s));
        return update?{...s,seen:[...new Set([...s.seen,...update.seen])]}:s;
      });
      break;
    }
  }
  return {collections,reviews,shows};
}

// Номер серии привязан к ключу издателя. Переподпись и смена обложки не дают новое уведомление.
export function episodeOf(r:VideoRow){
  const ep=r.episode;
  return ep?{source:r.source,name:ep.name,seen:[ep.season*1000+ep.number]}:undefined;
}
export function releasedShows(rows:VideoRow[],now:number){
  const byShow=new Map<string,Map<number,VideoRow>>();
  for(const row of rows){
    const show=episodeOf(row);
    if(!show||(row.edition?.video.premiere??row.edition?.issued??0)>now)continue;
    const key=showKey(show);
    let list=byShow.get(key);
    if(!list)byShow.set(key,list=new Map());
    const num=show.seen[0],prior=list.get(num);
    if(!prior||(prior.edition?.issued??0)<(row.edition?.issued??0))list.set(num,row);
  }
  return byShow;
}
export function episodeAlerts(rows:VideoRow[],shows:Favourite[]=[],now=Date.now()){
  const available=releasedShows(rows,now);
  return shows.flatMap(show=>{
    const seen=new Set(show.seen);
    return [...(available.get(showKey(show))??[])].filter(([n])=>!seen.has(n)).map(([,row])=>row);
  }).sort((a,b)=>(b.edition?.video.premiere??b.edition?.issued??0)-(a.edition?.video.premiere??a.edition?.issued??0));
}
export function receipt(rows:VideoRow[]):Favourite[]{
  const updates=new Map<string,Favourite>();
  for(const r of rows){
    const ep=episodeOf(r);
    if(!ep)continue;
    const key=showKey(ep),prior=updates.get(key);
    if(!prior)updates.set(key,ep);
    else if(!prior.seen.includes(ep.seen[0]))prior.seen.push(ep.seen[0]);
  }
  return [...updates.values()];
}

// Текстовое представление совместимо с обычными подписанными комментариями.
export function reviewText(value:Opinion){
  const {stars,spoiler,text}=opinion(value);
  return "★ "+stars+"/5 · AltNet"+(spoiler?" [спойлер]":"")+(text?" · "+text:"");
}
export function parseReview(c:Comment){
  if(c.reply)return;
  const m=/^★ ([1-5])\/5 · AltNet( \[спойлер\])?(?: · (.+))?$/u.exec(c.text);
  if(!m)return;
  const value={stars:Number(m[1]),text:m[3]??"",spoiler:!!m[2]};
  try{if(reviewText(value)===c.text)return value;}catch{return;}
}
export function audience(comments:Comment[],cid:string){
  const latest=new Map<string,Comment&Opinion>();
  for(const c of comments){
    if(c.cid!==cid)continue;
    const rating=parseReview(c),prior=latest.get(c.author);
    if(rating&&(!prior||prior.issued<c.issued||prior.issued===c.issued&&prior.key<c.key))
      latest.set(c.author,{...c,...rating});
  }
  const entries=[...latest.values()].sort((a,b)=>b.issued-a.issued);
  return {entries,average:entries.length?entries.reduce((sum,c)=>sum+c.stars,0)/entries.length:0};
}
