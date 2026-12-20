import {useEffect,useRef,useState} from "react";
import {Camera} from "lucide-react";
import {digest} from "../../core/identity/accountCrypto";
import type {PairingStep} from "../../core/identity/devicePairingQr";

export function CameraReader({consume}:{consume:(value:string)=>Promise<boolean>}){
  const [active,enable]=useState(false),[error,fail]=useState("");
  const ref=useRef<HTMLVideoElement>(null),consumer=useRef(consume);
  useEffect(()=>{consumer.current=consume;},[consume]);
  useEffect(()=>{
    if(!active)return;
    const video=ref.current!;
    let stream:MediaStream|undefined,timer=0,stopped=false;
    const stop=()=>{
      stopped=true;clearTimeout(timer);
      stream?.getTracks().forEach(t=>t.stop());video.srcObject=null;
    };
    const close=()=>{stop();enable(false);};
    const hide=()=>{if(document.hidden||video.closest("details:not([open])"))close();};
    const outside=video.closest("details");
    outside?.addEventListener("toggle",hide);
    document.addEventListener("visibilitychange",hide);
    window.addEventListener("pagehide",close);
    async function run(){
      const {default:decode}=await import("jsqr");
      if(stopped)return;
      stream=await navigator.mediaDevices.getUserMedia({video:{facingMode:{ideal:"environment"},width:{ideal:1280}},audio:false});
      if(stopped){stop();return;}
      video.srcObject=stream;
      await video.play();
      const canvas=document.createElement("canvas");
      const ctx=canvas.getContext("2d",{willReadFrequently:true});
      if(!ctx)throw Error();
      const poll=async()=>{
        if(stopped)return;
        if(!video.isConnected||document.hidden){close();return;}
        if(video.videoWidth&&video.readyState>=2){
          const zoom=Math.min(1,1280/Math.max(video.videoWidth,video.videoHeight));
          canvas.width=Math.round(video.videoWidth*zoom);canvas.height=Math.round(video.videoHeight*zoom);
          ctx.drawImage(video,0,0,canvas.width,canvas.height);
          const code=decode(ctx.getImageData(0,0,canvas.width,canvas.height).data,canvas.width,canvas.height,{inversionAttempts:"dontInvert"});
          if(code&&!stopped){
            try{
              const done=await consumer.current(code.data);
              if(stopped)return;
              fail("");if(done){close();return;}
            }catch{if(!stopped)fail("Код не подходит. Проверьте устройство и этап подключения.");}
          }
        }
        if(!stopped)timer=window.setTimeout(()=>void poll().catch(onError),290);
      };
      await poll();
    }
    function onError(){
      if(!stopped){close();fail("Камера недоступна. Выберите снимок или введите данные вручную.");}
    }
    void run().catch(onError);
    return ()=>{stop();document.removeEventListener("visibilitychange",hide);window.removeEventListener("pagehide",close);
      outside?.removeEventListener("toggle",hide);};
  },[active]);
  if(!navigator.mediaDevices?.getUserMedia)return null;
  return <div className="id-camera">
    {active&&<video muted playsInline ref={ref} aria-label="Сканирование QR-кода"/>}
    <button className="id-file" type="button" onClick={()=>{fail("");enable(!active);}}><Camera size={16}/> {active?"Выключить камеру":"Сканировать камерой"}</button>
    {error&&<small role="alert">{error}</small>}
  </div>;
}

async function inPersonQr(step:PairingStep,bound:string,code:string){
  if(!/^[a-f0-9]{64}$/.test(code)||!bound.startsWith(step==="request"?"alt-enroll-v2.":"alt-approved-v2."))throw Error();
  return ["ALTNET-CHECK1",step,await digest(bound),code].join(":");
}
export function CheckQr({step,bound,code}:{step:PairingStep;bound:string;code:string}){
  const [visible,show]=useState(false),[image,set]=useState("");
  useEffect(()=>{
    if(!visible)return;
    let active=true;
    const hide=()=>{if(document.hidden)show(false);};
    document.addEventListener("visibilitychange",hide);
    const timer=window.setTimeout(()=>show(false),60000);
    void inPersonQr(step,bound,code).then(async v=>(await import("qrcode")).toDataURL(v,{margin:4,scale:6,errorCorrectionLevel:"M"}))
      .then(url=>{if(active)set(url);}).catch(()=>{if(active)show(false);});
    return ()=>{active=false;clearTimeout(timer);document.removeEventListener("visibilitychange",hide);};
  },[step,bound,code,visible]);
  return <div className="id-camera"><small>Только для личной встречи. Не отправляйте снимок с кодом. Сверьте его с другим экраном.</small>
    <button type="button" className="id-file" onClick={()=>{set("");show(!visible);}}>{visible?"Скрыть":"Показать отдельный QR для сверки"}</button>
    {visible&&image&&<img alt="Личная сверка" width={310} style={{maxWidth:"100%"}} src={image}/>}</div>;
}
export function CheckInput({step,bound,name,label}:{step:PairingStep;bound:string;name:string;label:string}){
  const [code,change]=useState(""),[scan,scanned]=useState(false);
  return <div>
    <label className="id-field"><span>{label}</span>
      <input data-identity-field={name} name={name} type={step==="request"?"password":"text"} required maxLength={96} autoComplete="off"
        value={code} spellCheck={false} onChange={e=>{change(e.target.value);scanned(false);}}/></label>
    {bound&&<CameraReader consume={async raw=>{
      const value=raw.split(":").at(-1)??"";
      if(await inPersonQr(step,bound,value)!==raw)throw Error();
      change(value);scanned(true);return true;
    }}/>}
    {scan&&<label className="id-check"><input type="checkbox" required/>Сверил начало и конец с экраном своего устройства · {code.slice(0,8)} … {code.slice(-8)}</label>}
  </div>;
}
