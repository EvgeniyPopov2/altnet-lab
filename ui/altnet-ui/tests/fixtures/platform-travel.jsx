// Только изолированное окно Vite. Внешняя доставка и публикация отключены.
import {createRoot} from "react-dom/client";
import {useState} from "react";
import ExploreDiscover from "../../src/screens/ExploreDiscover";
import VideoHub from "../../src/screens/VideoHub";
import {accountService} from "../../src/core/identity/accountService";
import {editShelf,emptyShelf,videoSelection} from "../../src/core/sites/movieShelf";
import "../../src/index.css";

function mount(view){
  const host=document.createElement("main");
  host.style.height="100vh";document.body.appendChild(host);
  createRoot(host).render(view);
}
export function catalog(clips){
  const owner=accountService.getSnapshot().profiles.anon;
  const [a,b]=owner.contacts;
  const tag="c123456789012345",peer=a.id+":"+a.devices[0].id;
  const row={id:owner.id+":"+tag,person:owner,mine:true,joined:true,trusted:true,name:"Концерты",topic:"m",cid:clips[0].cid,tag};
  const events=[1,2,3,4].map(id=>({id,channel:1,title:"Сеанс "+id,detail:"Афиша",start:Date.now()+id*3600000,duration:20}));
  const state={hosted:[{tag,channels:[{id:1,name:"Зал"}],server:{events}}],inbox:[]};
  const sources=clips.reduce((rows,clip,i)=>{
    const source=rows[Math.floor(i/4)]??={id:(10+rows.length).toString(16).padStart(64,"0"),alias:"Канал "+i,issued:Date.now(),items:[]};
    source.items.push(videoSelection(clip));
    return rows;
  },[]);
  const comment={cid:clips[0].cid,alias:"Море",author:b.id,key:"c",issued:Date.now(),text:"Начинаем"};
  window.actions=[];
  const log=(op,value)=>window.actions.push([op,value]);
  function Catalog(){
    const [opened,open]=useState(false),[error,fail]=useState(true),[offline,stop]=useState(true);
    const [view,set]=useState({sources,talk:true,comments:[comment],links:[]});
    const [blocked,block]=useState(false),[listed,list]=useState(true);
    window.listCommunity=list;
    window.blockAuthor=block;
    const [data,save]=useState({...emptyShelf(),following:sources.map(c=>c.id)});
    accountService.discovery=async(mode,id,command)=>{
      if(id!==owner.id||mode!=="anon")throw Error("Неверный профиль");
      const {op}=command;
      log(op,command.end);
      if(op==="prepare"){
        if(command.peer!==peer)throw Error("Неверный получатель");
        return {send:async()=>{log("send",command.end);set(v=>({...v,links:command.end?[]:[peer]}));}};
      }
      if(op==="sync")return {view};
      if(op==="unlink"&&command.peer===peer)set(v=>({...v,links:[]}));
      else if(op==="mute"&&command.author===b.id)set(v=>({...v,muted:command.hide?[b.id]:[],comments:command.hide?[]:[comment]}));
      else throw Error("Нет такого действия");
      return {view};
    };
    const hub={profile:"anon",owner:opened?owner:undefined,ready:true,rows:listed?[row]:[],missing:[],error,retry:()=>fail(false),
      channels:{state,error:offline,refresh:()=>stop(false)}};
    const media={directoryState:{view},data,marks:blocked?[{kind:"person",id:a.id,mark:"blocked"}]:[],error:"",
      change:action=>save(v=>editShelf(v,action)),play:(list,i)=>log("play",[list[i].cid,list.length,!!list[i].radio])};
    return <ExploreDiscover openProfile={()=>{log("profile",true);open(true);}} onOpenServer={(...args)=>log("open",args)} onMedia={tab=>log("tab",tab)} hub={hub} media={media}/>;
  }
  mount(<Catalog/>);
}
export function video(){
  const show=()=>{window.profileOpened=true;};
  mount(<VideoHub servers={[]} profile="anon" back={id=>{window.server=id;}} initialTag={"a".repeat(64)+":c123456789012345"} openProfile={show}/>);
}
