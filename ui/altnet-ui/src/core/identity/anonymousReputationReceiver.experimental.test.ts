import {describe,expect,it} from "vitest";
import {base64url} from "jose";
import {createAccount,invitation,signReputationStatement} from "./account";
import {digest,keypair,sign,unpack} from "./accountCrypto";
import {device,signedCard,type Roster} from "./accountRoster";
import {evaluateReputationV2,makeReputationV2Event,REPUTATION_V2_TYPE} from "./reputationV2";
import {reputationGraphBundle} from "./reputationGraph";
import {verifyAnonymousReputation} from "./anonymousReputationReceiver.experimental";

async function fixture() {
  const [root,writer,member,other]=await Promise.all(Array.from({length:4},()=>keypair()));
  const dev=await device(member.x,"Устройство");
  const row:Roster={v:1,profile:"anon",root:root.x,writer:writer.x,revision:1,prev:null,kind:"create",
    name:"Участник",callsign:"Эфир",devices:[dev]};
  const card=await signedCard([],row,root);
  const {history}=await import("./accountRoster");
  const sender=(await history(card,"anon")).persona.id;
  const subject={kind:"person" as const,id:"a".repeat(64)};
  const emit=(key:typeof member,mark:"trusted"|"caution"|null,parents:string[])=>
    makeReputationV2Event(card,dev.id,subject,mark,parents,e=>sign(REPUTATION_V2_TYPE,e,key));
  const first=await emit(member,"trusted",[]),second=await emit(member,"caution",[await digest(first)]);
  const revoked=await emit(member,null,[await digest(second)]);
  const msg=async(events:string[])=>{const token=reputationGraphBundle(events);return {id:await digest(token),sender,device:dev.id,token};};
  return {card,row,dev,member,other,writer,first,second,revoked,emit,msg};
}

