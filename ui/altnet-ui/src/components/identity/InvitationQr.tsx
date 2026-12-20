import {CameraReader} from "./PairCamera";
import { useEffect, useRef, useState } from "react";
import { invitationParts, readInvitationPart, type Scan } from "../../core/identity/invitationQr";
import { deviceQrParts,readDevicePart,type PairingStep } from "../../core/identity/devicePairingQr";

export function DeviceQr({step,value}:{step:PairingStep;value:string}) {
  const [visible,setVisible]=useState(false);
  return <details className="id-pair-qr" name="pair-material" data-device-qr={step} onToggle={e=>setVisible(e.currentTarget.open)}>
    <summary>{step==="request"?"Показать QR запроса":"Показать QR ответа"}</summary>
    {visible && <InvitationQr key={value} value={value} step={step}/>}
  </details>;
}

export default function InvitationQr({value,step}: {value:string;step?:PairingStep}) {
  const [parts,setParts] = useState<string[]>([]);
  const [index,setIndex] = useState(0);
  const [auto,play]=useState(false);
  const [rendered,setRendered] = useState<{part:string;url:string}>();
  const part=parts[index];
  // Never label a previous PNG with the new index between render and effect.
  const image=part && rendered?.part===part?rendered.url:"";
  const [error,setError] = useState("");
  useEffect(() => {
    let active = true;
    setParts([]); setIndex(0); setRendered(undefined); setError("");
    (step?deviceQrParts(value,step):invitationParts(value)).then(list => {if (active) setParts(list);}).catch(() => {
      if (active) setError(step?"Для этого документа используйте зашифрованный файл.":"Приглашение можно передать ссылкой или файлом.");
    });
    return () => {active=false;};
  }, [value,step]);
  useEffect(() => {
    let active = true;
    if (part) void import("qrcode").then(qr => qr.toDataURL(part,{errorCorrectionLevel:"M",scale:6,margin:4}))
      .then(url => {if (active) setRendered({part,url});}).catch(() => {if (active) setError("Не удалось построить QR-код.");});
    return () => {active=false;};
  },[part]);
  useEffect(()=>{
    if(!auto||!image||!step||parts.length<2)return;
    const timer=window.setTimeout(()=>setIndex(i=>(i+1)%parts.length),1050);
    return ()=>clearTimeout(timer);
  },[image,auto,step,parts.length]);
  return <div>{error && <p role="status">{error}</p>}
    {step && parts.length>0 && <p>Передайте все части на второе устройство. Порядок снимков не важен. Для большой книги удобнее файл.</p>}
    {image && <img width={parts[index]?.length>480?360:260} style={{maxWidth:"100%",height:"auto"}} src={image}
      data-part={index+1} data-count={parts.length} alt={(step?"QR подключения, часть ":"QR приглашения, часть ") + (index+1)}/>}
    {parts.length>1 && <div className={step?"id-actions":undefined} aria-label="Части QR-кода"><button type="button" disabled={!index || !image} onClick={()=>setIndex(index-1)}>Назад</button>
      <span aria-live="polite"> {index+1} из {parts.length} </span>
      <button data-qr-next type="button" disabled={!image || index+1>=parts.length} onClick={()=>setIndex(index+1)}>Далее</button></div>}
    {step&&parts.length>1&&<button type="button" className="id-file" onClick={()=>play(!auto)}>{auto?"Приостановить":"Показывать по очереди"}</button>}
    {step && image && <a download={"altnet-"+step+"-"+(index+1)+".png"} href={image}>Сохранить эту часть</a>}</div>;
}

async function readPhoto(file:File) {
  if (!["image/png","image/jpeg","image/webp"].includes(file.type) || file.size>12*1024*1024) throw new Error("Выберите PNG, JPEG или WebP до 12 МБ.");
  const bitmap=await createImageBitmap(file);
  try {
    const scale=Math.min(1,1800/Math.max(bitmap.width,bitmap.height));
    const canvas=document.createElement("canvas");
    canvas.width=Math.max(1,Math.round(bitmap.width*scale)); canvas.height=Math.max(1,Math.round(bitmap.height*scale));
    const ctx=canvas.getContext("2d",{willReadFrequently:true});
    if (!ctx) throw new Error("Изображение недоступно.");
    ctx.drawImage(bitmap,0,0,canvas.width,canvas.height);
    const { default: decode }=await import("jsqr");
    const read=()=>decode(ctx.getImageData(0,0,canvas.width,canvas.height).data,canvas.width,canvas.height);
    let code=read();
    if (!code && Math.min(canvas.width,canvas.height)>=480) {
      canvas.width=Math.floor(canvas.width/2); canvas.height=Math.floor(canvas.height/2);
      ctx.imageSmoothingEnabled=false;
      ctx.drawImage(bitmap,0,0,canvas.width,canvas.height);
      code=read();
    }
    if (!code) throw new Error("QR-код не найден. Попробуйте снимок крупнее.");
    return code.data;
  } finally { bitmap.close(); }
}

export function InvitationQrReader({onRead,step}:{onRead:(value:string)=>void;step?:PairingStep}) {
  const scan=useRef<Scan|null>(null);
  const [status,setStatus]=useState("");
  const [busy,setBusy]=useState(false);
  async function read(files:File[]) {
    setBusy(true);
    try {
      for (const file of files) {
        const code=await readPhoto(file);
        const result=step?await readDevicePart(code,scan.current,step):await readInvitationPart(code,scan.current);
        scan.current=result.scan;
        if (result.value!==null) {setStatus("QR-код прочитан.");onRead(result.value);break;}
        if (result.scan) {
          const {chunks,count}=result.scan;
          const missing=Array.from({length:count},(_,i)=>i+1).filter(i=>!chunks.has(i));
          setStatus("Прочитано частей: "+chunks.size+" из "+count+(step && missing.length<=6?". Остались № "+missing.join(", "):""));
        }
      }
    } catch (error) {setStatus(error instanceof Error ? error.message : "Не удалось прочитать изображение.");}
    finally {setBusy(false);}
  }
  return <div className={step?"id-pair-reader":undefined} data-device-reader={step}><label className={step?"id-file":undefined}>Прочитать QR с изображения<input type="file" accept="image/png,image/jpeg,image/webp" multiple disabled={busy}
    onChange={e=>{const files=Array.from(e.currentTarget.files ?? []);e.currentTarget.value="";if(files.length) void read(files);}}/></label>
    {step&&!busy&&<CameraReader consume={async code=>{
      const result=await readDevicePart(code,scan.current,step);
      scan.current=result.scan;
      if(result.value!==null){onRead(result.value);setStatus("QR-код прочитан.");return true;}
      if(result.scan)setStatus("Считано "+result.scan.chunks.size+" из "+result.scan.count);
      return false;
    }}/>}
    {status && <p role="status">{status}</p>}{scan.current && <button type="button" disabled={busy}
      onClick={()=>{scan.current=null;setStatus("");}}>Начать заново</button>}</div>;
}
