import {useEffect,useState} from "react";
import {accountService as account,type Profile} from "../../core/identity/accountService";
import {changeEvent} from "../../core/identity/deviceSpace";
type Data=Awaited<ReturnType<typeof account.deviceSpace>>;
const message=(e:unknown)=>e instanceof Error?e.message:"Не удалось проверить другие устройства.";
export function useReplica(profile:Profile){
  const [data,show]=useState<{profile:Profile;value:Data}>(),[error,fail]=useState("");
  useEffect(()=>{
    let active=true,reading=false,next=false;
    const load=async()=>{
      if(!active)return;
      if(reading){next=true;return;}
      reading=true;
      try{
        const result=await account.deviceSpace(profile);
        if(active){show({profile,value:result});fail("");}
      }catch(e){if(active)fail(message(e));}
      finally{reading=false;if(next){next=false;void load();}}
    };
    void load();
    window.addEventListener(changeEvent,load);
    return ()=>{active=false;window.removeEventListener(changeEvent,load);};
  },[profile]);
  return {data:data?.profile===profile?data.value:undefined,error};
}
