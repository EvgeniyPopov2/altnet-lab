import {useState} from "react";
import {ShieldCheck} from "lucide-react";
import {makeRoster,quorum,type Witness} from "../core/identity/nameVote";
import {validMailName} from "../core/identity/mailClaim";
import {registeredOwner,registryProgress} from "../core/mail/nameRegistry";
import {verifiedChanges} from "../core/mail/networkNames";
import {messageError} from "../core/mail/presentation";
import type {MailSession} from "../core/mail/mailbox";
import type {Profile,ProfileView} from "../core/identity/accountService";

type Props={me:ProfileView;profile:Profile;session:MailSession;name:string};

export default function MailRegistry(props:Props){
  return props.session.snapshot().network?<GlobalNames {...props}/>:<LocalNames {...props}/>;
}

function GlobalNames({me,profile,session,name}:Props){
  const [busy,wait]=useState(false);
  const {error,say,confirming,confirm}=useClaimFeedback(name);
  const net=session.snapshot().network!;
  const owner=registeredOwner(net,name),own=net.records.find(r=>r.owner===me.id);
  const device=me.devices.find(d=>d.id===me.deviceId&&!d.revoked);
  const [notice,showNotice]=useState<{name:string;text:string}>();
  async function protect(code?:string){
    if(busy||owner!==me.id)return;
    wait(true);say("");showNotice(undefined);
    try{
      const changed=await session.names.control(name,me.id,code);
      showNotice({name,text:changed?"Пять проверяющих подтвердили действующий ключ. "+
        (me.mailName===name?"Имя восстановлено.":"Теперь подпишите адрес в карточке."):"Пять проверяющих подтвердили, что замены ключа не было."});
    }catch(e){say(messageError(e));}
    finally{wait(false);}
  }
  const locked=busy||!validMailName(name);
  async function run(register:boolean){
    if(locked||register&&(confirming!==name||!!owner||!!own))return;
    confirm("");showNotice(undefined);
    wait(true);say("");
    try{await session.names.request(name,register);}
    catch(e){say(messageError(e));}
    finally{wait(false);}
  }
  return <div className="im-setting im-claim" data-network-names="">
    <div className="im-bar"><ShieldCheck aria-hidden="true"/><b>Реестр AltNet</b><small>{net.period?"5 из 7":"4 из 6"} · {profile==="anon"?"Tor":"Yggdrasil"}</small></div>
    <small>Одно постоянное имя на профиль. После замены устройства имя остаётся у прежнего профиля. Удаление из карточки его не освобождает. Проверка доступности передаёт хеш имени.</small>
    {!!net.period&&<small data-auto-admission="">Автоматический допуск · из восьми проверяющих семь подписывают заявки. Состав меняется {net.period===60?"каждую минуту на стенде":"ежедневно"}.</small>}
    {!!verifiedChanges(net)&&<small data-verified-handover="" role="status">
      Замены проверяющих подтверждены · {verifiedChanges(net)}. Прежние имена сохранены.
      {!!net.checkpoints?.length&&<span data-verified-checkpoints={net.checkpoints.length}>
        {" "}Проверено контрольных снимков · {net.checkpoints.length}.
      </span>}
    </small>}
    {own&&<strong>Ваше имя · {own.name}@mail.alt</strong>}
    <div className="im-bar">
      <button type="button" disabled={locked} onClick={()=>void run(false)}>Проверить имя</button>
      {me.primary&&<button type="button" className="pm-primary" disabled={locked||!!owner||!!own}
        onClick={()=>{say("");confirm(name);}}>Зарегистрировать имя</button>}
    </div>
    {!locked&&!owner&&!own&&confirming===name&&<div role="group" aria-label="Подтверждение регистрации" data-confirm-name="">
      <strong><bdi>{name}@mail.alt</bdi></strong>
      <p>Закрепить адрес навсегда за текущим профилем? Проверяющие получат отпечаток профиля и открытые ключи профиля и устройства.</p>
      <div className="im-bar">
        <button type="button" onClick={()=>confirm("")}>Отмена</button>
        <button type="button" className="pm-primary" onClick={()=>void run(true)}>Закрепить навсегда</button>
      </div>
    </div>}
    {busy&&<small role="status">Ждём подписи. При задержке подключим резерв.</small>}
    {owner&&<div role="status"><b>{owner===me.id?(net.period?"Подтверждено пятью подписями":"Подтверждено четырьмя подписями"):"Такое имя уже занято в реестре"}</b>
      <br/><code dir="ltr">{owner}</code>
      {owner===me.id&&name!==me.mailName&&<small>Нажмите «Подписать адрес», чтобы обновить карточку.</small>}
    </div>}
    {error&&<small role="alert">{error}</small>}
    {me.primary&&net.period&&<section className="im-return" key={me.deviceId+name} aria-label="Защита имени">
      <b>{me.canRestoreMail?"Вернуть имя на это устройство":"Защита имени"}</b>
      {!me.canRestoreMail&&<small>Перед переносом откройте «Профиль → Устройства» и сохраните свежую копию. Держите код отдельно. На новом устройстве выберите восстановление.</small>}
      {me.canRestoreMail&&!owner&&<small>Введите прежнее имя выше и нажмите «Проверить имя». Повторная регистрация не нужна.</small>}
      {me.canRestoreMail&&owner===me.id&&<form data-mail-recovery="" onSubmit={e=>{
        e.preventDefault();
        const code=String(new FormData(e.currentTarget).get("restore")??"").trim();
        e.currentTarget.reset();
        if(code)void protect(code);
      }}>
        <small>Прежние карточки перестанут подходить для доставки по этому имени в обновлённых клиентах. Новую полную карточку передайте контактам. Код остаётся здесь.</small>
        <label>Новый код восстановления
          <input required name="restore" type="password" autoComplete="off" spellCheck={false} maxLength={54} placeholder="ALT-R1-…"/>
        </label>
        <label className="im-toggle"><input required type="checkbox"/>Сохранил новую копию и код отдельно</label>
        <button className="pm-primary" type="submit" disabled={busy}>Подтвердить перенос</button>
      </form>}
      {owner===me.id&&<button type="button" disabled={busy} onClick={()=>void protect()}>Проверить ключ устройства</button>}
      {notice?.name===name&&<small role="status">{notice.text}</small>}
    </section>}
    <details><summary>Сеть и допуск</summary>
      <small>Код сети из установленной сборки</small><code dir="ltr">{net.root}</code>
      {net.period?<small>Допуск запрашивается при регистрации. В сеть уходят только подписанные открытые данные этого профиля и хеш имени. Действуют ограничения частоты регистраций.</small>:device&&me.primary&&<>
        <small>Для допуска сверяйте профиль и устройство с независимыми проверяющими. Эти данные связывают устройство с профилем. Передавайте их только проверяющим своего профиля.</small>
        <code dir="ltr">{JSON.stringify({owner:me.id,device:device.key})}</code>
      </>}
    </details>
  </div>;
}

