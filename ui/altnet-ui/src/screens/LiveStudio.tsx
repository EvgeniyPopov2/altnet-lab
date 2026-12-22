import {useEffect,useRef,useState} from "react";
import {Antenna,Camera,Eye,Maximize2,Mic,MicOff,MonitorUp,Radio,ShieldCheck,Square,Volume2,VolumeX} from "lucide-react";
import {accountService,type ContactPreview,type ProfileView} from "../core/identity/accountService";
import type {Channel,Peer} from "../core/communities/rooms";
import type {Screening,CinemaEdit} from "../core/communities/cinema";
import {airRequest,type FastPeers} from "../core/rtc/contactAir";
import {TrackDisplay,trackFormats,type TrackFormat,type TrackSource,type Packet} from "../core/rtc/airTrackMedia";
import "./liveStudio.css";

type Status={peers?:FastPeers;entryTor?:boolean;mic:boolean;audio:boolean;video:boolean;level:number|null;gpu:boolean;error?:string;
  relay?:{branches:number;slots:number;only:boolean;assigned:boolean;indirect:boolean;capacity:number;waiting:number;prepared?:number;switched?:number;available?:number;reason?:string};
  viewers:{id:string;indirect?:boolean;level:number|null;fps:number;kbps:number;audio:boolean}[]};
type Props={owner:ProfileView;tag:string;channel:Channel;leader:boolean;host:ContactPreview;device?:string;
  members:(Peer&{epoch:number})[];film?:Screening};

