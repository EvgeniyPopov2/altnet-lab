import {useEffect,useState} from "react";
import {KeyRound,ShieldCheck,UsersRound} from "lucide-react";
import {accountService as account,type Profile,type ProfileView} from "../../core/identity/accountService";
import type {RecoveryMode} from "../../core/identity/recoveryParts";
import type {RecoveryKit} from "./IdentityAccess";
import {Field,IdentityForm,ImportText,Material,PasswordPair} from "./IdentityFields";
import "./recovery.css";

type Grant=Awaited<ReturnType<typeof account.recoveryList>>[number];
type Props={profile:Profile;persona:ProfileView};
const method={contacts:"Двое из трёх",own:"Моё устройство"};
const describe=(e:unknown)=>e instanceof Error?e.message:"Не удалось открыть хранилище восстановления.";
const scope=(p:Profile)=>p==="fast"?"Быстрый":"Анонимный";
function Modes({mode,select}:{mode:RecoveryMode;select:(m:RecoveryMode)=>void}){
  return <div className="id-tabs" aria-label="Способ восстановления">
    {(["own","contacts"] as const).map(m=><button type="button" key={m} data-rescue-mode={m}
      aria-pressed={mode===m} onClick={()=>select(m)}>{method[m]}</button>)}
  </div>;
}
function Setup({profile,persona,mode}:Props&{mode:RecoveryMode}){
  const [packets,show]=useState<Awaited<ReturnType<typeof account.prepareRecovery>>>([]);
  const marks=account.getSnapshot().reputation?.[profile]??[];
  const own=mode==="own";
  const people=own?[persona]:persona.contacts.filter(c=>marks.some(r=>r.kind==="person"&&r.id===c.id&&r.mark==="trusted"));
  const slots=people.flatMap(c=>c.devices.filter(d=>!d.revoked&&d.id!==persona.deviceId).map(d=>({
    id:c.id,device:d.id,label:c.callsign+" · "+d.label+" · "+d.id.slice(0,10)
  })));
  const count=own?1:3;
  const [selected,choose]=useState<string[]>([]);
  if(packets.length)return <>
    <p role="status">Комплект создан. Передайте каждый файл только указанному получателю. Завершите настройку на всех выбранных устройствах.</p>
    <p>Получатель открывает тот же профиль → «Устройства» → «Хранить часть или помочь». Сверьте полный отпечаток устройства. Попросите подтвердить сохранение. Фразу и код никому не передавайте.</p>
    {packets.map((p,i)=><div className="id-rescue-card" key={p.device}>
      <b>{slots.find(s=>s.id===p.id&&s.device===p.device)?.label}</b>
      <code>{p.device}</code>
      <Material label={"Зашифрованный файл "+(i+1)} name={"part-"+i} value={p.packet} filename={"altnet-part-"+(i+1)+".altnet"}/>
    </div>)}
    <button className="id-back" onClick={()=>show([])} type="button">Скрыть файлы</button>
  </>;
  return <>
    <p>{own?"Разрешите другому своему устройству помочь, если основное потеряется. Понадобятся доступ к нему и секретная фраза.":
      "Выберите трёх разных людей, которых знаете лично. В этом профиле вы должны взаимно проверить карточки и поставить отметку «Доверяю». Для восстановления понадобятся ответы любых двух из них и ваша секретная фраза."}</p>
    {new Set(slots.map(s=>s.id)).size<count?<small>{own?"Сначала подключите второе устройство через «Подтвердить новое устройство».":"Нужны три доверенных контакта с действующими устройствами."}</small>:
      <IdentityForm action="rescue-create" label="Подготовить зашифрованные файлы" run={async v=>{
        if(v.phrase!==v.repeat)throw Error("Фразы не совпадают.");
        const helpers=Array.from({length:count},(_,i)=>({id:v["helper"+i].slice(0,64),device:v["helper"+i].slice(65)}));
        show(await account.prepareRecovery(profile,mode,helpers,v.recoveryCode.trim(),v.phrase,v.password,v.book==="on"));
      }}>
        {Array.from({length:count},(_,i)=><label className="id-field" key={i}>
          <span>{own?"Второе устройство":"Помощник "+(i+1)}</span>
          <select name={"helper"+i} required value={selected[i]??""} onChange={e=>{
            const next=selected.slice();next[i]=e.target.value;choose(next);
          }}><option value="">Выберите устройство</option>
            {slots.map(s=><option key={s.device} value={s.id+"/"+s.device}
              disabled={selected.some((v,j)=>j!==i&&v?.startsWith(s.id+"/"))}>{s.label}</option>)}
          </select>
        </label>)}
        <Field name="password" label="Пароль этого устройства" password="current"/>
        <Field name="recoveryCode" label="Действующий код восстановления" secret/>
        <Field name="phrase" label="Отдельная секретная фраза" hint="Не менее четырёх разных слов и 20 знаков. Лучше шесть случайных слов. Запомните их или храните отдельно. Без фразы этот способ не сработает." maxLength={256} secret/>
        <Field name="repeat" label="Повторите фразу" maxLength={256} secret/>
        <label className="id-check"><input name="book" type="checkbox" defaultChecked/>Включить контакты и отметки в зашифрованный комплект</label>
        <small>Права восстанавливаются для обеих карточек. Переписка не входит. После изменений обновите файлы. Новая выдача не уничтожает старые файлы у получателей.</small>
      </IdentityForm>}
  </>;
}

