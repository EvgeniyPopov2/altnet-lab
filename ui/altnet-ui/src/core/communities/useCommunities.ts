import {useEffect,useMemo,useRef,useState} from "react";
import {accountService,type AccountSnapshot,type Profile} from "../identity/accountService";
import {useChannels} from "./useChannels";
import {directory,type Membership} from "./directory";

type List={scope:string;ids:string[];error?:boolean};
export function useCommunities(account:AccountSnapshot,profile:Profile,panic:boolean){
  const owner=!panic&&account.status==="unlocked"?account.profiles?.[profile]:undefined;
  const id=owner?.id, scope=id?profile+":"+id+":"+owner.deviceId:"";
  const [list,setList]=useState<List>();
  const [retry,refresh]=useState(0);
  const epoch=useRef(0);
  useEffect(()=>{
    const generation=++epoch.current;
    if(id){
      void accountService.memberships(profile,id).then(ids=>{
        if(generation===epoch.current)setList({scope,ids});
      }).catch(()=>{
        if(generation===epoch.current)setList({scope,ids:[],error:true});
      });
    }else queueMicrotask(()=>{if(generation===epoch.current)setList(undefined);});
    return ()=>{epoch.current=generation+1;};
  },[id,scope,profile,retry]);
  const saved=scope&&list?.scope===scope?list:undefined;
  const marks=account.reputation?.[profile];
  const rows=useMemo(()=>owner?directory(owner,saved?.ids??[],marks??[]):[],[owner,saved,marks]);
  const available=new Set(rows.map(c=>c.id));
  const missing=saved?.ids.filter(id=>!available.has(id))??[];
  async function change(action:Membership){
    if(!id||!saved||saved.error)throw Error();
    const generation=epoch.current;
    const ids=await accountService.memberships(profile,id,action);
    if(generation!==epoch.current)throw Error();
    setList({scope,ids});
  }
  const channels=useChannels({owner,profile,scope,rows});
  return {owner,profile,scope,rows,channels,missing,change,ready:!!saved&&!saved.error,error:saved?.error,
    retry:()=>refresh(n=>n+1)};
}
export type Communities=ReturnType<typeof useCommunities>;
