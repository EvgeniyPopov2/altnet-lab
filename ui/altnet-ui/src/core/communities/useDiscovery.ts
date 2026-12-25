import {useEffect,useState} from "react";
import {accountService,type Profile,type ProfileView} from "../identity/accountService";
import type {NetworkView} from "./catalogue";

const empty:NetworkView={links:[],sources:[],pending:0};
export function useDiscovery(profile:Profile,owner:ProfileView){
  const [sample,update]=useState<{owner:ProfileView;view:NetworkView;warning?:string}>();
  useEffect(()=>{
    let live=true,timer=0,sequence=0;
    async function read(sync=false){
      const seq=++sequence;
      try{
        const {view}=await accountService.discovery(profile,owner.id,sync?{op:"sync"}:undefined);
        if(!live||seq!==sequence)return;
        update({owner,view});
        window.clearTimeout(timer);
        if(view.links.length||view.own||view.channel)timer=window.setTimeout(()=>void read(true),view.pending?18000:60000);
      }catch{
        if(!live||seq!==sequence)return;
        // Не показываем копии при ошибке проверки локальной записи.
        const view=sync?await accountService.discovery(profile,owner.id).then(r=>r.view,()=>empty):empty;
        if(!live||seq!==sequence)return;
        update({owner,view,warning:sync?"Обмен приостановлен. Проверьте маршрут и разрешение.":"Каталог недоступен. Проверьте профиль и свободное место."});
        window.clearTimeout(timer);timer=window.setTimeout(()=>void read(sync),60000);
      }
    }
    const wake=()=>void read();
    const storage=(event:StorageEvent)=>{if(!event.key||event.key.startsWith("altnet.discovery."))wake();};
    wake();
    window.addEventListener("altnet:directory",wake);
    window.addEventListener("storage",storage);
    return ()=>{live=false;window.clearTimeout(timer);window.removeEventListener("altnet:directory",wake);window.removeEventListener("storage",storage);};
  },[profile,owner]);
  return sample?.owner===owner?sample:{owner,view:empty,warning:undefined};
}