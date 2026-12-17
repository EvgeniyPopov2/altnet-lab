import {useEffect,useRef,useState} from "react";
import {useMailboxStatus} from "../../components/identity/useMailboxStatus";
import {accountService} from "../identity/accountService";
import type {Communities} from "./useCommunities";
import type {Community} from "./directory";
import type {Store} from "./rooms";

export function receivedBoard(store:Store|undefined,row:Community){
  return store?.inbox.find(l=>l.packet.kind==="board"&&l.packet.tag===row.tag&&l.id===row.person.id&&
    row.person.devices.some(d=>d.id===l.device&&!d.revoked));
}

export function useChannels({owner,profile,scope}:Communities){
  const [sample,set]=useState<{scope:string;state?:Store}>();
  const {status,refresh}=useMailboxStatus(!!owner&&profile==="anon",owner?.revision);
  const seen=useRef(new Set<string>());
  const id=owner?.id;
  useEffect(()=>{
    if(!id)return;
    let live=true,seq=0;
    seen.current=new Set();
    function read(){
      const generation=++seq;
      if(id)void accountService.rooms(profile,id).then(({state})=>{
        if(live&&generation===seq)set({scope,state});
      }).catch(()=>{if(live&&generation===seq)set({scope});});
    }
    read();
    window.addEventListener("altnet:rooms",read);
    window.addEventListener("storage",read);
    return ()=>{live=false;window.removeEventListener("altnet:rooms",read);window.removeEventListener("storage",read);};
  },[scope,profile,id,owner]);
  useEffect(()=>{
    if(!id||profile!=="anon"||!status)return;
    const tokens=new Set<string>();
    for(const p of status.peers){
      if(!p.cards||p.state!=="paired")continue;
      for(const token of p.letters??[]){
        tokens.add(token);
        if(seen.current.has(token))continue;
        void accountService.rooms(profile,id,{op:"incoming",id:p.issuer,device:p.device,token})
          .catch(()=>tokens.delete(token));
      }
    }
    seen.current=tokens;
  },[id,profile,status,owner]);
  const current=sample?.scope===scope?sample:undefined;
  return {state:current?.state,error:!!current&&!current.state,status,refresh};
}
