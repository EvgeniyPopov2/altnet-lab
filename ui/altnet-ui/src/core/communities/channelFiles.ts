import type {ProfileView} from "../identity/accountService";
import {offlineUntil,active,canRead,hosted,samePeer,type Peer,type Store} from "./rooms";
import {allows,rights} from "./management";
import {visible,writes,portalWrite} from "./server";
import {keeperFor} from "./keepers";

export type ChannelTarget=Peer & {scope:string; canSend:boolean; canReceive:boolean; label:string};
export function channelTargets(state:Store,owner:ProfileView,root:Peer,tag:string,channel:number){
  const targets:ChannelTarget[]=[];
  function add(p:Peer,a:number,b:number,canSend:boolean,canReceive:boolean){
    const c=owner.contacts.find(x=>x.id===p.id);
    if(!c||!active(c,p)||(!canSend&&!canReceive))return;
    // Версия прав обеих сторон не даёт старому файлу попасть в новое приглашение.
    const scope=[tag,root.id,root.device,channel,Math.min(a,b),Math.max(a,b)].join(":");
    targets.push({id:p.id,device:p.device,label:c.callsign,scope,canSend,canReceive});
  }
  if(root.id===owner.id){
    if(!owner.primary||root.device!==owner.deviceId)return targets;
    const h=hosted(state,tag),c=h.channels.find(v=>v.id===channel);
    if(h.outgoing)return targets;
    if(c)for(const m of h.members)if(visible(h,m,c))add(m,1,m.epoch,true,h.group?allows(rights(h,m),"post"):writes(h,m,c,true));
  }else{
    const b=state.inbox.find(x=>samePeer(root,x)&&x.packet.kind==="board"&&x.packet.tag===tag)?.packet;
    if(b?.kind!=="board"||b.offer||b.role==="removed"||!b.channels.some(c=>c.id===channel&&canRead(b.role,c)))return targets;
    const write=b.group?allows(b.access,"post")&&offlineUntil(state,b,root,b.epoch)<=Date.now():portalWrite(b,channel,true);
    add(root,1,b.epoch,write,true);
    if(b.portal||b.group&&(!b.expires||b.expires<=Date.now()))return targets;
    for(const l of b.links??[]){
      const k=keeperFor(state,tag,root,l);
      if(k?.seen&&k.epoch===b.epoch&&k.target===l.epoch&&l.channels.includes(channel))
        add(l,b.epoch,l.epoch,write,!b.group||allows(l.access,"post")&&offlineUntil(state,b,root,l.epoch)<=Date.now());
    }
  }
  return targets;
}
