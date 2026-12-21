import {workspaceRecords} from "../nativeWorkspaceRecords";

export const destinations=[
  ["YouTube","www.youtube.com","Видео"],["TikTok","www.tiktok.com","Клипы"],
  ["SoundCloud","soundcloud.com","Музыка"],["Twitch","www.twitch.tv","Эфиры"],
  ["VK Видео","vkvideo.ru","Видео"],["Яндекс Музыка","music.yandex.ru","Музыка"]
] as const;

// Закладки хранят канонический адрес без кодов приглашения, рекламных и служебных параметров.
export function mediaLink(value:string){
  if(typeof value!=="string"||value.length>1024||!/^[\x21-\x7e]+$/.test(value)||/[\\%]/.test(value.split(/[?#]/)[0]))throw Error();
  const url=new URL(value);
  if(url.username||url.password||url.port||url.protocol!=="https:")throw Error();
  const domain=url.hostname.replace(/^(www|m)\./,""),path=url.pathname;
  if(domain==="youtube.com"||domain==="youtu.be"){
    const id=domain==="youtu.be"?path.slice(1):path==="/watch"?url.searchParams.get("v"):path.match(/^\/(?:shorts|live)\/([\w-]+)$/)?.[1];
    if(id&&/^[\w-]{11}$/.test(id))return "https://www.youtube.com/watch?v="+id;
  }
  if(domain==="tiktok.com"&&/^\/@[\w.-]{1,48}\/video\/\d{8,26}$/.test(path))return "https://www.tiktok.com"+path;
  if(domain==="soundcloud.com"&&/^\/[\w-]{1,100}\/(?:sets\/)?[\w-]{1,140}$/.test(path))return "https://soundcloud.com"+path;
  if(domain==="twitch.tv"&&/^\/(?:videos\/\d{1,20}|[\w]{2,36})$/.test(path))return "https://www.twitch.tv"+path;
  if(domain==="vkvideo.ru"&&/^\/video-?\d+_\d+$/.test(path))return "https://vkvideo.ru"+path;
  if(domain==="music.yandex.ru"&&/^\/album\/\d+(?:\/track\/\d+)?$/.test(path))return "https://music.yandex.ru"+path;
  const home=destinations.find(d=>d[1].replace(/^www\./,"")===domain);
  if(home&&path==="/")return "https://"+home[1]+"/";
  throw Error();
}
export async function openMediaTab(url:string,profile:"anon"|"fast"){
  const api=workspaceRecords();
  if(!api?.linuxSites||profile!=="anon")throw Error();
  const [ok]=await api.batch("media-tab",[{op:"start",key:mediaLink(url)}]);
  if(ok!==true)throw Error();
}
