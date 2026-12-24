import {useContext,useEffect,useState} from "react";
import {QueueContext} from "./downloadContext";
import {clearKeeperAvailability,refreshKeeperAvailability} from "../core/identity/keeperAvailability";
import {ChevronDown,HardDrive} from "lucide-react";
import {workspaceRecords} from "../core/nativeWorkspaceRecords";
import {sample,storagePolicy,trusted,type StoragePolicy} from "../core/identity/custodians";
import {helperDevices,fileTransfer,peerTag} from "../core/identity/fileTransfer";
import {accountService,type KeeperGroups,type Profile} from "../core/identity/accountService";
import {fmt} from "./storageFormat";

const changed="altnet-custody-settings";

function useKeeperAvailability(profile:Profile){
  const queue=useContext(QueueContext);
  useEffect(()=>{
    if(!workspaceRecords()?.linuxSites||!queue)return;
    const owner=accountService.getSnapshot().profiles?.[profile].id;
    if(!owner)return;
    let timer:number|undefined,running=false,session:AbortSignal|undefined,turn=0;
    let controller=new AbortController();
    const idle=()=>{
      const s=queue.snapshot(),r=s.resources;
      return !document.hidden&&navigator.onLine!==false&&s.online&&!s.paused&&!s.outside&&!s.active&&!s.busy&&
        !s.call&&!s.limit&&!s.budget?.blocked&&!r?.hold&&!r?.full&&!r?.weak&&!r?.flags.length;
    };
    const plan=(ms:number)=>{window.clearTimeout(timer);timer=window.setTimeout(()=>void run(),ms);};
    async function run(){
      if(running)return;
      running=true;
      const signal=controller.signal;
      let delay=20000;
      try{
        if(!idle())return;
        const groups=await accountService.keeperGroups(profile,owner!);
        if(signal.aborted||!idle()||groups.refresh===false)return;
        const peers=helperDevices(profile,[]).filter(p=>!groups.devices[p.device]?.metered&&trusted(profile,p));
        if(!peers.length)return;
        session=accountService.fileContact(profile,peers[0].id,peers[0].device).signal;
        const count=await refreshKeeperAvailability(profile,peers,signal,idle);
        // До шести устройств за цикл. Не запускаем обход всего списка контактов.
        if(count&&++turn<(profile==="fast"?3:6))delay=2500;
        else{turn=0;delay=60000;}
      }catch{/* Профиль или расписание могли измениться. */}
      finally{
        running=false;
        if(!signal.aborted)plan(delay);
        else if(!controller.signal.aborted)plan(6000);
      }
    }
    const reset=()=>{
      controller.abort();
      window.clearTimeout(timer);
      if(session)clearKeeperAvailability(session,profile);
      turn=0;
    };
    const restart=()=>{
      reset();
      controller=new AbortController();
      if(!running)plan(6000);
    };
    window.addEventListener("altnet-keeper-networks",restart);
    window.addEventListener("offline",restart);
    window.addEventListener("online",restart);
    document.addEventListener("visibilitychange",restart);
    plan(6000);
    return ()=>{
      reset();
      window.removeEventListener("altnet-keeper-networks",restart);
      window.removeEventListener("offline",restart);
      window.removeEventListener("online",restart);
      document.removeEventListener("visibilitychange",restart);
    };
  },[profile,queue]);
}

async function trustedDevices(){
  const peers=helperDevices("fast",[]).filter(p=>trusted("fast",p))
    .sort((a,b)=>a.device.localeCompare(b.device)).slice(0,24);
  return Promise.all(peers.map(peerTag));
}

