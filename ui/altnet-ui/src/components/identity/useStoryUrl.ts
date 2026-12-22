import {useEffect,useState} from "react";
export function useUrl(file?:Blob){
  const [view,set]=useState<{blob:Blob;url:string}>();
  useEffect(()=>{
    if(!file)return;
    const url=URL.createObjectURL(file);
    set({blob:file,url});
    return ()=>URL.revokeObjectURL(url);
  },[file]);
  return view?.blob===file?view?.url:undefined;
}
