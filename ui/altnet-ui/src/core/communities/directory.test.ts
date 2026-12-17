import {describe,expect,it} from "vitest";
import type {ProfileView} from "../identity/accountService";
import {announcement,readAnnouncement,directory,matchesCommunity,readMemberships,newTag,type Announcement} from "./directory";
import {channelClips,emptyShelf,recommendations,videoSelection} from "../sites/movieShelf";

const source:Announcement={tag:"c123456789012345",movie:true,topic:"m",name:"Северное сияние",
  cid:"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq"};
function person(key:string,items=[announcement(source)]):ProfileView{
  return {id:key.repeat(64),fingerprint:key.repeat(64),revision:2,devices:[],deviceId:"",primary:true,contacts:[],
    callsign:"Сигнал",displayName:"Север",showcase:{glyph:"comet",palette:"frost",bio:"",items}};
}
describe("Сообщества по проверенным карточкам",()=>{
  it("оставляет ссылку на настоящее видео и показывает название в плеере",()=>{
    expect(readAnnouncement(announcement(source))).toEqual(source);
    expect(channelClips(person("a"))[0]).toMatchObject({title:source.name,tag:source.tag,cid:source.cid});
    expect(channelClips(person("a",[announcement({...source,movie:false})]))).toEqual([]);
    const untrusted=videoSelection({cid:source.cid,title:"◈1m Тест"},source.tag);
    expect(readAnnouncement(untrusted)).toBeUndefined();
    expect(newTag()).toMatch(/^c[0-9a-f]{15}$/);
  });
  it("не принимает произвольные метки, неизвестные версии и внешние адреса",()=>{
    const item=announcement(source);
    for(const title of [item.title.replace("◈1","◈2"),item.title.replace("◈1m","◈1x"),"▶ #altdev Ролик",item.title+"\u202e"]){
      expect(readAnnouncement({...item,title})).toBeUndefined();
    }
    expect(readAnnouncement({...item,cid:"https://example.invalid"})).toBeUndefined();
    expect(()=>announcement({...source,name:"я".repeat(36)})).toThrow();
    expect(()=>announcement({...source,tag:"altdev"})).toThrow();
  });
  it("скопированный сервер не наследует подписку и права",()=>{
    const me=person("a",[]),b=person("b"),c=person("c");
    me.contacts=[b,c];
    expect(recommendations(me,emptyShelf(),[],{tag:source.tag,host:c.id})[0].channel?.id).toBe(c.id);
    const id=b.id+":"+source.tag;
    const rows=directory(me,[id],[]);
    expect(rows.map(c=>[c.mine,c.joined])).toEqual([[false,true],[false,false]]);
    expect(matchesCommunity(rows[0],"СИГНАЛ")).toBe(true);
    expect(matchesCommunity(rows[0],"музыка")).toBe(true);
    expect(directory(me,[id],[{kind:"person",id:b.id,mark:"blocked",label:""}]).map(x=>x.joined)).toEqual([false]);
    expect(directory(me,[id],[{kind:"content",id:source.cid,mark:"blocked",label:""}])).toEqual([]);
    expect(directory(me,[id],[{kind:"person",id:b.id,mark:"caution",label:""}])[0].caution).toBe(true);
    me.contacts=[c];
    expect(directory(me,[id],[]).some(c=>c.joined)).toBe(false);
  });
  it("отбрасывает конфликт у владельца и испорченное хранилище",()=>{
    const me=person("a",[announcement(source),announcement(source)]);
    expect(directory(me,[],[])).toEqual([]);
    const id=me.id+":"+source.tag;
    for(const bad of [{},[id,id],[id.slice(1)],[source.tag],[true]])expect(()=>readMemberships(bad)).toThrow();
  });
});