export default function LiveStudio({owner,tag,channel,leader,host,device,members,film}:Props){
  const [title,name]=useState(channel.name);
  const [source,pick]=useState<TrackSource>("screen");
  const [format,resolution]=useState<TrackFormat>("720p30");
  const [invited,invite]=useState<number[]>([]);
  const [closed,restrict]=useState(false);
  const [running,run]=useState(false);
  const [opening,pending]=useState(false);
  const [slots,share]=useState(0);
  const [only,relayOnly]=useState(false);
  const [limit,cap]=useState(0);
  const [muted,mute]=useState(false);
  const [accelerate,gpu]=useState(true);
  const [status,show]=useState<Status>();
  const [error,warn]=useState("");
  const stage=useRef<HTMLDivElement>(null);
  const screen=useRef<HTMLDivElement>(null);
  const prefs=useRef<{allow:(Peer&{epoch:number})[];limit:number;muted:boolean}>({allow:[],limit:0,muted:false});
  const stop=useRef<()=>void>(()=>{});
  const session=film?.session,live=tag+":"+session,b=film?.broadcast;
  const forward=!!b?.distributed&&!leader&&slots>0&&only;
  const route=status?.relay;
  const levels=[b?.format??format,"540p","360p","180p","144p"];
  const quality=(level:number|null)=>level===null?"Подключение":levels[level];
  const edit=(edit:CinemaEdit)=>accountService.rooms("fast",owner.id,{op:"edit",tag,edit});
  const label=(id:string)=>owner.contacts.find(c=>c.id===id)?.callsign??"Зритель";
  useEffect(()=>{
    const allow=members.filter(g=>!film?.audience?.closed||film.audience.invited?.includes(g.epoch)).map(({id,device,epoch})=>({id,device,epoch}));
    prefs.current={allow,limit,muted};
  },[members,limit,muted,film]);
  useEffect(()=>()=>{
    stop.current();
  },[live,device,leader]);
  useEffect(()=>{
    if(!session||!leader||!running)return;
    const t=window.setInterval(()=>{
      void accountService.rooms("fast",owner.id,{op:"edit",tag,edit:{op:"clock",session,clock:{ms:0,rate:1,running:true}}})
        .catch(()=>{stop.current();warn("Не удалось подтвердить права в канале. Показ остановлен.");});
    },15000);
    return ()=>window.clearInterval(t);
  },[owner.id,session,leader,running,tag]);

  function start(){
    if(!b||opening||running)return;
    warn("");pending(true);
    let alive=true,opened=false,software=!accelerate,display:TrackDisplay|undefined,timer=0,next=0;
    let allowed="",refresh=0;
    const cleanup=()=>{
      if(!alive)return;
      alive=false;
      window.clearTimeout(timer);
      display?.close();
      if(opened)void airRequest("airTrackStop",{live}).catch(()=>{});
      pending(false);run(false);show(undefined);
      window.removeEventListener("pagehide",cleanup);
    };
    stop.current=cleanup;
    window.addEventListener("pagehide",cleanup);
    function fail(){
      if(!alive)return;
      cleanup();warn("Воспроизведение недоступно. Проверьте поддержку VP8 в приложении.");
    }
    function decoder(){
      const fallback=()=>{
        if(!alive)return;
        if(software)return fail();
        software=true;
        display?.close();
        decoder();
      };
      try{
        display=new TrackDisplay({id:live,v:2,source:b!.source,format:b!.format,codec:"vp8"},fallback,
          undefined,software?"prefer-software":"prefer-hardware");
        screen.current?.replaceChildren(display.canvas);
      }catch{fallback();}
    }
    async function poll(){
      if(!alive)return;
      const before=performance.now();
      try{
        const {allow,limit,muted}=prefs.current;
        const policy=leader&&b!.distributed?JSON.stringify(allow):"";
        const update=!b!.distributed||leader&&(allowed!==policy||before>=refresh);
        const {frames,...state}=await airRequest<Status&{frames:Packet[]}>("airTrackPoll",{
          live,limit,muted,...(update?{allow}:{}),busy:display?.busy,stats:before>=next});
        if(update){allowed=policy;refresh=before+900;}
        if(!alive)return;
        if(frames.length)display?.append(frames);
        if(before>=next){show(state);next=before+400;}
        timer=window.setTimeout(poll,Math.max(4,(b!.format.endsWith("60")?16:30)-(performance.now()-before)));
      }catch(e){
        if(alive){cleanup();warn(e instanceof Error?e.message:"Связь прервана.");}
      }
    }
    void airRequest("airTrackOpen",{live,action:leader?"host":"watch",host:host.id,device,source:b.source,
      format:b.format,accelerate,...prefs.current,distributed:!!b.distributed,
      slots:b.distributed&&!leader?slots:0,only:forward}).then(()=>{
      if(!alive){void airRequest("airTrackStop",{live}).catch(()=>{});return;}
      opened=true;pending(false);run(true);
      if(!forward)decoder();
      void poll();
    }).catch(()=>{cleanup();warn("Проверьте подключение к «Эфиру», права канала и завершите другие звонки.");});
  }
  function finish(){
    stop.current();
    if(leader&&session)void edit({op:"finish",session}).catch(()=>warn("Показ остановлен. Повторите закрытие объявления."));
  }
  if(!b)return <details className="cinema-start live-start" data-live-setup>
    <summary><Radio size={17}/>Прямая трансляция <small>#{channel.name}</small></summary>
    {members.length?<form onSubmit={e=>{
      e.preventDefault();warn("");
      const selected=closed?invited.filter(n=>members.some(g=>g.epoch===n)):[];
      pending(true);
      void edit({op:"screen",cid:"",channel:channel.id,broadcast:{source,format,title:title.trim(),distributed:true},
        party:{closed,invited:selected,choices:[]}}).catch(()=>warn("Проверьте название, список зрителей и доступ к каналу.")).finally(()=>pending(false));
    }}>
      <input required maxLength={60} aria-label="Название трансляции" value={title} onChange={e=>name(e.target.value)}/>
      <div className="live-actions">
        <button type="button" className="cm-btn" aria-pressed={source==="screen"} onClick={()=>pick("screen")}><MonitorUp/>Окно или экран</button>
        <button type="button" className="cm-btn" aria-pressed={source==="camera"} onClick={()=>pick("camera")}><Camera/>Камера</button>
        <select aria-label="Максимальное качество" value={format} onChange={e=>resolution(e.target.value as TrackFormat)}>
          {Object.keys(trackFormats).map(f=><option key={f}>{f}</option>)}
        </select>
      </div>
      <label><input type="checkbox" checked={closed} onChange={e=>restrict(e.target.checked)}/> Только по приглашению</label>
      {closed&&members.map(g=><label key={g.epoch}><input type="checkbox" checked={invited.includes(g.epoch)}
        onChange={e=>invite(e.target.checked?[...invited,g.epoch]:invited.filter(n=>n!==g.epoch))}/> {label(g.id)}</label>)}
      <p>До 256 участников при достаточном числе помощников. От вас поток получат напрямую до четырёх участников. При выходе из канала показ остановится. {closed?"Только выбранные участники.":"Доступ получат проверенные участники канала с автодоставкой."} Камеру или экран включите следующим шагом.</p>
      <button className="cm-btn cm-primary" data-live-announce disabled={opening||!title.trim()||(closed&&(!invited.length||invited.length>256))}>Объявить трансляцию</button>
      {error&&<p role="alert">{error}</p>}
    </form>:<p>Включите автодоставку для проверенных участников канала.</p>}
  </details>;
  return <section className={"live-studio"+(running?" live-running":"")} ref={stage} data-live-panel>
    <div className="live-head"><span className="live-chip"><Radio/>{status?.video?"В эфире":"Студия"}</span>
      <div><strong>{b.title}</strong><small>{host.callsign} · {b.source==="camera"?"Камера":"Экран"} · {film?.audience?.closed?"По приглашению":"Канал"}</small></div>
      <span className="live-route" title="Быстрый профиль"><ShieldCheck/>{status?.entryTor?"Yggdrasil через Tor":running&&status?"Yggdrasil":"Быстрый профиль"}</span>
    </div>
    {running && status?.peers && <small className="live-peers">Пиры {status.peers.online} / {status.peers.total}
      {status.peers.rtt ? " · до пира "+status.peers.rtt+" мс" : ""}
      {status.peers.backup?" · Резерв в другой подсети":status.peers.shared?" · Пиры в одной подсети":" · Нет готового резерва"}</small>}
    {!leader&&b.distributed&&!running&&<div className="live-share">
      <label>Помощь зрителям <select aria-label="Раздача потока" disabled={opening} value={slots}
        onChange={e=>{share(Number(e.target.value));relayOnly(false);}}>
        <option value="0">Не раздавать</option><option value="2">До 2 участников</option><option value="4">До 4 участников</option>
      </select></label>
      {slots>0&&<>
        <label><input type="checkbox" disabled={opening} checked={only} onChange={e=>relayOnly(e.target.checked)}/> Только раздача</label>
        <small>Помогаем только проверенным контактам. «Эфир» учитывает скорость, заряд и лимит трафика. Резерв ждёт без передачи видео и звука. В режиме «Только раздача» ключ просмотра не выдаётся.</small>
      </>}
    </div>}
    {running&&route&&<div className="live-share" role="status">
      <span><Antenna size={16}/> {leader?"Раздача":!route.assigned?(forward?(route.available===0?"Раздача на паузе":"Ждём зрителей"):"Ожидаем свободное место"):route.indirect?"Через участника":"От ведущего"}</span>
      {route.slots>0&&<strong>{forward?"Только раздача · ":""}{route.branches} / {route.slots} ветвей</strong>}
      {!!route.prepared&&<span className="live-backup"><ShieldCheck size={15}/>{leader?`Готовых резервов · ${route.prepared}`:"Резерв готов"}</span>}
      {!!route.switched&&<span>Переходов на резерв · {route.switched}</span>}
      {!leader&&route.slots>0&&route.available!==undefined&&route.available<route.slots&&
        <small>{route.available?`Доступно подключений · ${route.available}. `:forward?"":"Раздача приостановлена. "}{
          route.reason==="battery"?"Низкий заряд":route.reason==="traffic"?"Лимит трафика":route.reason==="economy"?"Экономия ресурсов":
          route.reason==="policy"?"Ограничения сетевого центра":"Нестабильная связь"}. «Эфир» проверит условия снова.</small>}
      {route.waiting>0&&<span>Ждут места · {route.waiting}</span>}
    </div>}
    <div className="live-stage" hidden={!running||forward}>
      <div ref={screen} className="live-picture"/>
      {!status?.video&&<div className="live-wait"><Antenna/>{leader?"Ожидаем источник…":route&&!route.assigned?"Ждём свободное место…":"Подключаемся к ведущему…"}</div>}
      {status?.video&&<span className="live-badge">{quality(status.level)}{leader&&(status.gpu?" · VA-API":" · CPU")}</span>}
    </div>
    <div className="live-actions">
      {!running&&<>
        <button className="cm-btn cm-primary" disabled={opening} data-live-open onClick={start}>
          {leader?(b.source==="camera"?<Camera/>:<MonitorUp/>):<Eye/>}
          {leader?(b.source==="camera"?"Включить камеру":"Выбрать экран"):forward?"Начать раздачу":"Смотреть"}
        </button>
        {!forward&&<label><input type="checkbox" checked={accelerate} onChange={e=>gpu(e.target.checked)}/> Ускорение при наличии</label>}
      </>}
      {running&&leader&&<button className="cm-btn" aria-pressed={!!status?.mic} data-live-mic onClick={()=>{
        void airRequest(status?.mic?"airTrackStop":"airTrackOpen",{live,action:status?.mic?"mute":"mic"})
          .catch(()=>warn("Не удалось переключить микрофон."));
      }}>{status?.mic?<Mic/>:<MicOff/>}{status?.mic?"Выключить микрофон":"Включить микрофон"}</button>}
      {running&&!leader&&!forward&&<>
        <button className="cm-btn" aria-label={muted?"Включить звук":"Выключить звук"} onClick={()=>mute(!muted)}>{muted?<VolumeX/>:<Volume2/>}</button>
        <select value={limit} aria-label="Качество просмотра" onChange={e=>cap(+e.target.value)}>
          {levels.map((x,i)=><option key={x} value={i}>{i?"До "+x:"Авто · "+x}</option>)}
        </select>
        {!status?.audio&&<small>Ожидание звука</small>}
      </>}
      {running&&!forward&&<button className="cm-btn" aria-label="На весь экран" onClick={()=>void (document.fullscreenElement?document.exitFullscreen():stage.current?.requestFullscreen())?.catch(()=>warn("Полный экран недоступен."))}><Maximize2/></button>}
      {(leader||running)&&<button className="cm-btn live-end" data-live-stop onClick={finish}><Square/>{leader?"Завершить":"Выйти"}</button>}
    </div>
    {running&&leader&&<details className="live-list"><summary><Eye/>Зрители · {status?.viewers.length??0} / {route?.capacity??(b.distributed?256:12)}</summary>
      {status?.viewers.map(v=><div key={v.id}><bdi>{label(v.id)}</bdi><span>{v.indirect?"Через участника · ":""}{quality(v.level)} · {v.fps} кадр/с · {v.kbps} кбит/с</span></div>)}
    </details>}
    {(error||status?.error)&&<p role="alert">{error||status?.error}</p>}
  </section>;
}
