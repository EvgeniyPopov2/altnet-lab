import {useEffect,useState} from "react";
import {ArrowRight,Check,Globe2,Headphones,Play,RadioTower,Star} from "lucide-react";
import {accountService,type Profile,type ProfileView} from "../core/identity/accountService";
import type {ReputationEntry,ReputationMark} from "../core/identity/reputation";
import type {ReputationSummary} from "../core/identity/reputationSummary";
import type {NetworkView} from "../core/communities/catalogue";
import type {Picked} from "../core/communities/travel";
import type {Mix,publications} from "../core/communities/exploration";
import type {Change,Shelf} from "../core/sites/movieShelf";
import {parseBrowserRoot} from "../core/sites/siteCid";
import {topics} from "../core/communities/directory";
import "./discovery.css";
import {AuthorButton,Permissions,Discussion} from "./Social";

type Common={mode:Profile;owner:ProfileView;marks:ReputationEntry[]};
export function NetworkSettings({mode,owner,marks,view,warning}:Common&{view:NetworkView;warning?:string}){
  const [alias,name]=useState(view.own?.alias??""),[selected,select]=useState(view.own?.items.map(i=>i.cid)??[]);
  const [peer,pick]=useState(""),[busy,wait]=useState(false),[note,tell]=useState("");
  const [renew,extend]=useState(!!view.renewUntil);
  const [confirm,review]=useState<{peer:string;end:boolean;send:()=>Promise<void>}>();
  const peers=availablePeers(owner,marks);
  if(peer&&!peers.some(p=>p.key===peer)){pick("");review(undefined);tell("");}
  const active=view.links.includes(peer);
  const items=owner.showcase?.items??[];
  async function act(op:"publish"|"remove"|"prepare"|"send"|"sync"|"unlink"){
    wait(true);tell("");
    try{
      if(op==="send"&&confirm&&confirm.peer===peer){
        await confirm.send();
        tell(confirm.end?"Обмен с устройством остановлен.":"Обмен разрешён. Ждём обновлений от второго участника.");
        review(undefined);
      }else if(op==="unlink"){
        await accountService.discovery(mode,owner.id,{op:"unlink",peer});
        review(undefined);
        tell("На этом устройстве обмен отключён. Ранее отправленные записи могут остаться в очереди и у получателей.");
      }else if(op==="prepare"){
        const {send}=await accountService.discovery(mode,owner.id,{op:"prepare",peer,end:active});
        if(send)review({peer,end:active,send});
      }else if(op==="sync"){
        const {view:next}=await accountService.discovery(mode,owner.id,{op:"sync"});
        tell(next.pending?"Есть обновления в очереди. Повторим автоматически.":"Каталог проверен. Новые записи появятся после обмена.");
      }else if(op==="publish"||op==="remove"){
        await accountService.discovery(mode,owner.id,{op:"publish",alias,cids:op==="remove"?[]:selected,renew,waveIssued:view.own?.wave?view.own.issued:undefined});
        if(op==="remove")select([]);
        tell(op==="remove"?"Снятие подготовлено. Уже полученные копии могут остаться.":"Подборка подписана. Для передачи нужен разрешённый обмен.");
      }
    }catch(error){
      if(!confirm?.end)review(undefined);
      tell(op==="send"&&error instanceof Error&&error.message==="Подготовьте обмен заново."?
        "Каталог изменился или время подтверждения истекло. Проверьте выбранное устройство и заново настройте обмен.":
        "Изменения не подтверждены. Проверьте карточку, доступ к сети и разрешение в клиенте.");
    }
    finally{wait(false);}
  }
  return <section className="ds-settings" data-network-settings>
    <div><h2><RadioTower/> Каталог сети</h2>
      <p>Получайте открытые объявления через проверенных участников. Поиск идёт на устройстве. Для обмена обе стороны выбирают друг друга.</p>
      <p>Маршрут · {mode==="anon"?"Tor":"Yggdrasil"} · Устройств {view.links.length} · Издателей {view.sources.length}</p>
      {!peers.length?<small>Сначала добавьте проверенный контакт в этом профиле.</small>:<>
        <select aria-label="Устройство для каталога" disabled={busy} value={peer} onChange={e=>{pick(e.target.value);review(undefined);tell("");}}>
          <option value="">Выберите контакт и устройство</option>
          {peers.map(p=><option key={p.key} value={p.key}>{view.links.includes(p.key)?"✓ ":""}{p.label}</option>)}
        </select>
        <p>Разрешение включает автоматическую пересылку подписанных объявлений другим выбранным устройствам, пока профиль открыт.</p>
        <div className="tr-choices">
          <button disabled={!peer||busy} onClick={()=>void act("prepare")}>{active?"Остановить обмен":"Настроить обмен"}</button>
          {confirm&&confirm.peer===peer&&confirm.end===active&&<button className="tr-play" disabled={busy} onClick={()=>void act("send")}>{active?"Подтвердить остановку":"Разрешить обмен"}</button>}
          {confirm?.end&&confirm.peer===peer&&active&&<button disabled={busy} onClick={()=>void act("unlink")}>Отключить только здесь</button>}
          {!!view.links.length&&<button disabled={busy} onClick={()=>void act("sync")}>Обновить</button>}
        </div></>}
      {active&&confirm?.end&&<small>Отключение только здесь останавливает новые отправки в этом профиле. Уведомление второй стороне не отправляется. Уже поставленные в очередь пакеты могут быть доставлены.</small>}
      {warning&&<p role="alert">{warning}</p>}
    </div>
    <div><h2>Ваша публикация</h2><p>Доступна за пределами контактов до трёх дней с момента публикации. Уже полученные копии могут остаться после снятия. Имя может связать профили.</p>
      {view.own&&<small>До {new Date(view.own.issued+259200000).toLocaleString("ru-RU")} · {view.own.alias} · Ключ {view.own.id.slice(0,12)}</small>}
      {!!view.library?.length&&<p>Выпуски видеоканала публикуются и снимаются отдельно в разделе «Видео» → «Мои выпуски».</p>}
      {view.own?.wave&&<p>В объявление входит AltWave «{view.own.wave.name}». Обновление и снятие касаются всей публикации. Отдельно изменить подборку можно в разделе «Музыка → Плейлисты».</p>}
      {owner.primary&&items.length?<><input aria-label="Имя в открытом каталоге" autoComplete="off" maxLength={32} placeholder="Псевдоним в каталоге" value={alias} onChange={e=>name(e.target.value)}/>
        {items.map(i=><label key={i.cid}><input type="checkbox" checked={selected.includes(i.cid)} onChange={()=>select(list=>list.includes(i.cid)?list.filter(x=>x!==i.cid):[...list,i.cid])}/><bdi>{i.title}</bdi></label>)}
        <label><input type="checkbox" checked={renew} onChange={e=>extend(e.target.checked)}/>Продлевать на этом устройстве в течение 30 дней</label>
        <small>Пока профиль открыт, через двое суток обновим подпись активных записей. Снятые и истёкшие записи не возвращаются. Измените выбор и обновите публикацию, чтобы отключить продление.</small>
        {view.renewUntil&&<small>Продление включено до {new Date(view.renewUntil).toLocaleDateString("ru-RU")}</small>}
        <div className="tr-choices"><button disabled={busy||!selected.length||!alias.trim()} onClick={()=>void act("publish")}>{view.own?"Обновить публикацию":"Опубликовать выбранное"}</button>
        {view.own&&<button disabled={busy} onClick={()=>void act("remove")}>Снять с публикации</button>}</div></>:
        <small>Добавьте материалы в витрину профиля на основном устройстве.</small>}
    </div>
    <Permissions/>
    {note&&<p role="status">{note}</p>}
  </section>;
}
const labels={trusted:"Доверяю",caution:"Осторожно",blocked:"Избегать"};
export function Rating({mode,cid,title,marks}:{mode:Profile;cid:string;title:string;marks:ReputationEntry[]}){
  const [open,expand]=useState(false),[score,set]=useState<ReputationSummary>(),[note,tell]=useState("");
  const mine=marks.find(m=>m.kind==="content"&&m.id===cid)?.mark;
  useEffect(()=>{
    if(!open)return;
    let live=true;
    void accountService.getReputationSummary(mode,"content",cid).then(s=>{if(live)set(s);},()=>{if(live)tell("Не удалось сверить оценки.");});
    return ()=>{live=false;};
  },[mode,cid,open,marks]);
  async function rate(mark:ReputationMark){
    try{await accountService.setReputation(mode,"content",cid,mine===mark?null:mark,title);tell("Личная отметка сохранена.");}
    catch{tell("Не удалось сохранить оценку.");}
  }
  return <div className="ds-rating">
    <button aria-expanded={open} aria-label={"Рейтинг "+title} onClick={()=>{expand(!open);set(undefined);tell("");}}><Star size={15} fill={mine==="trusted"?"currentColor":"none"}/>{mine?labels[mine]:"Рейтинг"}</button>
    {open&&<div>{score&&<p>{score.votes.length?"Доверяют "+score.counts.trusted+" из "+score.votes.length+" · Осторожно "+score.counts.caution+" · Избегают "+score.counts.blocked:"От проверенных контактов оценок пока нет."}
      {!!score.conflictingIssuers.length&&" Спорные оценки исключены."}</p>}
      <small>Оценки относятся к этой версии публикации. Предупреждение и блокировка скроют её в подборках. Изменить отметку можно в разделе «Репутация».</small>
      <div className="tr-choices">{(Object.keys(labels) as ReputationMark[]).map(mark=><button key={mark} aria-pressed={mark===mine} onClick={()=>void rate(mark)}>{labels[mark]}</button>)}</div>
      {note&&<p role="status">{note}</p>}</div>}
  </div>;
}
export type OpenSite=(address:string,trigger:HTMLElement)=>void;
function address(cid:string){
  try{return "ipfs://"+parseBrowserRoot(cid).toString();}catch{return "";}
}
export function RankedResults({hits,mode,owner,limit,...props}:React.ComponentProps<typeof SearchResults>&{owner:ProfileView;limit:number}){
  const [sort,rank]=useState(false);
  const [snapshot,save]=useState<{owner:ProfileView;scores?:Map<string,ReputationSummary>}>();
  useEffect(()=>{
    if(!sort)return;
    let active=true;
    void accountService.publicationRatings(mode,owner.id).then(scores=>{if(active)save({owner,scores});},()=>{if(active)save({owner});});
    return ()=>{active=false;};
  },[mode,owner,sort]);
  const checked=sort&&snapshot?.owner===owner?snapshot:undefined;
  const scores=checked?.scores;
  function value(cid:string){
    const c=scores?.get(cid)?.counts;
    return c?c.trusted-c.caution-c.blocked:0;
  }
  const sorted=scores?[...hits].sort((a,b)=>value(b.cid)-value(a.cid)):hits;
  return <section>
    <div className="tr-title"><h2>Публикации · {hits.length}</h2>
      <button className="cm-btn" aria-pressed={sort} onClick={()=>{save(undefined);rank(!sort);}}>По рейтингу</button>
    </div>
    {sort&&<p className="ds-tip" role="status">{!checked?"Проверяем подписи…":!scores?"Проверка оценок не удалась. Сохранён исходный порядок.":
      sorted.some(h=>scores.get(h.cid)?.votes.length)?"Оценки ваших контактов. Из числа положительных вычитаем предупреждения и блокировки.":"Для этих публикаций пока нет подтверждённых оценок."}</p>}
    <SearchResults {...props} mode={mode} hits={sorted.slice(0,limit)} scores={scores}/>
  </section>;
}
export function SearchResults({hits,mode,marks,open,play,scores}:{scores?:Map<string,ReputationSummary>;hits:ReturnType<typeof publications>;mode:Profile;marks:ReputationEntry[];open?:OpenSite;play:(m:Picked)=>void}){
  return <div className="tr-grid">{hits.map(h=><article className="ds-hit" data-ds-result={h.network?"network":"local"} key={h.key}>
    <small>{h.row?"Сообщество · "+topics[h.row.topic]:"Публикация"} · {h.network?"Из сети":"Из карточки"}</small>
    <h3 dir="auto">{h.label}</h3>
    <span><bdi>{h.author}</bdi> · {h.source.slice(0,12)}</span>
    <AuthorButton id={h.source} name={h.author}/>
    <details><summary>Источник и CID</summary>
      {h.network&&<p>Псевдоним издателя не подтверждает личность. Для входа в каналы нужно приглашение.</p>}
      <code>{h.source}</code><code>{h.cid}</code>
    </details>
    {h.clip?<button className="an-text-action" onClick={()=>play(h.clip!)}><Play size={16}/> {h.clip.kind==="music"?"Слушать":"Смотреть"}</button>:
      open&&address(h.cid)?<button className="an-text-action" onClick={e=>open(address(h.cid),e.currentTarget)}><Globe2 size={16}/> Открыть в AltNet <ArrowRight size={14}/></button>:null}
    {scores&&<small>Доверяют · {scores.get(h.cid)?.counts.trusted??0} из {scores.get(h.cid)?.votes.length??0}</small>}
    <Rating cid={h.cid} mode={mode} title={h.label} marks={marks}/><Discussion cid={h.cid}/>
  </article>)}</div>;
}

