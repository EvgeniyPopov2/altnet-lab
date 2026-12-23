import {useState} from "react";
import {ShieldCheck,ArrowRightLeft,KeyRound,Download} from "lucide-react";
import {accountService,type RoomDispatch} from "../core/identity/accountService";
import {grant,modes,type GroupAction} from "../core/communities/succession";
import {boardFrom,hosted,type Peer} from "../core/communities/rooms";
import type {GroupRow} from "../core/communities/groups";
import type {Communities} from "../core/communities/useCommunities";

type Base={hub:Communities;open:(id:string)=>void};
function download(text:string,name:string){
  const url=URL.createObjectURL(new Blob([text],{type:"application/octet-stream"}));
  const link=document.createElement("a");link.href=url;link.download=name+".altgroup";link.click();
  window.setTimeout(()=>URL.revokeObjectURL(url),2000);
}
function FilePick({select}:{select:(f?:File)=>void}){
  return <label>Комплект группы<input type="file" accept=".altgroup" onChange={e=>select(e.target.files?.[0])}/></label>;
}
async function read(file:File){
  if(file.size>6300000)throw Error("Слишком большой комплект.");
  return file.text();
}
export function RestoreGroup({hub,open}:Base){
  const [file,pick]=useState<File>(),[code,enter]=useState(""),[busy,wait]=useState(false),[error,fail]=useState("");
  const id=hub.owner?.id;
  if(!id||!hub.owner?.primary)return null;
  return <details className="gc-shift gc-recover" onToggle={e=>{if(!e.currentTarget.open){enter("");fail("");}}}>
    <summary><KeyRound size={15}/> Восстановить группу</summary>
    <div className="gc-edit"><small>Сначала восстановите прежний профиль с отзывом утерянного устройства. Выберите сохранённую копию. Перед отправкой каналов проверьте, кому ещё разрешён доступ. Ссылки и дополнительные права нужно выдать заново.</small>
      <FilePick select={pick}/>
      <label>Код группы<input value={code} type="password" maxLength={54} autoComplete="off" spellCheck={false} onChange={e=>enter(e.target.value)}/></label>
      <button className="cm-btn" disabled={busy||!file||!code.trim()} onClick={async()=>{
        if(!file)return;
        wait(true);fail("");
        try{
          const r=await accountService.rooms(hub.profile,id,{op:"recoverGroup",file:await read(file),code:code.trim()});
          enter("");if(r.selected)open(id+":"+r.selected);
        }catch{fail("Проверьте код, копию, профиль и отзыв старого устройства. Существующую группу заменить нельзя.");}
        finally{wait(false);}
      }}>Открыть копию</button>
      {error&&<small role="alert">{error}</small>}
    </div>
  </details>;
}
export function GroupSuccession({hub,open,row}:Base&{row:GroupRow}){
  const [busy,wait]=useState(false),[error,fail]=useState(""),[note,tell]=useState("");
  const [choice,choose]=useState(""),[permanent,forever]=useState(false),[armed,arm]=useState<number>();
  const [file,pick]=useState<File>(),[reserve,save]=useState<{code:string;file:string}>();
  const [dispatch,ready]=useState<RoomDispatch>();
  const state=hub.channels.state,me=hub.owner,tag=row.tag;
  if(!state||!me?.primary||!row.joined)return null;
  const {id}=me;
  const room=hosted(state,tag),src={id:row.person.id,device:row.device};
  const acting=row.mine&&room.authority?grant(room.authority):undefined;
  const home=acting?.mode==="shift"?acting.from:undefined;
  const outgoing=row.mine&&room.outgoing?grant(room.outgoing):undefined;
  const peer=outgoing?.to??src;
  const board=boardFrom(state,tag,peer);
  const offer=board?.offer&&JSON.parse(board.offer) as {proof:string;room?:unknown};
  const drafts=state.retired?.flatMap(x=>x.tag===tag?x.pending??[]:[])??[];
  const saved=drafts.length?<details className="gc-shift"><summary>Неотправленные сообщения · {drafts.length}</summary>
    <small>При смене управления очередь остановлена. Перед повторной отправкой проверьте историю и адресата.</small>
    {drafts.map((d,i)=><p key={i}><bdi>{d.text}</bdi></p>)}
  </details>:null;
  if(room.council||board?.council||!row.mine&&!offer&&board?.role!=="moderator")return saved;
  const marks=accountService.getSnapshot().reputation?.[hub.profile]??[];
  const contact=(p:Peer)=>me.contacts.find(c=>c.id===p.id&&!marks.some(m=>m.id===p.id&&m.mark==="blocked")&&c.devices.some(d=>d.id===p.device&&!d.revoked));
  const candidates=room.members.filter(m=>m.role==="moderator"&&contact(m)?.devices.find(d=>!d.revoked)?.id===m.device&&(!m.pause||m.pause.until<=Date.now()));
  const target=home??candidates.find(m=>m.device===choice);
  const mode=home?"return":permanent?"transfer":"shift";
  async function run(task:()=>Promise<void>){
    wait(true);fail("");tell("");
    try{await task();}catch(e){fail(e instanceof Error?e.message:"Не удалось подтвердить действие.");}
    finally{wait(false);}
  }
  const act=(cmd:GroupAction)=>accountService.rooms(hub.profile,id,cmd);
  const take=(!row.mine||outgoing?.mode==="shift"&&offer)&&<div className="gc-edit">
    <strong>{offer&&grant(offer.proof).mode==="shift"?"Временное управление":outgoing?"Возврат управления":"Приём владения"}</strong>
    <small>Передаёт {contact(peer)?.callsign} · {peer.device.slice(0,12)}. Сверьте устройство. Для обмена с участниками понадобятся их проверенные карточки.</small>
    {(!offer||!offer.room)&&<FilePick select={pick}/>}
    <button className="cm-btn cm-primary" data-gc-take disabled={busy||!file&&(!offer||!offer.room)} onClick={()=>void run(async()=>{
      await act({op:"takeGroup",tag,peer,...(file?{file:await read(file)}:{})});
      open(id+":"+tag);
    })}>Принять управление</button>
  </div>;
  return <>{saved}<details className="gc-shift" data-gc-succession open={!!(outgoing||offer)} onToggle={e=>{if(!e.currentTarget.open){arm(undefined);save(undefined);ready(undefined);}}}>
    <summary><ShieldCheck size={17}/>{outgoing?"Управление передано":home?"Временное управление":row.mine?"Права владельца и резерв":offer?"Вам передают группу":"Принять комплект группы"}</summary>
    {outgoing?<div className="gc-edit">
      <strong>{outgoing.mode==="shift"?"На время":"Завершена передача прав"} · {contact(peer)?.callsign} · {peer.device.slice(0,12)}</strong>
      <small>Изменения здесь заблокированы. Доставьте комплект адресату. Если история не помещается в одно сообщение, передайте ему также защищённый файл.</small>
      <div className="gc-row">
        {dispatch?<button className="cm-btn cm-primary" data-room-send disabled={busy} onClick={()=>void run(async()=>{
          await dispatch.send();ready(undefined);tell("Комплект в очереди. Попросите получателя подтвердить приём.");
        })}>Отправить комплект</button>:
        <button className="cm-btn cm-primary" data-gc-package disabled={busy} onClick={()=>void run(async()=>{
          ready((await accountService.rooms(hub.profile,id,{op:"prepare",tag,peer})).prepared);
        })}>Подготовить комплект</button>}
        <button className="cm-btn" disabled={busy} onClick={()=>void run(async()=>{
          const r=await act({op:"exportGroup",tag});download(r.file!,"AltNet-transfer");
        })}>Скачать защищённый файл</button>
      </div>
    </div>:row.mine&&<>
      {!home&&<section className="gc-edit">
        <strong><KeyRound size={15}/> Резерв на случай потери устройства</strong>
        <small>Сохраните файл и код отдельно. Обновляйте копию после изменений состава. Нужен также комплект восстановления профиля.</small>
        {!reserve?<button className="cm-btn" disabled={busy} onClick={()=>void run(async()=>{
          const r=await act({op:"saveGroup",tag});save({code:r.code!,file:r.file!});
        })}>Создать защищённую копию</button>:<>
          <label>Код восстановления группы<input readOnly spellCheck={false} value={reserve.code} onFocus={e=>e.target.select()}/></label>
          <div className="gc-row"><button className="cm-btn" onClick={()=>download(reserve.file,"AltNet-reserve")}><Download size={15}/>Сохранить копию</button>
          <button className="cm-btn" onClick={()=>save(undefined)}>Скрыть код</button></div></>}
      </section>}
      <section className="gc-edit">
        <strong><ArrowRightLeft size={15}/> {home?"Возврат владельцу":"Смена управляющего"}</strong>
        {home?<p>Вы управляете группой до возврата. Передать её другому участнику или удалить нельзя.</p>:
          candidates.length?<><label>Доверенный модератор<select value={choice} onChange={e=>{choose(e.target.value);arm(undefined);}}>
          <option value="">Выберите устройство</option>
          {candidates.map(m=><option key={m.id} value={m.device}>{contact(m)?.callsign} · {m.device.slice(0,12)}</option>)}
          </select></label>
          <div className="gc-modes">{[false,true].map(value=><button key={String(value)} aria-pressed={value===permanent} onClick={()=>{forever(value);arm(undefined);}}>
            {value?"Навсегда":"На время"}<small>{value?"Вы выйдете из группы":"До явного возврата"}</small></button>)}</div></>:
          <small>Назначьте доверенного модератора на его основном устройстве. Проверьте, что он принял приглашение.</small>}
        {target&&<><small>Управление перейдёт к {contact(target)?.callsign} · {target.device.slice(0,12)}. Адресат получит состав, каналы, историю и настройки. Открытые опросы закроются с сохранением итогов. Ссылки, взаимное хранение и отдельные полномочия потребуется настроить заново.</small>
          {armed===room.seq?<div className="gc-case"><b>Сверьте устройство с получателем. После подтверждения управление здесь прекратится. Отменить передачу нельзя.</b>
          <button className="cm-btn gc-danger" data-gc-confirm disabled={busy} onClick={()=>void run(async()=>{
            await act({op:"handoff",tag,mode,target:{id:target.id,device:target.device},version:armed});arm(undefined);save(undefined);
          })}>Подтвердить передачу</button><button className="cm-btn" onClick={()=>arm(undefined)}>Отмена</button></div>:
          <button className="cm-btn" disabled={busy} onClick={()=>arm(room.seq)}>{modes[mode]}</button>}</>}
      </section>
    </>}
    {take}
    {error&&<p role="alert">{error}</p>}{note&&<p role="status">{note}</p>}
  </details></>;
}
