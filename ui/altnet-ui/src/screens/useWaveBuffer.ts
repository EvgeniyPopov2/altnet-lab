import {useEffect,useRef} from "react";
import {useDownloads} from "../components/downloadContext";
import type {QueueClip} from "../core/communities/travel";
import type {Profile} from "../core/identity/accountService";
import {watchMovie} from "../core/sites/movieLibrary";
import {useMediaEvent} from "./cinemaSession";

import {allowsWarmup} from "../core/sites/downloadQueue";

type Ready={cid:string;controller:AbortController;pending:ReturnType<typeof watchMovie>};
export function useWaveBuffer(profile:Profile,next:QueueClip|undefined,verified:(c:QueueClip)=>boolean){
  const {state,queue}=useDownloads();
  const slot=useRef<Ready|null>(null);
  const target=next?.wave?.warm&&allowsWarmup(state)&&verified(next)?next.cid:undefined;
  const clear=useMediaEvent(()=>{
    slot.current?.controller.abort();
    slot.current=null;
  });
  useEffect(()=>{
    if(slot.current?.cid!==target)clear();
    return clear;
  },[target,profile,clear]);
  const warm=useMediaEvent((remaining:number)=>{
    if(!target||slot.current||remaining<=0||remaining>18||!next||!verified(next)||!navigator.onLine||
       (navigator as Navigator&{connection?:{saveData?:boolean}}).connection?.saveData)return;
    const controller=new AbortController();
    const pending=(async()=>{
      if(!queue||queue.profile!==profile||!await queue.sample(false)||!allowsWarmup(queue.snapshot()))throw Error();
      controller.signal.throwIfAborted();
      return watchMovie(target,profile,controller.signal,false);
    })();
    slot.current={cid:target,controller,pending};
    // Не повторяем фоновый запрос при каждом обновлении времени.
    void pending.catch(()=>{});
  });
  const take=useMediaEvent((cid:string)=>{
    if(!target||target!==cid||slot.current?.cid!==cid||!next||!verified(next))return;
    const ready=slot.current;
    slot.current=null;
    return ready;
  });
  return {warm,take,clear};
}
