import {useEffect,useState,useSyncExternalStore,type CSSProperties,type ReactNode} from "react";
import {ArrowUp,BookOpen,Check,ChevronDown,Copy,Eye,Fingerprint,Globe2,Layers3,Plus,ShieldCheck,Trash2,UsersRound} from "lucide-react";
import {parseBrowserRoot} from "../../core/sites/siteCid";
import {RoomMark} from "../../design/MotifArt";
import {signPalettes,signShapes,type CallSign} from "../../design/callSigns";
import {accountService,type ContactPreview,type Profile,type ProfileView} from "../../core/identity/accountService";
import {colors,defaultSign,glyphs,showcase,type Showcase,type Selection} from "../../core/identity/profileShowcase";
import {reputationId,type ReputationKind} from "../../core/identity/reputation";
import type {ReputationSummary} from "../../core/identity/reputationSummary";
import {fingerprint} from "./fingerprint";
import {IdentityForm} from "./IdentityFields";
import ReputationSummaryView from "./ReputationSummaryView";
import ReputationControl from "./ReputationControl";
import "./profileCard.css";

export function ProfileMark({person}:{person:ContactPreview}) {
  return <RoomMark motif="callsign" roomId="profile" preview={person.showcase??defaultSign(person.id)}/>;
}

function Banner({person,caption}:{person:ContactPreview;caption:string}) {
  const sign=person.showcase??defaultSign(person.id);
  const palette=signPalettes[sign.palette];
  return <div className="pc-banner" style={{"--pc-color":palette.paper,"--pc-ink":palette.ink,"--pc-tint":palette.tint} as CSSProperties}>
    <svg className="pc-sky" aria-hidden="true" viewBox="0 0 360 160" preserveAspectRatio="xMaxYMid slice">
      <g fill="none" stroke="currentColor">
        {[42,57,74,95,119,147,178].map((r,i)=><circle key={r} cx="243" cy="82" r={r} opacity={i===2?.62:.21} strokeDasharray={i===4?"2 5":undefined}/>)}
        <path opacity=".6" d="M25 119H106L151 74H201M213 66L267 12H360M269 103H301L321 123H360"/>
        <path d="M243 48V116M209 82H277" opacity=".42"/>
      </g>
      <g fill="currentColor">
        <path d="M243 60L248 77 265 82 248 87 243 104 238 87 221 82 238 77Z"/>
        <circle cx="169" cy="82" r="3.6"/><circle cx="302" cy="37" r="4"/><circle cx="106" cy="119" r="3"/>
        <path d="M145 23h10m-5-5v10M286 137h8m-4-4v8" stroke="currentColor"/>
      </g>
      <g className="pc-orbit"><circle cx="243" cy="8" r="4.5" fill="currentColor"/><circle cx="243" cy="8" r="8" fill="none" opacity=".35" stroke="currentColor"/></g>
    </svg>
    <div className="pc-badge" key={sign.glyph+sign.palette}><ProfileMark person={person}/></div>
    <div className="pc-name"><small>{caption}</small><h2 dir="auto">{person.displayName}</h2><span dir="auto">{person.callsign}</span></div>
  </div>;
}

function CopyValue({value,label}:{value:string;label:string}){
  const [result,setResult]=useState("");
  useEffect(()=>{if(!result)return;const id=setTimeout(()=>setResult(""),2400);return ()=>clearTimeout(id);},[result]);
  return <><button type="button" className="pc-icon" title={label} aria-label={label} onClick={async()=>{
    try{await navigator.clipboard.writeText(value);setResult("Скопировано");}
    catch{setResult("Выделите значение и скопируйте вручную.");}
  }}>{result==="Скопировано"?<Check/>:<Copy/>}</button>{result && <small role="status">{result}</small>}</>;
}

function Opinions({profile,kind,id}:{profile:Profile;kind:ReputationKind;id:string}){
  const account=useSyncExternalStore(accountService.subscribe,accountService.getSnapshot,accountService.getSnapshot);
  const current=account.profiles?.[profile];
  const [attempt,refresh]=useState(0);
  const [outcome,setOutcome]=useState<{summary?:ReputationSummary;error?:string;revision?:number;owner:string;subject:string}>();
  const revision=account.accountRevision;
  const owner=current?.id;
  useEffect(()=>{
    if(!owner)return;
    let active=true;
    const context={revision,owner,subject:id};
    accountService.getReputationSummary(profile,kind,id).then(summary=>{
      if(active)setOutcome({...context,summary});
    },()=>{if(active)setOutcome({...context,error:"Не удалось проверить подписи оценок."});});
    return ()=>{active=false;};
  },[owner,profile,kind,id,revision,attempt]);
  if(!current || account.status!=="unlocked")return null;
  if(!outcome || outcome.revision!==revision || outcome.owner!==owner || outcome.subject!==id)
    return <p role="status">Проверяем подписи…</p>;
  if(!outcome.summary)return <p role="alert">{outcome.error} <button type="button" className="id-link" onClick={()=>{setOutcome(undefined);refresh(n=>n+1);}}>Повторить</button></p>;
  return <ReputationSummaryView summary={outcome.summary} contactNames={Object.fromEntries(current.contacts.map(c=>[c.id,c.displayName]))}/>;
}

