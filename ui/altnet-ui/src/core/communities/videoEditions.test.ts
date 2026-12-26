import {describe,expect,it} from "vitest";
import {CID} from "multiformats/cid";
import {sha256} from "multiformats/hashes/sha2";
import {compressPalette} from "./album";
import {announce,connectIndex,emptyIndex,maintain,networkView,prepareBatch,purge,receiveIndex,type Index} from "./catalogue";
import {visibleRoots} from "./discussion";
import {fixture,tag} from "./groupFixture";
import {playable,type QueueClip} from "./travel";
import {artSize,drawArt,encodeArt} from "./videoArtwork";
import {encodeCinema} from "./cinemaArt";
import {posterSize,previewWindow} from "./filmStudio";
import {filmography,relatedFilms,episodeRun,feedRows,releaseAt,forViewer,highlights,seriesGroups,videoCatalogue} from "./videoCatalogue";
import {posterPixels,publishVideo,readVideo,type VideoAction} from "./videoEditions";
import {editShelf,emptyShelf,readShelf,videoSelection} from "../sites/movieShelf";

const day=86400000,now=Date.now()-5000;
const peer=(i:number)=>i.toString().padStart(64,"0")+":"+"a".repeat(64);
const root=async(i:number)=>CID.createV1(0x71,await sha256.digest(new Uint8Array([i]))).toString();
const cover=compressPalette(new Uint8ClampedArray(48*27*4),48*27);
async function release(i:number):Promise<Extract<VideoAction,{op:"video"}>>{
  return {op:"video",alias:"Море",issued:0,cid:await root(i),video:{
    title:"Маяк "+i,genre:"drama",short:false,cover,description:"Открытие",trailer:await root(100),
    episode:{name:"Путь",season:1+Math.floor(i/4),number:1+i%4}}};
}
function pair(){
  const a=emptyIndex(),b=emptyIndex(),c=emptyIndex();
  connectIndex(a,peer(2),false);connectIndex(b,peer(1),false);
  connectIndex(b,peer(3),false);connectIndex(c,peer(2),false);
  return {a,b,c};
}
async function transmit(a:Index,b:Index,n=1){
  const batch=prepareBatch(a,peer(n+1),tag,[],false,now+200);
  expect(batch.packet.ads.join("").length).toBeLessThanOrEqual(18000);
  expect(await receiveIndex(b,"anon",peer(n),batch.packet,now+200)).toBe(true);
  batch.accept();
  return batch.packet;
}
describe("Библиотека автора",()=>{
  it("доставляет оформление за два перехода и снимает только закрепление при отзыве выпуска",async()=>{
    const {a,b,c}=pair(),featured=await root(1);
    const art={banner:compressPalette(new Uint8ClampedArray(80*16*4),80*16),bio:"Новые фильмы",featured};
    const brand={op:"branding",issued:0,alias:"Кинозал",art} as const;
    await expect(publishVideo(a,"anon",brand,[],now)).rejects.toThrow();
    for(let i=0;i<2;i++)await publishVideo(a,"anon",await release(i),[],now+i);
    await expect(publishVideo(a,"anon",{...brand,art:{...art,banner:cover}},[],now+2)).rejects.toThrow();
    await publishVideo(a,"anon",brand,[],now+3);
    await expect(publishVideo(a,"anon",brand,[],now+4)).rejects.toThrow();
    // Channel and edition are independently signed and delivered in separate batches.
    await transmit(a,b);await transmit(b,c,2);
    const early=(await networkView(c,[])).sources[0];
    expect(early.films?.map(f=>f.cid)).toContain(featured);
    expect(early.art).toBeUndefined();
    await transmit(a,b);await transmit(b,c,2);
    const view=async()=> (await networkView(c,[])).sources[0];
    expect((await view()).art).toEqual(art);
    expect((await view()).alias).toBe("Кинозал");
    expect((await view()).films?.length).toBe(2);
    expect(visibleRoots(c,[],now+201).has("channel")).toBe(false);
    await publishVideo(a,"anon",{...await release(1),issued:now+1,video:null},[],now+5);
    await transmit(a,b);await transmit(b,c,2);
    expect((await view()).art).toEqual({bio:art.bio,banner:art.banner});
    await publishVideo(a,"anon",{...brand,art:null,issued:now+3},[],now+6);
    await transmit(a,b);await transmit(b,c,2);
    expect((await view()).art).toBeUndefined();
    expect((await view()).films).toHaveLength(1);
  });
  it("хранит отдельную очередь и рекомендует следующую серию только при персонализации",async()=>{
    const {a}=pair();
    for(let i=0;i<3;i++)await publishVideo(a,"anon",await release(i),[],now+i);
    const channel=(await networkView(a,[])).channel!;
    const {videos}=videoCatalogue((await fixture()).view(0),emptyShelf(),[],[channel]);
    const clip={kind:"film" as const,cid:await root(0),title:"Первая серия"};
    const add={op:"later",clip,value:true} as const;
    const queued=readShelf(editShelf(editShelf(emptyShelf(),add),add));
    expect(queued.saved).toEqual([]);
    expect(queued.later).toEqual([clip]);
    expect(()=>editShelf(emptyShelf(),{...add,clip:{...clip,kind:"music"}})).toThrow();
    expect(forViewer(videos,queued).some(v=>v.reason==="Похожий жанр")).toBe(true);
    const watched=editShelf(queued,{op:"watch",clip:{...clip,at:915,duration:1000}});
    const ranked=forViewer(videos,watched);
    expect(ranked[0].reason).toBe("Следующая серия");
    expect(ranked[0].item.cid).toBe(await root(1));
    expect(ranked[0].fromHistory).toBe(true);
    expect(episodeRun(videos,ranked[0],now+50).map(c=>c.cid)).toEqual([await root(1),await root(2)]);
    expect(highlights(ranked,watched).map(v=>v.clip.cid)).not.toContain(clip.cid);
    const [one,two,three]=seriesGroups(videos)[0];
    const short=editShelf(emptyShelf(),{op:"watch",clip:{...clip,at:1,duration:1000}});
    expect(forViewer(videos,short).some(v=>v.fromHistory)).toBe(false);
    expect(forViewer(videos,queued).some(v=>v.fromHistory)).toBe(false);
    expect(forViewer([one,three],watched).some(v=>v.reason==="Следующая серия")).toBe(false);
    const hidden=editShelf(watched,{op:"hide",id:one.item.cid});
    expect(forViewer(videos,hidden).some(v=>v.fromHistory)).toBe(false);
    const other={...one,source:"другой канал"};
    expect(forViewer([...videos,other],watched).some(v=>v.fromHistory)).toBe(false);
    expect(highlights([one,two,other,{...three,source:"новый канал"}],emptyShelf())).toHaveLength(3);
    const older=editShelf(watched,{op:"watch",clip:{...clip,cid:await root(40),at:900,duration:1000}});
    const weight=(s:typeof watched)=>forViewer(videos,s).find(v=>v.item.cid===three.item.cid)!.score;
    expect(weight(watched)).toBeGreaterThan(weight(older));
    expect(forViewer(videos,editShelf(watched,{op:"personal",value:false}))).toEqual(videos);
    expect(editShelf(watched,{...add,value:false}).later??[]).toEqual([]);
  });
  it("передаёт 12 эпизодов с обложками через два перехода независимо от старой витрины",async()=>{
    const {a,b,c}=pair();
    await announce(a,"anon","Море",[videoSelection({cid:await root(60),title:"Дебют",kind:"film"},"")],now);
    for(let i=0;i<12;i++)await publishVideo(a,"anon",await release(i),[],now+i);
    for(const [x,y,n] of [[a,b,1],[b,c,2]] as const){
      expect((await transmit(x,y,n)).ads).toHaveLength(1);
      for(let i=0;i<4&&y.films?.length!==12;i++)await transmit(x,y,n);
      expect(y.films).toHaveLength(12);
      expect(prepareBatch(x,peer(n+1),tag,[],false,now+201).packet.ads).toHaveLength(0);
    }
    const {sources,library}=await networkView(c,[]);
    expect(library).toBeUndefined();
    expect(sources).toHaveLength(1);
    expect(sources[0].items).toHaveLength(13);
    expect(posterPixels(sources[0].films![0].video.cover!)).toHaveLength(696);
    const {videos}=videoCatalogue((await fixture()).view(0),emptyShelf(),[],sources);
    const groups=seriesGroups(videos);
    expect(groups).toHaveLength(1);
    expect(groups[0].map(r=>r.episode!.title)).toEqual(Array.from({length:12},(_,i)=>"Маяк "+i));
    expect(visibleRoots(c,[],now+500).has(await root(4))).toBe(true);
  });
  it("проверяет подпись, профиль и структуру до записи в каталог",async()=>{
    const {a,b}=pair(),cmd=await release(0);
    await publishVideo(a,"anon",cmd,[],now);
    const {packet}=prepareBatch(a,peer(2),tag,[],false,now);
    await expect(receiveIndex(b,"fast",peer(1),packet,now)).rejects.toThrow();
    const [header,data,sig]=packet.ads[0].split(".");
    const fake=header+"."+data+"."+(sig[0]==="X"?"Y":"X")+sig.slice(1);
    await expect(receiveIndex(b,"anon",peer(1),{...packet,ads:[fake]},now)).rejects.toThrow();
    expect(b.water).toHaveLength(0);
    expect(b.films).toBeUndefined();
    for(const bad of [{link:"foo"},{trailer:cmd.cid},{trailer:"http://example.invalid/"},{cover:cover.slice(1)},
      {episode:{name:"Путь",season:0,number:1}},{description:"data:text/plain,x"},{title:"abc\u202e"}]){
      expect(()=>readVideo({...cmd.video,...bad},cmd.cid)).toThrow();
    }
  });
  it("обновление и отзыв закрывают старую очередь, повтор через соседа не возвращает выпуск",async()=>{
    const {a,b,c}=pair(),cmd=await release(1),me=(await fixture()).view(0);
    await publishVideo(a,"anon",cmd,[],now);
    const replay=await transmit(a,b);
    await transmit(b,c,2);
    const {sources}=await networkView(c,[]);
    const clip:QueueClip={kind:"short",title:"Трейлер",cid:cmd.video!.trailer!,previewOf:cmd.cid,edition:now,network:true,sourceId:sources[0].id};
    expect(playable(clip,me,[],undefined,sources)).toBe(true);
    expect(playable({...clip,cid:cmd.cid},me,[],undefined,sources)).toBe(false);
    expect((await networkView(c,[{id:clip.cid,kind:"content",label:"",mark:"blocked"}])).sources).toHaveLength(0);
    await publishVideo(a,"anon",{...cmd,issued:now,video:{...cmd.video!,trailer:await root(50)}},[],now+1);
    await transmit(a,b);await transmit(b,c,2);
    expect(playable(clip,me,[],undefined,(await networkView(c,[])).sources)).toBe(false);
    await expect(publishVideo(a,"anon",{...cmd,issued:now},[],now+2)).rejects.toThrow();
    await publishVideo(a,"anon",{...cmd,issued:now+1,video:null},[],now+3);
    await transmit(a,b);await transmit(b,c,2);
    connectIndex(c,peer(1),false);
    await receiveIndex(c,"anon",peer(1),{...replay,seq:now+501},now+502);
    expect((await networkView(c,[])).sources).toHaveLength(0);
    expect(visibleRoots(c,[],now+502).size).toBe(0);
  });
  it("резервирует место до истечения отзыва, в том числе при полном канале",async()=>{
    const a=emptyIndex();
    for(let i=0;i<48;i++)await publishVideo(a,"anon",await release(i),[],now+i);
    expect((await networkView(a,[])).library).toHaveLength(48);
    const extra=await release(49);
    await expect(publishVideo(a,"anon",extra,[],now+60)).rejects.toThrow(/Нет свободных/);
    await publishVideo(a,"anon",{...await release(0),issued:now,video:null},[],now+61);
    const removed=await networkView(a,[]);
    expect(removed.library).toHaveLength(47);
    expect(removed.withdrawn?.[await root(0)]).toBe(now+61);
    await expect(publishVideo(a,"anon",await release(0),[],now+62)).rejects.toThrow(/уже изменён/);
    await expect(publishVideo(a,"anon",extra,[],now+62)).rejects.toThrow(/Нет свободных/);
    purge(a,now+4*day);
    await publishVideo(a,"anon",extra,[],now+4*day);
    const view=await networkView(a,[],now+4*day);
    expect(view.channel?.films).toHaveLength(1);
    expect(view.library).toHaveLength(48);
  });
  it("название не может превратить фильм в музыку, клип или публикацию сообщества",async()=>{
    const {a,b}=pair();
    for(const [i,title] of ["♫ Волна","▸ Клип","#other Фильм"].entries()){
      const cmd=await release(i);
      cmd.video={title,genre:"",description:"",short:false};
      await publishVideo(a,"anon",cmd,[],now+i);
    }
    await transmit(a,b);
    const {sources}=await networkView(b,[]);
    const {videos}=videoCatalogue((await fixture()).view(0),emptyShelf(),[],sources);
    const channel=videos.filter(v=>v.source===sources[0].id);
    expect(channel).toHaveLength(3);
    expect(channel.every(v=>v.kind==="film"&&!v.tag)).toBe(true);
  });
  it("отклоняет одинаковый номер серии и не возобновляет истёкшее разрешение",async()=>{
    const {a}=pair(),cmd=await release(1);
    await publishVideo(a,"anon",{...cmd,renew:true},[],now);
    await expect(publishVideo(a,"anon",{...cmd,cid:await root(40)},[],now+1)).rejects.toThrow(/уже занят/);
    await maintain(a,"anon",true,[],[],now+2*day);
    expect(a.films![0].body.issued).toBe(now+2*day);
    expect(a.films![0].renewUntil).toBe(now+30*day);
    await maintain(a,"anon",true,[],[],now+6*day);
    purge(a,now+6*day);
    const expired=await networkView(a,[],now+6*day);
    expect(expired.channel).toBeUndefined();
    expect(expired.library).toHaveLength(1);
    await publishVideo(a,"anon",{...cmd,issued:now+2*day},[],now+6*day);
    await maintain(a,"anon",false,[],[],now+6*day+1);
    expect(a.films![0].body.video).toBeNull();
    purge(a,now+10*day);
    expect(a.films).toHaveLength(0);
  });
});

