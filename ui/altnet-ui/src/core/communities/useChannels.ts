import {useEffect,useRef,useState} from "react";
import {useMailboxStatus} from "../../components/identity/useMailboxStatus";
import {accountService} from "../identity/accountService";
import type {Profile,ProfileView} from "../identity/accountService";
type CommunitiesBase={owner?:ProfileView;profile:Profile;scope:string;rows:Community[]};
import type {Community} from "./directory";
import {groups} from "./groups";
import {lease} from "./management";
import {mirrorReady} from "./keepers";
import {readyPacket,type Store} from "./rooms";

export function receivedBoard(store:Store|undefined,row:Pick<Community,"person"|"tag">){
  return store?.inbox.find(l=>l.packet.kind==="board"&&!!l.packet.group===("group" in row)&&l.packet.tag===row.tag&&l.id===row.person.id&&
    row.person.devices.some(d=>d.id===l.device&&!d.revoked));
}

export function useChannels({owner,profile,scope,rows}:Pick<CommunitiesBase,"owner"|"profile"|"scope"|"rows">){
  const [sample,set]=useState<{scope:string;state?:Store}>();
  const {status,refresh}=useMailboxStatus(!!owner&&profile==="anon",owner?.revision);
  const cursor=useRef(0);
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
  const state=current?.state;
  // В очереди остаётся только свежая версия каждой изменённой группы.
  // Сама рассылка, как и для текста, требует заранее включённой связи.
  const dirty=owner?.primary?state?.hosted.filter(h=>h.council&&h.archive&&h.archive.live!==h.seq)
    .map(h=>h.tag+"-"+h.seq).join(","):undefined;
  useEffect(()=>{
    if(!dirty||!id)return;
    const timer=window.setTimeout(async()=>{
      for(const row of dirty.split(",")){
        const [tag,version]=row.split("-");
        try{await accountService.rooms(profile,id,{op:"archive",tag,version:Number(version)});}
        catch{ /* Не публикуем старую копию. Состояние видно владельцу в совете. */ }
      }
    },3500);
    return ()=>window.clearTimeout(timer);
  },[dirty,id,profile]);
  // При активном основном профиле обновляем допуск даже в тихих группах.
  useEffect(()=>{
    if(!state||!id||!owner?.primary)return;
    const groups=state.hosted.filter(h=>(h.group||h.server?.autonomous)&&!h.outgoing&&h.members.some(m=>m.mesh||m.office));
    if(!groups.length)return;
    const tick=()=>{
      const now=Date.now();
      const elapsed=(seq:number,t?:number)=>!!t&&t>seq&&t<=now;
      const next=groups.find(h=>now-h.seq>=lease/2||h.members.some(m=>elapsed(h.seq,m.pause?.until))||
        h.server?.seats.some(m=>elapsed(h.seq,m.until))||
        h.passes?.some(p=>p.applied&&elapsed(h.seq,p.expires)));
      if(next)void accountService.rooms(profile,id,{op:"edit",tag:next.tag,edit:{op:"renew"}}).catch(()=>{});
    };
    const timer=window.setInterval(tick,60000);
    const first=window.setTimeout(tick,600);
    return ()=>{window.clearInterval(timer);window.clearTimeout(first);};
  },[state,owner,id,profile]);
  useEffect(()=>{
    if(!id||!state?.streams?.length)return;
    const all=owner?[...rows,...groups(owner,state)]:rows;
    const queue=state.streams.filter(s=>all.some(r=>r.joined&&r.mine===s.host&&r.tag===s.tag&&
      (s.host||r.person.id===s.id))&&readyPacket(state,s));
    const keepers=state.keepers?.filter(k=>all.some(r=>r.joined&&!r.mine&&r.tag===k.tag&&
      r.person.id===k.root.id)&&mirrorReady(state,k))??[];
    if(!queue.length&&!keepers.length)return;
    let live=true,timer:number,backoff=1400;
    async function flush(){
      if(!id||!live)return;
      // По одному локальному сохранению. Отказ одного маршрута не останавливает остальные.
      // Отключённый владелец не блокирует постановку копий в очередь.
      // После очередного обновления доски продолжаем обход с прежнего места.
      const pending=[...keepers,...queue];
      for(let index=0;index<pending.length;index++){
        if(!live)return;
        const s=pending[cursor.current%pending.length];
        cursor.current=(cursor.current+1)%pending.length;
        try{
          await accountService.rooms(profile,id,{op:"sync",tag:s.tag,...("root" in s?{root:s.root,host:false}:{host:s.host}),peer:{id:s.id,device:s.device}});
        }catch{ /* Очередь остаётся зашифрованной до возврата маршрута. */ }
      }
      if(live){
        timer=window.setTimeout(flush,backoff);
        backoff=Math.min(backoff*2,20000);
      }
    }
    timer=window.setTimeout(flush,90);
    return ()=>{live=false;window.clearTimeout(timer);};
  },[id,profile,rows,state,owner]);
  return {state,error:!!current&&!current.state,status,refresh};
}