function LocalNames({me,profile,session,name}:Props){
  const [setup,show]=useState(false),[selected,select]=useState<Witness[]>([]);
  const [code,display]=useState(""),[confirmed,confirm]=useState(false);
  const [busy,wait]=useState(false),[error,say]=useState("");
  const r=session.snapshot().registry;
  const api=session.registry;
  const candidates=setup||r?api.candidates():[];
  const contact=(id:string)=>id===me.id?"Это устройство":me.contacts.find(c=>c.id===id)?.callsign??"Нет связи";
  const progress=r&&registryProgress(r,me.id);
  const owner=r&&registeredOwner(r,name);
  const voter=r?.members.some(p=>p.device===me.deviceId&&p.id===me.id);
  const applicants=me.contacts.filter(c=>!r?.members.some(w=>w.id===c.id)&&
    (r?.admit.includes(c.id)||candidates.some(m=>m.id===c.id)));
  async function act(work:()=>Promise<void>){
    wait(true);say("");
    try{await work();}catch(e){say(messageError(e));}
    finally{wait(false);}
  }
  return <div className="im-setting im-claim" data-name-registry="">
    <div className="im-bar"><ShieldCheck aria-hidden="true"/><b>Реестр имён</b>
      {r&&<small>Нужно {quorum(r)} из {r.members.length}</small>}</div>
    {!r?<><small>Общий реестр в этой сборке не подключён. Без локального реестра имя действует по карточке. Для общей регистрации участники выбирают одну группу проверяющих и сверяют её код.</small>
      <button type="button" onClick={()=>show(!setup)}>{setup?"Свернуть":"Настроить реестр"}</button>
      {setup&&<>
        <small>Выберите 4–7 разных владельцев с отметкой «Доверяю». По одному устройству у каждого. Выберите себя только для участия в проверке заявок.</small>
        {candidates.map(w=><label key={w.device} className="im-toggle">
          <input type="checkbox" disabled={busy} checked={selected.some(x=>x.device===w.device)} onChange={e=>{
            display("");confirm(false);say("");
            select(e.target.checked?[...selected.filter(x=>x.id!==w.id),w]:selected.filter(x=>x.device!==w.device));
          }}/><bdi>{contact(w.id)} · {w.device.slice(0,12)}</bdi>
        </label>)}
        {new Set(candidates.map(x=>x.id)).size<4&&<small>Пока недостаточно проверенных контактов. Добавьте их в текущем профиле.</small>}
        <button type="button" disabled={busy||selected.length<4||selected.length>7}
          onClick={()=>void act(async()=>display((await makeRoster(profile,selected)).domain))}>Получить код группы</button>
        {code&&<>
          <code dir="ltr">{code}</code>
          <small>Сравните весь код по независимому каналу. После подключения короткие адреса в этом профиле на этом устройстве требуют подтверждения реестра. Состав закрепляется без замены.</small>
          <label className="im-toggle"><input type="checkbox" checked={confirmed} onChange={e=>confirm(e.target.checked)}/>Я сверил код группы</label>
          <button className="pm-primary" type="button" disabled={!confirmed||busy} onClick={()=>void act(async()=>api.connect(selected,code))}>Подключить реестр</button>
        </>}
      </>}
    </>:<>
      <details><summary>Код и участники группы</summary><code dir="ltr">{r.domain}</code>
        {r.members.map(w=><div key={w.device}><bdi>{contact(w.id)}</bdi> · {w.device.slice(0,12)}</div>)}</details>
      <small>Имя уникально внутри этой группы и профиля сети. Проверяющие видят запрошенное имя. Закрепить можно одно имя навсегда. Удаление из карточки его не освобождает.</small>
      <div className="im-bar">
        {me.primary&&<button type="button" className="pm-primary" disabled={busy||!validMailName(name)||!!owner}
          onClick={()=>{if(window.confirm("Закрепить "+name+"@mail.alt за этим профилем без возможности смены?"))
            void act(()=>api.request(name,true));}}>Зарегистрировать имя</button>}
        <button type="button" disabled={busy||!validMailName(name)||!!owner} onClick={()=>void act(()=>api.request(name,false))}>Проверить имя</button>
      </div>
      {owner&&<strong role="status">{owner===me.id?"Имя закреплено за вами":"Такое имя уже занято в реестре"}</strong>}
      {progress&&!progress.finished&&!progress.expired&&<button type="button" disabled={busy} onClick={()=>void act(async()=>{
        let reached=0;
        for(const m of r.members){
          if(m.id===me.id)continue;
          try{if(!await api.refresh(m))reached++;}catch{continue;}
        }
        if(!reached)throw Error("Участники пока недоступны. Заявка сохранена.");
      })}>Проверить ответы</button>}
      {progress&&<div role="status"><bdi>{progress.name}@mail.alt</bdi>
        {progress.owner?<><code dir="ltr">{progress.owner}</code>
          {progress.owner===me.id&&me.mailName!==progress.name&&<small>Для публикации в карточке введите это имя и нажмите «Подписать адрес».</small>}</>:
          progress.register&&progress.other?<small>За вами уже закреплено имя {progress.other}.</small>:
          progress.expired?<small>Срок запроса истёк. Повторите проверку, прежние подписи сохраняются.</small>:
          <small>{progress.register?" Согласий — "+progress.ready+" из "+progress.needed+". Подписей — "+progress.bound+".":" Пока нет подтверждённого ответа."}
            {" "}Продолжим при проверке почты. Отсутствие ответа не означает, что имя свободно.</small>}
      </div>}
      {voter&&<details><summary>Допуск к регистрации</summary>
        <small>Проверяющие уже допущены. Разрешайте по одному профилю на человека после независимой сверки. Допуск действует сразу и не отменяет выданные подписи.</small>
        {applicants.map(p=><label className="im-toggle" key={p.id}><input type="checkbox" disabled={busy}
          checked={r.admit.includes(p.id)} onChange={e=>{const grant=e.target.checked;void act(()=>api.admit(p.id,grant));}}/>
          <bdi>{p.callsign} · {p.id.slice(0,12)}</bdi></label>)}</details>}
    </>}
    {error&&<small role="alert">{error}</small>}
  </div>;
}

// Запрос может завершиться уже после изменения поля имени.
// Занятость реестра остаётся общей, ошибка и согласие относятся к одному имени.
function useClaimFeedback(name:string){
  const [failure,setFailure]=useState({name,text:""});
  const [confirming,confirm]=useState("");
  if(confirming&&confirming!==name)confirm("");
  if(failure.name!==name)setFailure({name,text:""});
  return {error:failure.text,say:(text:string)=>setFailure({name,text}),confirming,confirm};
}
