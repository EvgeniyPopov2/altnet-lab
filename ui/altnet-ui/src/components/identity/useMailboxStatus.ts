import { useCallback, useEffect, useState } from "react";
import { nativePanel, type MailStatus } from "../../core/security/panelPolicy";

// Один опрос родителя для состояния своих устройств и доставки контактам.
export function useMailboxStatus(enabled:boolean, revision?:number) {
  const api=enabled && nativePanel() && typeof window!=="undefined" ? window.altNetSecurity : undefined;
  const [sample,setSample]=useState<{status:MailStatus|null; revision?:number; request:number}>();
  const [request,setRequest]=useState(0);
  const refresh=useCallback(()=>setRequest(n=>n+1),[]);
  useEffect(()=>{
    if(!api?.mailStatus)return;
    let active=true, reading=false, timer:number|undefined;
    async function read(){
      if(!active || reading)return;
      reading=true;
      window.clearTimeout(timer);
      try{
        const status=await api!.mailStatus!();
        if(active)setSample({status,revision,request});
      }catch{if(active)setSample(undefined);}
      finally{
        reading=false;
        if(active)timer=window.setTimeout(read,document.hidden?10000:2500);
      }
    }
    function visible(){if(!document.hidden)void read();}
    document.addEventListener("visibilitychange",visible);
    void read();
    return ()=>{active=false;window.clearTimeout(timer);document.removeEventListener("visibilitychange",visible);};
  },[api,revision,request]);
  const status=api && sample?.request===request && sample.revision===revision ? sample.status : undefined;
  return {status,refresh,supported:!!api?.mailbox && !!api.mailStatus};
}
export type MailboxMonitor=ReturnType<typeof useMailboxStatus>;
