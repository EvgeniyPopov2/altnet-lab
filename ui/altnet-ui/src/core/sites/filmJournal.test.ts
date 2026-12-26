import {describe,expect,it} from "vitest";
import type {VideoRow} from "../communities/videoCatalogue";
import {setDiscussion,writeNote,type Comment} from "../communities/discussion";
import {connectIndex,emptyIndex,networkView,prepareBatch,receiveIndex} from "../communities/catalogue";
import {publishVideo} from "../communities/videoEditions";
import {audience,episodeAlerts,parseReview,receipt,reviewText} from "./filmJournal";
import {editShelf,emptyShelf,readShelf} from "./movieShelf";

const source="a".repeat(64),other="b".repeat(64);
const film={source,cid:"bafyreie2ql3col22ytkrher7kxbxmhnj2isxadcvdff2cb4suqh7o2pmlq",title:"В пути"};
const second={source,cid:"bafyreidgayitfnn2mz3nyq3euzukpnwffojsol5imbpkjguiprx5ah3eqe",title:"Ветер"};
const value={stars:4,text:"Финал меняет всё",spoiler:true};
const note:Comment={issued:1,alias:"Кино",text:reviewText(value),cid:film.cid,reply:"",mine:false,author:other,key:"k"};
const row=(season=1,number=1,by=source,premiere=90,name="Маяк"):VideoRow=>({
  author:"Режиссёр",source:by,kind:"film",label:"Путь",reason:"",score:0,progress:0,clip:film,item:film,
  episode:{season,number,name,title:"Путь"},edition:{cid:film.cid,alias:"Режиссёр",issued:80,
    video:{title:"Путь",premiere,short:false,description:"",genre:""}}
});
describe("Личная видеотека",()=>{
  it("открывает старый формат без миграции и не сохраняет данные о маршруте",()=>{
    expect(readShelf(emptyShelf())).toEqual(emptyShelf());
    const full={...film,extra:"токен"};
    let data=editShelf(emptyShelf(),{op:"collection",name:"Кино",first:full});
    data=editShelf(data,{op:"opinion",film:full,value});
    expect(JSON.stringify(data)).not.toContain("токен");
    expect(readShelf(JSON.parse(JSON.stringify(data)))).toEqual(data);
  });
  it("добавляет в две коллекции, исключает дубликаты и сохраняет оценку после удаления",()=>{
    const first=editShelf(emptyShelf(),{op:"collection",name:"Кино",first:film});
    let data=editShelf(first,{op:"collection",name:"Вечер",first:film});
    data=editShelf(data,{op:"collect",name:"Вечер",film,add:true});
    expect(data.collections?.map(c=>c.items.length)).toEqual([1,1]);
    expect(()=>editShelf(data,{op:"collection",name:"Кино",rename:"ВЕЧЕР"})).toThrow();
    data=editShelf(data,{op:"collection",name:"Кино",rename:"Ещё"});
    data=editShelf(data,{op:"collect",name:"Ещё",film,add:false});
    data=editShelf(data,{op:"opinion",film,value});
    data=editShelf(data,{op:"collection",name:"Вечер",remove:true});
    expect(data.collections).toEqual([{name:"Ещё",items:[]}]);
    expect(data.reviews).toEqual([{...film,...value}]);
    expect(first.collections?.[0].items).toEqual([film]);
  });
  it("изменяет и удаляет личные впечатления по CID, не трогает историю и отложенные",()=>{
    let data=editShelf(emptyShelf(),{op:"later",clip:second,value:true});
    data=editShelf(data,{op:"opinion",film,value});
    data=editShelf(data,{op:"opinion",film,value:{stars:5,text:"",spoiler:true}});
    expect(data.reviews).toEqual([{...film,stars:5,text:"",spoiler:false}]);
    data=editShelf(data,{op:"opinion",film,value:null});
    expect(data.reviews).toBeUndefined();
    expect(data.later).toHaveLength(1);
    expect(data.history).toEqual([]);
  });
  it("ограничивает размер и отбрасывает недопустимые значения",()=>{
    for(const stars of [0,6,1.5,NaN])expect(()=>reviewText({...value,stars})).toThrow();
    for(const text of ["x".repeat(441),"x\u202ey"])expect(()=>reviewText({...value,text})).toThrow();
    for(const f of [{...film,source:"user"},{...film,cid:"https://example.org"}])
      expect(()=>editShelf(emptyShelf(),{op:"opinion",film:f,value})).toThrow();
    expect(()=>readShelf({...emptyShelf(),collections:Array.from({length:49},(_,i)=>({name:String(i),items:[]}))})).toThrow();
  });
  it("различает издателей, сезоны, анонсы и перевыпуск той же серии",()=>{
    const first=row(),later=row(1,2,source,150),next=row(2,1,source,120,"МАЯК");
    const rows=[first,row(1,3,other),later,next,{...next,clip:second},row(1,3,source,120,"Маяк 2")];
    const data=editShelf(emptyShelf(),{op:"favourite",show:receipt([first])[0],on:true});
    expect(episodeAlerts(rows,data.shows,119)).toHaveLength(0);
    expect(episodeAlerts(rows,data.shows,120)).toEqual([next]);
    const alerts=episodeAlerts(rows,data.shows,150);
    expect(alerts).toEqual([later,next]);
    const read=editShelf(data,{op:"ackEpisodes",shows:receipt(alerts)});
    expect(episodeAlerts(rows,read.shows,151)).toHaveLength(0);
    const off=editShelf(read,{op:"favourite",show:read.shows![0],on:false});
    expect(editShelf(off,{op:"ackEpisodes",shows:receipt(alerts)}).shows).toBeUndefined();
  });
  it("отличает голос от ответа и учитывает только последнюю оценку подписанта",()=>{
    expect(parseReview(note)).toEqual(value);
    expect(parseReview({...note,reply:"parent"})).toBeUndefined();
    expect(parseReview({...note,text:"★ 9/5 · AltNet"})).toBeUndefined();
    const update={...note,issued:2,text:reviewText({...value,stars:3})};
    const stats=audience([update,note,{...note,author:source},{...note,cid:second.cid}],film.cid);
    expect(stats.entries).toHaveLength(2);
    expect(stats.average).toBe(3.5);
    expect(audience([],film.cid)).toEqual({entries:[],average:0});
  });
});

