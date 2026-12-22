import {useContext,useEffect,useState,type ReactNode} from "react";
import {QueueContext} from "../downloadContext";
import {startDialogs} from "../../core/identity/dialogSync";
import {workspaceRecords} from "../../core/nativeWorkspaceRecords";
import type {ContactPreview,Profile} from "../../core/identity/accountService";
import {useReplica} from "./useReplica";
import {timeline,channel} from "../../core/identity/dialog";
import StoryFeed from "./StoryFeed";
import "./dialogs.css";

export function DialogAgent({profile,origin}:{profile:Profile;origin:string}){
  const queue=useContext(QueueContext);
  useEffect(()=>{
    if(!workspaceRecords()?.linuxSites)return;
    return startDialogs(profile,origin,()=>{
      const s=queue?.snapshot(),r=s?.resources;
      if(s?.call||s?.budget?.blocked||r?.hold||r?.full)return 0;
      return profile==="anon"||s?.active||s?.limit||r?.weak||r?.flags.length?1:2;
    });
  },[queue,profile,origin]);
  return null;
}
export function DialogList({profile,contacts,search,children}:{profile:Profile;contacts:ContactPreview[];search:string;
  children:(person:ContactPreview,subtitle:string)=>ReactNode}){
  const {data}=useReplica(profile);
  const [tab,select]=useState("*");
  const folders=new Set<string>();
  const all=contacts.map(person=>{
    const prefs=data?.preferences[person.id];
    const folder=prefs?.folder??"";
    if(folder&&!prefs?.archive)folders.add("f:"+folder);
    const lines=data?.messages.filter(r=>r.contact===person.id)??[];
    const pairs=new Map(lines.map(r=>[r.origin+r.device,r]));
    const rows=[...pairs.values()].flatMap(r=>timeline(channel(lines,r.origin,r)));
    const unread=rows.filter(r=>!r.sent&&!r.seen).length;
    const time=rows.reduce((t,r)=>Math.max(t,r.event.time),0);
    const label=person.callsign+(unread?"  ·  "+unread+" новых":folder?"  ·  "+folder:"  ·  Проверен");
    return {folder:"f:"+folder,person,archive:!!prefs?.archive,time,label};
  });
  const current=tab.startsWith("f:")&&!folders.has(tab)?"*":tab;
  return <>
    {contacts.length>0&&<StoryFeed profile={profile}/>}
    {contacts.length>0&&<div className="dm-folders">
      {["*",...folders,"arch"].map(f=><button key={f} type="button" aria-pressed={current===f} onClick={()=>select(f)}>
        {f==="*"?"Чаты":f==="arch"?"Архив":f.slice(2)}</button>)}
    </div>}
    {all.filter(({person:p,archive,folder})=>(current==="arch"?archive:!archive&&(current==="*"||folder===current))&&
      (p.displayName+" "+p.callsign).toLocaleLowerCase("ru-RU").includes(search.trim().toLocaleLowerCase("ru-RU")))
      .sort((a,b)=>b.time-a.time).map(({person,label})=>children(person,label))}
  </>;
}
