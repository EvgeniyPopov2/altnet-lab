import { useEffect, useRef, useState } from "react";
import { ArrowLeft, Check, ChevronRight, ContactRound, Link2, ShieldCheck, UserRoundPlus } from "lucide-react";
import { accountService, type ContactPreview, type ProfileView } from "../../core/identity/accountService";
import type { PrivacyProfile } from "../../core/policy/types";
import { airRequest, inviteToAir } from "../../core/rtc/contactAir";
import {workspaceRecords} from "../../core/nativeWorkspaceRecords";
import ContactFiles from "./ContactFiles";
import ContactVoice from "../rtc/ContactVoice";
import InvitationQr, { InvitationQrReader } from "./InvitationQr";
import { Field, IdentityForm, ImportText, Material } from "./IdentityFields";
import { isJoinLink } from "./contactAddress";
import NetworkInvitation from "./NetworkInvitation";
import {ProfileCard,ProfileMark,type OpenSite} from "./ProfileCard";
import ReputationControl from "./ReputationControl";
import "../../screens/reputation.css";

export function VerifiedContact({ profile, contact, back, onOpenSite }: {profile:PrivacyProfile; contact:ContactPreview; back?:()=>void;onOpenSite?:OpenSite}) {
  const [confirm,setConfirm] = useState(false);
  const [sending,setSending] = useState(false);
  const [networkNotice,setNetworkNotice] = useState("");
  const cardRef=useRef<HTMLElement>(null);
  const openedFromList=!!back;
  useEffect(()=>{
    if(!openedFromList)return;
    cardRef.current?.focus({preventScroll:true});
    cardRef.current?.scrollIntoView({block:"start",behavior:"instant"});
  },[contact.id,openedFromList]);
  async function inviteToNetwork() {
    setSending(true);setNetworkNotice("");
    try {
      await airRequest("airNetworkInvite",{contact:contact.id});
      setNetworkNotice("Приглашение подготовлено. Контакт получит его при следующем соединении.");
    } catch (e) {setNetworkNotice(e instanceof Error ? e.message : "Не удалось пригласить в сеть.");}
    finally {setSending(false);}
  }
  return <section className="id-panel" ref={cardRef} tabIndex={-1} data-identity-contact={contact.id} aria-label={"Карточка контакта " + contact.displayName}>
    {back && <button className="id-back" onClick={back} type="button"><ArrowLeft size={15}/>К контактам</button>}
    {!back&&(workspaceRecords()?.linuxSites
      ? <ContactFiles key={profile+contact.id} profile={profile} contact={contact} thread/>
      : <p role="status">Для защищённой доставки сообщений и вложений откройте эту беседу в приложении AltNet.</p>)}
    <ProfileCard key={contact.id+":"+contact.revision} person={contact} profile={profile} mode="contact" onOpenSite={onOpenSite}>
      <ReputationControl profile={profile} kind="person" id={contact.id} label={contact.displayName}/>
    </ProfileCard>
    <div className="id-devices">{contact.devices.map(device=><div key={device.id}><span>{device.label}</span><small>{device.revoked ? "Отозвано" : "Подписанное устройство"}</small></div>)}</div>
    {back&&<ContactFiles key={profile+contact.id} profile={profile} contact={contact}/>}
    {profile==="fast" && window.altNetVoice?.air && <button data-air-invite-contact="" className="id-link" onClick={()=>inviteToAir(contact.id)}><UserRoundPlus size={16}/>Пригласить в Эфир</button>}
    {profile==="fast" && window.altNetVoice?.air && <>
      <button type="button" className="id-link" data-network-invite="" disabled={sending} onClick={()=>void inviteToNetwork()}><Link2 size={16}/>Пригласить в сеть</button>
      {networkNotice && <p role="status" data-network-sent="">{networkNotice}</p>}
    </>}
    {profile === "fast" && <ContactVoice contactId={contact.id} profile={profile}/>}
    {confirm ? <IdentityForm action="remove-contact" label="Удалить из проверенных" run={async()=>{ await accountService.removeContact(profile,contact.id); back?.(); }}>
      <p>Чтобы добавить контакт снова, потребуется новая сверка отпечатка.</p>
      <button type="button" className="id-back" onClick={()=>setConfirm(false)}>Отмена</button>
    </IdentityForm> : <button type="button" className="id-link" onClick={()=>setConfirm(true)}>Удалить контакт</button>}
  </section>;
}

