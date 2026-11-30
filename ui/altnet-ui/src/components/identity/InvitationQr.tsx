import { useEffect, useRef, useState } from "react";
import { invitationParts, readInvitationPart, type Scan } from "../../core/identity/invitationQr";

export default function InvitationQr({value}: {value:string}) {
  const [parts,setParts] = useState<string[]>([]);
  const [index,setIndex] = useState(0);
  const [image,setImage] = useState("");
  const [error,setError] = useState("");
  useEffect(() => {
    let active = true;
    setParts([]); setIndex(0); setImage(""); setError("");
    invitationParts(value).then(list => {if (active) setParts(list);}).catch(() => {
      if (active) setError("Приглашение можно передать ссылкой или файлом.");
    });
    return () => {active=false;};
  }, [value]);
  useEffect(() => {
    let active = true;
    setImage("");
    if (parts[index]) void import("qrcode").then(qr => qr.toDataURL(parts[index],{errorCorrectionLevel:"M",scale:6,margin:4}))
      .then(url => {if (active) setImage(url);}).catch(() => {if (active) setError("Не удалось построить QR-код.");});
    return () => {active=false;};
  },[parts,index]);
  return <div>{error && <p role="status">{error}</p>}
    {image && <img width={parts[index]?.length>480?360:260} style={{maxWidth:"100%",height:"auto"}} src={image} alt={"QR приглашения, часть " + (index+1)}/>}
    {parts.length>1 && <div aria-label="Части QR-кода"><button type="button" disabled={!index} onClick={()=>setIndex(index-1)}>Назад</button>
      <span aria-live="polite"> {index+1} из {parts.length} </span>
      <button type="button" disabled={index+1>=parts.length} onClick={()=>setIndex(index+1)}>Далее</button></div>}</div>;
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

export function InvitationQrReader({onRead}:{onRead:(value:string)=>void}) {
  const scan=useRef<Scan|null>(null);
  const [status,setStatus]=useState("");
  const [busy,setBusy]=useState(false);
  async function read(files:File[]) {
    setBusy(true);
    try {
      for (const file of files) {
        const result=await readInvitationPart(await readPhoto(file),scan.current);
        scan.current=result.scan;
        if (result.value!==null) {setStatus("QR-код прочитан.");onRead(result.value);break;}
        if (result.scan) setStatus("Прочитано частей: "+result.scan.chunks.size+" из "+result.scan.count);
      }
    } catch (error) {setStatus(error instanceof Error ? error.message : "Не удалось прочитать изображение.");}
    finally {setBusy(false);}
  }
  return <div><label>Прочитать QR с изображения<input type="file" accept="image/png,image/jpeg,image/webp" multiple disabled={busy}
    onChange={e=>{const files=Array.from(e.currentTarget.files ?? []);e.currentTarget.value="";if(files.length) void read(files);}}/></label>
    {status && <p role="status">{status}</p>}{scan.current && <button type="button" disabled={busy}
      onClick={()=>{scan.current=null;setStatus("");}}>Начать заново</button>}</div>;
}
