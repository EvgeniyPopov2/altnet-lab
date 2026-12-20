import {useState} from "react";
import {ArrowLeft,Check,Copy,Plus,Trash2,X} from "lucide-react";
import {validMailName} from "../core/identity/mailClaim";
import {accountService,type Profile,type ProfileView} from "../core/identity/accountService";
import {address,shortAddress,validBox} from "../core/mail/letter";
import {checkConfig,defaults,localDate,uid,type Settings,type Rule} from "../core/mail/organizer";
import {routeUsage} from "../core/mail/routeDelivery";
import {registeredOwner,registryGuard} from "../core/mail/nameRegistry";
import MailRegistry from "./MailRegistry";
import type {MailBook,MailSession} from "../core/mail/mailbox";

const tabs=["Общие","Входящие","Ящики","Ярлыки","Фильтры и блокировка","Подписи","Шаблоны","Автоответчик","Оформление","Офлайн и уведомления","Клавиши"];
const actions={label:"Добавить ярлык",star:"Отметить звездой",important:"Сделать важным",archive:"В архив",spam:"В спам",read:"Прочитано"};
const blankRule=():Rule=>({key:uid(),match:"",sender:"",label:"",files:false,action:"star"});
const themes={inherit:"Как в AltNet",midnight:"Полночь",paper:"Бумага",forest:"Хвойный лес"};

type Props={profile:Profile;me:ProfileView;book:MailBook;session:MailSession;start:number;close:()=>void;
  save:(s:Settings,apply:boolean)=>Promise<void>;legacy:()=>void};
