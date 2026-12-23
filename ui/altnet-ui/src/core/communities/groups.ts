import {dropCopy} from "./groupArchive";
import type {ProfileView} from "../identity/accountService";
import {requireValue} from "../identity/accountCrypto";
import type {Community} from "./directory";
import type {Group} from "./forum";
import {active,boardFrom,checkedStore,samePeer,type Peer,type Store} from "./rooms";
import {defaults,roomKey,type RoomKey,type Settings} from "./alerts";

export type GroupRow=Pick<Community,"person"|"id"|"tag"|"mine"|"joined"|"name">&{group:Group;device:string};
export function joined(state:Store,peer:Peer,tag:string,epoch:number){
  return state.enroll?.find(e=>samePeer(e,peer)&&e.tag===tag&&e.epoch===epoch)?.joined;
}
export function enrollGroup(state:Store,peer:Peer,tag:string,epoch:number,accept:boolean){
  const b=boardFrom(state,tag,peer);
  requireValue(b?.group&&b.epoch===epoch&&b.role!=="removed"&&joined(state,peer,tag,epoch)!==false,"Приглашение устарело.");
  const enroll=[...(state.enroll??[]).filter(e=>e.id!==peer.id||e.tag!==tag),
    {id:peer.id,device:peer.device,tag,epoch,joined:accept}];
  if(accept)return checkedStore({...state,enroll});
  return checkedStore({...state,enroll,copies:dropCopy(state,tag,peer),streams:state.streams?.filter(s=>s.host||s.tag!==tag||!samePeer(peer,s))??[],
    keepers:state.keepers?.filter(k=>k.tag!==tag||!samePeer(peer,k.root))??[],
    watches:state.watches?.filter(w=>w.tag!==tag||peer.id!==w.id)??[]});
}
export function groups(owner:ProfileView,state:Store):GroupRow[]{
  const rows:GroupRow[]=[];
  if(owner.primary)for(const h of state.hosted)if(h.group){
    rows.push({id:owner.id+":"+h.tag,tag:h.tag,mine:true,person:owner,device:owner.deviceId,group:h.group,name:h.group.name,joined:true});
  }
  for(const l of state.inbox){
    const p=l.packet,person=owner.contacts.find(c=>c.id===l.id);
    if(p.kind!=="board"||!p.group||state.hosted.some(h=>h.group&&p.tag===h.tag)||p.role==="removed"||!person||!active(person,l))continue;
    const accepted=joined(state,l,p.tag,p.epoch);
    if(accepted!==false)rows.push({id:l.id+":"+p.tag,tag:p.tag,mine:false,person,device:l.device,
      group:p.group,name:p.group.name,joined:!!accepted});
  }
  return rows;
}
export function watchRoom(state:Store,key:RoomKey,seen?:number,settings?:Settings){
  const old=state.watches?.find(w=>roomKey(w)===roomKey(key));
  const next={id:key.id,tag:key.tag,channel:key.channel,seen:Math.max(old?.seen??0,seen??0),settings:settings??old?.settings??defaults};
  if(JSON.stringify(old)===JSON.stringify(next))return state;
  return checkedStore({...state,watches:[...(state.watches??[]).filter(w=>w!==old),next]});
}