describe("Изолированная проверка анонимных оценок",()=>{
  it("сохраняет единый ключ v1 при разных оболочках, сохраняя исходный id для ACK",async()=>{
    const account=await createAccount({password:"fixture-anon-password",name:"Тест",callsign:"След",deviceName:"Устройство"});
    const card=invitation(account.session,"anon"),sender=account.session.personas.anon.id;
    const token=await signReputationStatement(account.session,"anon",{kind:"person",id:"a".repeat(64),mark:"caution",label:""});
    const prefix="alt://reputation/v1/",wrapper=unpack(prefix,token);
    const variant=prefix+base64url.encode(new TextEncoder().encode(JSON.stringify(wrapper)+"  "));
    const message={id:await digest(variant),sender,device:account.session.deviceIds.anon,token:variant};
    const result=await verifyAnonymousReputation(message,"b".repeat(64),card,new AbortController().signal);
    expect(result.id).toBe(message.id);
    expect(result.records).toEqual([{id:await digest(token),sender,token}]);
  },30000);
  it("не принимает подпись одного контакта от другого подтверждённого отправителя",async()=>{
    const options={password:"fixture-anon-password",name:"Тест",callsign:"След",deviceName:"Устройство"};
    const first=await createAccount(options),second=await createAccount(options);
    const entry={kind:"person" as const,id:"a".repeat(64),mark:"caution" as const,label:""};
    const token=await signReputationStatement(first.session,"anon",entry);
    const message={id:await digest(token),sender:second.session.personas.anon.id,device:second.session.deviceIds.anon,token};
    const signal=new AbortController().signal;
    await expect(verifyAnonymousReputation(message,"b".repeat(64),invitation(second.session,"anon"),signal)).rejects.toThrow();
    const ownToken=await signReputationStatement(second.session,"anon",entry);
    const valid=await verifyAnonymousReputation({...message,id:await digest(ownToken),token:ownToken},
      "b".repeat(64),invitation(second.session,"anon"),signal);
    expect(valid.records[0].sender).toBe(message.sender);
    expect(valid.records[0].token).toBe(ownToken);
    expect(valid.records[0].id).not.toBe(await digest(token));
  },30000);
  it("проверяет все подписи графа изменения и отзыва и готовит все события к сохранению",async()=>{
    const f=await fixture(), message=await f.msg([f.first,f.second,f.revoked]);
    const checked=await verifyAnonymousReputation(message,"b".repeat(64),f.card,new AbortController().signal);
    expect(checked.cardHash).toBe(await digest(f.card));
    expect(checked.records.map(x=>x.token)).toEqual([f.first,f.second,f.revoked]);
    expect(checked.records.map(x=>x.id)).toEqual(await Promise.all([f.first,f.second,f.revoked].map(digest)));
  });
  it("отвергает неполный граф, чужую подпись, чужой профиль и подмену сетевых полей",async()=>{
    const f=await fixture(), signal=new AbortController().signal, recipient="b".repeat(64);
    await expect(verifyAnonymousReputation(await f.msg([f.second]),recipient,f.card,signal)).rejects.toThrow();
    const forged=await f.emit(f.other,"trusted",[]);
    await expect(verifyAnonymousReputation(await f.msg([forged]),recipient,f.card,signal)).rejects.toThrow();
    const valid=await f.msg([f.first]);
    await expect(verifyAnonymousReputation({...valid,id:"c".repeat(64)},recipient,f.card,signal)).rejects.toThrow();
    await expect(verifyAnonymousReputation({...valid,device:"c".repeat(64)},recipient,f.card,signal)).rejects.toThrow();
    await expect(verifyAnonymousReputation({...valid,sender:"c".repeat(64)},recipient,f.card,signal)).rejects.toThrow();
    await expect(verifyAnonymousReputation(valid,valid.sender,f.card,signal)).rejects.toThrow();
    await expect(verifyAnonymousReputation(valid,recipient,f.card,AbortSignal.abort())).rejects.toThrow();
  });
  it("отклоняет автора после отзыва устройства в актуальной карточке",async()=>{
    const f=await fixture();
    const replacement=await device((await keypair()).x,"Новое");
    const chain=unpack("alt://contact/v1/",f.card) as string[];
    const updated=await signedCard(chain,{...f.row,revision:2,prev:await digest(chain[0]),kind:"edit",
      devices:[{...f.dev,revoked:true},replacement]},f.writer);
    await expect(verifyAnonymousReputation(await f.msg([f.first]),"b".repeat(64),updated,new AbortController().signal)).rejects.toThrow();
  });
  it("повтор старого графа не возвращает оценку после сохранённого отзыва",async()=>{
    const f=await fixture(), signal=new AbortController().signal, recipient="b".repeat(64);
    const newer=await verifyAnonymousReputation(await f.msg([f.first,f.second,f.revoked]),recipient,f.card,signal);
    const replay=await verifyAnonymousReputation(await f.msg([f.first]),recipient,f.card,signal);
    // Устойчивое хранилище обязано объединять события, не заменять историю
    // более коротким графом; Map здесь имитирует только это правило слияния.
    const rows=new Map([...newer.records,...replay.records].map(row=>[row.id,row]));
    const result=await evaluateReputationV2("anon",f.card,{kind:"person",id:"a".repeat(64)},
      [...rows.values()].map(row=>row.token));
    expect(result.state).toBe("revoked");
    expect(result.mark).toBeNull();
  });
  it("не возвращает проверенный результат после блокировки во время проверки",async()=>{
    const f=await fixture(), controller=new AbortController();
    const message=await f.msg([f.first,f.second,f.revoked]);
    const pending=verifyAnonymousReputation(message,"b".repeat(64),f.card,controller.signal);
    controller.abort();
    await expect(pending).rejects.toThrow();
  });
  it("фиксирует сетевые поля до асинхронной проверки и не вызывает геттеры",async()=>{
    const f=await fixture(), signal=new AbortController().signal;
    const message=await f.msg([f.first]),sender=message.sender,device=message.device,id=message.id;
    const pending=verifyAnonymousReputation(message,"b".repeat(64),f.card,signal);
    message.sender="c".repeat(64);message.device="d".repeat(64);message.id="e".repeat(64);
    const checked=await pending;
    expect(checked).toMatchObject({sender,device,id});
    expect(checked.records.every(record=>record.sender===sender)).toBe(true);
    let invoked=false;
    const accessor={...message};Object.defineProperty(accessor,"sender",{enumerable:true,get(){invoked=true;return sender;}});
    await expect(verifyAnonymousReputation(accessor,"b".repeat(64),f.card,signal)).rejects.toThrow();
    expect(invoked).toBe(false);
  });
  it("показывает условие атомарной фиксации при смене карточки или блокировке после проверки",async()=>{
    const f=await fixture();
    const replacement=await device((await keypair()).x,"Новое");
    const chain=unpack("alt://contact/v1/",f.card) as string[];
    const updated=await signedCard(chain,{...f.row,revision:2,prev:await digest(chain[0]),kind:"edit",
      devices:[{...f.dev,revoked:true},replacement]},f.writer);
    const checked=await verifyAnonymousReputation(await f.msg([f.first]),"b".repeat(64),f.card,new AbortController().signal);
    // Только модель контракта, а не реализация хранилища/IPC: реальный gate
    // обязан выполнить сравнение и запись в одной транзакции под блокировкой.
    let active=true,liveCardHash=await digest(f.card),saved=0,acks=0;
    const simulatedAtomicCommit=()=>{
      if(!active || checked.cardHash!==liveCardHash)return false;
      saved+=checked.records.length;acks++;return true;
    };
    liveCardHash=await digest(updated);
    expect(simulatedAtomicCommit()).toBe(false);
    liveCardHash=await digest(f.card);active=false;
    expect(simulatedAtomicCommit()).toBe(false);
    expect({saved,acks}).toEqual({saved:0,acks:0});
  });
});
