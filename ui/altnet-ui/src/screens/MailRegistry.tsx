import {useState} from "react";
import {ShieldCheck} from "lucide-react";
import {makeRoster,quorum,type Witness} from "../core/identity/nameVote";
import {validMailName} from "../core/identity/mailClaim";
import {registeredOwner,registryProgress} from "../core/mail/nameRegistry";
import {messageError} from "../core/mail/presentation";
import type {MailSession} from "../core/mail/mailbox";
import type {Profile,ProfileView} from "../core/identity/accountService";

type Props={me:ProfileView;profile:Profile;session:MailSession;name:string};

export default function MailRegistry({me,profile,session,name}:Props){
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
    {!r?<><small>Без реестра имя действует по карточке. Для общей регистрации участники выбирают одну группу проверяющих и сверяют её код.</small>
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
