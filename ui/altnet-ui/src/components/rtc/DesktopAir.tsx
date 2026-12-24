import {useEffect,useRef,useState} from "react";
import {ArrowUp,CheckCheck,Copy,Headphones,Link2,Mic,MicOff,Phone,PhoneOff,ShieldCheck,Video,VideoOff,X} from "lucide-react";
import "./desktopAir.css";

type Reply={op:string;value?:string;id?:number};
type Line={mine:boolean;text:string;id:number};
type Phase="idle"|"waiting"|"verify"|"approved"|"online"|"closed";
type Voice="off"|"incoming"|"calling"|"on";
const title:Record<Phase,string>={idle:"Новое приглашение",waiting:"Ждём собеседника",verify:"Сверьте код",approved:"Ожидаем подтверждения",online:"Соединение подтверждено",closed:"Связь завершена"};

export default function DesktopAir({close}:{close:()=>void}){
  const host=window.altNetDesktopRole==="host";
  const [phase,set]=useState<Phase>("idle"),[invite,link]=useState(""),[local,lab]=useState(false);
  const [code,check]=useState(""),[message,write]=useState(""),[rows,lines]=useState<Line[]>([]);
  const draftRevision=useRef(0);
  const [sending,setSending]=useState(false);
  const [voice,call]=useState<Voice>("off"),[muted,mute]=useState(false),[level,meter]=useState(0);
  const [received,ack]=useState(0),[notice,note]=useState("");
  const [capable,enableVideo]=useState(false),[camera,live]=useState(false);
  const [localFrame,self]=useState(""),[remoteFrame,peer]=useState("");
  const stale=useRef<number|undefined>(undefined);
  function clearVideo(){
    window.clearTimeout(stale.current);
    enableVideo(false);live(false);self("");peer("");
  }
  const end=useRef<HTMLDivElement>(null),alive=useRef(true),busy=useRef(false),pending=useRef(false);
  const api=window.altNetSecurity!.desktopAir!;
  function finish(){
    clearVideo();set("closed");link("");check("");call("off");meter(0);
  }
  function apply(events:Reply[]){
    for(const {op,value="",id=0} of events){
      switch(op){
        case "link":link(value);break;
        case "local":lab(true);break;
        case "verify":link("");check(value);set("verify");break;
        case "connected":check("");set("online");break;
        case "sent":case "text":lines(old=>[...old.slice(-299),{mine:op==="sent",text:value,id}]);break;
        case "ack":ack(id);break;
        case "call":call("incoming");break;
        case "talking":call("on");mute(false);break;
        case "level":meter(id);break;
        case "videoReady":enableVideo(true);break;
        case "cameraOn":live(true);break;
        case "cameraOff":live(false);self("");break;
        case "cameraError":note("Нет изображения. Проверьте доступ к камере в системе. Голосовая связь продолжается.");break;
        case "selfFrame":if(value.startsWith("data:image/jpeg;base64,"))self(value);break;
        case "remoteFrame":
          if(value.startsWith("data:image/jpeg;base64,")){
            peer(value);window.clearTimeout(stale.current);
            stale.current=window.setTimeout(()=>peer(""),3000);
          }
          break;
        case "remoteOff":window.clearTimeout(stale.current);peer("");break;
        case "end":clearVideo();call("off");meter(0);break;
        case "deviceError":clearVideo();note("Звук недоступен. Проверьте микрофон и устройство вывода в системе.");call("off");break;
        case "closed":finish();break;
      }
    }
  }
  async function send(op:string,value=""){
    const poll=op==="poll";
    if(poll?pending.current||busy.current:busy.current)return;
    const revision=draftRevision.current;
    if(op==="text")setSending(true);
    if(poll)pending.current=true;else{busy.current=true;note("");}
    try{
      const events=await api(op,value);
      if(!alive.current)return;
      // A late response may only clear the revision that was submitted.
      if(op==="text"&&draftRevision.current===revision)write("");
      if(op==="mute"||op==="unmute")mute(op==="mute");
      if(op==="end"){clearVideo();call("off");meter(0);}
      if(op==="call")call("calling");
      if(op==="confirm")set("approved");
      if(op==="host"||op==="join"){set("waiting");link("");}
      apply(events);
    }catch{
      if(alive.current){
        finish();
        note("Сеанс недоступен. Проверьте приглашение, быстрый профиль и точку Yggdrasil. Завершите другое подключение или проверку устройств.");
        void api("close","").catch(()=>{});
      }
    }finally{
      if(poll)pending.current=false;else busy.current=false;
      if(op==="text"&&alive.current)setSending(false);
    }
  }
  useEffect(()=>{
    alive.current=true;
    return ()=>{window.clearTimeout(stale.current);alive.current=false;void api("close","").catch(()=>{});};
  },[api]);
  const pollEvents=useRef<() => void>(()=>{});
  useEffect(()=>{pollEvents.current=()=>{void send("poll");};});
  useEffect(()=>{
    if(phase==="idle"||phase==="closed")return;
    const id=window.setInterval(()=>pollEvents.current(),voice==="on"?60:400);
    return ()=>window.clearInterval(id);
  },[phase,voice]);
  useEffect(()=>{end.current?.scrollIntoView({block:"nearest"});},[rows]);
  return <section className="pair-shell" aria-label="Эфир по приглашению">
    <header><span className="pair-mark"><Headphones/></span><div><h2>Эфир вдвоём</h2><small>Yggdrasil · {title[phase]}</small></div>
      <button onClick={close} title="Завершить сеанс" aria-label="Завершить сеанс"><X/></button></header>
    {notice&&<p role="status">{notice}</p>}
    {phase==="idle"&&<div className="pair-start">
      <Link2/><h3>{host?"Пригласить собеседника":"Подключиться по приглашению"}</h3>
      <p>Личная переписка и звонок в одном сеансе. История не записывается на диск. При выходе из беседы связь закроется.</p>
      {host?<><p>Передайте ссылку только собеседнику. Она действует 15 минут.</p>
      <button className="pair-accent" onClick={()=>void send("host")}>Создать приглашение</button></>:<>
        <textarea value={invite} rows={3} maxLength={2413} onChange={e=>link(e.target.value.trim())} aria-label="Приглашение в Эфир" placeholder="alt://air/v1/…" autoComplete="off" spellCheck={false}/>
        <p>Открывайте ссылки только от знакомых. Входной узел увидит ваш сетевой адрес. Для подключения сверим код.</p>
        <button className="pair-accent" disabled={!/^alt:\/\/air\/v1\/[A-Za-z0-9_-]{400,2400}$/.test(invite)} onClick={()=>void send("join",invite)}>Подключиться</button>
      </>}
    </div>}
    {phase==="waiting"&&<div className="pair-start"><h3>{host?"Ссылка готова":"Устанавливаем защищённую связь…"}</h3>
      {local&&<p role="status">У этой Ubuntu только локальная точка входа. Ссылка сработает на стенде с настроенным локальным соединением. Для другой сети нужен доступный адрес узла.</p>}
      {invite&&<><textarea aria-label="Ссылка на Эфир" readOnly value={invite} onFocus={e=>e.target.select()}/>
      <button onClick={()=>void navigator.clipboard.writeText(invite).then(()=>note("Ссылка скопирована"),()=>note("Выделите ссылку и нажмите Ctrl+C"))}><Copy/>Скопировать</button></>}</div>}
    {(phase==="verify"||phase==="approved")&&<div className="pair-start">
      <ShieldCheck/><h3>Сравните цифры по другому каналу</h3>
      <strong className="pair-code">{code.slice(0,3)} {code.slice(3)}</strong>
      <p>Если цифры отличаются, закройте сеанс. Микрофон пока выключен.</p>
      {phase==="verify"&&<button className="pair-accent" onClick={()=>void send("confirm",code)}>Код совпадает</button>}
    </div>}
    {phase==="online"&&voice==="on"&&(camera||remoteFrame)&&<div className="pair-stage">
      {remoteFrame?<img className="pair-peer" src={remoteFrame} alt="Видео собеседника"/>:
        <div className="pair-no-video"><Headphones/><span>Собеседник на связи без видео</span></div>}
      {camera&&<div className="pair-preview">{localFrame?<img src={localFrame} alt="Ваша камера"/>:<span>Запуск камеры…</span>}
        <small>Вы</small></div>}
    </div>}
    {phase==="online"&&<div className="pair-controls">
      {voice==="off"||voice==="incoming"?<button className="pair-accent" onClick={()=>void send("call")}><Phone/>{voice==="incoming"?"Принять звонок":"Позвонить"}</button>:voice==="calling"?<span>Вызываем…</span>:<>
        <button onClick={()=>void send(muted?"unmute":"mute")}>{muted?<MicOff/>:<Mic/>}{muted?"Включить микрофон":"Выключить микрофон"}</button>
        <meter aria-label="Микрофон" value={muted?0:level} max={100}/>
        {capable?<button className="pair-camera" aria-pressed={camera} onClick={()=>void send(camera?"videoOff":"videoOn")}>
          {camera?<VideoOff/>:<Video/>}{camera?"Выключить камеру":"Включить камеру"}</button>:<small>Только голос · у собеседника прежняя версия</small>}</>}
      {voice!=="off"&&<button className="pair-end" onClick={()=>void send("end")}><PhoneOff/>{voice==="incoming"?"Отклонить":"Завершить"}</button>}
    </div>}
    {(phase==="online"||phase==="closed")&&<div className="pair-chat" role="log">
      {rows.map(row=><div key={String(row.mine)+row.id} className={row.mine?"pair-mine":""}>{row.text}
        {row.mine&&<span title={row.id<=received?"Доставлено":"Отправлено"}>{row.id<=received?<CheckCheck/>:"·"}</span>}</div>)}<div ref={end}/>
    </div>}
    {phase==="online"&&<form onSubmit={e=>{e.preventDefault();if(message.trim())void send("text",message);}}>
      <input placeholder="Сообщение" aria-label="Сообщение" value={message} maxLength={1000} autoComplete="off" onChange={e=>{draftRevision.current++;write(e.target.value);}}/>
      <button className="pair-accent" disabled={sending||!message.trim()} aria-label="Отправить"><ArrowUp/></button>
    </form>}
    {phase==="closed"&&<button onClick={close}>Вернуться к сообщениям</button>}
  </section>;
}