export type OpenSite=(address:string,trigger:HTMLElement)=>void;
function siteAddress(cid:string){
  try {return "ipfs://"+parseBrowserRoot(cid).toString();}catch{return "";}
}
function Publications({profile,items,preview,onOpenSite}:{profile:Profile;items:Selection[];preview:boolean;onOpenSite?:OpenSite}){
  const [active,select]=useState("");
  if(!items.length)return null;
  return <div className="pc-items">
    <p>Материалы выбрал владелец карточки. Авторство и содержание проверяйте отдельно.</p>
    {items.map(item=><div key={item.cid} className="pc-item">
      <div className="pc-cid"><BookOpen size={17}/><div><b dir="auto">{item.title}</b><code>{item.cid}</code></div>
        <CopyValue value={item.cid} label={"Копировать CID · "+item.title}/></div>
      {!preview && <>
        <div className="pc-item-actions">
          {onOpenSite && siteAddress(item.cid) && <button type="button" className="id-link" data-card-open onClick={e=>onOpenSite(siteAddress(item.cid),e.currentTarget)}><Globe2 size={16}/>Открыть в AltNet</button>}
          <button type="button" className="id-link" data-card-material aria-expanded={active===item.cid} onClick={()=>select(active===item.cid?"":item.cid)}>
            {active===item.cid?"Скрыть оценки":"Оценки материала"}<ChevronDown size={16}/></button>
        </div>
        {active===item.cid && <><ReputationControl profile={profile} kind="content" id={item.cid} label={item.title}/>
          <Opinions profile={profile} kind="content" id={item.cid}/></>}
      </>}
    </div>)}
  </div>;
}

type CardProps={person:ContactPreview;profile:Profile;mode:"self"|"contact"|"preview";children?:ReactNode;onOpenSite?:OpenSite};
import ProfileHighlights from "./ProfileHighlights";
export function ProfileCard({person,profile,mode,children,onOpenSite}:CardProps){
  const [section,show]=useState("");
  const self=mode==="self",preview=mode==="preview";
  const items=person.showcase?.items??[];
  const caption=preview?"До сверки отпечатка":self?(profile==="anon"?"Анонимная карточка":"Быстрая карточка"):
    "Проверенный контакт · "+(profile==="anon"?"Анонимный":"Быстрый");
  const button=(key:string,label:string,icon:ReactNode)=><button type="button" data-card-tab={key} aria-expanded={section===key}
    onClick={()=>show(section===key?"":key)}>{icon}{label}<ChevronDown size={14}/></button>;
  return <div className="pc-card" data-profile-card={mode}>
    <Banner person={person} caption={caption}/>
    {!preview&&<ProfileHighlights key={profile+person.id+mode} profile={profile} id={person.id} self={self}/>}
    {person.showcase?.bio && <p className="pc-bio" dir="auto">{person.showcase.bio}</p>}
    <div className="pc-fingerprint"><Fingerprint size={17}/><code dir="ltr" title={person.fingerprint} data-identity-value={self?"fingerprint":preview?"preview-fingerprint":undefined}>{fingerprint(person.fingerprint)}</code>
      <CopyValue value={person.fingerprint} label="Копировать отпечаток"/></div>
    {children}
    {preview?<Publications profile={profile} items={items} preview/>:<>
      <div className="pc-tabs">
        {button("opinions","Оценки профиля",<UsersRound/>)}
        {(items.length>0 || self) && button("materials","Подборка · "+items.length,<Layers3/>)}
        {button("visibility",self?"Что видно другим":"Проверка",self?<Eye/>:<ShieldCheck/>)}
      </div>
      {section && <div className="pc-view" data-card-view={section}>
        {section==="opinions" && <Opinions profile={profile} kind="person" id={person.id}/>}
        {section==="materials" && (items.length?<Publications profile={profile} items={items} preview={false} onOpenSite={onOpenSite}/>:
          <p>Подборка пуста. На основном устройстве нажмите «Изменить карточку» и включите витрину.</p>)}
        {section==="visibility" && <>
          <strong>{self?"Открытая карточка":"Сверка контакта"} · версия {person.revision}</strong>
          {self?<><p>Получатель увидит имя, позывной, отпечаток и подписанную историю, включая старые имена и сведения об устройствах. {person.showcase?"Включены ваш знак, описание и подборка.":"Витрина выключена. Значок создаётся из отпечатка."}</p>
            <p>Адресная книга и личные оценки в приглашение не входят. Подписанные оценки передают историю профиля без витрины. Для разовой передачи без витрины выберите обычную карточку в «Моём приглашении».</p>
            {profile==="fast" && <p>Быстрое приглашение в «Эфир» может содержать адрес Yggdrasil и сертификат звонков.</p>}
            </>:<p>Полностью сверьте отпечаток по независимому каналу. Совпадение имени или знака не подтверждает личность. Личная отметка «Избегать» не блокирует соединения. Удаление из проверенных доступно ниже.</p>}
        </>}
      </div>}
    </>}
  </div>;
}