// В фоне работает только один приём. Источник должен быть явно отмечен,
// а устройство получателя уже знакомо хранителю. Опрос не обходит расписание сети.
export function CustodyAgent({profile}:{profile:Profile}){
  useKeeperAvailability(profile);
  useEffect(()=>{
    if(!workspaceRecords()?.linuxSites)return;
    const c=new AbortController();
    const misses=new Map<string,number>();
    let timer:number|undefined,running=false,round=0;
    async function run(){
      if(c.signal.aborted||running)return;
      running=true;
      window.clearTimeout(timer);
      let delay=document.hidden?120000:30000;
      try{
        const policy=await storagePolicy(profile);
        if(profile==="fast"&&policy.keeper?.paired&&policy.keeper.autonomous){
          const delegates=await trustedDevices();
          if(c.signal.aborted)return;
          await storagePolicy(profile,"usage",{delegates});
        }
        if(!policy.mode||policy.paused){delay=180000;return;}
        if(!policy.enabled){delay=120000;return;}
        const contacts=helperDevices(profile,[]);
        const trustedContacts=contacts.filter(p=>trusted(profile,p));
        const sources=sample(trustedContacts,String(++round),3);
        if(!sources.length)return;
        delay=document.hidden?60000:15000;
        const targets=new Map(await Promise.all(contacts.map(async p=>[await peerTag(p),p] as const)));
        for(const [key,at] of misses)if(Date.now()-at>600000)misses.delete(key);
        const queue=policy.pending??[];
        // Не заставляем резерв ждать случайного попадания автора в выборку.
        const urgent=Array.from({length:Math.min(3,queue.length)},(_,i)=>targets.get(queue[(round*3+i)%queue.length]))
          .filter((p):p is NonNullable<typeof p>=>!!p&&trusted(profile,p));
        for(const peer of new Set([...urgent,...sources])){
          try{
            const api=fileTransfer(profile,peer.id,peer.device,c.signal);
            const held=await api.held(true);
            for(const h of held){
              if(h.repair&&await api.heal(h,targets,misses)){delay=2500;return;}
            }
            if(!sources.includes(peer))continue;
            const rows=await api.offers();
            for(const r of rows){
              const stored=held.find(h=>h.id===r.id);
              if(!r.automatic||stored?.complete||(stored?.lane!==undefined&&stored.lane>=(stored.lanes??3))||(!stored&&r.size>policy.free)||!targets.has(r.target)||!trusted(profile,peer))continue;
              await api.keep(r,()=>{},true);
              delay=2500;
              return;
            }
          }catch{if(c.signal.aborted)return;}
        }
      }catch{/* Сеанс может ещё открываться. */}
      finally{
        running=false;
        if(!c.signal.aborted&&delay)timer=window.setTimeout(run,delay);
      }
    }
    const start=()=>{void run();};
    window.addEventListener(changed,start);
    window.addEventListener("online",start);
    timer=window.setTimeout(start,5000);
    return ()=>{c.abort();window.clearTimeout(timer);window.removeEventListener(changed,start);window.removeEventListener("online",start);};
  },[profile]);
  return null;
}

