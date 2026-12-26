import {base64url} from "multiformats/bases/base64";
import {boundedText,fields,fingerprint,keypair,readUnverified,record,requireValue,sign,verify} from "../identity/accountCrypto";
import type {Profile} from "../identity/accountRoster";
import type {ReputationEntry} from "../identity/reputation";
import {parseSiteRoot} from "../sites/siteCid";
import type {Index,PublicSource} from "./catalogue";
import {videoGenres} from "./waveList";
import {encodeCinema,frameSize,readCinema} from "./cinemaArt";
import {artSize,encodeArt} from "./videoArtwork";

export const posterWidth=48,posterHeight=27,libraryCapacity=48;
const type="altnet-channel-video-v1+jws",day=86400000,ttl=3*day;
export type Episode={name:string;season:number;number:number};
export type VideoDetails={poster?:string;excerpt?:number;cast?:string[];stills?:string[];premiere?:number;title:string;description:string;genre:string;short:boolean;trailer?:string;cover?:string;episode?:Episode};
export type Edition={cid:string;issued:number;alias:string;video:VideoDetails};
export type ChannelArt={bio:string;banner?:string;featured?:string};
type ArtAction={op:"branding";issued:number;alias:string;art:ChannelArt|null;renew?:boolean};
export type VideoAction=ArtAction|{op:"video";cid:string;issued:number;alias:string;video:VideoDetails|null;renew?:boolean};
type Signed={art?:ChannelArt|null;profile:Profile;publisher:string;issued:number;alias:string;cid:string;video:VideoDetails|null};
export type VideoRecord={token:string;body:Signed;via:string;key:string;id:string;renewUntil?:number};
export type VideoArchive={films?:VideoRecord[]};
export type LibraryView={brand?:{alias:string;issued:number;art:ChannelArt|null;renewUntil?:number};channel?:PublicSource;withdrawn?:Record<string,number>;library?:Array<Edition&{renewUntil?:number}>};

