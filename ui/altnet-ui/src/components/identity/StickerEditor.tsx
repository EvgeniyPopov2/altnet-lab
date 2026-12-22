import {useEffect,useRef,useState} from "react";
import {Eraser,Paintbrush,Redo2,Undo2,WandSparkles,RotateCcw} from "lucide-react";
import {base64url} from "jose";
import {selectSubject} from "../../core/identity/selectSubject";
import license from "../../core/identity/subject-license.txt?raw";
import {alphaOf,brush,cutBackground,trimMask} from "../../core/identity/stickerMask";
import {accountService} from "../../core/identity/accountService";
import {cdrSanitizeUpload} from "../../core/security/cdr";
import {fileDigest} from "../../core/identity/attachmentCrypto";
import type {Stamp} from "../../core/identity/deviceSpace";

function draw(canvas:HTMLCanvasElement,source:ImageData,mask:Uint8ClampedArray){
  const ctx=canvas.getContext("2d");if(!ctx)throw Error();
  const pixels=ctx.createImageData(source.width,source.height);
  pixels.data.set(source.data);
  for(let i=0;i<mask.length;i++){
    if(!mask[i])pixels.data.fill(0,i*4,i*4+3);
    pixels.data[i*4+3]=mask[i];
  }
  ctx.putImageData(pixels,0,0);
}
type Props={source:ImageData;title:string;cancel:()=>void;save:(art:Stamp)=>Promise<void>};
export default function StickerEditor({source,title,cancel,save}:Props){
  const canvas=useRef<HTMLCanvasElement>(null),[mask,set]=useState<Uint8ClampedArray>(()=>alphaOf(source));
  const [undo,back]=useState<Uint8ClampedArray[]>([]),[redo,ahead]=useState<Uint8ClampedArray[]>([]);
  const [mode,tool]=useState<"object"|"cut"|"erase"|"restore">("cut"),[threshold,tune]=useState(44),[radius,size]=useState(16);
  const [note,hint]=useState(""),[busy,wait]=useState(false),[trim,crop]=useState(true);
  const drag=useRef<{id:number;value:Uint8ClampedArray;x:number;y:number}|undefined>(undefined);
  useEffect(()=>{if(canvas.current)draw(canvas.current,source,mask);},[mask,source]);
  const commit=(next:Uint8ClampedArray)=>{back([...undo.slice(-11),mask]);ahead([]);set(next);hint("");};
  function cut(start?:number){
    try{commit(cutBackground(source,mask,threshold,start));}
    catch(e){hint(e instanceof Error?e.message:"Не удалось выделить фон.");}
  }
  const [method,used]=useState(""),[selecting,pending]=useState(false);
  const job=useRef<AbortController|null>(null);
  useEffect(()=>()=>job.current?.abort(),[]);
  async function select(seed?:number){
    if(job.current||busy)return;
    const ctl=new AbortController(),lock=accountService.uploadSignal();
    if(lock.aborted)return;
    lock.addEventListener("abort",()=>ctl.abort(),{once:true,signal:ctl.signal});
    job.current=ctl;
    tool("object");wait(true);pending(true);used("");hint("");
    try{
      const {mask,method}=await selectSubject(source,ctl.signal,seed);
      ctl.signal.throwIfAborted();
      commit(mask);used(method);
    }catch(e){if(!ctl.signal.aborted)hint(e instanceof Error?e.message:"Не удалось выделить объект.");}
    finally{ctl.abort();job.current=null;wait(false);pending(false);}
  }
  function paint(e:React.PointerEvent<HTMLCanvasElement>,start=false){
    if(busy||!e.isPrimary||!canvas.current)return;
    const box=canvas.current.getBoundingClientRect();
    if(!box.width||!box.height)return;
    const x=Math.max(-radius,Math.min(source.width+radius,Math.floor((e.clientX-box.x)*source.width/box.width)));
    const y=Math.max(-radius,Math.min(source.height+radius,Math.floor((e.clientY-box.y)*source.height/box.height)));
    if(start){
      if(mode==="object"){if(x>=0&&x<source.width&&y>=0&&y<source.height)select(y*source.width+x);return;}
      if(mode==="cut"){if(x>=0&&x<source.width&&y>=0&&y<source.height)cut(y*source.width+x);return;}
      canvas.current.setPointerCapture(e.pointerId);
      drag.current={id:e.pointerId,x,y,value:mask.slice()};
    }
    const d=drag.current;
    if(!d||d.id!==e.pointerId)return;
    const steps=Math.max(1,Math.ceil(Math.hypot(x-d.x,y-d.y)/Math.max(1,radius*.35)));
    for(let j=1;j<=steps;j++)brush(source,d.value,Math.round(d.x+(x-d.x)*j/steps),Math.round(d.y+(y-d.y)*j/steps),radius,mode==="restore");
    d.x=x;d.y=y;draw(canvas.current,source,d.value);
  }
  async function finish(){
    if(!canvas.current||busy)return;
    wait(true);hint("");
    try{
      const signal=accountService.uploadSignal(),bounds=trimMask(mask,source.width);
      const {x,y,width,height}=trim?bounds:{x:0,y:0,width:source.width,height:source.height};
      const out=document.createElement("canvas"),ratio=Math.min(1,144/Math.max(width,height));
      out.width=Math.max(1,Math.round(width*ratio));out.height=Math.max(1,Math.round(height*ratio));
      const ctx=out.getContext("2d");if(!ctx)throw Error();
      ctx.imageSmoothingQuality="high";
      ctx.drawImage(canvas.current,x,y,width,height,0,0,out.width,out.height);
      const raw=await new Promise<Blob>((ok,no)=>out.toBlob(b=>b?ok(b):no(),"image/png"));
      const clean=await cdrSanitizeUpload(raw);
      const data=new Uint8Array(await clean.file.arrayBuffer()),id=await fileDigest(data);
      signal.throwIfAborted();
      await save({id,name:title,png:base64url.encode(data)});
    }catch{hint("Проверьте свободное место и убедитесь, что стикер не пуст.");}finally{wait(false);}
  }
  return <section className="stamp-editor" aria-label="Редактор стикера">
    <strong>{title}</strong>
    <canvas width={source.width} height={source.height} ref={canvas} aria-label="Область редактирования"
      onPointerDown={e=>paint(e,true)} onPointerMove={e=>paint(e)} onLostPointerCapture={e=>{
        if(e.pointerId===drag.current?.id){commit(drag.current.value);drag.current=undefined;}
      }}/>
    <button type="button" data-stamp-object={method} onClick={()=>select()} aria-pressed={mode==="object"} disabled={busy}><WandSparkles size={16}/> {selecting?"Выделяем объект…":"Выделить объект"}</button>
    <div className="dm-options"><button type="button" data-stamp-cut="" onClick={()=>cut()} disabled={busy}><WandSparkles size={16}/>Убрать фон</button>
      <button type="button" title="Отменить правку" disabled={busy||!undo.length} onClick={()=>{set(undo.at(-1)!);back(undo.slice(0,-1));ahead([...redo,mask]);hint("");}}><Undo2 size={16}/></button>
      <button type="button" title="Повторить правку" disabled={busy||!redo.length} onClick={()=>{set(redo.at(-1)!);ahead(redo.slice(0,-1));back([...undo,mask]);hint("");}}><Redo2 size={16}/></button>
      <button type="button" title="Сбросить" disabled={busy} onClick={()=>commit(alphaOf(source))}><RotateCcw size={16}/></button></div>
    <div className="dm-options">{([["cut","По цвету"],["erase","Ластик"],["restore","Вернуть"]] as const).map(([m,t])=>
      <button key={m} type="button" disabled={busy} aria-pressed={mode===m} onClick={()=>tool(m)}>
        {m==="erase"?<Eraser size={14}/>:m==="restore"?<Paintbrush size={14}/>:null}{t}</button>)}</div>
    {mode==="object"?<small>Выберите другой объект касанием. Кисти помогут уточнить края.</small>:<><label>{mode==="cut"?"Допуск":"Кисть"} <input type="range" min={mode==="cut"?0:2} max={mode==="cut"?160:60} value={mode==="cut"?threshold:radius}
      onChange={e=>(mode==="cut"?tune:size)(Number(e.target.value))}/>{mode==="cut"?threshold:radius}</label>
    <small>{mode==="cut"?"Автоудаление работает от краёв. Коснитесь участка, чтобы убрать близкие цвета.":"Проведите по картинке пальцем или мышью."}</small></> }
    <label><input type="checkbox" checked={trim} onChange={e=>crop(e.target.checked)}/>Обрезать прозрачные поля</label>
    {mode==="object"&&<details><summary>Обработка на устройстве</summary><small>Фото остаётся на устройстве. Для сложного фона используется U²-Net, при недоступности модели — выделение по контуру.</small><p style={{whiteSpace:"pre-wrap",overflowWrap:"anywhere",maxHeight:155,overflow:"auto",fontSize:12}}>{license}</p></details>}
    {note&&<small role="alert">{note}</small>}
    <div className="dm-options"><button type="button" data-stamp-save="" disabled={busy} onClick={()=>void finish()}>Сохранить стикер</button>
      <button type="button" disabled={busy} onClick={cancel}>Отмена</button></div>
  </section>;
}