describe("Публичная рецензия на подписанный выпуск",()=>{
  it("дожидается согласия, проверяет профиль, применяет правку и не возвращает отозванную оценку",async()=>{
    const video=emptyIndex(),viewer=emptyIndex();
    const host=source+":"+source,guest=other+":"+other,tag="c123456789012345",cid=film.cid;
    connectIndex(video,guest,false);
    connectIndex(viewer,host,false);
    await publishVideo(video,"fast",{op:"video",issued:0,alias:"Кино",cid,video:{
      title:"В пути",short:false,description:"",genre:"drama"}},[]);
    async function sendMovie(){
      const batch=prepareBatch(video,guest,tag,[]);
      expect(await receiveIndex(viewer,"fast",host,batch.packet)).toBe(true);
      batch.accept();
    }
    await sendMovie();
    const post={op:"comment" as const,alias:"Луна",cid,text:reviewText(value)};
    await expect(writeNote(viewer,"fast",post,[])).rejects.toThrow();
    setDiscussion(viewer,true);
    await writeNote(viewer,"fast",post,[]);
    const greeting=prepareBatch(viewer,host,tag,[]);
    expect(greeting.packet.posts).toHaveLength(0);
    await receiveIndex(video,"fast",guest,greeting.packet);
    greeting.accept();
    expect(prepareBatch(viewer,host,tag,[]).packet.posts).toHaveLength(0);
    setDiscussion(video,true);
    await sendMovie();
    const send=async()=>{
      const batch=prepareBatch(viewer,host,tag,[]);
      expect(batch.packet.posts).toHaveLength(1);
      expect(await receiveIndex(video,"fast",guest,batch.packet)).toBe(true);
      batch.accept();
      return batch.packet;
    };
    const pending=prepareBatch(viewer,host,tag,[]).packet;
    await expect(receiveIndex(video,"anon",guest,pending)).rejects.toThrow();
    const first=await send();
    const stats=async()=>audience((await networkView(video,[])).comments??[],cid);
    const received=await stats();
    expect(received.entries[0]).toMatchObject({...value,mine:false});
    const edit=received.entries[0].key;
    await expect(writeNote(video,"fast",{...post,edit,text:""},[])).rejects.toThrow();
    await writeNote(viewer,"fast",{...post,edit,text:reviewText({...value,stars:5})},[]);
    await send();
    expect((await stats()).average).toBe(5);
    await writeNote(viewer,"fast",{...post,edit,text:""},[]);
    const revoke=await send();
    await receiveIndex(video,"fast",guest,{...first,seq:revoke.seq+1});
    expect((await stats()).entries).toHaveLength(0);
  });
});
