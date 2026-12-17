import type {ContactPreview, ProfileView} from "../identity/accountService";
import {boundedText} from "../identity/accountCrypto";
import type {Selection} from "../identity/profileShowcase";
import type {ReputationEntry} from "../identity/reputation";
import {parseSiteRoot} from "../sites/siteCid";

// Коды входят в подписанные названия. Не переиспользовать при смене перевода.
export const topics = {
  g:"Игры", m:"Музыка", e:"Развлечения", t:"Технологии", l:"Образование", a:"Искусство", o:"Другое",
};
export type Topic = keyof typeof topics;
export type Announcement = {tag:string; topic:Topic; name:string; movie:boolean; cid:string};
export type Community = Announcement & {
  id:string; person:ContactPreview; mine:boolean; joined:boolean; caution:boolean; trusted:boolean;
};
export type Membership = {id:string; join:boolean};

export function newTag(){
  return "c"+Array.from(crypto.getRandomValues(new Uint8Array(8)),n=>n.toString(16).padStart(2,"0")).join("").slice(0,15);
}

export function announcement({tag,topic,name,movie,cid}:Announcement):Selection {
  if(!/^c[a-f0-9]{15}$/.test(tag) || !Object.hasOwn(topics,topic))throw Error("Некорректная метка сообщества.");
  boundedText(name,35,"Название сообщества");
  return {title:(movie?"▶ ":"")+"#"+tag+" ◈1"+topic+" "+name,cid:parseSiteRoot(cid).toString()};
}

export function readAnnouncement(item:Selection):Announcement|undefined {
  const match=/^(▶ )?#(c[a-f0-9]{15}) ◈1([a-z]) (.+)$/u.exec(item.title);
  if(!match)return;
  const row={movie:!!match[1],tag:match[2],topic:match[3] as Topic,name:match[4],cid:item.cid};
  try {if(announcement(row).title===item.title)return row;} catch { /* Обычный материал. */ }
}

export function readMemberships(value:unknown):string[] {
  if(!Array.isArray(value)||value.length>768||new Set(value).size!==value.length||
    value.some(id=>typeof id!=="string"||!/^[a-f0-9]{64}:c[a-f0-9]{15}$/.test(id)))throw Error("Проверьте список серверов.");
  return [...value];
}

// Вход только из снимка проверенных карточек текущего профиля. Публичная
// метка сама по себе не даёт прав, даже при полном совпадении имён и CID.
export function directory(owner:ProfileView, members:string[], marks:ReputationEntry[]):Community[]{
  const ratings=new Map(marks.map(m=>[m.id,m.mark]));
  const joined=new Set(members);
  return [owner,...owner.contacts].flatMap(person=>{
    const author=ratings.get(person.id);
    if(author==="blocked")return [];
    const items=(person.showcase?.items??[]).map(readAnnouncement).filter(a=>a!==undefined);
    return items.flatMap(row=>{
      const content=ratings.get(row.cid);
      if(content==="blocked"||items.filter(a=>a.tag===row.tag).length!==1)return [];
      const mine=person.id===owner.id, id=person.id+":"+row.tag;
      const caution=author==="caution"||content==="caution";
      return [{...row,id,person,mine,joined:mine||joined.has(id),caution,
        trusted:!caution&&(author==="trusted"||content==="trusted")}];
    });
  });
}

export function matchesCommunity(row:Community,term:string){
  return [row.name,topics[row.topic],row.person.callsign,row.person.displayName,"#"+row.tag,row.cid,row.person.id]
    .some(word=>word.toLocaleLowerCase("ru").includes(term.trim().toLocaleLowerCase("ru")));
}