export default function IdentityContacts({ profile, persona, initialCard = "", onInvitationHandled, onOpenSite }: {
  onOpenSite?:OpenSite;
  profile:PrivacyProfile; persona:ProfileView; initialCard?:string; onInvitationHandled:()=>void;
}) {
  const [page,setPage] = useState<"list"|"invite"|"receive">(initialCard ? "receive" : "list");
  const [selected,setSelected] = useState<string|null>(null);
  const [issued,setIssued] = useState<{value:string; revision:number}>();
  const [plain,setPlain]=useState(false);
  const invite = issued?.revision === persona.revision ? issued.value : "";
  const [card,setCard] = useState(initialCard);
  const [mixedLink,setMixedLink] = useState("");
  const [checked,setChecked] = useState<{token:string; value:ContactPreview}>();
  const preview = checked?.token === card.trim() ? checked.value : undefined;
  const previewHeading=useRef<HTMLHeadingElement>(null);
  useEffect(()=>{
    if (!preview || page!=="receive") return;
    previewHeading.current?.focus({preventScroll:true});
    previewHeading.current?.scrollIntoView({block:"nearest",behavior:"instant"});
  },[preview,page]);
  const [notice,setNotice] = useState("");
  const [incomingError,setIncomingError] = useState("");
  useEffect(()=>{
    if (!initialCard || isJoinLink(initialCard)) return;
    let current=true;
    void accountService.inspectContact(profile,initialCard).then(result=>{if(current) setChecked({token:initialCard,value:result});})
      .catch(cause=>{if(current) setIncomingError(cause instanceof Error ? cause.message : "Не удалось проверить карточку.");});
    return ()=>{current=false;};
  },[profile,initialCard]);
  const current = persona.contacts.find(item=>item.id===selected);
  function change(value:string) { setCard(value); setChecked(undefined); setNotice(""); setIncomingError(""); }
  function go(next:typeof page) {
    setIssued(undefined);setPlain(false);
    setPage(next); setSelected(null); setChecked(undefined); setNotice("");
    if(initialCard && next==="list") onInvitationHandled();
  }
  const existing = preview && persona.contacts.find(item=>item.id===preview.id);
  if (current) return <VerifiedContact profile={profile} contact={current} back={()=>setSelected(null)} onOpenSite={onOpenSite}/>;
  return <section className="id-panel" aria-label="Контакты и приглашения"><header><ContactRound/><h2>Контакты</h2></header>
    {page==="list" ? <>
      {notice && <p role="status"><Check size={16}/>{notice}</p>}
      <div className="id-actions"><button type="button" data-identity-open="invite" onClick={()=>go("invite")}><Link2 size={16}/>Моё приглашение</button>
        <button type="button" data-identity-open="receive" onClick={()=>go("receive")}><UserRoundPlus size={16}/>Добавить контакт</button></div>
      <div className="id-contact-list">{persona.contacts.map(person=><button key={person.id} data-identity-contact={person.id} type="button" onClick={()=>setSelected(person.id)}>
        <ProfileMark person={person}/><span><b>{person.displayName}</b><small>{person.callsign}</small></span><ShieldCheck size={16}/><ChevronRight/></button>)}</div>
      {!persona.contacts.length && <p>Здесь появятся контакты после сверки отпечатков.</p>}</> :
      <button type="button" className="id-back" onClick={()=>go("list")}><ArrowLeft size={15}/>К контактам</button>}
    {page==="invite" && <>
      {profile==="fast" && window.altNetVoice?.air && <NetworkInvitation/>}
      {!invite ? <IdentityForm action="invite" label={profile==="fast" && window.altNetVoice?.air?"Экспортировать открытую карточку":"Создать ссылку-приглашение"} run={async()=>setIssued({value:await accountService.exportCard(profile,plain),revision:persona.revision})}>
        <p>Ссылка содержит открытую карточку текущего профиля и сведения о его устройствах. Отпечаток передайте знакомому отдельно.</p>
        {(persona.mailName || persona.showcase || profile==="fast") && <label className="id-check"><input type="checkbox" data-plain-card checked={plain} onChange={e=>setPlain(e.target.checked)}/>Обычная карточка без витрины, короткой почты и адреса «Эфира»</label>}
        {persona.mailName && <p>{plain?"Имя почты скрыто только в этой ссылке.":"В карточку войдёт "+persona.mailName+"@mail.alt"}</p>}
        {persona.showcase && <p>{plain?"Только для этой ссылки. При последующем обмене витрина может быть видна.":"В ссылку войдут ваш знак, описание и подборка."}</p>}
      </IdentityForm> : <>
        <Material name="invite" label="Ссылка-приглашение" value={invite} filename="altnet-contact.txt"/>
        <details className="id-qr"><summary>Показать QR-код</summary><InvitationQr value={invite}/></details>
        <Material name="share-fingerprint" label="Отпечаток для сверки через другой канал" value={persona.fingerprint}/></>}
    </>}
    {page==="receive" && <>
      {incomingError && <p role="alert" className="id-error">{incomingError}</p>}
      <IdentityForm action="preview" label={isJoinLink(card.trim())?"Войти по приглашению":"Посмотреть карточку"} run={async()=>{
        const token=card.trim();
        if(isJoinLink(token)) {
          if(profile!=="fast") throw Error("Переключитесь на быстрый профиль, чтобы войти в сеть.");
          await airRequest("airLinkRedeem",{link:token,allowMixed:mixedLink===token});setMixedLink("");change("");go("list");return;
        }
        setChecked({token,value:await accountService.inspectContact(profile,token)});
      }}>
        <ImportText label="Приглашение контакта" name="card" value={card} onChange={change} hint="Вставьте ссылку AltNet, загрузите файл или прочитайте QR-код."/>
        {isJoinLink(card.trim()) && card.trim().startsWith("alt://join/v2/") && <p>При входе быстрый профиль подключится к пирам из приглашения. Эти узлы увидят IP вашего подключения.</p>}
        {isJoinLink(card.trim()) && card.trim().startsWith("alt://join/v3/") && <label><input type="checkbox" checked={mixedLink===card.trim()} onChange={e=>setMixedLink(e.target.checked?card.trim():"")}/> Разрешить быстрому профилю входить в Yggdrasil через Tor только через точки этого приглашения. Разрешение можно отозвать в «Эфире».</label>}
        <details className="id-qr"><summary>Прочитать QR из изображения</summary><InvitationQrReader onRead={change}/></details>
      </IdentityForm>
      {preview && <div className="id-preview"><header><ShieldCheck/><h3 ref={previewHeading} tabIndex={-1}>Сверьте отпечаток</h3></header>
        <ProfileCard key={preview.id} person={preview} profile={profile} mode="preview"/>
        <IdentityForm action="trust" label={existing ? "Подтвердить обновление" : "Подтвердить контакт"} run={async v=>{
          const expected=v.expectedFingerprint.replace(/[\s:-]/g,"").toLowerCase();
          if (existing) {
            if(expected!==preview.fingerprint.replace(/[\s:-]/g,"").toLowerCase()) throw Error("Отпечатки не совпадают.");
            await accountService.updateContact(profile,card.trim());
          } else await accountService.trustContact(profile,card.trim(),expected);
          setPage("list"); setChecked(undefined); setCard(""); setNotice(existing ? "Карточка обновлена." : "Контакт добавлен.");
          if(initialCard) onInvitationHandled();
        }}>
          <Field name="expectedFingerprint" label="Отпечаток, полученный от собеседника" hint="Сверьте все 64 знака по независимому каналу, например при личной встрече."/>
        </IdentityForm></div>}
    </>}
  </section>;
}
