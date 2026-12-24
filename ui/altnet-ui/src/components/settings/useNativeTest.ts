import {useEffect,useRef,useState} from "react";

type Mode="microphone"|"speaker"|"preview";
// Capture must start in the original click, never on tab change or mount.
export function useNativeTest(visible:boolean,tab:string) {
  const api=window.altNetSecurity?.desktopAir;
  const [mode,set]=useState<Mode>(),[level,meter]=useState(0),[image,frame]=useState(""),[error,fail]=useState("");
  const ref=useRef(0),active=useRef(false);
  function close(){
    ++ref.current;
    if(active.current)void api?.("close","test").catch(()=>{});
    active.current=false;set(undefined);frame("");meter(0);
  }
  useEffect(()=>{
    fail("");
    return ()=>close();
  },[visible,tab,api]);
  async function toggle(next:Mode){
    if(active.current){close();return;}
    if(!api||!visible)return;
    const generation=++ref.current;
    active.current=true;set(next);fail("");
    let command:string=next;
    try{
      while(generation===ref.current){
        const events=await api(command,"");
        if(generation!==ref.current)return;
        for(const row of events){
          if(row.op==="closed"||row.op==="deviceError")throw Error();
          if(row.op==="image"&&row.value?.startsWith("data:image/jpeg;base64,"))frame(row.value);
          if(row.op==="level")meter(Math.min(1,(row.id??0)/100));
          if(row.op==="played"){close();return;}
        }
        command="poll";
        await new Promise(resolve=>window.setTimeout(resolve,100));
      }
    }catch{
      if(generation===ref.current){
        close();fail("Проверка остановлена. Проверьте доступ к устройству в системе и завершите активный звонок. Лимит проверки — 90 секунд.");
      }
    }
  }
  return {native:!!api,level,mode,image,error,toggle};
}