function Help({profile,grant,refresh}:{profile:Profile;grant:Grant;refresh:()=>void}){
  const [request,change]=useState(""),[reply,show]=useState("");
  const [reset,clear]=useState(0);
  return <details className="id-rescue-card" data-rescue-saved="" onToggle={e=>{
    if(!e.currentTarget.open){show("");change("");clear(i=>i+1);}
  }}>
    <summary>{grant.callsign} · {method[grant.mode]}</summary>
    <small>Отпечаток владельца · {new Date(grant.created).toLocaleDateString("ru-RU")}</small>
    <code data-rescue-owner="">{grant.owner}</code>
    <p>Убедитесь, что перед вами владелец. Сверьте код с экраном нового устройства лично или по заранее известному независимому каналу. Не доверяйте коду из того же сообщения, что и запрос.</p>
    <IdentityForm key={reset} action="rescue-approve" label="Подтвердить запрос" run={async v=>{
      show("");show(await account.approveRecovery(profile,grant.plan,request.trim(),v.check,v.password));
      change("");clear(i=>i+1);
    }}>
      <ImportText name="request" label="Запрос нового устройства" value={request} onChange={s=>{change(s);show("");}}/>
      <Field name="check" label="Код сверки с другого экрана" hint="Все 32 знака. Не вводите чужой пароль или секретную фразу."/>
      <Field name="password" label="Пароль этого устройства" password="current"/>
      <label className="id-check"><input type="checkbox" required/>Я проверил личность владельца и код</label>
    </IdentityForm>
    {reply&&<Material label="Передайте ответ только владельцу" name="answer" value={reply} filename="altnet-answer.altnet"/>}
    <details><summary>Прекратить хранение</summary>
      <IdentityForm action="rescue-forget" label="Удалить с этого устройства" run={async v=>{
        await account.forgetRecoveryPart(profile,grant.plan,v.password);refresh();
      }}><small>Удалится только местная часть. Переданные файлы и ответы останутся у получателей.</small>
        <Field name="password" label="Подтвердите пароль" password="current"/></IdentityForm></details>
  </details>;
}
function Shelf({profile}:{profile:Profile}){
  const [saved,list]=useState<Grant[]>([]),[error,say]=useState(""),[packet,input]=useState(""),[version,bump]=useState(0);
  const refresh=()=>bump(v=>v+1);
  useEffect(()=>{
    let active=true;
    account.recoveryList(profile).then(rows=>{if(active){list(rows);say("");}},e=>{if(active)say(describe(e));});
    return ()=>{active=false;};
  },[profile,version]);
  return <>
    {error&&<p role="alert">{error}</p>}
    {saved.map(r=><Help profile={profile} grant={r} key={r.plan} refresh={refresh}/>)}
    <IdentityForm key={version} action="rescue-import" label="Проверить и сохранить" run={async v=>{
      await account.storeRecoveryPart(profile,packet.trim(),v.replace||undefined);
      input("");refresh();
    }}>
      <ImportText name="packet" label="Файл от владельца" value={packet} onChange={input}/>
      {saved.length>0&&<label className="id-field"><span>Если комплект обновился</span>
        <select name="replace"><option value="">Сохранить без замены</option>
          {saved.map(r=><option value={r.plan} key={r.plan}>Заменить · {r.callsign} · {r.owner.slice(0,10)}</option>)}
        </select></label>}
      <small>Файл привязан к этому устройству. Сохраните его в профиле, для которого он создан. Для помощи знакомому нужна отметка «Доверяю».</small>
    </IdentityForm>
  </>;
}
export function RecoveryTeam({profile,persona}:Props){
  const [mode,select]=useState<RecoveryMode>("own");
  const [open,setOpen]=useState(false),[setup,expand]=useState(false);
  return <div className="id-rescue">
    {persona.primary&&<details data-rescue-setup="" onToggle={e=>expand(e.currentTarget.open)}><summary><ShieldCheck size={17}/>Настроить восстановление без копии</summary>
      {setup&&<><Modes mode={mode} select={select}/><Setup key={mode} {...{profile,persona,mode}}/></>}
    </details>}
    <details data-rescue-shelf="" onToggle={e=>setOpen(e.currentTarget.open)}>
      <summary><UsersRound size={17}/>Хранить часть или помочь</summary>
      {open&&<Shelf profile={profile}/>}
    </details>
  </div>;
}

