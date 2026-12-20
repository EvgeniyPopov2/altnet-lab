import type {Draft} from "./letter";
import {checkLetter,validBox,validId} from "./letter";
import type {Row} from "./mailbox";

export type Mark={folder?:"archive"|"spam"|"trash"|"normal";star?:boolean;important?:boolean;until?:number;labels?:string[]};
export type Editing=Draft&{key:string;updated:number};
export type Planned={draft:Editing;at:number;state:"waiting"|"sending"|"uncertain";auto?:boolean;archive?:string};
export type Rule={key:string;sender:string;match:string;files:boolean;label:string;action:"label"|"star"|"important"|"archive"|"spam"|"read"};
export type Tag={key:string;name:string;color:string};
export type Snippet={key:string;name:string;text:string};
export type Settings={
  acceptSearch:boolean;relaySearch:boolean;chainSearch:boolean;
  chainMail:boolean;forwardMail:boolean;mailQuota:number;
  theme:"inherit"|"midnight"|"paper"|"forest";density:"roomy"|"compact";pane:"right"|"single";
  pages:number;snippets:boolean;hover:boolean;group:boolean;sort:"date"|"unread"|"important"|"old";
  advance:"list"|"next"|"previous";readAfter:number;undo:number;hotkeys:boolean;sendArchive:boolean;
  font:"system"|"serif"|"mono";size:number;markup:boolean;autosave:boolean;quote:boolean;quick:boolean;
  signature:string;replySignature:string;signatures:Snippet[];templates:Snippet[];
  alerts:"off"|"all"|"important";background:boolean;interval:number;remind:number;
  boxes:string[];primary:string;tags:Tag[];rules:Rule[];blocked:string[];
  vacation:{enabled:boolean;since:number;start:string;end:string;subject:string;text:string};
};
export type Storage={
  settings:Settings;drafts:Editing[];plans:Planned[];answered:Record<string,number>;
};
export const defaults=():Settings=>({
  acceptSearch:false,relaySearch:false,chainSearch:false,chainMail:false,forwardMail:false,mailQuota:32,
  theme:"inherit",density:"roomy",pane:"right",pages:25,snippets:true,hover:true,group:true,sort:"date",
  advance:"list",readAfter:0,undo:5,hotkeys:false,sendArchive:false,font:"system",size:16,markup:true,
  autosave:true,quote:true,quick:true,signature:"",replySignature:"",signatures:[],templates:[],
  alerts:"off",background:false,interval:45,remind:0,boxes:[],primary:"",tags:[],rules:[],blocked:[],
  vacation:{enabled:false,since:0,start:"",end:"",subject:"Сейчас я вне сети",text:""}
});
export const uid=()=>crypto.randomUUID();
export const localDate=(time:number)=>{
  const d=new Date(time);
  return new Date(time-d.getTimezoneOffset()*60000).toISOString().slice(0,16);
};
export const myBox=(row:Row)=>(row.sent?row.via?.from:row.via?.to)??"";
export const theirBox=(row:Row)=>(row.sent?row.via?.to:row.via?.from)??"";
const safe=(v:unknown,n:number)=>typeof v==="string"&&v.length<=n;
function requireValue(test:unknown,msg="Проверьте параметры почты."):asserts test{
  if(!test)throw Error(msg);
}
function unique(list:string[],max:number){
  requireValue(Array.isArray(list)&&list.length<=max&&new Set(list).size===list.length&&list.every(s=>safe(s,64)&&s.trim()));
}
export function checkConfig(c:Settings){
  const basic=defaults();
  for(const [k,v] of Object.entries(basic))if(typeof v==="boolean")requireValue(typeof c[k as keyof Settings]==="boolean");
  requireValue([16,32,64,128,256].includes(c.mailQuota));
  requireValue(["inherit","midnight","paper","forest"].includes(c.theme)&&["roomy","compact"].includes(c.density)&&
    ["right","single"].includes(c.pane)&&[10,25,50,100].includes(c.pages)&&["date","unread","important","old"].includes(c.sort)&&
    ["list","next","previous"].includes(c.advance)&&[-1,0,3,10,30].includes(c.readAfter)&&[0,5,10,20,30].includes(c.undo)&&
    ["system","serif","mono"].includes(c.font)&&[14,16,18,20].includes(c.size)&&["all","important","off"].includes(c.alerts)&&
    [0,45,120,300,900].includes(c.interval)&&[0,1,3,7].includes(c.remind));
  unique(c.boxes,24);
  requireValue(c.boxes.every(validBox)&&(!c.primary||c.boxes.includes(c.primary)),"Проверьте адрес отправителя.");
  unique(c.blocked,500);
  requireValue(c.blocked.every(validId));
  for(const group of [c.tags,c.rules,c.signatures,c.templates])unique(group.map(x=>x.key),100);
  unique(c.tags.map(t=>t.name.trim().toLowerCase()),100);
  for(const t of c.tags)requireValue(/^#[a-f0-9]{6}$/i.test(t.color)&&safe(t.name,32));
  for(const s of [...c.signatures,...c.templates])requireValue(safe(s.name,40)&&s.name.trim()&&safe(s.text,4000)&&s.text.trim(),"Укажите название и текст.");
  for(const key of [c.signature,c.replySignature])requireValue(key===""||c.signatures.some(s=>s.key===key));
  for(const r of c.rules){
    requireValue((r.sender===""||validId(r.sender))&&safe(r.match,120)&&typeof r.files==="boolean"&&(r.sender||r.files||r.match.trim()),
      "Задайте отправителя, слова или наличие вложений.");
    requireValue(["label","star","important","archive","spam","read"].includes(r.action)&&
      (r.label?c.tags.some(t=>t.key===r.label):r.action!=="label"),"Выберите ярлык фильтра.");
  }
  const v=c.vacation;
  requireValue(typeof v.enabled==="boolean"&&Number.isSafeInteger(v.since)&&v.since>=0&&safe(v.subject,140)&&safe(v.text,4000));
  for(const date of [v.start,v.end])requireValue(date===""||(/^\d{4}-\d\d-\d\d$/.test(date)&&Number.isFinite(Date.parse(date))));
  requireValue(!v.end||v.end>=v.start,"Дата окончания раньше начала.");
  if(v.enabled){
    requireValue(v.since>0&&v.subject.trim()&&v.text.trim(),"Заполните тему и текст автоответа.");
    checkLetter({subject:v.subject,text:v.text,files:[]});
  }
}
export function checkDraft(d:Draft){
  requireValue(safe(d.subject,160)&&safe(d.text,24000)&&safe(d.address,120)&&(d.device===""||validId(d.device))&&
    (d.boundId===undefined||validId(d.boundId))&&(!d.from||validBox(d.from))&&(!d.reply||validId(d.reply)),"Повреждён черновик.");
}
export function checkStorage(s:Storage){
  checkConfig(s.settings);
  unique([...s.drafts,...s.plans.map(p=>p.draft)].map(d=>d.key),500);
  for(const d of [...s.drafts,...s.plans.map(p=>p.draft)]){
    checkDraft(d);
    requireValue(Number.isSafeInteger(d.updated));
  }
  for(const p of s.plans){
    requireValue(Number.isSafeInteger(p.at)&&["waiting","sending","uncertain"].includes(p.state)&&
      (p.auto===undefined||typeof p.auto==="boolean")&&(!p.archive||validId(p.archive)));
    checkLetter({subject:p.draft.subject,text:p.draft.text,files:[]});
  }
  for(const [id,t] of Object.entries(s.answered))requireValue(validId(id)&&Number.isSafeInteger(t));
}
export function applyRules(row:Row,c:Settings):Row{
  if(row.sent||row.folder==="trash")return row;
  if(c.blocked.includes(row.issuer))return {...row,folder:"spam",until:0};
  const result={...row};
  for(const r of c.rules){
    if((r.sender&&r.sender!==row.issuer)||(r.files&&!row.files.length)||
      !(row.subject+"\n"+row.text).toLowerCase().includes(r.match.trim().toLowerCase()))continue;
    if(r.label)result.labels=[...new Set([...(result.labels??[]),r.label])];
    if(r.action==="spam")return {...result,folder:"spam",until:0};
    if(r.action==="archive")result.folder="archive";
    else if(r.action!=="label")result[r.action]=true;
  }
  return result;
}
export const visible=(row:Row)=>row.folder!=="spam"&&row.folder!=="trash";
export function matchesFolder(row:Row,folder:string,now:number){
  if(!visible(row))return row.folder===folder;
  const sleeping=(row.until??0)>now;
  switch(folder){
    case "inbox":return !row.sent&&!sleeping&&row.folder!=="archive";
    case "sent":return row.sent;
    case "archive":return row.folder==="archive";
    case "snoozed":return sleeping;
    case "star":return !!row.star;
    case "important":return !!row.important;
    case "all":return true;
    default:return folder.startsWith("tag:")&&!!row.labels?.includes(folder.slice(4));
  }
}
export function matchesSearch(r:Row,query:string,contact:string){
  const q=query.toLowerCase().match(/"[^"]+"|\S+/g)??[];
  const person=contact.toLowerCase()+" "+r.issuer+"@mail.alt "+theirBox(r);
  const text=person+" "+r.subject.toLowerCase()+" "+r.text.toLowerCase();
  return q.every(token=>{
    if(token==="has:file")return !!r.files.length;
    if(token==="is:unread")return !r.read;
    if(token==="is:starred")return !!r.star;
    if(token.startsWith("from:"))return !r.sent&&person.includes(token.slice(5));
    if(token.startsWith("to:"))return r.sent&&person.includes(token.slice(3));
    if(token.startsWith("subject:"))return r.subject.toLowerCase().includes(token.slice(8));
    return text.includes(token.replace(/^"|"$/g,""));
  });
}
// Не склеиваем одноимённые письма и никогда не следуем ссылке на другого участника.
export function threads(rows:Row[]){
  const byId=new Map(rows.map(r=>[r.id,r]));
  const groups=new Map<string,Row[]>();
  const root=new Map<string,string>();
  for(const row of rows){
    let p=row;
    const visited=new Set<string>();
    while(p.via?.reply&&!visited.has(p.id)){
      visited.add(p.id);
      const parent=byId.get(p.via.reply);
      if(!parent||parent.issuer!==row.issuer||parent.device!==row.device||myBox(parent)!==myBox(row)||theirBox(parent)!==theirBox(row))break;
      p=parent;
      if(root.has(p.id))break;
    }
    const key=root.get(p.id)??p.id;
    for(const id of visited)root.set(id,key);
    root.set(row.id,key);
    if(!groups.has(key))groups.set(key,[]);
    groups.get(key)!.push(row);
  }
  return (r:Row)=>groups.get(root.get(r.id)??"")??[r];
}
export function canRespond(row:Row,c:Settings,last:number,now:number){
  const v=c.vacation,today=localDate(now).slice(0,10),sent=row.expires-7*86400000;
  return v.enabled&&!row.sent&&visible(row)&&!row.via?.auto&&!c.blocked.includes(row.issuer)&&
    sent>=v.since&&(!last||now-last>=4*86400000)&&(!v.start||today>=v.start)&&(!v.end||today<=v.end)&&
    (!myBox(row)||c.boxes.includes(myBox(row)));
}
