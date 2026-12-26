import {boundedText,requireValue} from "../identity/accountCrypto";
import type {Content} from "./rooms";
import {parseSiteRoot} from "../sites/siteCid";
import type {FilmRef} from "../sites/filmJournal";

// Ordinary channel posts. The board controls identity, order, access and moderation.
// A reference is never itself a playable URL or a trusted catalogue entry.
const heading="🎬 Подборка · ";
export function jointTitle(name:string){
  boundedText(name,48,"Название подборки");
  return heading+name;
}
export function jointEntry(id:number,film:FilmRef){
  requireValue(Number.isSafeInteger(id)&&id>0&&/^[0-9a-f]{64}$/.test(film.source)&&parseSiteRoot(film.cid).toString()===film.cid);
  boundedText(film.title,128,"Название фильма");
  return "🎞 №"+id+" · "+film.title+" · "+film.source+":"+film.cid;
}
type Entry={id:number;author:string;film:FilmRef};
type Joint={id:number;author:string;name:string;items:Entry[]};
export function jointFilms(posts:Content["posts"],channel:number){
  const lists=new Map<number,Joint>();
  for(const p of posts.filter(p=>p.channel===channel&&!p.topic).sort((a,b)=>a.id-b.id)){
    try{
      if(p.text.startsWith(heading)){
        const name=p.text.slice(heading.length);
        if(p.text===jointTitle(name))lists.set(p.id,{id:p.id,name,author:p.author,items:[]});
        continue;
      }
      const m=/^🎞 №([1-9]\d*) · (.+) · ([0-9a-f]{64}):([a-z0-9]+)$/u.exec(p.text);
      if(!m)continue;
      const list=lists.get(Number(m[1]));
      if(!list)continue;
      const film={title:m[2],source:m[3],cid:m[4]};
      if(p.text===jointEntry(list.id,film)&&!list.items.some(i=>i.film.cid===film.cid&&i.film.source===film.source))
        list.items.push({id:p.id,author:p.author,film});
    }catch{continue;}
  }
  return [...lists.values()].reverse();
}
