import {useEffect,useState} from "react";
import {LockKeyhole,Send,Link2,Copy,CheckCheck,Clock3,History,RefreshCcw,ShieldCheck} from "lucide-react";
import {accountService,type ProfileView} from "../../core/identity/accountService";
import type {ReputationEntry} from "../../core/identity/reputation";
import type {MailStatus} from "../../core/security/panelPolicy";
import type {MailboxMonitor} from "./useMailboxStatus";

const retryReasons={
  route:"Tor пока не установил связь с устройством. Повторим автоматически.",
  secure:"Защищённое соединение не установлено. Проверим его заново.",
  receipt:"Получатель пока не подтвердил сохранение. Повторим отправку.",
  local:"Не удалось сохранить подтверждение на этом устройстве. Повторим попытку.",
};
const phases:Record<string,string>={
  starting:"Подключаемся к Tor",listening:"Приём включён",retry:"Повторяем подключение",
  bridge:"Проверяем соединение через мост Tor…",policy:"Ждём рабочий мост. Очередь сохранена.",idle:"Нет активных маршрутов",
};
const transports={obfs4:"obfs4",webtunnel:"WebTunnel",snowflake:"Snowflake"};
type MailJob=MailStatus["peers"][number]["jobs"][number];
const deliveryState=(j:MailJob)=>j.outdated?"changed":j.saved?"saved":"pending";
const deliveryLabels={changed:"Нужна новая отправка",saved:"Сохранено",pending:"В очереди"};
const queuedNotice="Запрос сохранён на этом устройстве.";
const deliveryIcons={changed:RefreshCcw,saved:CheckCheck,pending:Clock3};
export default function ReputationMailbox({persona,entry,entries,withdraw,monitor}:{persona:ProfileView;entry:ReputationEntry|null;entries:readonly ReputationEntry[];withdraw:boolean;monitor:MailboxMonitor}){
  const [selected,select]=useState(""),[code,setCode]=useState(""),[input,setInput]=useState("");
  const [busy,setBusy]=useState(false),[error,setError]=useState(""),[notice,setNotice]=useState("");
  const {status,refresh,supported}=monitor;
  const [issuer,device]=selected.split("/");
  const options=persona.contacts.flatMap(c=>c.devices.filter(d=>!d.revoked).map(d=>({
    id:c.id+"/"+d.id,name:c.displayName+" · "+d.label+" · "+d.id.slice(-8),
  })));
  const recipient=options.find(p=>p.id===selected);
  const peer=recipient && status?.peers.find(p=>!p.own && p.issuer===issuer && p.device===device);
  const delivery=entry && peer?.jobs.find(j=>j.kind===entry.kind && j.id===entry.id);
  const queue=peer?.jobs.filter(j=>!j.saved&&!j.outdated).length??0;
  const ready=peer?.state==="paired" && status?.phase==="listening" && peer.expires>Date.now()/1000;
  const labels=new Map(entries.map(row=>[row.kind+"/"+row.id,row.label]));
  useEffect(()=>{
    setNotice("");setError("");
  },[entry?.kind,entry?.id,entry?.mark,withdraw]);
  if(!persona.primary)return <p className="rep-mail-info"><LockKeyhole size={16}/> Отправлять оценки контактам через Tor можно с основного устройства.</p>;
  if(!supported)return <p className="rep-mail-info"><LockKeyhole size={16}/> Фоновый обмен через Tor доступен в приложении AltNet для Windows и Ubuntu.</p>;
  async function act(op:string){
    setBusy(true);setError("");setNotice("");setCode("");
    try{
      const data:Record<string,string|null>={op,issuer,device};
      if(op==="accept")data.code=input.trim();
      if(op==="queue"&&entry)Object.assign(data,{kind:entry.kind,id:entry.id,mark:withdraw?null:entry.mark});
      const result=await accountService.mailbox(data);
      if((op==="offer"||op==="renew")&&result)setCode(result);
      if(["accept","renew","disable","auto"].includes(op))setInput("");
      refresh();
      setNotice(op==="cardsOn"?"Обмен карточками разрешён на этом устройстве.":op==="cardsOff"?"Обмен карточками отключён.":
        op==="queue"?queuedNotice:op==="accept"?"Код проверен и сохранён.":op==="disable"?"Обмен отключён.":op==="auto"?"Вы разрешили привязку.":"Код готов. Передайте его только выбранному контакту.");
    }catch(e){setError(e instanceof Error?e.message:"Не удалось сохранить маршрут.");}
    finally{setBusy(false);}
  }
  return <section className="rep-exchange rep-mail" data-tor-mailbox aria-label="Обмен через Tor">
    <h2><ShieldCheck size={21}/> Обмен через Tor</h2>
    {!peer && <p>Выберите проверенный контакт. Нажмите «Связать через Tor» на обоих устройствах и оставьте профили открытыми. Связь действует до 28 дней.</p>}
    <label>Контакт и устройство
      <select data-mail-peer disabled={busy} value={selected} onChange={event=>{
        select(event.target.value);setCode("");setInput("");setNotice("");setError("");
      }}>
        <option value="">Выберите устройство</option>
        {options.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}
      </select>
    </label>
    {!options.length && <small>Сначала добавьте проверенный контакт в анонимном профиле.</small>}
    {recipient && <>
      <div className="rep-mail-state" role="status" data-mail-state={peer?.state??"none"} data-mail-phase={status?.phase??""}>
        <span className="rep-route-label"><i aria-hidden="true" data-ready={ready}/>{status===undefined?"Проверяем состояние…":peer?.state==="paired"?(phases[status?.phase??""]??"Ожидание"):peer?.state==="linking"?
          (status?.phase==="policy"||status?.phase==="bridge"?phases[status.phase]:"Ожидаем второе устройство через Tor…"):
          peer?.state==="invalid"?"Отключите обмен на обоих устройствах и свяжите их заново":peer?.state==="offer"?"Ожидается ответный код":"Настройте обмен"}</span>
        {status?.transport && <small data-mail-transport={status.transport}>Мост · {transports[status.transport]}</small>}
        {peer && <small>Срок привязки до {new Date(peer.expires*1000).toLocaleDateString("ru-RU")}</small>}
      </div>
      {(!peer || peer.state==="offer") && <button className="rep-save" type="button" data-mail-auto disabled={busy} onClick={()=>void act("auto")}>
        <Link2 size={16}/> Связать через Tor</button>}
      {peer?.state==="paired" && <>
        <button type="button" className={peer.cards?"rep-close":"rep-save"} disabled={busy}
          data-mail-cards={peer.cards?"on":"off"} aria-pressed={!!peer.cards}
          onClick={()=>void act(peer.cards?"cardsOff":"cardsOn")}>
          <Link2 size={16}/> {peer.cards?"Отключить обмен карточками":"Обновлять карточки через Tor"}</button>
        <small data-card-sync={peer.cardReady?"ready":peer.cards?"waiting":"off"}>
          {peer.cardReady?"Карточка проверена. Сайты из подборки можно запрашивать по CID.":
            peer.cards?"Ждём разрешения и подключения второго участника.":"Включите с обеих сторон для обновления позывного, оформления и подборки."}
        </small>
      </>}
      <p>Оценки отправляются только по вашему выбору. В Windows для связи нужен проверенный мост. В Ubuntu используются настройки мостов AltNet.</p>
      {entry && <button className="rep-save" type="button" data-mail-send disabled={busy||peer?.state!=="paired"||!!(delivery&&!delivery.saved&&!delivery.outdated)} onClick={()=>void act("queue")}>
        <Send size={16}/> {withdraw?"Отправить отзыв":"Отправить оценку"} через Tor</button>}
      {delivery && <div role="status" data-mail-delivery={deliveryState(delivery)} data-mail-notice={notice===queuedNotice?true:undefined} className="rep-receipt">
        <strong>{delivery.saved?<CheckCheck size={18}/>:delivery.outdated?<RefreshCcw size={17}/>:<Clock3 size={17}/>}{deliveryLabels[deliveryState(delivery)]}</strong>
        <span>{delivery.saved?"Устройство подтвердило сохранение выбранной версии.":delivery.outdated?"Версия или маршрут изменились. Чтобы передать текущую версию, подтвердите отправку ещё раз.":delivery.reason?retryReasons[delivery.reason]:"Ждём подтверждения от устройства. Если оно не в сети, продолжим при следующем подключении."}</span></div>}
      {peer && peer.jobs.length>0 && <details className="rep-deliveries">
        <summary><History size={16}/> Доставка на это устройство · {peer.jobs.length}{queue>0 && <b>В очереди · {queue}</b>}</summary>
        <p>Показана последняя отправка для каждой отметки. Квитанция подтверждает запись на устройстве. Статус прочтения мы не отслеживаем.</p>
        {peer.jobs.slice().reverse().map(j=>{
          const state=deliveryState(j), Icon=deliveryIcons[state];
          return <div key={j.kind+j.id} data-delivery-row={state}>
            <span>{labels.get(j.kind+"/"+j.id) || (j.kind==="person"?"Профиль":"Материал")}<small>{j.id.slice(0,10)}…{j.id.slice(-6)}</small></span>
            <b><Icon size={16}/>{deliveryLabels[state]}</b>
          </div>;
        })}
      </details>}
      {peer && <button type="button" data-mail-disable className="rep-close" disabled={busy} onClick={()=>void act("disable")}>Отключить и отменить очередь</button>}
      {peer?.state!=="linking" && <details data-mail-manual open={!!code||peer?.state==="offer"}>
        <summary>Ручная привязка по коду</summary>
        <p>Получите коды на обоих устройствах и передайте их друг другу по проверенному личному каналу. Отдельный Tor следует настройкам мостов AltNet.</p>
        <button type="button" data-mail-offer className="rep-close" disabled={busy} onClick={()=>void act("offer")}><Link2 size={16}/> Получить мой код</button>
        {peer && <button type="button" className="rep-close" disabled={busy} onClick={()=>void act("renew")}>Заменить код и отменить очередь</button>}
        {code && <><label>Ваш зашифрованный код<textarea data-mail-code readOnly rows={3} value={code} onFocus={e=>e.target.select()}/></label>
          <button type="button" className="rep-close" onClick={()=>void navigator.clipboard.writeText(code).then(()=>setNotice("Код скопирован."),()=>setError("Выделите и скопируйте код вручную."))}><Copy size={15}/> Копировать</button></>}
        <label>Код контакта<textarea rows={2} data-mail-input placeholder="alt-anon-mailbox-intro-v2.…" value={input} disabled={busy} maxLength={65536} autoComplete="off" spellCheck={false} onChange={e=>setInput(e.target.value)}/></label>
        <button type="button" className="rep-save" data-mail-accept disabled={busy||!input.trim()||!peer} onClick={()=>void act("accept")}>Проверить и включить</button>
      </details>}
    </>}
    {notice && !(delivery && notice===queuedNotice) && <p role="status" data-mail-notice>{notice}</p>}
    {error && <p role="alert" className="rep-error">{error}</p>}
  </section>;
}