export function MixCards({lists,play,data,change}:{lists:Mix[];play:(list:Picked[])=>void;data:Shelf;change:(action:Change)=>void}){
  return <div className="ds-mixes">{lists.map(l=>{
    const ids=l.tracks.map(t=>t.clip.cid).join(" ");
    const saved=data.playlists?.some(p=>p.items.map(t=>t.cid).join(" ")===ids);
    const names=new Set(data.playlists?.map(p=>p.name.toLowerCase()));
    let name=l.title;
    for(let i=2;names.has(name.toLowerCase());i++)name=l.title+" "+i;
    return <article className="ds-mix" key={l.title}><span><Headphones size={17}/> {l.tracks.length}</span><h3>{l.title}</h3><p>{l.note}</p>
      <div className="tr-choices"><button onClick={()=>play(l.tracks)}><Play size={15}/>Включить</button>
        <button disabled={saved} onClick={()=>change({op:"mix",name,items:l.tracks.map(m=>m.clip)})}>{saved?<><Check size={15}/>Сохранено</>:"В плейлист"}</button></div>
    </article>;
  })}</div>;
}
function availablePeers(owner:ProfileView,marks:ReputationEntry[]){
  return owner.contacts.filter(c=>!marks.some(m=>m.id===c.id&&m.mark!=="trusted")).flatMap(c=>
    c.devices.filter(d=>!d.revoked).map(d=>({key:c.id+":"+d.id,label:c.callsign+" · "+d.label+" · "+d.id.slice(0,8)})));
}
