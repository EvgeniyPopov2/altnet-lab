import {workspaceRecords} from "../nativeWorkspaceRecords";
import {localTranslate,wantsTranslation,type Language} from "./localTranslation";

export type WebState={remember:boolean;language:Language|"off";count:number;
  log:{host:string;at:number}[];rules:[string,"block"|"skip"][]};

export function publicWebsite(raw:string){
  if(!raw||raw.length>2048||!/^https:\/\/[^/@:?#\\]+(?:[/?#]|$)/i.test(raw)||/[\s\\]/u.test(raw)||[...raw].some(c=>c.charCodeAt(0)<32||c.charCodeAt(0)===127))throw Error();
  const url=new URL(raw);
  if(!/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]$/.test(url.hostname)||
     url.hostname.length>253||/\.(localhost|local|internal|intranet|onion|alt|arpa|test|invalid|lan|home|i2p)$/.test(url.hostname)||
     url.href.length>2048||url.username||url.password||url.port)throw Error();
  return url;
}
// Адреса и идентификаторы AltNet никогда не превращаем в запрос к поисковику.
export function internetDestination(input:string){
  const q=input.trim();
  if(!q||q.length>2048||/[\x00-\x1f\x7f\\]/.test(q))throw Error();
  if(/^https:\/\//i.test(q))return publicWebsite(q).href;
  if(/^[^\s/]+\.[^\s/?#]+(?:[/?#]|$)/u.test(q))return publicWebsite("https://"+q).href;
  if(/[:@/#]|(?:^|[^a-z0-9])(?:b[a-z2-7]{40,}|Qm[1-9A-HJ-NP-Za-km-z]{44})\b|\.(?:alt|onion|local|internal|lan)\b/i.test(q)
    ||q.length>256||/^\d+(?:\.\d+)*$/.test(q))throw Error();
  return publicWebsite("https://duckduckgo.com/?q="+encodeURIComponent(q)).href;
}
export async function torWeb(op:"put"|"read"|"start"|"delete"|"configure"|"stop",key:string,value?:unknown){
  const api=workspaceRecords();
  const win=window.altNetSecurity?.torWeb;
  if(!api?.linuxSites&&!win)throw Error();
  const result=win?await win(op,key,value):(await api!.batch("tor-sites",[{op,key,value}]))[0];
  if(op==="start"||op==="stop"){if(result!==true)throw Error();return;}
  return result as WebState;
}

export async function translateArticle(rows:string[],target:Language,signal:AbortSignal){
  if(rows.length>600||rows.some(t=>typeof t!=="string"||t.length>1200)||rows.join("").length>48000)throw Error();
  const source=[...new Set(rows.filter(t=>wantsTranslation(t,target)))];
  if(!source.length)return "";
  const result=await localTranslate(source,target,signal);
  const map=new Map(source.map((s,i)=>[s,result[i]]));
  return rows.map(t=>map.get(t)??t).join("\n\n");
}

// Получаем только строки из верхнего документа. Идентификатор задания выдаёт Gecko.
export function bindTorReader(){
  if(window.location.protocol!=="resource:"||window.location.hostname!=="altnet-workspace")return;
  const api=window.altNetRecords;
  if(!api?.linuxSites&&!window.altNetSecurity?.torWeb)return;
  let controller:AbortController|undefined;
  const cancel=()=>{controller?.abort();controller=undefined;};
  const start=(event:Event)=>{
    cancel();
    const {token,lang,rows}=(event as CustomEvent).detail??{};
    if(typeof token!=="string"||!["ru","en"].includes(lang)||!Array.isArray(rows))return;
    controller=new AbortController();
    const {signal}=controller;
    void translateArticle(rows,lang,AbortSignal.any([signal,AbortSignal.timeout(60000)]))
      .catch(()=>null).then(value=>{
        if(!signal.aborted)return torWeb("put",token,value);
      }).catch(()=>{ /* Документ или сеанс сменился. */ });
  };
  window.addEventListener("altnet-tor-translate",start);
  window.addEventListener("pagehide",cancel);
  return ()=>{cancel();window.removeEventListener("altnet-tor-translate",start);window.removeEventListener("pagehide",cancel);};
}
