export type LocalLetter={id:string;to:string;subject:string;text:string;fileKind?:string;time:number};
export type LetterInput={id:string;to:string;subject:string;text:string;fileKind?:string;file?:{kind:string;bytes:ArrayBuffer}};
export type MailRules={enabled:boolean;blocked:string[];allowed:string[]};
export type MailBook={sent:LocalLetter[];drafts:LocalLetter[];rules:MailRules};
export type Folder={key:string;label:string;kind:string};
export type Login="gmail"|"yandex"|"password"|"microsoft"|"domain";
export type MailBox={email:string;imap:string;smtp:string;gateway:string;auth?:Login;clientId?:string;local?:MailBook};

export function freshBook():MailBook{
  return {sent:[],drafts:[],rules:{enabled:true,allowed:[],blocked:[]}};
}
export function localCopy(d:LetterInput):LocalLetter{
  return {id:d.id,to:d.to,subject:d.subject,text:d.text,time:Date.now(),fileKind:d.file?.kind??d.fileKind};
}
export function record(book:MailBook,d:LetterInput,sent:boolean):MailBook{
  const drafts=book.drafts.filter(x=>x.id!==d.id);
  if(!sent)return {...book,drafts:[localCopy(d),...drafts]};
  return {...book,drafts,sent:[localCopy(d),...book.sent]};
}
export function findLocal(rows:LocalLetter[],value:string){
  const needle=value.toLowerCase().trim();
  return rows.filter(x=>[x.to,x.subject,x.text].some(v=>v.toLowerCase().includes(needle)));
}
export function rule(rules:MailRules,sender:string,action:"block"|"allow"|"forget"):MailRules{
  const key=sender.toLowerCase();
  if(!key)throw Error();
  const allowed=rules.allowed.filter(s=>s!==key),blocked=rules.blocked.filter(s=>s!==key);
  if(action==="allow")allowed.push(key);
  if(action==="block")blocked.push(key);
  return {...rules,allowed,blocked};
}
export function spamReason(row:{sender:string;hints?:string[]},rules:MailRules){
  const key=row.sender.toLowerCase();
  if(rules.blocked.includes(key))return "Ваш список спама";
  if(!rules.enabled||rules.allowed.includes(key))return "";
  return row.hints?.join(" · ")??"";
}
// Никакие локальные письма, правила или исходные имена файлов не уходят в IPC.
export function networkBox(box:MailBox){
  const {email,imap,smtp,gateway,auth="password",clientId=""}=box;
  return {email,imap,smtp,gateway,auth,clientId:auth==="password"?"":clientId};
}

export function settings(input:MailBox):MailBox{
  const box=networkBox(input);
  box.email=box.email.trim();
  box.imap=box.imap.trim().toLowerCase();
  box.smtp=box.smtp.trim().toLowerCase();
  box.gateway=box.gateway.trim().toLowerCase();
  box.clientId=box.clientId.trim();
  const domain=box.email.split("@")[1]?.toLowerCase();
  if(!/^[a-zA-Z0-9_+.%=-]{1,64}@[a-zA-Z0-9.-]{3,189}$/.test(box.email) ||
     ![box.imap,box.smtp,domain].every(s=>
       s.length<=253&&/^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/.test(s)&&
       !/\.(alt|onion|internal|local|localhost|invalid)$/.test(s)) ||
     !/^0?2[0-9a-f]{2}:[0-9a-f:]{2,35}$/.test(box.gateway))throw Error();
  if(!["password","microsoft","domain","gmail","yandex"].includes(box.auth))throw Error();
  if(box.auth!=="password"&&!/^[a-zA-Z0-9._-]{3,128}$/.test(box.clientId))throw Error();
  if(box.auth==="gmail"&&(!/^\d+(?:-[a-zA-Z0-9_-]+)?\.apps\.googleusercontent\.com$/.test(box.clientId)||
    box.imap!=="imap.gmail.com"||box.smtp!=="smtp.gmail.com"))throw Error();
  if(box.auth==="yandex"&&(!/^[a-f0-9]{32}$/.test(box.clientId)||
    box.imap!=="imap.yandex.com"||box.smtp!=="smtp.yandex.com"))throw Error();
  if(box.auth==="microsoft"&&(!/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(box.clientId)||
    box.imap!=="outlook.office365.com"||!["smtp.office365.com","smtp-mail.outlook.com"].includes(box.smtp)))throw Error();
  if(box.auth==="domain"&&(box.imap!=="imap."+domain||box.smtp!=="smtp."+domain))throw Error();
  return {...box,local:input.local??freshBook()};
}