export function dimensions(wide=false,cover?:string){if(!wide&&cover?.startsWith("b3."))return frameSize();if(cover?.startsWith("b2."))return artSize(wide);return wide?[80,16]:[posterWidth,posterHeight];}
export function posterPixels(cover:string,wide=false){
  requireValue(typeof cover==="string");
  if(!wide&&cover.startsWith("b3."))return readCinema(cover);
  const block=cover.startsWith("b2.");
  const [width,height]=dimensions(wide,cover);
  if(block)cover=cover.slice(3);
  const length=(block?0:48)+width*height/2;
  requireValue(typeof cover==="string"&&cover.length===1+Math.ceil(length*4/3));
  const raw=base64url.decode(cover);
  requireValue(raw.length===length&&base64url.encode(raw)===cover);
  return raw;
}
export async function makePoster(file:File,wide=false){
  const {cdrSanitizeUpload}=await import("../security/cdr");
  const clean=await cdrSanitizeUpload(file);
  const image=await createImageBitmap(clean.file);
  try{
    const canvas=document.createElement("canvas");
    [canvas.width,canvas.height]=wide?artSize(true):frameSize();
    const ctx=canvas.getContext("2d")!;
    ctx.fillStyle="#151922";ctx.fillRect(0,0,canvas.width,canvas.height);
    const scale=Math.min(image.width/canvas.width,image.height/canvas.height);
    const w=canvas.width*scale,h=canvas.height*scale;
    ctx.imageSmoothingQuality="high";
    ctx.drawImage(image,(image.width-w)/2,(image.height-h)/2,w,h,0,0,canvas.width,canvas.height);
    const rgba=ctx.getImageData(0,0,canvas.width,canvas.height).data;
    return wide?encodeArt(rgba,true):encodeCinema(rgba);
  }finally{image.close();}
}
function text(value:unknown,limit:number){
  boundedText(value,limit,"Текст видеоканала");
  requireValue(!/(?:https?|file|javascript|data):|\.onion\b|◈1|[\uD800-\uDFFF]/iu.test(value));
  return value;
}
function root(value:unknown){
  requireValue(typeof value==="string"&&parseSiteRoot(value).toString()===value);
  return value;
}
export function readVideo(raw:unknown,cid:string):VideoDetails{
  requireValue(record(raw));
  fields(raw,["title","description","genre","short",...["episode","cover","trailer","premiere","cast","stills","poster","excerpt"].filter(k=>Object.hasOwn(raw,k))]);
  const {title,description,genre,short,cover,trailer,episode}=raw;
  requireValue(typeof short==="boolean"&&typeof genre==="string"&&(!genre||Object.hasOwn(videoGenres,genre)));
  const video:VideoDetails={title:text(title,80),description:description===""?"":text(description,360),genre,short};
  if(raw.premiere!==undefined){
    requireValue(typeof raw.premiere==="number"&&Number.isSafeInteger(raw.premiere)&&raw.premiere>0&&raw.premiere<8640000000000000);
    video.premiere=raw.premiere;
  }
  if(raw.poster!==undefined){
    const poster=root(raw.poster);
    requireValue(!!cover&&poster!==cid&&poster!==trailer);
    video.poster=poster;
  }
  if(raw.excerpt!==undefined){
    requireValue(typeof raw.excerpt==="number"&&Number.isSafeInteger(raw.excerpt)&&raw.excerpt>=0&&raw.excerpt<86400);
    video.excerpt=raw.excerpt;
  }
  if(raw.cast!==undefined){
    requireValue(Array.isArray(raw.cast)&&raw.cast.length>0&&raw.cast.length<=12);
    const names=raw.cast.map(name=>text(name,48));
    requireValue(names.join(", ").length<=200&&names.every(name=>!name.includes(","))&&
      new Set(names.map(name=>name.normalize("NFC").toLocaleLowerCase("ru"))).size===names.length,"Проверьте список актёров.");
    video.cast=names;
  }
  if(raw.stills!==undefined){
    requireValue(typeof cover==="string"&&Array.isArray(raw.stills)&&raw.stills.length>0&&raw.stills.length<=2&&new Set(raw.stills).size===raw.stills.length);
    video.stills=raw.stills.map(frame=>{
      requireValue(typeof frame==="string");readCinema(frame,true);return frame;
    });
  }
  if(cover!==undefined){
    requireValue(typeof cover==="string");posterPixels(cover);video.cover=cover;
  }
  if(trailer!==undefined){
    requireValue(trailer!==cid);
    video.trailer=root(trailer);
  }
  if(episode!==undefined){
    fields(episode,["name","season","number"]);
    const {name,season,number}=episode;
    requireValue(typeof season==="number"&&Number.isInteger(season)&&season>=1&&season<=99&&
      typeof number==="number"&&Number.isInteger(number)&&number>=1&&number<=999);
    video.episode={name:text(name,32),season,number};
  }
  return video;
}
function readArt(raw:unknown):ChannelArt{
  requireValue(record(raw));
  fields(raw,["bio",...["banner","featured"].filter(k=>Object.hasOwn(raw,k))]);
  const art:ChannelArt={bio:raw.bio===""?"":text(raw.bio,220)};
  if(raw.banner!==undefined){
    requireValue(typeof raw.banner==="string");
    posterPixels(raw.banner,true);
    art.banner=raw.banner;
  }
  if(raw.featured!==undefined)art.featured=root(raw.featured);
  return art;
}
export function videoToken(token:string){
  const raw=readUnverified(token);
  return record(raw)&&Object.hasOwn(raw,"video");
}
async function inspect(token:string,profile:Profile,via:string,now:number):Promise<VideoRecord>{
  requireValue(token.length<=11200);
  const raw=readUnverified(token);
  const branding=record(raw)&&Object.hasOwn(raw,"art");
  fields(raw,["publisher","profile","issued","alias","cid","video",...(branding?["art"]:[])]);
  const {publisher,issued}=raw;
  requireValue(raw.profile===profile&&typeof publisher==="string"&&typeof issued==="number"&&
    Number.isSafeInteger(issued)&&issued>now-ttl&&issued<=now+120000);
  await verify(type,token,publisher);
  if(branding)requireValue(raw.cid==="channel"&&raw.video===null);
  const cid=branding?"channel":root(raw.cid);
  const art=branding?raw.art===null?null:readArt(raw.art):undefined;
  const video=raw.video===null?null:readVideo(raw.video,cid);
  if(video?.premiere)requireValue(video.premiere<=issued+30*day);
  if(!video&&!art)requireValue(raw.alias==="");
  const body={publisher,profile,issued,cid,video,...(branding?{art}:{}),alias:video||art?text(raw.alias,32):""};
  return {token,via,body,id:await fingerprint(publisher),key:"video:"+publisher+":"+cid};
}
export function visibleVideo(row:VideoRecord,marks:ReputationEntry[],now:number){
  const {cid,video,issued,art}=row.body;
  return issued>now-ttl&&issued<=now+120000&&!!(video||art)&&!marks.some(m=>m.mark!=="trusted"&&
    [cid,video?.trailer,video?.poster,art?.featured,row.id,row.via.slice(0,64)].includes(m.id));
}
export function purgeVideos(index:Index,now:number){
  // Истёкшие собственные выпуски остаются редактируемыми только на устройстве автора.
  if(index.films)index.films=index.films.filter(r=>r.body.issued>now-ttl||(!r.via&&(r.body.video||r.body.art)));
}
export function unlinkVideos(index:Index,peer:string){
  if(index.films)index.films=index.films.filter(r=>r.via!==peer||!(r.body.video||r.body.art));
}
export async function publishVideo(index:Index,profile:Profile,cmd:VideoAction,marks:ReputationEntry[],now=Date.now()){
  const key=index.key??await keypair();
  if(cmd.op==="branding"){
    const old=index.films?.find(r=>!r.via&&r.body.cid==="channel");
    requireValue(cmd.issued===(old?.body.issued??0),"Оформление уже изменено. Откройте канал заново.");
    const art=cmd.art===null?null:readArt(cmd.art);
    requireValue(art||old?.body.art);
    if(art?.featured)requireValue(index.films?.some(r=>!r.via&&r.body.cid===art.featured&&visibleVideo(r,marks,now)),
      "Выберите действующий выпуск своего канала.");
    const issued=Math.max(now,(old?.body.issued??0)+1);
    const token=await sign(type,{profile,publisher:key.x,issued,alias:art?text(cmd.alias,32):"",cid:"channel",video:null,art},key);
    const row=await inspect(token,profile,"",now);
    if(art&&cmd.renew)row.renewUntil=now+30*day;
    index.key=key;
    index.films=[row,...(index.films??[]).filter(r=>r!==old)];
    return;
  }
  const mine=(index.films??[]).filter(r=>!r.via&&r.body.cid!=="channel");
  const old=mine.find(r=>r.body.cid===cmd.cid);
  requireValue(cmd.issued===(old?.body.issued??0),"Выпуск уже изменён. Откройте его заново.");
  requireValue(!!old||mine.length<libraryCapacity,"Нет свободных мест. Снятые выпуски резервируют место до трёх суток.");
  const cid=root(cmd.cid);
  const video=cmd.video===null?null:readVideo(cmd.video,cid);
  requireValue(video||old?.body.video);
  if(video){
    video.premiere??=old?.body.video?.premiere??old?.body.issued??now;
    requireValue(video.premiere<=now+(cmd.renew?30:3)*day,"Проверьте дату премьеры и срок объявления.");
  }
  const alias=video?text(cmd.alias,32):"";
  if(video?.episode){
    const e=video.episode;
    requireValue(!mine.some(r=>{
      const other=r.body.video?.episode;
      return r!==old&&other&&other.name.normalize("NFC").toLocaleLowerCase("ru")===e.name.normalize("NFC").toLocaleLowerCase("ru")&&
        e.season===other.season&&e.number===other.number;
    }),"Этот номер серии уже занят в выбранном сезоне.");
  }
  const issued=Math.max(now,(old?.body.issued??0)+1);
  const token=await sign(type,{profile,publisher:key.x,issued,alias,cid,video},key);
  requireValue(token.length<=11200,"Сократите описание или уберите обложку. Выпуск слишком велик для обмена.");
  const row=await inspect(token,profile,"",now);
  requireValue(!video||visibleVideo(row,marks,now),"Проверьте отметки репутации записи, постера и трейлера.");
  if(video&&cmd.renew)row.renewUntil=now+30*day;
  index.key=key;
  index.films=[row,...(index.films??[]).filter(r=>r!==old)];
}
export async function maintainVideos(index:Index,profile:Profile,primary:boolean,marks:ReputationEntry[],now:number){
  for(const row of index.films??[]){
    const {issued,video,cid,alias}=row.body;
    if(row.via||issued<=now-ttl)continue;
    if(row.body.art){
      const art=row.body.art,remove=!primary||!visibleVideo(row,marks,now);
      const unpin=art.featured&&!index.films?.some(r=>!r.via&&r.body.cid===art.featured&&visibleVideo(r,marks,now));
      if(remove||row.renewUntil&&row.renewUntil>now&&issued<=now-2*day){
        const next=remove?null:{...art};
        if(unpin&&next)delete next.featured;
        await publishVideo(index,profile,{op:"branding",issued,alias,art:next},marks,now);
        if(next)index.films![0].renewUntil=row.renewUntil;
      }
      continue;
    }
    if(!video)continue;
    if(!primary||!visibleVideo(row,marks,now)){
      await publishVideo(index,profile,{op:"video",issued,cid,alias:"",video:null},marks,now);
    }else if(row.renewUntil&&row.renewUntil>now&&issued<=now-2*day){
      await publishVideo(index,profile,{op:"video",issued,cid,alias,video,renew:true},marks,now);
      index.films![0].renewUntil=row.renewUntil;
    }
  }
}
export async function receivedVideos(index:Index,profile:Profile,peer:string,tokens:string[],now:number){
  const rows=await Promise.all(tokens.map(token=>inspect(token,profile,peer,now)));
  requireValue(new Set(rows.map(r=>r.key)).size===rows.length);
  const next=(index.films??[]).slice();
  for(const row of rows){
    if(row.body.publisher===index.key?.x)continue;
    const at=next.findIndex(r=>r.key===row.key);
    if(at>=0&&next[at].body.issued>=row.body.issued)continue;
    const brand=row.body.cid==="channel";
    const same=next.filter(r=>r.via&&(r.body.cid==="channel")===brand);
    if(at<0&&same.length>=(brand?32:96))continue;
    if(next[at]?.via!==peer&&same.filter(r=>r.via===peer).length>=(brand?16:libraryCapacity)&&
      (at<0||row.body.video||row.body.art))continue;
    if(row.body.video||row.body.art){
      const remote=next.filter((r,i)=>r.via&&i!==at);
      if(new TextEncoder().encode(JSON.stringify([...remote,row])).length>1024*1024)continue;
    }
    if(at>=0)next[at]=row;else next.push(row);
  }
  return next;
}
export function videoSources(index:Index,sources:PublicSource[],marks:ReputationEntry[],now:number):LibraryView{
  const result:LibraryView={};
  const items=(index.films??[]).slice().sort((a,b)=>b.body.issued-a.body.issued);
  for(const row of items){
    const {alias,publisher,profile,issued,cid,video}=row.body;
    if(cid==="channel"){
      if(!row.via)result.brand={alias,issued,art:row.body.art??null,renewUntil:row.renewUntil};
      continue;
    }
    if(!video){
      if(!row.via&&issued>now-ttl)(result.withdrawn??={})[cid]=issued;
      continue;
    }
    const edition={cid,alias,issued,video};
    if(!row.via)(result.library??=[]).push({...edition,renewUntil:row.renewUntil});
    if(!visibleVideo(row,marks,now))continue;
    let channel=row.via?sources.find(s=>s.id===row.id):result.channel;
    if(!channel){
      channel={publisher,profile,id:row.id,alias,issued,items:[]};
      if(row.via)sources.push(channel);else result.channel=channel;
    }
    (channel.films??=[]).push(edition);
    // В общую ленту и поиск входит только краткая проекция подписанного выпуска.
    const e=video.episode;
    const label=(e?e.name+" · S"+String(e.season).padStart(2,"0")+"E"+String(e.number).padStart(2,"0")+" · ":"")+video.title;
    const title="▶ "+(video.short?"▸ ":"")+(video.genre?"[#"+video.genre+"] ":"")+label;
    // В старом формате начальные маркеры #, ♫ и ▸ означают иной канал или вид медиа.
    const safeTitle=/^▶ (?:#|♫ |▸ )/.test(title)&&!video.short?"▶ «"+label+"»":title;
    channel.items=[...channel.items.filter(i=>i.cid!==cid),{cid,title:safeTitle}];
  }
  for(const row of items){
    const {alias,art}=row.body;
    if(!art||!visibleVideo(row,marks,now))continue;
    const channel=row.via?sources.find(s=>s.id===row.id):result.channel;
    if(!channel?.films?.length)continue;
    channel.art={...art};
    if(!channel.films.some(f=>f.cid===art.featured))delete channel.art.featured;
    channel.alias=alias;
  }
  return result;
}