export default function MailPreferences({profile,me,book,session,start,close,save,legacy}:Props){
  const [tab,go]=useState(start),[c,set]=useState(book.settings),[error,report]=useState("");
  const [alias,setAlias]=useState(me.mailName??"");
  const source=book.network??book.registry;
  const verified=source&&registeredOwner(source,alias)===me.id;
  const taken=!!alias&&(!verified&&me.contacts.some(p=>p.mailName===alias)||book.pins.some(p=>p.name===alias));
  async function signAddress(name:string){
    if(name&&taken)return;
    wait(true);report("");
    try{
      if(name)registryGuard(session.snapshot().network??session.snapshot().registry,name,me.id);
      await accountService.setMailName(profile,name);
      setAlias(name);
      report("Проверьте адрес в карточке. Для обновления у контактов нужна её новая полная версия.");
    }catch{report("Не удалось обновить карточку. Проверьте основной профиль и подтверждение.");}
    finally{wait(false);}
  }
  const [box,setBox]=useState(""),[tag,setTag]=useState(""),[blocked,block]=useState("");
  const [rule,edit]=useState(blankRule),[reapply,apply]=useState(false),[busy,wait]=useState(false);
  const patch=(p:Partial<Settings>)=>{set({...c,...p});report("");};
  const v=c.vacation;
  const vacation=(p:Partial<typeof v>)=>patch({vacation:{...v,...p,since:Date.now()}});
  const select=(key:keyof Settings,label:string,choices:(string|number)[],titles?:string[])=>
    <label className="im-field">{label}<select value={String(c[key])} onChange={e=>patch({[key]:choices[e.target.selectedIndex]})}>
      {choices.map((x,i)=><option key={x} value={x}>{titles?.[i]??x}</option>)}</select></label>;
  const toggle=(key:keyof Settings,label:string)=><label className="im-toggle">
    <input type="checkbox" checked={!!c[key]} onChange={e=>patch({[key]:e.target.checked})}/>{label}</label>;
  const peers=me.contacts.map(p=><option key={p.id} value={p.id}>{p.callsign} · {p.id.slice(0,10)}</option>);
  const snippets=tab===5?"signatures":"templates";
  const list=c[snippets];
  function addRule(){
    const next={...c,rules:[...c.rules.filter(r=>r.key!==rule.key),rule]};
    try{checkConfig(next);patch(next);edit(blankRule());}
    catch(e){report((e as Error).message);}
  }
  async function submit(){
    wait(true);report("");
    try{
      checkConfig(c);
      if(c.alerts!=="off"&&c.alerts!==book.settings.alerts){
        if(!("Notification" in window)||await Notification.requestPermission()!=="granted")
          throw Error("Нет разрешения на уведомления. Выберите «Выкл.» или дайте разрешение в системе.");
      }
      await save(c,reapply);
    }catch(e){report(e instanceof Error&&/[а-яё]/i.test(e.message)?e.message:"Не удалось сохранить параметры.");}
    finally{wait(false);}
  }
  return <section className="im-prefs" data-theme={c.theme} aria-label="Настройки почты">
    <div className="im-bar"><button onClick={close} disabled={busy} aria-label="Вернуться в почту"><ArrowLeft/></button>
      <h2>Настройки почты</h2><small>{profile==="anon"?"Tor":"Yggdrasil"} · {me.callsign}</small></div>
    <select className="im-sections" aria-label="Раздел настроек" value={tab} onChange={e=>{go(Number(e.target.value));report("");}}>
      {tabs.map((name,i)=><option key={i} value={i}>{name}</option>)}
    </select>
    <nav>{tabs.map((name,i)=><button aria-current={tab===i} key={name} onClick={()=>{go(i);report("");}}>{name}</button>)}</nav>
    <div className="im-scroll" key={tab}><fieldset disabled={busy} className="im-options">
      <h3>{tabs[tab]}</h3>
      {tab===0&&<>
        {select("undo","Время на отмену отправки",[0,5,10,20,30],["Без задержки","5 секунд","10 секунд","20 секунд","30 секунд"])}
        {select("advance","После перемещения письма",["list","next","previous"],["К списку","К следующему","К предыдущему"])}
        {toggle("autosave","Сохранять текст черновика автоматически")}
        {toggle("sendArchive","Показывать «Отправить и архивировать» в ответах")}
        {toggle("quote","Вставлять цитату при ответе")}
        {toggle("quick","Предлагать быстрые ответы")}
        {toggle("markup","Показывать выделение, курсив и цитаты")}
        <p>Письма открываются без сценариев, внешних картинок и счётчиков. Вложения выдаются только после проверки на устройстве.</p>
      </>}
      {tab===1&&<>
        {select("pages","Писем или цепочек на странице",[10,25,50,100])}
        {select("sort","Порядок писем",["date","unread","important","old"],["Сначала новые","Сначала непрочитанные","Сначала важные","Сначала старые"])}
        {select("pane","Просмотр письма",["right","single"],["Справа от списка","На всю ширину"])}
        {select("readAfter","Отметить прочитанным",[0,3,10,30,-1],["Сразу","Через 3 секунды","Через 10 секунд","Через 30 секунд","Вручную"])}
        {select("remind","Напомнить об ответе",[0,1,3,7],["Никогда","Через день","Через 3 дня","Через неделю"])}
        {toggle("group","Собирать ответы в цепочки")}
        {toggle("snippets","Показывать начало письма")}
        {toggle("hover","Быстрые действия при наведении")}
      </>}
      {tab===2&&<>
        <div className="im-setting im-claim">
          <b>Короткий адрес</b>
          <small>{book.network?"Имя общее для всей сети. Получателям понадобится обновлённая карточка.":"Локальные имена в разных группах и профилях могут совпасть."}</small>
          {me.primary?<><div className="im-bar">
            <label className="im-alias"><input aria-label="Короткое имя почты" autoCapitalize="none" autoComplete="off" spellCheck={false}
              placeholder="evgeniy" maxLength={32} value={alias} onChange={e=>setAlias(e.target.value.replace(/[A-Z]/g,x=>x.toLowerCase()))}/>@mail.alt</label>
            <button type="button" className="pm-primary" disabled={busy||taken||!!source&&!verified||!validMailName(alias)||me.mailName===alias}
              onClick={()=>void signAddress(alias)}>Подписать адрес</button>
            {me.mailName&&<button type="button" onClick={()=>void signAddress("")}>Убрать адрес</button>}
          </div>
          {taken&&<small role="alert">Такое имя уже занято в вашей адресной книге. Выберите другое имя.</small>}
          <small>{source?"Сначала закрепите имя в реестре ниже. При знакомстве сверяйте полный отпечаток ключа.":"Без общего реестра подписанные имена могут совпасть. При знакомстве сверяйте полный отпечаток ключа."}</small>
          <small>3–32 знака. Начните с латинской буквы. Допустимы цифры, дефис и подчёркивание. Подпись меняет карточку сразу, отдельно от настроек.</small></>:
          <small>Изменить имя можно на основном устройстве.</small>}
        </div>
        <MailRegistry {...{profile,me,session}} name={alias}/>
        <div className="im-setting">
          <b>Знакомства через почту</b>
          {toggle("acceptSearch","Принимать запросы по моему короткому адресу")}
          <small>Только через знакомых с отметкой «Доверяю». Полную карточку вы отправляете после сверки ключа.</small>
          {toggle("relaySearch","Помогать доверенным контактам находить друг друга")}
          <small>При поиске через общего знакомого посредник видит запрос и ответ. Для пересылки владельцу нужна его полная карточка.</small>
          {toggle("chainSearch","Разрешить цепочки для выбранных действий")}
          <small>В цепочке запрос может прийти от незнакомого участника через доверенного соседа. При включённой помощи запрос с неизвестным именем может уйти одному из ваших доверенных контактов. Ответ зашифрован для инициатора. Хранение писем включается отдельно.</small>
        </div>
        <div className="im-setting im-routing">
          <b>Доставка по цепочке</b>
          {toggle("chainMail","Отправлять и принимать письма через доверенных участников")}
          <small>Включите на обоих концах. Если сосед недоступен, почта попробует другой путь. Подтверждение приходит от устройства получателя. Прямое получение остаётся доступным.</small>
          {toggle("forwardMail","Помогать пересылать чужие зашифрованные письма")}
          <small>Только между доверенными соседями в этом профиле. Соседи видят размер и время передачи. Для пересылки нужна открытая почта или фоновая проверка.</small>
          {select("mailQuota","Лимит пересылки, МиБ",[16,32,64,128,256])}
          <small>Активные копии занимают около {(routeUsage(book.routes)/1048576).toFixed(2)} МиБ. Повторные попытки идут до 24 часов.</small>
        </div>
        <p>Дополнительные адреса привязаны к ключу этого профиля. У них общий отпечаток, поэтому адреса можно сопоставить. Для независимой личности используйте другой профиль.</p>
        {select("primary","Отправлять по умолчанию",["",...c.boxes],["Основной ящик",...c.boxes])}
        {["",...c.boxes].map(key=><div className="im-setting" key={key}>
          <div className="im-bar"><b>{key||"Основной ящик"}</b>
            <button aria-label="Копировать адрес" onClick={()=>void navigator.clipboard.writeText(address(profile,me.id,key)).then(()=>report("Скопировано."),()=>report("Скопируйте адрес вручную."))}><Copy/></button>
            {key&&<button aria-label="Убрать ящик" onClick={()=>{
              if(book.plans.some(p=>p.draft.from===key))return report("Сначала отмените запланированные письма этого ящика.");
              patch({boxes:c.boxes.filter(x=>x!==key),primary:c.primary===key?"":c.primary});
            }}><X/></button>}</div>
          {me.mailName&&(!source||registeredOwner(source,me.mailName)===me.id)&&<div className="im-bar"><code>{shortAddress(me.mailName,key)}</code>
            <button aria-label="Копировать короткий адрес" onClick={()=>void navigator.clipboard.writeText(shortAddress(me.mailName!,key))
              .then(()=>report("Скопировано."),()=>report("Скопируйте адрес вручную."))}><Copy/></button></div>}
          <code>{address(profile,me.id,key)}</code>
        </div>)}
        <div className="im-bar"><input aria-label="Имя ящика" value={box} placeholder="studio" maxLength={24} onChange={e=>setBox(e.target.value.toLowerCase())}/>
          <button onClick={()=>{if(!validBox(box)||c.boxes.includes(box))return report("Нужно свободное имя, начиная с латинской буквы. Допустимы цифры, дефис и подчёркивание.");
            patch({boxes:[...c.boxes,box]});setBox("");}}><Plus/>Добавить ящик</button></div>
        <p>При удалении ящика его письма останутся в «Все ящики». Отправители по-прежнему смогут написать на этот адрес. Для запрета используйте блокировку.</p>
        {profile==="fast"&&localStorage.getItem("altnet.mail.store.v1")&&<button onClick={legacy}>Читать локальный архив прежней версии</button>}
      </>}
      {tab===3&&<>
        {c.tags.map(t=><div className="im-bar" key={t.key}>
          <input type="color" aria-label="Цвет ярлыка" value={t.color} onChange={e=>patch({tags:c.tags.map(x=>x===t?{...x,color:e.target.value}:x)})}/>
          <input aria-label="Название ярлыка" maxLength={32} value={t.name} onChange={e=>patch({tags:c.tags.map(x=>x===t?{...x,name:e.target.value}:x)})}/>
          <button aria-label="Удалить ярлык" onClick={()=>{
            if(c.rules.some(r=>r.label===t.key))return report("Сначала измените фильтр с этим ярлыком.");
            patch({tags:c.tags.filter(x=>x!==t)});
          }}><Trash2/></button></div>)}
        <div className="im-bar"><input value={tag} placeholder="Название ярлыка" aria-label="Новый ярлык" maxLength={32} onChange={e=>setTag(e.target.value)}/>
          <button disabled={!tag.trim()} onClick={()=>{patch({tags:[...c.tags,{key:uid(),name:tag.trim(),color:"#71c6dd"}]});setTag("");}}><Plus/>Создать ярлык</button></div>
        <p>Ярлыки доступны в списке, в самом письме и в фильтрах. Удаление ярлыка сохраняет письма.</p>
      </>}
      {tab===4&&<>
        {c.rules.map(r=><div className="im-bar" key={r.key}><button onClick={()=>edit(r)}>
          {[me.contacts.find(p=>p.id===r.sender)?.callsign,r.match,r.files?"С файлом":"",actions[r.action],c.tags.find(t=>t.key===r.label)?.name].filter(Boolean).join(" · ")}</button>
          <button aria-label="Удалить фильтр" onClick={()=>{patch({rules:c.rules.filter(x=>x!==r)});edit(blankRule());}}><Trash2/></button></div>)}
        <label className="im-field">Отправитель<select value={rule.sender} onChange={e=>edit({...rule,sender:e.target.value})}><option value="">Любой контакт</option>{peers}</select></label>
        <label className="im-field">Тема или текст содержит<input value={rule.match} maxLength={120} onChange={e=>edit({...rule,match:e.target.value})}/></label>
        <label className="im-toggle"><input type="checkbox" checked={rule.files} onChange={e=>edit({...rule,files:e.target.checked})}/>Только с вложениями</label>
        <label className="im-field">Действие<select value={rule.action} onChange={e=>edit({...rule,action:e.target.value as Rule["action"]})}>
          {Object.entries(actions).map(([k,val])=><option key={k} value={k}>{val}</option>)}</select></label>
        <label className="im-field">Ярлык<select value={rule.label} onChange={e=>edit({...rule,label:e.target.value})}><option value="">Без ярлыка</option>
          {c.tags.map(t=><option key={t.key} value={t.key}>{t.name}</option>)}</select></label>
        <button onClick={addRule}><Plus/>{c.rules.some(r=>r.key===rule.key)?"Изменить фильтр":"Добавить фильтр"}</button>
        <label className="im-toggle"><input type="checkbox" checked={reapply} onChange={e=>apply(e.target.checked)}/>При сохранении применить правила к полученным письмам</label>
        <h3>Заблокированные контакты</h3>
        <p>Останавливает получение и отправку в этом профиле. Действует на все ящики контакта.</p>
        {c.blocked.map(id=><button key={id} onClick={()=>patch({blocked:c.blocked.filter(k=>k!==id)})}>Разблокировать · {me.contacts.find(p=>p.id===id)?.callsign??id.slice(0,10)}</button>)}
        <div className="im-bar"><select aria-label="Контакт для блокировки" value={blocked} onChange={e=>block(e.target.value)}><option value="">Выберите контакт</option>{peers}</select>
          <button disabled={!blocked||c.blocked.includes(blocked)} onClick={()=>{patch({blocked:[...c.blocked,blocked]});block("");}}>Заблокировать</button></div>
      </>}
      {(tab===5||tab===6)&&<>
        {tab===5&&<>
          {select("signature","Новые письма",["",...list.map(s=>s.key)],["Без подписи",...list.map(s=>s.name)])}
          {select("replySignature","Ответы и пересылка",["",...list.map(s=>s.key)],["Без подписи",...list.map(s=>s.name)])}
        </>}
        {list.map(t=><div className="im-setting" key={t.key}>
          <div className="im-bar"><input value={t.name} maxLength={40} placeholder="Название" aria-label="Название" onChange={e=>patch({[snippets]:list.map(x=>x===t?{...x,name:e.target.value}:x)})}/>
            <button aria-label="Удалить" onClick={()=>patch({[snippets]:list.filter(x=>x!==t),
              signature:c.signature===t.key?"":c.signature,replySignature:c.replySignature===t.key?"":c.replySignature})}><Trash2/></button></div>
          <textarea aria-label="Содержимое" value={t.text} maxLength={4000} placeholder="Введите текст…" onChange={e=>patch({[snippets]:list.map(x=>x===t?{...x,text:e.target.value}:x)})}/>
        </div>)}
        <button onClick={()=>patch({[snippets]:[...list,{key:uid(),name:"",text:""}]})}><Plus/>{tab===5?"Создать подпись":"Создать шаблон"}</button>
      </>}
      {tab===7&&<>
        <label className="im-toggle"><input type="checkbox" checked={v.enabled} onChange={e=>vacation({enabled:e.target.checked,start:v.start||localDate(Date.now()).slice(0,10)})}/>Отвечать во время отсутствия</label>
        <p>Только проверенным контактам, раз в четыре дня на человека. Спам и автоответы исключены. Работает в запущенном приложении при разблокированном активном профиле и получении новой почты.</p>
        <label className="im-field">Первый день<input type="date" value={v.start} onChange={e=>vacation({start:e.target.value})}/></label>
        <label className="im-field">Последний день (необязательно)<input type="date" min={v.start} value={v.end} onChange={e=>vacation({end:e.target.value})}/></label>
        <label>Тема<input maxLength={140} value={v.subject} onChange={e=>vacation({subject:e.target.value})}/></label>
        <label>Текст ответа<textarea maxLength={4000} value={v.text} onChange={e=>vacation({text:e.target.value})}/></label>
      </>}
      {tab===8&&<>
        <div className="im-themes">{Object.entries(themes).map(([key,title])=>
          <button key={key} data-theme={key} aria-pressed={key===c.theme} onClick={()=>patch({theme:key as Settings["theme"]})}>
            <span><i/><i/><i/></span>{title}</button>)}</div>
        {select("density","Плотность списка",["roomy","compact"],["Свободная","Компактная"])}
        {select("font","Шрифт писем",["system","serif","mono"],["Системный","С засечками","Моноширинный"])}
        {select("size","Размер текста, пикс.",[14,16,18,20])}
        <p className="im-copy im-setting" data-font={c.font} style={{fontSize:c.size}}>Север, привет!<br/>Встречаемся в субботу у маяка.</p>
        <p>Шрифт и тема меняются только у вас.</p>
      </>}
      {tab===9&&<>
        {select("interval","Проверять почту",[0,45,120,300,900],["Только вручную","Каждые 45 секунд","Раз в 2 минуты","Раз в 5 минут","Раз в 15 минут"])}
        {toggle("background","Проверять в других разделах AltNet")}
        {select("alerts","Уведомления системы",["off","all","important"],["Выкл.","Все новые","Только важные"])}
        <p>Уведомления скрывают имена, темы и текст. В фоне проверяется только текущий разблокированный профиль. Сетевой центр может приостановить обмен.</p>
        <h3>На этом устройстве</h3>
        <p>{book.rows.length} писем · {book.drafts.length} черновиков · {book.plans.length} в очереди · {Math.ceil(new TextEncoder().encode(JSON.stringify(book)).length/1024)} КиБ до шифрования</p>
        <p>Тексты доступны без сети. Срок получения вложения и конверта у хранителей составляет 7 дней с отправки. Отдельно сохранённые файлы хранятся у вас.</p>
      </>}
      {tab===10&&<>
        {toggle("hotkeys","Включить сочетания клавиш в почте")}
        {["C · Написать","/ · Поиск","J / K · Следующее или предыдущее","R · Ответить","E · Архивировать","S · Поставить или снять звезду","Escape · К списку","Ctrl / ⌘ + Enter · Отправить из редактора"].map(line=><p key={line}>{line}</p>)}
      </>}
    </fieldset></div>
    <footer>{error&&<span role="alert">{error}</span>}
      <button disabled={busy} onClick={()=>{if(window.confirm("Вернуть параметры по умолчанию? Ящики, ярлыки, правила, подписи и шаблоны сохранятся.")){
        const {boxes,tags,rules,blocked,templates,signatures}=c;
        patch({...defaults(),boxes,tags,rules,blocked,templates,signatures,vacation:{...v,enabled:false}});
      }}}>Сбросить</button>
      <button disabled={busy} onClick={close}>Отмена</button>
      <button className="pm-primary" disabled={busy} onClick={()=>void submit()}><Check/>Сохранить</button></footer>
  </section>;
}
