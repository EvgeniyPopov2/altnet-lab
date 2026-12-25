import {useEffect,useRef} from "react";
import {edge,pixels} from "../core/communities/album";
import MovieCover from "./MovieCover";

export default function AlbumArt({cover,cid}:{cover?:string;cid:string}){
  const ref=useRef<HTMLCanvasElement>(null);
  useEffect(()=>{
    if(!cover||!ref.current)return;
    const raw=pixels(cover),ctx=ref.current.getContext("2d")!;
    const img=ctx.createImageData(edge,edge);
    for(let i=0;i<edge*edge;i++){
      const colour=(raw[48+(i>>1)]>>((i&1)*4))&15;
      img.data.set(raw.subarray(colour*3,colour*3+3),4*i);
      img.data[4*i+3]=255;
    }
    ctx.putImageData(img,0,0);
  },[cover]);
  return <span className="aw-art" aria-hidden="true">{cover?<canvas ref={ref} width={edge} height={edge}/>:<MovieCover cid={cid}/>}</span>;
}