describe("Киноафиша",()=>{
  it("доставляет постер, кадры и актёров с подписью через два перехода",async()=>{
    const {a,b,c}=pair(),cmd=await release(0);
    const frame=(tone:number)=>encodeCinema(new Uint8ClampedArray(80*48*4).fill(tone),true);
    const video={...cmd.video!,cover:encodeCinema(new Uint8ClampedArray(256*144*4).fill(160)),
      poster:await root(137),excerpt:30,description:"Л".repeat(360),stills:[frame(30),frame(100)],cast:["Вера Летова","Даниил Берег"]};
    for(const extra of [{poster:cmd.cid},{poster:video.trailer},{poster:"https://example.invalid"},{excerpt:-1},
      {excerpt:3.2},{excerpt:86400},{poster:""},{cast:["Лиа","лиа"]},{cast:["Х".repeat(49)]},{cast:["https://example.invalid"]},
      {cast:["Вера, Ольга"]},{cast:[]},{stills:[frame(15),frame(15)]},{stills:[frame(10),frame(20),frame(30)]},
      {stills:["https://example.invalid"]},{stills:[video.cover]},{cover:undefined}]){
      expect(()=>readVideo({...video,...extra},cmd.cid)).toThrow();
    }
    await publishVideo(a,"anon",{...cmd,video},[],now);
    expect(a.films![0].token.length).toBeLessThanOrEqual(11200);
    await transmit(a,b);await transmit(b,c,2);
    const received=(await networkView(c,[])).sources[0].films![0].video;
    expect(received).toMatchObject(video);
  });
  it("ограничивает полный постер, сохраняя ориентацию и размер небольших оригиналов",()=>{
    expect(posterSize(3840,2160)).toEqual([1920,1080]);
    expect(posterSize(2160,3840)).toEqual([1080,1920]);
    expect(posterSize(320,180)).toEqual([320,180]);
    const [w,h]=posterSize(4096,4096);
    expect(w).toBe(h);expect(w*h).toBeLessThanOrEqual(1920*1080);
    for(const n of [0,-1,Infinity,NaN,99999])expect(()=>posterSize(n,64)).toThrow();
  });
  it("ограничивает превью десятью секундами и не выходит за конец короткой записи",()=>{
    expect(previewWindow(100,30)).toEqual({start:30,end:40});
    expect(previewWindow(100,0)).toEqual({start:0,end:10});
    expect(previewWindow(100)).toEqual({start:12,end:22});
    expect(previewWindow(6,200)).toEqual({start:0,end:6});
    expect(previewWindow(13,200)).toEqual({start:3,end:13});
    expect(()=>previewWindow(Number.NaN)).toThrow();
  });
  it("собирает фильмографию по полному имени, исключая тёзок с другим написанием, дубли и будущие серии",async()=>{
    const {a}=pair();
    for(let i=0;i<5;i++){
      const cmd=await release(i);
      if(i>=2)delete cmd.video!.episode;
      if(i===4)cmd.video!.premiere=now+day;
      cmd.video!.cast=[i===3?"Вера Северная":i===2?"ВЕРА СЕВЕР":"Вера Север"];
      await publishVideo(a,"anon",cmd,[],now+i);
    }
    const {videos}=videoCatalogue((await fixture()).view(0),emptyShelf(),[],[(await networkView(a,[])).channel!]);
    expect(filmography([...videos,...videos],"Вера Север",now+50).map(r=>r.clip.cid)).toEqual([await root(2),await root(1)]);
    expect(filmography(videos,"Север",now+50)).toEqual([]);
  });
  it("не включает другие серии того же сериала, повторы CID и будущие выпуски в похожие",async()=>{
    const {a}=pair();
    for(let i=0;i<5;i++){
      const cmd=await release(i);
      if(i>=2)delete cmd.video!.episode;
      if(i===4)cmd.video!.premiere=now+day;
      if(i===0||i===3)cmd.video!.cast=["Мария Озёрная"];
      await publishVideo(a,"anon",cmd,[],now+i);
    }
    const {videos}=videoCatalogue((await fixture()).view(0),emptyShelf(),[],[(await networkView(a,[])).channel!]);
    const lead=videos.find(r=>r.episode?.number===1)!;
    const result=relatedFilms([...videos,...videos],lead,now+100);
    expect(result.map(r=>r.row.clip.cid)).toEqual([await root(3),await root(2)]);
    expect(result[0].reason).toContain("Мария Озёрная");
  });
  it.each([false,true])("чёткая миниатюра, без внешнего источника и байтов сверх лимита, баннер %s",wide=>{
    const [w,h]=artSize(wide),data=new Uint8ClampedArray(w*h*4);
    for(let i=0;i<w*h;i++)data.set([(i%w)*255/w,Math.floor(i/w)*255/h,i%w+12,255],i*4);
    const art=encodeArt(data,wide),out=new Uint8ClampedArray(data.length);
    drawArt(out,posterPixels(art,wide),wide);
    expect(out.reduce((sum,c,i)=>sum+Math.abs(c-data[i]),0)/data.length).toBeLessThan(3);
    expect(new Set(Array.from(out.filter((_,i)=>!(i%4)))).size).toBeGreaterThan(24);
    for(const bad of [art+"A",art.slice(1),"https://example.invalid/","b2."+cover])
      expect(()=>posterPixels(bad,wide)).toThrow();
    expect(()=>posterPixels(art,!wide)).toThrow();
    expect(posterPixels(cover)).toHaveLength(696);
  });
  it("подписывает премьеру и передаёт новые обложки по частям без увеличения пакета",async()=>{
    const {a,b,c}=pair(),poster=encodeArt(new Uint8ClampedArray(128*72*4));
    for(let i=0;i<3;i++){
      const cmd=await release(i);
      cmd.video!.cover=poster;
      cmd.video!.premiere=now+day;
      cmd.video!.description="Я".repeat(360);
      await publishVideo(a,"anon",cmd,[],now+i);
    }
    for(let i=0;i<3;i++){
      await transmit(a,b);
      await transmit(b,c,2);
    }
    const {sources}=await networkView(c,[]);
    const {videos}=videoCatalogue((await fixture()).view(0),emptyShelf(),[],sources);
    expect(videos).toHaveLength(3);
    expect(videos.every(v=>releaseAt(v)===now+day&&v.edition?.video.cover===poster)).toBe(true);
    const group=seriesGroups(videos)[0];
    expect(episodeRun(videos,group[0],now)).toHaveLength(0);
    expect(episodeRun(videos,group[0],now+day)).toHaveLength(3);
    expect(episodeRun([group[0],group[2]],group[0],now+day)).toHaveLength(1);
    expect(episodeRun([group[0],{...group[1],source:"other"}],group[0],now+day)).toHaveLength(1);
    expect(episodeRun([group[0],group[1],group[1]],group[0],now+day)).toHaveLength(1);
  });
  it("обновляет объявление будущей премьеры, не сдвигая конец разрешения автора",async()=>{
    const {a}=pair(),cmd=await release(0);
    const premiere=now+28*day;
    await publishVideo(a,"anon",{...cmd,renew:true,video:{...cmd.video!,premiere}},[],now);
    for(let i=2;i<=28;i+=2){
      await maintain(a,"anon",true,[],[],now+i*day);
      expect(a.films![0].body.issued).toBe(now+i*day);
      expect(a.films![0].body.video?.premiere).toBe(premiere);
      expect(a.films![0].renewUntil).toBe(now+30*day);
    }
  });
  it("не выдаёт продление за премьеру и отклоняет недопустимые даты",async()=>{
    const {a}=pair(),cmd=await release(0);
    for(const premiere of [-10,null,2.4,now+4*day,"2026"]){
      await expect(publishVideo(a,"anon",{...cmd,video:{...cmd.video!,premiere:premiere as number}},[],now)).rejects.toThrow();
    }
    await publishVideo(a,"anon",cmd,[],now);
    await publishVideo(a,"anon",{...cmd,issued:now},[],now+1000);
    expect(a.films![0].body.video?.premiere).toBe(now);
  });
  it("отметки не затрагивают другие каналы, автопереход сохраняется в текущем профиле",async()=>{
    const {a,b}=pair();
    for(let i=0;i<2;i++)await publishVideo(a,"anon",await release(i),[],now+i);
    await transmit(a,b);
    const {sources}=await networkView(b,[]);
    const {videos}=videoCatalogue((await fixture()).view(0),emptyShelf(),[],sources);
    const from=sources[0].id;
    const shelf=editShelf(emptyShelf(),{op:"follow",id:from,value:true});
    const rows=feedRows([...videos,{...videos[0],source:"elsewhere"}],shelf,true);
    expect(rows).toHaveLength(2);
    expect(releaseAt(rows[0])).toBe(now+1);
    const read=editShelf(shelf,{op:"readNews",items:[{author:from,cid:rows[0].clip.cid}]});
    expect(feedRows(videos,read,true)).toEqual([rows[1]]);
    expect(feedRows(videos,read,false,from)).toEqual(rows);
    expect(readShelf(editShelf(read,{op:"autoNext",value:false})).autoNext).toBe(false);
    expect(emptyShelf().autoNext).toBeUndefined();
    expect(()=>readShelf({...read,autoNext:"true"})).toThrow();
  });
});
