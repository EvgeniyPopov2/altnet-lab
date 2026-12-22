import raw from "emojibase-data/ru/data.json";

export type EmojiPrefs={tone:number;stars:string[];recent:string[]};
export const initialEmoji=():EmojiPrefs=>({tone:0,stars:[],recent:[]});
export const categories=["Эмоции","Люди","","Природа","Еда","Места","Игры","Предметы","Знаки","Флаги","Новые"];
const normalize=(text:string)=>text.trim().toLowerCase().replace(/ё/g,"е");
export const icons=raw.filter(x=>x.group!==undefined&&categories[x.group]).map(x=>({
  icon:x.emoji,name:x.label,group:x.version>14?10:x.group,words:normalize([x.label,...(x.tags??[]),x.emoji].join(" ")),
  tones:x.skins?.map(s=>s.emoji)??[]
}));
const index=new Map(icons.map(x=>[x.icon,x]));
export function findEmoji(group:number,query:string,prefs:EmojiPrefs){
  const words=normalize(query).split(/\s+/).filter(Boolean);
  if(words.length){
    const text=words.join(" ");
    const score=(item:typeof icons[number])=>item.icon===text||normalize(item.name)===text?0:normalize(item.name).startsWith(text)?1:2;
    return icons.filter(x=>words.every(w=>x.words.includes(w)||x.tones.includes(w))).sort((a,b)=>score(a)-score(b));
  }
  if(group>=0)return icons.filter(x=>x.group===group);
  return (group===-1?prefs.stars:prefs.recent).flatMap(id=>index.get(id)??[]);
}
export function changeEmoji(prefs:EmojiPrefs,event:{tone:number}|{star:string}|{recent:string}|{clear:true}){
  if("tone" in event&&Number.isInteger(event.tone)&&event.tone>=0&&event.tone<=5)return {...prefs,tone:event.tone};
  if("clear" in event)return {...prefs,recent:[]};
  const move=(id:string,list:string[])=>[id,...list.filter(x=>x!==id)];
  if("recent" in event&&index.has(event.recent))return {...prefs,recent:move(event.recent,prefs.recent).slice(0,40)};
  if("star" in event&&index.has(event.star)){
    const stars=prefs.stars.includes(event.star)?prefs.stars.filter(x=>x!==event.star):move(event.star,prefs.stars);
    if(stars.length<=100)return {...prefs,stars};
  }
  throw Error("Проверьте выбор. В избранном до 100 эмодзи.");
}