function KeeperNetworks({profile}:{profile:Profile}){
  const [groups,edit]=useState<KeeperGroups>(),[busy,wait]=useState(false),[notice,say]=useState("");
  const [open,expand]=useState(false),[page,turn]=useState(0);
  const owner=accountService.getSnapshot().profiles?.[profile]?.id;
  useEffect(()=>{
    if(!owner||!open)return;
    let active=true;
    void accountService.keeperGroups(profile,owner).then(g=>{if(active)edit(g);},
      ()=>{if(active)say("Не удалось открыть настройки профиля.");});
    return ()=>{active=false;};
  },[profile,owner,open]);
  function change(device:string,key:"network"|"machine"|"metered",value:number|boolean){
    if(!groups)return;
    const row=groups.devices[device]??{network:0,machine:0};
    edit({...groups,devices:{...groups.devices,[device]:{...row,[key]:value}}});
    say("");
  }
  async function save(){
    if(!owner||!groups||busy)return;
    wait(true);
    try{
      const trustedIds=new Set(helperDevices(profile,[]).filter(p=>trusted(profile,p)).map(p=>p.device));
      const devices=Object.fromEntries(Object.entries(groups.devices).filter(([id])=>trustedIds.has(id)));
      edit(await accountService.keeperGroups(profile,owner,{...groups,devices}));
      window.dispatchEvent(new Event("altnet-keeper-networks"));
      say("Сохранено только на этом устройстве.");
    }catch{say("Не удалось сохранить. Откройте настройки заново.");}
    finally{wait(false);}
  }
  const peers=open?helperDevices(profile,[]).filter(p=>trusted(profile,p)):[];
  const at=Math.min(page,Math.max(0,Math.ceil(peers.length/8)-1));
  const count=new Set(peers.map(p=>groups?.devices[p.device]?.network).filter(Boolean)).size;
  return <details className="nc-networks" data-keeper-networks onToggle={e=>{
    const active=e.currentTarget.open;
    expand(active);
    if(!active){edit(undefined);say("");turn(0);}
  }}>
    <summary><b>Сети хранителей</b><ChevronDown size={15}/></summary>
    <small>Для автоматической отправки. Отметьте одинаковым номером общую сеть или один компьютер с несколькими профилями. Номера видны только вам. Не знаете — оставьте «Авто».</small>
    {groups&&<>
      <label><input type="checkbox" disabled={busy} checked={groups.refresh!==false} data-keeper-refresh
        onChange={e=>{edit({...groups,refresh:e.target.checked});say("");}}/>Заранее проверять доступность хранителей</label>
      <small>Пока AltNet открыт, приложение запрашивает у доверенных устройств зашифрованные списки без скачивания видео. Хранитель видит соединение. Списки остаются в памяти до минуты. Устройства с отметкой «Экономить трафик» пропускаются.</small>
      <div className="nc-effective"><span>Отмечено сетей</span><b>{count}</b></div>
      <div className="nc-keeper-list">
        {!peers.length&&<small>Здесь появятся устройства контактов с отметкой «Доверяю».</small>}
        {peers.slice(at*8,at*8+8).map(p=><div key={p.device}>
          <b>{p.label}</b>
          {(["network","machine"] as const).map(key=>{
            const label=key==="network"?"Сеть":"Устройство";
            return <label key={key}>{label}<select aria-label={label+" · "+p.label} disabled={busy}
              data-keeper-group={key} value={groups.devices[p.device]?.[key]??0}
              onChange={e=>change(p.device,key,Number(e.target.value))}>
              <option value="0">Авто</option>
              {Array.from({length:64},(_,i)=><option key={i} value={i+1}>№ {i+1}</option>)}
            </select></label>;
          })}
          <label className="nc-metered"><input type="checkbox" disabled={busy}
            aria-label={"Экономить трафик · "+p.label} checked={groups.devices[p.device]?.metered===true}
            onChange={e=>change(p.device,"metered",e.target.checked)}/>Экономить трафик</label>
        </div>)}
      </div>
      {peers.length>8&&<div className="nc-effective">
        <button type="button" disabled={!at} onClick={()=>turn(at-1)}>Назад</button>
        <span>{at+1} / {Math.ceil(peers.length/8)}</span>
        <button type="button" disabled={(at+1)*8>=peers.length} onClick={()=>turn(at+1)}>Далее</button>
      </div>}
      <label><input type="checkbox" disabled={busy} checked={groups.strict} data-keeper-strict
        onChange={e=>{edit({...groups,strict:e.target.checked});say("");}}/>Только разные отмеченные сети</label>
      <small>{groups.strict?"Для файлов от 8 МиБ нужно минимум три сети, для остальных — две. Если их не хватает, автоматическая отправка остановится.":"Клиент учитывает общие сбои и совпадения устройств. Разные подключения к интернету не гарантированы."}</small>
      <small>При равной надёжности AltNet сначала выберет устройства без отметки «Экономить трафик». Если их мало, отмеченные устройства тоже могут получить поручение.</small>
      <button type="button" disabled={busy} data-keeper-save onClick={save}>Сохранить группы</button>
    </>}
    {notice&&<small role="status">{notice}</small>}
  </details>;
}