export function ProfileEditor({person,profile,done}:{person:ProfileView;profile:Profile;done:()=>void}){
  const [name,setName]=useState(person.displayName),[callsign,setCallsign]=useState(person.callsign);
  const [enabled,enable]=useState(!!person.showcase);
  const [style,change]=useState<Showcase>(person.showcase??{...defaultSign(person.id),bio:"",items:[]});
  const update=(patch:Partial<Showcase>)=>change(s=>({...s,...patch}));
  function editItem(index:number,patch:Partial<Selection>){
    update({items:style.items.map((row,i)=>i===index?{...row,...patch}:row)});
  }
  const sign:CallSign=enabled?style:defaultSign(person.id);
  return <div className="pc-editor">
    <Banner person={{...person,displayName:name.trim()||"Имя",callsign:callsign.trim()||"Позывной",showcase:enabled?style:undefined}} caption="Предпросмотр"/>
    <IdentityForm action="rename" label="Сохранить карточку" run={async()=>{
      const next=enabled?showcase({...style,bio:style.bio.trim(),items:style.items.map(row=>({title:row.title.trim(),cid:reputationId("content",row.cid.trim())}))}):null;
      if(name.trim()===person.displayName && callsign.trim()===person.callsign && JSON.stringify(next)===JSON.stringify(person.showcase??null)){done();return;}
      await accountService.rename(profile,{name:name.trim(),callsign:callsign.trim(),...(enabled||person.showcase?{showcase:next}:{})});
      done();
    }}>
      <div className="id-columns">
        <label className="id-field"><span>Отображаемое имя</span><input data-identity-field="name" name="name" value={name} onChange={e=>setName(e.target.value)} autoComplete="off" maxLength={64} required/></label>
        <label className="id-field"><span>Позывной</span><input data-identity-field="callsign" name="callsign" value={callsign} onChange={e=>setCallsign(e.target.value)} autoComplete="off" maxLength={32} required/></label>
      </div>
      <label className="id-check pc-switch"><input type="checkbox" data-showcase checked={enabled} onChange={e=>enable(e.target.checked)}/>Включить витрину в открытую карточку</label>
      {enabled && <>
        <p className="pc-disclosure">Сначала обновите AltNet на всех устройствах. Старые версии не откроют профиль с витриной. Знак, описание и подборку увидят получатели полной карточки. Копии могут остаться у них.</p>
        <div className="pc-picker">
          <div><b>Знак · {signShapes[sign.glyph].label}</b>
            <div className="pc-choices">{glyphs.map(glyph=><button type="button" key={glyph} aria-pressed={glyph===sign.glyph}
              aria-label={signShapes[glyph].label} title={signShapes[glyph].label} onClick={()=>update({glyph})}>
              <RoomMark motif="callsign" roomId="profile" preview={{glyph,palette:sign.palette}}/></button>)}</div></div>
          <div><b>Цвет · {signPalettes[sign.palette].label}</b>
            <div className="pc-choices">{colors.map(palette=><button type="button" key={palette} aria-pressed={palette===sign.palette}
              aria-label={signPalettes[palette].label} title={signPalettes[palette].label} onClick={()=>update({palette})}>
              <span style={{backgroundColor:signPalettes[palette].paper}}>{palette===sign.palette&&<Check size={16}/>}</span></button>)}</div></div>
        </div>
        <label className="id-field"><span>О себе · {style.bio.length}/140</span>
          <input data-card-bio autoComplete="off" maxLength={140} value={style.bio} onChange={e=>update({bio:e.target.value})} placeholder="Пара слов о себе"/></label>
        <div className="pc-materials"><b>Подборка IPFS · {style.items.length}/3</b>
          {style.items.map((row,i)=><div key={i} className="pc-edit-item">
            <label className="id-field"><span>Название</span><input required autoComplete="off" maxLength={60} value={row.title} onChange={e=>editItem(i,{title:e.target.value})}/></label>
            <label className="id-field"><span>CID материала</span><input required autoComplete="off" spellCheck={false} maxLength={200} value={row.cid} placeholder="bafy…" onChange={e=>editItem(i,{cid:e.target.value})}/></label>
            <button type="button" className="pc-icon" disabled={!i} aria-label={"Поднять материал "+(i+1)} onClick={()=>{
              const items=[...style.items];[items[i-1],items[i]]=[items[i],items[i-1]];update({items});
            }}><ArrowUp/></button>
            <button type="button" className="pc-icon" aria-label={"Удалить материал "+(i+1)} onClick={()=>update({items:style.items.filter((_,k)=>k!==i)})}><Trash2/></button>
          </div>)}
          {style.items.length<3 && <button className="id-link" type="button" onClick={()=>update({items:[...style.items,{title:"",cid:""}]})}><Plus size={15}/>Добавить материал</button>}
        </div>
      </>}
      {!enabled && person.showcase && <p>Новые карточки будут без витрины. Ранее переданные копии сохранятся у получателей.</p>}
      <button type="button" className="id-back" onClick={done}>Отмена</button>
    </IdentityForm>
  </div>;
}