export function RecentCards(){
  return <details><summary>Карточка менялась после создания комплекта?</summary>
    <p>У проверенного контакта можно получить свою последнюю полную карточку для проверки непрерывности истории. Оба поля необязательны.</p>
    <label className="id-field">Быстрый профиль<textarea name="latestFast" rows={2} maxLength={6291456} spellCheck={false}/></label>
    <label className="id-field">Анонимный профиль<textarea name="latestAnon" rows={2} maxLength={6291456} spellCheck={false}/></label>
  </details>;
}
export function HelpEntry({saved}:{saved:(v:RecoveryKit)=>void}){
  const [mode,select]=useState<RecoveryMode>("own"),[profile,choose]=useState<Profile>("fast");
  const [job,start]=useState<Awaited<ReturnType<typeof account.requestRecovery>>>();
  const [resume,resuming]=useState(false),[pending,load]=useState("");
  const [first,one]=useState(""),[second,two]=useState("");
  const reset=()=>{start(undefined);load("");one("");two("");resuming(false);};
  return <div className="id-rescue">
    <header className="id-card-heading"><KeyRound size={19}/><b>Восстановление с помощью</b></header>
    {!job&&!resume?<><p>Этот способ работает, если вы заранее передали зашифрованные файлы. Выберите профиль и способ, которые использовали тогда.</p>
      <Modes mode={mode} select={select}/>
      <div className="id-tabs">{(["fast","anon"] as const).map(p=><button key={p} type="button" aria-pressed={profile===p} onClick={()=>choose(p)}>{scope(p)}</button>)}</div>
      <IdentityForm key={profile+mode} action="rescue-request" label="Создать запрос на 30 минут" run={async v=>start(await account.requestRecovery(profile,mode,v.password))}>
        <p>Задайте новый пароль этого устройства. Он также защитит черновик запроса.</p><PasswordPair/>
      </IdentityForm>
      <button type="button" className="id-back" onClick={()=>resuming(true)}>Продолжить с сохранённым запросом</button>
    </>:<>
      {job&&<>
        <small>{scope(profile)} · {method[mode]} · до {new Date(job.expires).toLocaleTimeString("ru-RU")}</small>
        <Material label={mode==="own"?"Передайте запрос своему устройству":"Передайте один запрос двум помощникам"} name="helpRequest" value={job.request} filename="altnet-help.altnet"/>
        <p>На другом устройстве откройте «Устройства» → «Хранить часть или помочь». Сверьте этот код отдельно от запроса.</p>
        <code data-rescue-check="">{job.check.match(/.{4}/g)?.join(" ")}</code>
        <details><summary>Сохранить черновик до окончания запроса</summary>
          <Material label="Оставьте только у себя" name="privateRequest" value={job.pending} filename="altnet-private-request.altnet" secret/>
        </details>
      </>}
      <IdentityForm action="rescue-finish" label="Восстановить и отозвать прежние устройства" run={async v=>{
        saved(await account.finishRecovery({pending:job?.pending??pending.trim(),password:v.password,deviceName:v.deviceName,
          expectedOwner:v.owner.trim().toLowerCase(),phrase:v.phrase,responses:mode==="own"?[first.trim()]:[first.trim(),second.trim()],
          latestCards:{fast:v.latestFast.trim(),anon:v.latestAnon.trim()}}));
      }}>
        {resume&&<ImportText name="pending" label="Личный черновик запроса" value={pending} onChange={load}/>}
        <ImportText name="first" label="Зашифрованный ответ" value={first} onChange={one}/>
        {mode==="contacts"&&<ImportText name="second" label="Ответ второго помощника" value={second} onChange={two}/>}
        <Field name="owner" label="Ваш полный отпечаток" hint="Сверьте все 64 знака с записью у помощника или на своём устройстве."/>
        <Field name="phrase" label="Секретная фраза восстановления" maxLength={256} secret/>
        <Field name="password" label="Новый пароль, заданный для запроса" password="current"/>
        <Field name="deviceName" label="Название нового устройства" maxLength={64}/>
        <RecentCards/>
        <label className="id-check"><input required type="checkbox"/>Отозвать прежние устройства обеих карточек</label>
        <small>Сохраните новый комплект. Для каждого имени @mail.alt откройте «Почта» → «Ящики», проверьте имя и подтвердите перенос новым кодом. Затем настройте помощь заново.</small>
      </IdentityForm>
      <button className="id-back" type="button" onClick={reset}>Начать заново</button>
    </>}
  </div>;
}
