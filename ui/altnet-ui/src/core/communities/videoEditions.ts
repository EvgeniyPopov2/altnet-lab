import {base64url} from "multiformats/bases/base64";
import {boundedText,fields,fingerprint,keypair,readUnverified,record,requireValue,sign,verify} from "../identity/accountCrypto";
import type {Profile} from "../identity/accountRoster";
import type {ReputationEntry} from "../identity/reputation";
import {parseSiteRoot} from "../sites/siteCid";
import type {Index,PublicSource} from "./catalogue";
import {videoGenres} from "./waveList";
import {compressPalette} from "./album";

export const posterWidth=48,posterHeight=27,libraryCapacity=48;
const type="altnet-channel-video-v1+jws",day=86400000,ttl=3*day;
export type Episode={name:string;season:number;number:number};
export type VideoDetails={title:string;description:string;genre:string;short:boolean;trailer?:string;cover?:string;episode?:Episode};
export type Edition={cid:string;issued:number;alias:string;video:VideoDetails};
export type VideoAction={op:"video";cid:string;issued:number;alias:string;video:VideoDetails|null;renew?:boolean};
type Signed={profile:Profile;publisher:string;issued:number;alias:string;cid:string;video:VideoDetails|null};
export type VideoRecord={token:string;body:Signed;via:string;key:string;id:string;renewUntil?:number};
export type VideoArchive={films?:VideoRecord[]};
export type LibraryView={channel?:PublicSource;withdrawn?:Record<string,number>;library?:Array<Edition&{renewUntil?:number}>};

export function posterPixels(cover:string){
  const length=48+posterWidth*posterHeight/2;
  requireValue(typeof cover==="string"&&cover.length===1+Math.ceil(length*4/3));
  const raw=base64url.decode(cover);
  requireValue(raw.length===length&&base64url.encode(raw)===cover);
  return raw;
}
export async function makePoster(file:File){
  const {cdrSanitizeUpload}=await import("../security/cdr");
  const clean=await cdrSanitizeUpload(file);
  const image=await createImageBitmap(clean.file);
  try{
    const canvas=document.createElement("canvas");
    canvas.width=posterWidth;canvas.height=posterHeight;
    const ctx=canvas.getContext("2d")!;
    ctx.fillStyle="#151922";ctx.fillRect(0,0,canvas.width,canvas.height);
    const scale=Math.min(image.width/canvas.width,image.height/canvas.height);
    const w=canvas.width*scale,h=canvas.height*scale;
    ctx.imageSmoothingQuality="high";
    ctx.drawImage(image,(image.width-w)/2,(image.height-h)/2,w,h,0,0,canvas.width,canvas.height);
    return compressPalette(ctx.getImageData(0,0,canvas.width,canvas.height).data,canvas.width*canvas.height);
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
  fields(raw,["title","description","genre","short",...["episode","cover","trailer"].filter(k=>Object.hasOwn(raw,k))]);
  const {title,description,genre,short,cover,trailer,episode}=raw;
  requireValue(typeof short==="boolean"&&typeof genre==="string"&&(!genre||Object.hasOwn(videoGenres,genre)));
  const video:VideoDetails={title:text(title,80),description:description===""?"":text(description,360),genre,short};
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
export function videoToken(token:string){
  const raw=readUnverified(token);
  return record(raw)&&Object.hasOwn(raw,"video");
}
async function inspect(token:string,profile:Profile,via:string,now:number):Promise<VideoRecord>{
  requireValue(token.length<=3200);
  const raw=readUnverified(token);
  fields(raw,["publisher","profile","issued","alias","cid","video"]);
  const {publisher,issued}=raw;
  requireValue(raw.profile===profile&&typeof publisher==="string"&&typeof issued==="number"&&
    Number.isSafeInteger(issued)&&issued>now-ttl&&issued<=now+120000);
  await verify(type,token,publisher);
  const cid=root(raw.cid);
  const video=raw.video===null?null:readVideo(raw.video,cid);
  if(!video)requireValue(raw.alias==="");
  const body={publisher,profile,issued,cid,video,alias:video?text(raw.alias,32):""};
  return {token,via,body,id:await fingerprint(publisher),key:"video:"+publisher+":"+cid};
}
export function visibleVideo(row:VideoRecord,marks:ReputationEntry[],now:number){
  const {cid,video,issued}=row.body;
  return issued>now-ttl&&issued<=now+120000&&!!video&&!marks.some(m=>m.mark!=="trusted"&&
    [cid,video.trailer,row.id,row.via.slice(0,64)].includes(m.id));
}
export function purgeVideos(index:Index,now:number){
  // Истёкшие собственные выпуски остаются редактируемыми только на устройстве автора.
  if(index.films)index.films=index.films.filter(r=>r.body.issued>now-ttl||(!r.via&&r.body.video));
}
export function unlinkVideos(index:Index,peer:string){
  if(index.films)index.films=index.films.filter(r=>r.via!==peer||!r.body.video);
}
export async function publishVideo(index:Index,profile:Profile,cmd:VideoAction,marks:ReputationEntry[],now=Date.now()){
  const key=index.key??await keypair();
  const mine=(index.films??[]).filter(r=>!r.via);
  const old=mine.find(r=>r.body.cid===cmd.cid);
  requireValue(cmd.issued===(old?.body.issued??0),"Выпуск уже изменён. Откройте его заново.");
  requireValue(!!old||mine.length<libraryCapacity,"Нет свободных мест. Снятые выпуски резервируют место до трёх суток.");
  const cid=root(cmd.cid);
  const video=cmd.video===null?null:readVideo(cmd.video,cid);
  requireValue(video||old?.body.video);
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
  requireValue(token.length<=3200,"Сократите описание или уберите обложку. Выпуск слишком велик для обмена.");
  const row=await inspect(token,profile,"",now);
  requireValue(!video||visibleVideo(row,marks,now),"Проверьте отметки репутации записи и трейлера.");
  if(video&&cmd.renew)row.renewUntil=now+30*day;
  index.key=key;
  index.films=[row,...(index.films??[]).filter(r=>r!==old)];
}
export async function maintainVideos(index:Index,profile:Profile,primary:boolean,marks:ReputationEntry[],now:number){
  for(const row of index.films??[]){
    const {issued,video,cid,alias}=row.body;
    if(row.via||!video||issued<=now-ttl)continue;
    if(!primary||!visibleVideo(row,marks,now)){
      await publishVideo(index,profile,{op:"video",issued,cid,alias:"",video:null},marks,now);
    }else if(row.renewUntil&&row.renewUntil>now&&issued<=now-2*day){
      await publishVideo(index,profile,{op:"video",issued,cid,alias,video},marks,now);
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
    if(at<0&&next.filter(r=>r.via).length>=96)continue;
    if(next[at]?.via!==peer&&next.filter(r=>r.via===peer).length>=libraryCapacity&&
      (at<0||row.body.video))continue;
    if(at>=0)next[at]=row;else next.push(row);
  }
  return next;
}
export function videoSources(index:Index,sources:PublicSource[],marks:ReputationEntry[],now:number):LibraryView{
  const result:LibraryView={};
  const items=(index.films??[]).slice().sort((a,b)=>b.body.issued-a.body.issued);
  for(const row of items){
    const {alias,publisher,profile,issued,cid,video}=row.body;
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
  return result;
}
