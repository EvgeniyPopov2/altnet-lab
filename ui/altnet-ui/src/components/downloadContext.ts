import {createContext,useContext,useSyncExternalStore} from "react";
import {DownloadQueue} from "../core/sites/downloadQueue";

export const QueueContext=createContext<DownloadQueue|null>(null);
const empty=()=>undefined;
const skip=()=>()=>{};
export function useDownloads(){
  const queue=useContext(QueueContext);
  const state=useSyncExternalStore(queue?.subscribe??skip,queue?.snapshot??empty);
  return {queue,state};
}
