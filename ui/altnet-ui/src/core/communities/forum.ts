import {boundedText,bytes,fields,requireValue as check} from "../identity/accountCrypto";
import type {Channel,Hosted} from "./rooms";

export const icons=["💬","📌","🎧","💡","📣","🎮","🛠","🎬","✨","📚","📅","🌿"];
export type Group={name:string;about:string;icon:number};
type Section={id:number;channel:number};
export type Thread=Section & {name:string;icon:number;closed:boolean;pin:boolean};
type Card=Section & {topic:number;title:string;own:boolean;self:boolean;rev:number};
export type Survey=Card & {options:string[];multi:boolean;closed:boolean;mine:number[];counts:number[];total:number};
export type Tasks=Card & {items:{label:string;done:boolean;rev:number}[]};
export type Forum={topics:Thread[];polls:Survey[];lists:Tasks[]};
// Только в зашифрованном хранилище владельца. Не входит в Board или резервные копии участников.
export type Book={id:number;by:string;last:string;sealed?:true;votes:{by:string;choices:number[]}[]}[];
export type Move=
 | {kind:"topic";id:number;name:string;icon:number}
 | {kind:"pin"|"lock";id:number;value:boolean}
 | {kind:"poll";topic:number;title:string;options:string[];multi:boolean}
 | {kind:"tasks";topic:number;title:string;items:string[]}
 | {kind:"vote";id:number;choices:number[]}
 | {kind:"close"|"delete"|"erase";id:number}
 | {kind:"item";id:number;index:number;rev:number;label:string}
 | {kind:"tick";id:number;index:number;rev:number;done:boolean};