export function AttachmentStorage({profile}:{profile:Profile}){
  const [value,setValue]=useState<StoragePolicy>();
  const [draft,setDraft]=useState<Pick<StoragePolicy,"mode"|"quota"|"paused"|"background"|"permanent"|"autonomous">>();
  const [busy,wait]=useState(false),[notice,say]=useState(""),[confirm,ask]=useState(false);
  useEffect(()=>{
    let live=true;
    async function read(){try{const next=await storagePolicy(profile);if(live)setValue(next);}catch{if(live)setValue(undefined);}}
    if(!workspaceRecords()?.linuxSites)return;
    void read();
    const id=window.setInterval(read,10000);
    return ()=>{live=false;window.clearInterval(id);};
  },[profile]);
  if(!workspaceRecords()?.linuxSites)return null;
  const settings=draft??value;
  const keeper=profile==="fast"?value?.keeper:undefined;
  const autonomous=!!(draft?.autonomous??keeper?.autonomous);
  const tiered=!!settings?.mode&&settings.quota>=1024;
  const extra=tiered?settings!.quota-1024:0;
  const background=settings?.background??0;
  const valid=!!settings&&Number.isInteger(background)&&background>=0&&background<=8388608&&
    Number.isInteger(settings.quota)&&settings.quota>=0&&settings.quota<=32768;
  async function save(purge=false){
    if(!settings||!valid||busy)return;
    wait(true);say("");
    try{
      const {mode,quota,paused}=settings;
      const allowKeeper=tiered&&!!settings.permanent&&autonomous;
      setValue(await storagePolicy(profile,purge?"purge":"settings",{mode,quota,paused,background,permanent:tiered&&!!settings.permanent,
        ...(keeper?.paired?{autonomous:allowKeeper,delegates:allowKeeper?await trustedDevices():[]}:{})}));
      setDraft(undefined);ask(false);
      say(purge?"Зашифрованные копии удалены.":"Настройки сохранены");
      window.dispatchEvent(new Event(changed));
    }catch{say("Не удалось сохранить. Проверьте подключение профиля.");}
    finally{wait(false);}
  }
  return <details className="nc-resource" data-custody-plan={value?.mode}>
    <summary><HardDrive size={16}/><b>Помощь друзьям</b>
      <span>{!value?"Нет связи":value.paused?"Пауза":value.exhausted?"Лимит трафика":value.enabled?"Автоматически":value.mode?"Ожидание сети":"Вручную"}</span><ChevronDown size={15}/></summary>
    {value&&settings?<><p>Хранить зашифрованные вложения до 7 дней, чтобы друзья могли забрать их, пока отправитель офлайн.</p>
      <small>От 8 МиБ · любые 4 из 6 частей. При меньшем числе хранителей достаточно 2 из 3. Восстановление возможно, пока доступны нужные части. Хранители не видят содержимое и подпись.</small>
      <div className="nc-effective"><span>Готово {value.done} из {value.count}</span><b>{fmt(value.used)} / {fmt(value.quota*1048576)}</b></div>
      {!!(value.fragments||value.reserve)&&<small>Распределённых частей · {value.fragments}&#x3000;В резерве · {value.reserve}</small>}
      <progress max={Math.max(1,value.quota*1048576)} value={value.used} aria-label="Зарезервировано под вложения"/>
      <div className="nc-presets">
        <button type="button" aria-pressed={tiered&&!extra}
          onClick={()=>setDraft({...settings,mode:1,quota:1024})}>Базовый · 1 ГиБ</button>
        <button type="button" aria-pressed={extra>0}
          onClick={()=>setDraft({...settings,mode:1,quota:Math.max(settings.quota,4096)})}>Помощь друзьям · свой лимит</button>
      </div>
      <small>Базовый вклад участника · до 1 ГиБ. Остальное вы выделяете дополнительно. Место заранее не занято. Спящее устройство может быть недоступно.</small>
      {tiered&&<div className="nc-effective"><span>База · 1 ГиБ</span><b>Дополнительно · {fmt(extra*1048576)}</b></div>}
      {tiered&&<label className="nc-cap">Сверх базы, МиБ<input type="number" min={0} max={31744} value={extra}
        onChange={e=>setDraft({...settings,quota:1024+Math.max(0,Number(e.target.value))})}/></label>}
      <label className="nc-cap">Всего, МиБ<input type="number" min={0} max={32768} data-custody-quota required value={Number.isFinite(settings.quota)?settings.quota:""}
        onChange={e=>setDraft({...settings,quota:e.target.valueAsNumber})}/></label>
      <div className="nc-presets">{[0,128,512,1024,4096,8192].map(n=><button type="button" key={n}
        aria-pressed={settings.quota===n} onClick={()=>setDraft({...settings,quota:n})}>{n?fmt(n*1048576):"0"}</button>)}</div>
      <label>Когда принимать и выдавать автокопии
        <select data-custody-mode value={settings.mode} onChange={e=>setDraft({...settings,mode:Number(e.target.value)})}>
          <option value="0">Только по моему выбору</option>
          <option value="1">Авто · сеть отмечена как безлимитная</option>
          <option value="2">Авто · разрешаю трафик в любой сети</option>
        </select>
      </label>
      <small>Только от контактов с отметкой «Доверяю» и при внешнем питании. Уменьшение лимита не удаляет принятые копии.</small>
      <KeeperNetworks key={profile+accountService.getSnapshot().profiles?.[profile]?.id} profile={profile}/>
      <div className="nc-duty">
        <label><input type="checkbox" data-custody-duty disabled={!tiered} checked={tiered&&!!settings.permanent}
          onChange={e=>setDraft({...settings,permanent:e.target.checked})}/>Дежурный хранитель</label>
        <small>{tiered?"При потере одной или двух частей резерв может собрать их заново. Для работы при закрытом приложении подключите ПК или NAS.":"Включите автоматическую помощь и выделите от 1 ГиБ. Дежурство работает при открытом профиле."}</small>
        {keeper&&<div className="nc-keeper" data-keeper-paired={keeper.paired}>
          <div className="nc-effective"><b>ПК или NAS</b><span>{keeper.paired?"Привязан":"Не привязан"}</span></div>
          {keeper.paired?<small role="status">{keeper.checked?
            (keeper.ready===-1?"Нет подтверждения от службы":"Подтверждено копий · "+keeper.ready)+" · "+new Date(keeper.checked*1000).toLocaleString("ru-RU"):
            "Ожидаем первую проверку службы."}</small>:
            <details><summary>Как подключить</summary><small>Установите службу AltNet Keeper. Для привязки используйте личный файл службы и этот код быстрого профиля.</small>
              <code>{keeper.scope}</code></details>}
          <small>Дежурство передаёт привязанной службе готовые зашифрованные автокопии. Их можно получить после закрытия приложения. У службы отдельные лимиты.</small>
          {keeper.paired&&<>
            <label><input type="checkbox" data-keeper-inbox disabled={!tiered||!settings.permanent}
              checked={tiered&&!!settings.permanent&&autonomous}
              onChange={e=>setDraft({...settings,autonomous:e.target.checked})}/>Автономный приём и ремонт</label>
            <small>До 24 доверенных устройств получат адрес службы. Она сможет принимать и восстанавливать части до 7 дней без входа в профиль. Действуют отдельные лимиты и тариф сети хранителя.</small>
            {!!keeper.active&&<small role="status">Доступ до {new Date((keeper.until??0)*1000).toLocaleString("ru-RU")} · устройств {keeper.active} · готово {keeper.stored} из {keeper.total}</small>}
            {!!keeper.active&&<small data-keeper-reserve>В резерве · {(keeper.waiting??0)-(keeper.queued??0)} · Готовых замен · {keeper.covered??0}</small>}
            {!!keeper.active&&!!keeper.candidates&&<small data-keeper-pool>
              В пуле · {keeper.candidates} · Место ещё не занято
            </small>}
            {!!keeper.active&&!!(keeper.queued||keeper.replenished)&&<small data-keeper-refill>
              В очереди на пополнение · {keeper.queued??0} · Пополнили резерв · {keeper.replenished??0}
            </small>}
            {!!keeper.active&&keeper.preventive!==undefined&&<small data-keeper-forecast>
              Скопировано заранее · {keeper.preventive} · Копируется сейчас · {keeper.copying??0}
            </small>}
            {autonomous&&<small>Место для резерва и очереди учитывается сразу. После повторных сбоев служба может заранее скопировать часть. Когда замена готова, в резерв вступает сменщик. Когда очередь закончится, служба выберет доступное устройство из разрешённого автором пула и повторно проверит лимиты.</small>}
            {autonomous&&!keeper.active&&<small>Нет подтверждённых разрешений. Проверьте соединение и отметки «Доверяю».</small>}
          </>}
          {keeper.paired&&<small>Выключение отправляет запрос на отзыв при следующей связи. Для немедленной остановки выключите службу на хранителе.</small>}
        </div>}
        <div className="nc-effective"><b>Помощь за месяц</b><span>{fmt((value.incoming??0)+(value.outgoing??0))} / {value.background?fmt(value.background*1048576):"без лимита"}</span></div>
        <small>Приём · {fmt(value.incoming??0)}&#x3000;Отдача · {fmt(value.outgoing??0)}</small>
        <label className="nc-cap">Фоновый лимит, МиБ<input type="number" min={0} max={8388608} data-custody-background
          required value={Number.isFinite(background)?background:""} onChange={e=>setDraft({...settings,background:e.target.valueAsNumber})}/></label>
        <small>0 отключает лимит. Приём резервируется до запроса. Для восстановления одной части может потребоваться скачать четыре.</small>
      </div>
      <small>Приём и раздача входят в месячный бюджет приложения. Оператор может отдельно учитывать зарубежный трафик. При сомнениях включите паузу.</small>
      <label><input type="checkbox" checked={settings.paused} onChange={e=>setDraft({...settings,paused:e.target.checked})}/> Приостановить хранение и выдачу копий</label>
      <button type="button" data-custody-apply className="nc-apply" disabled={busy||!valid}
        onClick={()=>void save()}>Сохранить</button>
      {(value.count>0||value.reserve>0||value.fragments>0)&&<button type="button" disabled={busy||!valid} onClick={()=>confirm?void save(true):ask(true)}>
        {confirm?"Отключить автоприём и удалить копии друзей":"Удалить копии друзей"}</button>}
      {confirm&&<button type="button" onClick={()=>ask(false)}>Отмена</button>}
      {!valid?<small role="alert">Укажите целые числа. Для снятия фонового лимита введите 0.</small>:notice&&<small role="status">{notice}</small>}</>:<small>Откройте подключённый профиль.</small>}
  </details>;
}
