import { useEffect, useRef, useState } from "react";
import { accountService, type ContactPreview } from "../../core/identity/accountService";
import type { ReputationEntry } from "../../core/identity/reputation";

type Props = {entry:ReputationEntry;contacts:ContactPreview[];onlyWithdraw?:boolean};
type Delivery = {device:string;state:"pending"|"accepted"|"rejected"|"unknown"};
const statuses={pending:"Ожидает доставки",accepted:"Подтверждена",rejected:"Отклонена",unknown:"Нет данных"} as const;

export default function ReputationSend({entry,contacts,onlyWithdraw=false}:Props) {
  const [recipient,setRecipient]=useState("");
  const [prepared,setPrepared]=useState(false);
  const [withdrawing,setWithdrawing]=useState(false);
  const [busy,setBusy]=useState(false);
  const [receipt,setReceipt]=useState("");
  const [delivery,setDelivery]=useState<Delivery[]>();
  const [error,setError]=useState("");
  const generation=useRef(0);
  useEffect(()=>()=>{generation.current++;},[]);
  const available=typeof window!=="undefined" && !!window.altNetVoice?.air;
  async function prepare(withdraw=false) {
    const current=++generation.current;
    setError("");setPrepared(false);setReceipt("");setDelivery(undefined);setBusy(true);
    try {
      await accountService.prepareFastReputation(recipient,entry.kind,entry.id,withdraw);
      if(generation.current===current){setWithdrawing(withdraw);setPrepared(true);}
    } catch (failure) {
      if(generation.current===current)setError(failure instanceof Error ? failure.message : "Не удалось подготовить оценку.");
    } finally {if(generation.current===current)setBusy(false);}
  }
  function send() {
    const current=++generation.current;
    try {
      // The bridge must be called synchronously from this trusted click.
      const request=accountService.sendPreparedFastReputation();
      setPrepared(false);setBusy(true);setError("");
      void request.then(value=>{if(generation.current===current)setReceipt(value.id);},failure=>{
        if(generation.current===current)setError(failure instanceof Error ? failure.message : "Не удалось поставить оценку в очередь.");
      }).finally(()=>{if(generation.current===current)setBusy(false);});
    } catch (failure) {
      setPrepared(false);setError(failure instanceof Error ? failure.message : "Подготовьте отметку заново.");
    }
  }
  async function checkDelivery() {
    const current=generation.current;
    setDelivery(undefined);setBusy(true);setError("");
    try {
      const result=await accountService.fastReputationDeliveryStatus(recipient,receipt);
      if(generation.current===current)setDelivery(result);
    } catch(failure) {
      if(generation.current===current)setError(failure instanceof Error ? failure.message : "Статус доставки недоступен.");
    } finally {if(generation.current===current)setBusy(false);}
  }
  return <div className="rep-send">
    <h3>Отправить контакту</h3>
    {!available ? <p>Откройте AltNet, чтобы отправить отметку через быстрый профиль.</p> : <>
      <label>Получатель
        <select data-reputation-recipient value={recipient} disabled={busy} onChange={event=>{
          generation.current++;setRecipient(event.target.value);setPrepared(false);setReceipt("");setDelivery(undefined);setError("");
        }}>
          <option value="">Выберите контакт</option>
          {contacts.map(person=><option key={person.id} value={person.id}>{person.displayName} · {person.callsign}</option>)}
        </select>
      </label>
      {!prepared && <>{!onlyWithdraw && <button data-reputation-prepare type="button" className="rep-save" disabled={busy || !recipient} onClick={()=>void prepare()}>Подготовить отправку</button>}
        <button data-reputation-withdraw type="button" className="rep-close" disabled={busy || !recipient} onClick={()=>void prepare(true)}>Подготовить отзыв</button></>}
      {prepared && <button data-reputation-send type="button" className="rep-save" disabled={busy} onClick={send}>{withdrawing?"Отправить отзыв":"Отправить отметку"}</button>}
      {receipt && <><p data-reputation-queued role="status">Отметка поставлена в очередь для выбранного контакта.</p>
        <button type="button" className="rep-close" disabled={busy} onClick={()=>void checkDelivery()}>Проверить доставку</button></>}
      {delivery && <ul data-reputation-delivery aria-label="Состояние доставки">{delivery.map(row=><li key={row.device} data-state={row.state}>
        Устройство {row.device.slice(0,12)}… · {statuses[row.state]}</li>)}</ul>}
      {error && <p role="alert" className="rep-error">{error}</p>}
    </>}
  </div>;
}
