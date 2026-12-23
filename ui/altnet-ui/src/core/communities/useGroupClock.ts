import {useEffect,useState} from "react";
export function useGroupClock(active:boolean){
  const [now,set]=useState(Date.now);
  useEffect(()=>{
    if(!active)return;
    const update=()=>set(Date.now());
    const timer=window.setInterval(update,5000);
    document.addEventListener("visibilitychange",update);
    return ()=>{window.clearInterval(timer);document.removeEventListener("visibilitychange",update);};
  },[active]);
  return now;
}
