import {describe,expect,it} from "vitest";
import {directory,announcement} from "./directory";
import {updateScreening} from "./cinema";
import {fixture,tag} from "./groupFixture";
import {emptyRooms,type Board} from "./rooms";
import {playable,showtimes,travelIndex,findServer,terms} from "./travel";
import {emptyShelf,readShelf,editShelf,videoSelection} from "../sites/movieShelf";

const a="bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq";
const b="bafyreidgayitfnn2mz3nyq3euzukpnwffojsol5imbpkjguiprx5ah3eqe";
async function fixtureTravel(){
  const {view,peer}=await fixture();
  const me=view(0),host=me.contacts[0],friend=me.contacts[1];
  host.showcase={glyph:"wave",palette:"frost",bio:"",items:[
    announcement({tag,topic:"m",name:"Тёплый берег",movie:true,cid:a}),
    videoSelection({cid:b,title:"Рассвет",kind:"music"},tag)]};
  friend.showcase={glyph:"wave",palette:"frost",bio:"",items:[videoSelection({cid:b,title:"Другой канал",kind:"music"},tag)]};
  const rows=directory(me,[host.id+":"+tag],[]);
  const time=Date.now();
  const board:Board={kind:"board",seq:time,role:"writer",chat:0,tag,epoch:1,channels:[{id:7,name:"Студия",min:"reader"}],posts:[],
    cinema:{channel:7,session:time,stamp:time,cid:a,ms:0,running:true,rate:1}};
  const state=emptyRooms();state.inbox.push({...peer(1),packet:board});
  return {me,host,friend,rows,state,board,time};
}
describe("Путешествия",()=>{
  it("находит несколько слов по позывному, теме, метке и названию",async()=>{
    const {rows}=await fixtureTravel();
    expect(findServer(rows[0],terms("берег СЕВЕР теплый музы"))).toBe(true);
    expect(findServer(rows[0],terms("#"+tag))).toBe(true);
    expect(findServer(rows[0],terms("берег север чужой"))).toBe(false);
  });
  it("удаляет повторы, чужая метка не даёт приоритета владельца",async()=>{
    const {me,friend,host,rows}=await fixtureTravel();
    const shelf=editShelf(emptyShelf(),{op:"follow",id:friend.id,value:true});
    const result=travelIndex(me,rows,shelf,[]).media;
    expect(result).toHaveLength(2);
    expect(result[0]).toMatchObject({source:friend.id,reason:"Вы подписаны",topic:undefined});
    const interests=editShelf(shelf,{op:"topic",topic:"m"});
    expect(travelIndex(me,rows,interests,[]).media[0].source).toBe(host.id);
    expect(travelIndex(me,rows,editShelf(interests,{op:"personal",value:false}),[]).media.every(m=>!m.score)).toBe(true);
  });
  it("не показывает заблокированный CID и не рекомендует сомнительный источник",async()=>{
    const {me,host,rows}=await fixtureTravel();
    const shelf=editShelf(emptyShelf(),{op:"follow",id:host.id,value:true});
    const data=travelIndex(me,rows,shelf,[{kind:"content",mark:"blocked",id:b,label:"Тест"},{kind:"person",mark:"caution",id:host.id,label:"Тест"}]);
    expect(data.media).toEqual([]);
    expect(data.servers[0].score).toBeLessThan(0);
    expect(showtimes(me,"fast",rows,undefined,[])).toEqual([]);
  });
  it("проверяет источник в момент смены записи, учитывает скрытие и отзыв карточки",async()=>{
    const {me,host,rows,time,state}=await fixtureTravel();
    const item={cid:a,sourceId:host.id,title:"Берег",tag};
    expect(playable(item,me,[])).toBe(true);
    const shelf=editShelf(emptyShelf(),{op:"hide",id:rows[0].id});
    expect(playable(item,me,[],shelf)).toBe(false);
    expect(travelIndex(me,rows,shelf,[]).media.some(m=>m.source===host.id)).toBe(false);
    expect(showtimes(me,"fast",rows,state,[],time,shelf.interests!.hidden)).toEqual([]);
    expect(playable(item,me,[{id:host.id,label:"Тест",kind:"person",mark:"caution"}])).toBe(false);
    host.showcase=undefined;
    expect(playable(item,me,[])).toBe(false);
  });
  it("продолжает фильм, скрывает материал и сбрасывает интересы отдельно от истории",async()=>{
    const {me,rows}=await fixtureTravel();
    const shelf=editShelf(emptyShelf(),{op:"watch",clip:{cid:a,kind:"film",title:"Берег",at:25,duration:100}});
    expect(travelIndex(me,rows,shelf,[]).media[0]).toMatchObject({reason:"Продолжить просмотр",progress:.25});
    const hidden=editShelf(shelf,{op:"hide",id:a});
    expect(travelIndex(me,rows,hidden,[]).media.every(m=>m.clip.cid!==a)).toBe(true);
    expect(editShelf(hidden,{op:"resetInterests"})).toEqual(shelf);
    expect(editShelf(hidden,{op:"hide",id:a,undo:true}).interests?.hidden).toEqual([]);
  });
  it("отвергает произвольные адреса, неподдерживаемые темы и повторы",()=>{
    const s=emptyShelf();
    expect(readShelf(s)).toEqual(s);
    for(const bad of [{hidden:["https://example.invalid"]},{hidden:[b,b]},{topics:["__proto__"]},{personal:"да"}])
      expect(()=>readShelf({...s,interests:{personal:true,topics:[],hidden:[],...bad}})).toThrow();
  });
  it("учитывает доступ к показу, отзыв устройства, срок и предупреждения",async()=>{
    const {me,host,rows,state,board,time}=await fixtureTravel();
    expect(showtimes(me,"anon",rows,state,[])[0]).toMatchObject({kind:"cinema",channel:7});
    expect(showtimes(me,"fast",rows,state,[],time+75000)).toEqual([]);
    expect(showtimes(me,"anon",rows,state,[{kind:"content",id:a,mark:"blocked",label:"Тест"}])).toEqual([]);
    board.role="removed";expect(showtimes(me,"fast",rows,state,[])).toEqual([]);
    board.role="reader";host.devices[0].revoked=true;
    expect(showtimes(me,"fast",rows,state,[])).toEqual([]);
  });
  it("сохраняет показ при долгой загрузке только пока ведущий обновляет часы",async()=>{
    const {me,rows,state,board,time}=await fixtureTravel();
    const update={op:"clock",session:time,clock:{running:false,ms:0,rate:1}} as const;
    expect(showtimes(me,"anon",rows,state,[],time+100000)).toEqual([]);
    expect(()=>updateScreening(board.cinema,update,time+100000,time+100000)).toThrow();
    for(let i=1;i<=5;i++){
      board.seq=time+i*18000;
      board.cinema=updateScreening(board.cinema,update,board.seq,board.seq);
    }
    expect(showtimes(me,"anon",rows,state,[],time+100000)[0]).toMatchObject({session:time,detail:"Показ на паузе"});
    expect(showtimes(me,"anon",rows,state,[],time+165000)).toEqual([]);
  });
  it("закрывает прямой эфир для Tor и при потере записи о членстве",async()=>{
    const {me,rows,state,board}=await fixtureTravel();
    board.cinema!.cid="";board.cinema!.broadcast={title:"На связи",format:"720p30",source:"camera"};
    expect(showtimes(me,"fast",rows,state,[])[0]).toMatchObject({kind:"broadcast",title:"На связи"});
    expect(showtimes(me,"anon",rows,state,[])).toEqual([]);
    rows[0].joined=false;
    expect(showtimes(me,"fast",rows,state,[])).toEqual([]);
  });
});