const int=(n:number,max=Number.MAX_SAFE_INTEGER)=>Number.isSafeInteger(n)&&n>=0&&n<=max;
const key=(n:number)=>int(n)&&n>0;
const flag=(x:unknown)=>typeof x==="boolean";
function title(v:string,len=90){boundedText(v,len,"Название");}
function strings(v:string[],min:number,max:number,len:number){
  check(Array.isArray(v)&&v.length>=min&&v.length<=max,"Проверьте количество строк.");
  v.forEach(x=>title(x,len));
  check(new Set(v.map(x=>x.toLowerCase())).size===v.length,"Строки должны отличаться.");
}
function choices(a:number[],n=8,multi=true){
  check(Array.isArray(a)&&a.length<=(multi?n:1)&&a.every(x=>int(x,n-1))&&new Set(a).size===a.length,"Недопустимый выбор.");
}
export function checkGroup(g:Group){
  fields(g,["name","about","icon"]);title(g.name,35);
  if(g.about!=="")boundedText(g.about,160,"Описание");
  check(int(g.icon,icons.length-1));
}
export function checkMove(m:Move){
  if(m.kind==="topic"){
    fields(m,["kind","id","name","icon"]);title(m.name,36);
    check(int(m.id)&&int(m.icon,icons.length-1));
  }else if(m.kind==="poll"||m.kind==="tasks"){
    title(m.title);check(int(m.topic));
    if(m.kind==="poll"){
      fields(m,["kind","topic","title","options","multi"]);check(flag(m.multi));strings(m.options,2,8,58);
    }else{
      fields(m,["kind","topic","title","items"]);strings(m.items,1,16,96);
    }
  }else{
    check(key(m.id));
    if(m.kind==="vote"){fields(m,["kind","id","choices"]);choices(m.choices);}
    else if(m.kind==="lock"||m.kind==="pin"){fields(m,["kind","id","value"]);check(flag(m.value));}
    else if(m.kind==="item"||m.kind==="tick"){
      fields(m,["kind","id","index","rev",m.kind==="tick"?"done":"label"]);
      check(int(m.index,16)&&key(m.rev));
      if(m.kind==="tick")check(flag(m.done));else if(m.label!=="")title(m.label,96);
    }else{check(m.kind==="close"||m.kind==="delete"||m.kind==="erase");fields(m,["kind","id"]);}
  }
}
export function checkForum(f:Forum,channels:Channel[],seq:number){
  fields(f,["topics","polls","lists"]);
  check(Array.isArray(f.topics)&&Array.isArray(f.polls)&&Array.isArray(f.lists)&&
    f.topics.length<=32&&f.polls.length+f.lists.length<=32&&bytes(JSON.stringify(f)).length<=10500,
    "В группе мало места. Удалите завершённые опросы или списки.");
  const ids=new Set<number>();
  function section(s:Section){
    check(key(s.id)&&s.id<=seq&&!ids.has(s.id)&&channels.some(c=>c.id===s.channel));ids.add(s.id);
  }
  for(const t of f.topics){
    fields(t,["id","channel","name","icon","closed","pin"]);section(t);title(t.name,36);
    check(flag(t.closed)&&flag(t.pin)&&int(t.icon,icons.length-1));
  }
  const base=["id","channel","topic","title","rev","own","self"];
  function card(c:Card){
    section(c);title(c.title);check(flag(c.own)&&flag(c.self)&&key(c.rev)&&c.rev>=c.id&&c.rev<=seq);
    check(c.topic===0||f.topics.some(t=>t.id===c.topic&&t.channel===c.channel));
  }
  for(const p of f.polls){
    fields(p,[...base,"options","multi","closed","mine","counts","total"]);card(p);
    strings(p.options,2,8,58);check(flag(p.closed)&&flag(p.multi)&&int(p.total,257));
    choices(p.mine,p.options.length,p.multi);
    check(Array.isArray(p.counts)&&p.counts.length===p.options.length&&p.counts.every((x,i)=>int(x,p.total)&&(!p.mine.includes(i)||x>0)));
    const n=p.counts.reduce((a,b)=>a+b,0);check(p.multi?n>=p.total:n===p.total);
  }
  for(const list of f.lists){
    fields(list,[...base,"items"]);card(list);
    check(Array.isArray(list.items));strings(list.items.map(x=>x.label),1,16,96);
    for(const i of list.items){fields(i,["label","done","rev"]);check(flag(i.done)&&key(i.rev)&&i.rev<=list.rev);}
  }
}
const identity=(s:string)=>typeof s==="string"&&/^[a-f0-9]{64}$/.test(s);
export function checkBook(f:Forum,b:Book){
  const cards=[...f.polls,...f.lists];
  check(Array.isArray(b)&&b.length===cards.length&&new Set(b.map(r=>r.id)).size===b.length);
  for(const row of b){
    fields(row,["id","by","last","votes",...("sealed" in row?["sealed"]:[])]);check(identity(row.by)&&identity(row.last)&&cards.some(c=>c.id===row.id)&&Array.isArray(row.votes));
    const poll=f.polls.find(p=>p.id===row.id);
    // После смены управляющего сохраняются только итоги закрытых опросов.
    if("sealed" in row){check(row.sealed===true&&poll?.closed&&!row.votes.length);continue;}
    check(row.votes.length===(poll?.total??0)&&new Set(row.votes.map(v=>v.by)).size===row.votes.length);
    const counts=poll?.options.map(()=>0);
    for(const v of row.votes){
      fields(v,["by","choices"]);check(poll&&counts&&identity(v.by)&&v.choices.length);
      choices(v.choices,poll.options.length,poll.multi);for(const n of v.choices)counts[n]++;
    }
    check(!poll||counts?.every((n,i)=>n===poll.counts[i]));
  }
}
export function visibleForum(h:Hosted,channels:Channel[],by:string):Forum|undefined{
  if(!h.forum)return;
  const show=(s:Section)=>channels.some(c=>c.id===s.channel);
  const info=(c:Card)=>h.book!.find(r=>r.id===c.id)!;
  const f={topics:h.forum.topics.filter(show),
    polls:h.forum.polls.filter(show).map(p=>({...p,own:info(p).by===by,self:info(p).last===by,mine:info(p).votes.find(v=>v.by===by)?.choices??[]})),
    lists:h.forum.lists.filter(show).map(l=>({...l,own:info(l).by===by,self:info(l).last===by}))};
  return f.topics.length||f.polls.length||f.lists.length?f:undefined;
}
export function writable(f:Forum|undefined,channel:number,topic:number){
  return topic===0||!!f?.topics.some(t=>t.channel===channel&&t.id===topic&&!t.closed);
}
// Ни имя, ни идентификатор автора не берутся из команды. by — проверенная сторона конверта.
export function changeForum(h:Hosted,channel:number,m:Move,by:string,role:"owner"|"moderator"|"writer"):Hosted{
  checkMove(m);check(h.channels.some(c=>c.id===channel));
  const denied="Недостаточно прав или объект изменился.";
  const mod=role!=="writer",own=role==="owner",rev=h.seq;
  if(m.kind==="erase"){
    check(mod&&h.posts.some(p=>p.id===m.id&&p.channel===channel),denied);
    return {...h,posts:h.posts.filter(p=>p.id!==m.id)};
  }
  const f:Forum=structuredClone(h.forum??{topics:[],polls:[],lists:[]});
  let b:Book=structuredClone(h.book??[]);
  let posts=h.posts;
  if(m.kind==="topic"){
    check(mod,denied);
    check(!f.topics.some(t=>t.channel===channel&&t.id!==m.id&&t.name.toLowerCase()===m.name.toLowerCase()),"Такая тема уже есть.");
    if(m.id){
      const t=f.topics.find(x=>x.id===m.id&&x.channel===channel);check(t,denied);
      t.name=m.name;t.icon=m.icon;
    }else f.topics.push({id:rev,channel,name:m.name,icon:m.icon,closed:false,pin:false});
  }else if(m.kind==="poll"||m.kind==="tasks"){
    check(writable(f,channel,m.topic),"Тема закрыта.");
    const card={id:rev,channel,topic:m.topic,title:m.title,own,self:own,rev};
    if(m.kind==="poll")f.polls.push({...card,options:m.options,multi:m.multi,closed:false,counts:m.options.map(()=>0),mine:[],total:0});
    else f.lists.push({...card,items:m.items.map(label=>({label,done:false,rev}))});
    b.push({id:rev,by,last:by,votes:[]});
  }else{
    const t=f.topics.find(x=>x.id===m.id&&x.channel===channel);
    const p=f.polls.find(x=>x.id===m.id&&x.channel===channel);
    const l=f.lists.find(x=>x.id===m.id&&x.channel===channel);
    const row=b.find(r=>r.id===m.id);
    if(t){
      check(mod,denied);
      if(m.kind==="pin")t.pin=m.value;
      else if(m.kind==="lock")t.closed=m.value;
      else{
        check(m.kind==="delete",denied);
        f.topics=f.topics.filter(x=>x!==t);f.polls=f.polls.filter(x=>x.topic!==t.id);
        f.lists=f.lists.filter(x=>x.topic!==t.id);posts=posts.filter(x=>x.topic!==t.id||x.channel!==channel);
      }
    }else{
      const card=p??l;
      check(row&&card,denied);
      const manage=mod||row.by===by;
      card.self=own;row.last=by;
      if(m.kind==="delete"){
        check(manage,denied);f.polls=f.polls.filter(x=>x!==p);f.lists=f.lists.filter(x=>x!==l);
      }else if(m.kind==="close"){
        check(p&&manage&&!p.closed,denied);p.closed=true;p.rev=rev;
      }else{
        check(writable(f,channel,card.topic),"Тема закрыта.");
        if(m.kind==="vote"){
          check(p&&!p.closed,"Опрос завершён.");choices(m.choices,p.options.length,p.multi);
          row.votes=row.votes.filter(v=>v.by!==by);
          if(m.choices.length)row.votes.push({by,choices:m.choices});
          p.total=row.votes.length;p.counts=p.options.map((_,i)=>row.votes.filter(v=>v.choices.includes(i)).length);
          if(own)p.mine=m.choices;
          p.rev=rev;
        }else{
          check(l&&(m.kind==="tick"||m.kind==="item"),denied);
          const item=l.items[m.index];
          if(m.kind==="tick"){
            check(item&&item.rev===m.rev,denied);
            item.done=m.done;item.rev=rev;
          }else{
            check(manage&&l.rev===m.rev&&m.index<=l.items.length,denied);
            if(!m.label){check(item&&l.items.length>1,denied);l.items.splice(m.index,1);}
            else l.items[m.index]={label:m.label,done:false,rev};
            // После сдвига индексов старая отметка не должна попасть на соседний пункт.
            for(const i of l.items)i.rev=rev;
          }
          l.rev=rev;
        }
      }
    }
  }
  b=b.filter(r=>[...f.lists,...f.polls].some(x=>x.id===r.id));
  checkForum(f,h.channels,rev);checkBook(f,b);
  check(bytes(JSON.stringify(f)).length<=9200,"Лимит группы. Завершите и удалите старые опросы или списки.");
  return {...h,forum:f,book:b,posts};
}
