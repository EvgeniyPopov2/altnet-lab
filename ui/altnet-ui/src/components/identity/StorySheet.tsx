import {useEffect,useRef} from "react";
import {createPortal} from "react-dom";
import "./storyFeed.css";
export default function Sheet({close,locked,children}:{close:()=>void;locked:boolean;children:React.ReactNode}){
  const ref=useRef<HTMLDialogElement>(null);
  useEffect(()=>{
    const d=ref.current!;
    d.showModal();
    return ()=>d.close();
  },[]);
  return createPortal(<dialog className="story-sheet dm-live" aria-label="Истории" ref={ref} onCancel={e=>{if(e.target!==e.currentTarget)return;e.preventDefault();if(!locked)close();}}>
    {children}
  </dialog>,document.body);
}
