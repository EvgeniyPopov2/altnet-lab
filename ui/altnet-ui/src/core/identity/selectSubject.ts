import {subject} from "./subject";
import type {Pixels} from "./stickerMask";

// Flat backgrounds, transparent art and taps need precise edge selection.
// Reserve the local photo model for complex backgrounds.
function plain(p:Pixels){
  const {width:w,height:h,data}=p;
  let changed=0;
  for(let i=0;i<w*h;i++){
    if(i%w&&i%w!==w-1&&i>=w&&i<w*(h-1))continue;
    const k=i*4;
    if(data[k+3]>16&&Math.abs(data[k]-data[0])+Math.abs(data[k+1]-data[1])+Math.abs(data[k+2]-data[2])>30)changed++;
  }
  return changed<(w+h)/6;
}
export async function selectSubject(p:Pixels,signal:AbortSignal,point?:number){
  signal.throwIfAborted();
  if(point===undefined&&!plain(p)&&typeof WebAssembly!=="undefined"){
    try{
      const {salient}=await import("./subjectModel");
      signal.throwIfAborted();
      const mask=await salient(p,signal);
      signal.throwIfAborted();
      return {mask,method:"photo"};
    }catch{signal.throwIfAborted();} // Unsupported SIMD or ambiguous subject.
  }
  return {mask:subject(p,point),method:"edges"};
}
