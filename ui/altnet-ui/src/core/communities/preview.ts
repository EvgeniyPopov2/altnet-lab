import type {Board,Entry,Peer,Store} from "./rooms";
import {samePeer,streamFor} from "./rooms";
import {allowedCopy} from "./keepers";
import {permitted} from "./management";

// Только временное представление. Не записываем предположения в подписанный
// снимок владельца и не пересчитываем чужие голоса по неполной информации.
export function previewGroup(state:Store,b:Board,root:Peer,contacts:Peer[],now:number){
  const events:{entry:Entry;actor:string}[]=[];
  for(const k of state.keepers??[]){
    if(k.tag!==b.tag||!samePeer(root,k.root)||!contacts.some(c=>samePeer(c,k)))continue;
    for(const entry of k.saved)if(entry.move&&allowedCopy(b,k,entry,false,now))events.push({entry,actor:k.id});
  }
  for(const entry of streamFor(state,b.tag,root,false)?.pending??[]){
    if(entry.move&&b.access&&permitted(b.access,entry,false,now))events.push({entry,actor:""});
  }
  const drafts:{entry:Entry;actor:string}[]=[];
  if(!events.length)return {feed:b,drafts,count:0};
  const feed=structuredClone(b);
  let count=0;
  events.sort((a,c)=>a.entry.id-c.entry.id||a.actor.localeCompare(c.actor));
  for(const item of events){
    const {entry:e}=item,m=e.move!;
    const f=feed.forum;
    if(m.kind==="vote")continue;
    if(m.kind==="tick"){
      const task=f?.lists.find(x=>x.channel===e.channel&&x.id===m.id)?.items[m.index];
      if(!task||task.rev!==m.rev)continue;
      task.done=m.done;
    }else if(m.kind==="erase"){
      feed.posts=feed.posts.filter(p=>p.id!==m.id||p.channel!==e.channel);
    }else if(m.kind==="tasks"||m.kind==="poll"||m.kind==="topic"&&!m.id){
      drafts.push(item);
    }else if(m.kind==="pin"||m.kind==="lock"||m.kind==="topic"){
      const t=f?.topics.find(x=>x.id===m.id&&x.channel===e.channel);
      if(!t)continue;
      if(m.kind==="lock")t.closed=m.value;
      if(m.kind==="pin")t.pin=m.value;
      if(m.kind==="topic"){t.name=m.name;t.icon=m.icon;}
    }else continue;
    count++;
  }
  return {feed,drafts,count};
}
