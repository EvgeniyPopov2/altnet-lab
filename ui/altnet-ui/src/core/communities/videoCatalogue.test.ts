import {describe,it,expect} from "vitest";
import {fixture,tag} from "./groupFixture";
import {announcement} from "./directory";
import {emptyShelf,videoSelection,editShelf} from "../sites/movieShelf";
import {episodeName,seriesGroups,seriesTitle,videoCatalogue} from "./videoCatalogue";
import {playable} from "./travel";
import type {PublicSource} from "./catalogue";

const a="bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq";
const b="bafyreidgayitfnn2mz3nyq3euzukpnwffojsol5imbpkjguiprx5ah3eqe";
const first=videoSelection({cid:a,title:seriesTitle("Мы",2,3,"В пути")!},"","travel");
const second=videoSelection({cid:b,title:seriesTitle("Мы",2,120,"На месте")!},"","travel");
async function setup(){
  const {view}=await fixture();
  const me=view(0),[host,other]=me.contacts;
  host.showcase={glyph:"wave",palette:"frost",bio:"Подписанный канал",items:[second,first]};
  other.showcase={glyph:"wave",palette:"frost",bio:"",items:[first]};
  other.displayName=host.displayName;
  return {me,host,other};
}
describe("Видеоканалы профиля",()=>{
  it("оставляет в одном сериале только эпизоды одного автора и сортирует по номеру",async()=>{
    const {me}=await setup();
    const groups=seriesGroups(videoCatalogue(me,emptyShelf(),[],[]).videos);
    expect(groups).toHaveLength(2);
    const rows=groups.find(g=>g.length===2)!;
    expect(rows.map(v=>v.episode!.number)).toEqual([3,120]);
    expect(rows.every(v=>v.genre==="travel"&&v.item.sourceId===rows[0].source)).toBe(true);
  });
  it("отсекает неправильную нумерацию и слишком длинное имя",()=>{
    for(const n of [0,1.1,1000,NaN])expect(seriesTitle("Мы",1,n,"Я")).toBeUndefined();
    expect(seriesTitle("а".repeat(33),1,1,"Я")).toBeUndefined();
    expect(episodeName("Серия · S00E08 · Пример")).toBeUndefined();
    expect(episodeName("Серия · S01E00 · Пример")).toBeUndefined();
    expect(episodeName("Серия · S01E08 · ")).toBeUndefined();
  });
  it("исключает музыку и объявления, не смешивает интересы и подписки",async()=>{
    const {me,host,other}=await setup();
    other.showcase!.items=[announcement({tag,topic:"m",name:"Тёплый берег",movie:true,cid:a}),
      videoSelection({cid:b,title:"Рассвет",kind:"music"})];
    const sub=editShelf(emptyShelf(),{op:"follow",id:host.id,value:true});
    const result=videoCatalogue(me,sub,[],[]);
    expect(result.videos).toHaveLength(2);
    expect(result.videos[0].reason).toMatch(/подпис/i);
    const anonymous=editShelf(sub,{op:"personal",value:false});
    expect(videoCatalogue(me,anonymous,[],[]).videos[0].reason).not.toMatch(/подпис/i);
    expect(anonymous.following).toEqual([host.id]);
  });
  it("исключает скрытые видео, повторно проверяет следующий эпизод при отзыве устройства",async()=>{
    const {me,host}=await setup();
    const shelf=editShelf(emptyShelf(),{op:"hide",id:a});
    const {videos}=videoCatalogue(me,shelf,[],[]);
    expect(videos.map(c=>c.clip.cid)).toEqual([b]);
    expect(playable(videos[0].item,me,[],shelf)).toBe(true);
    host.devices.forEach(d=>d.revoked=true);
    expect(playable(videos[0].item,me,[],shelf)).toBe(false);
    expect(videoCatalogue(me,shelf,[],[]).videos).toHaveLength(0);
  });
  it("не показывает просроченные выпуски и записи заблокированных источников",async()=>{
    const {me,host}=await setup();
    const ad={id:"f".repeat(64),items:[second],alias:"Облака",issued:Date.now()-3*86400000} as PublicSource;
    const shelf=emptyShelf();
    expect(videoCatalogue(me,shelf,[],[ad]).authors.has(ad.id)).toBe(false);
    ad.issued=Date.now();
    const active=videoCatalogue(me,shelf,[],[ad]);
    expect(active.videos.some(row=>row.network)).toBe(true);
    const filtered=videoCatalogue(me,shelf,[ad.id,host.id].map(id=>({id,mark:"blocked",kind:"person",label:"Источник"})),[ad]);
    expect(filtered.authors.has(ad.id)).toBe(false);
    expect(filtered.authors.has(host.id)).toBe(false);
  });
});
