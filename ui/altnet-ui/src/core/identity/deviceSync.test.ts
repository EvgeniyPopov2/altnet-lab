import {describe,expect,it} from "vitest";
import {digest,envelope,keypair,seal,sign,unpack} from "./accountCrypto";
import {device,history,signedCard,type Roster} from "./accountRoster";
import {DEVICE_SYNC_EVENT_TYPE,evaluateDeviceSync,inspectDeviceSyncEvent,makeDeviceSyncEvent,renewStoredDeviceEvents,type DeviceSyncEvent,type DeviceSyncKey,type DeviceSyncValue} from "./deviceSync";
import {DEVICE_SYNC_PACKET_TYPE,openDeviceSyncPacket,sealDeviceSyncPacket} from "./deviceSyncPacket";
import {deriveOwnDeviceSyncKey,deriveOwnDeviceTransportKey} from "./deviceSyncKey";
import {reconcileLocalDeviceSync} from "./deviceSyncState";

const mark:DeviceSyncKey={kind:"person",target:"a".repeat(64)};
async function fixture() {
  const [root,writer,first,second,outsider]=await Promise.all(Array.from({length:5},()=>keypair()));
  const one=await device(first.x,"Первое"),two=await device(second.x,"Второе");
  const row:Roster={v:1,profile:"fast",root:root.x,writer:writer.x,revision:1,prev:null,kind:"create",name:"Участник",callsign:"Волна",devices:[one]};
  const initial=await signedCard([],row,root),chain=unpack("alt://contact/v1/",initial) as string[];
  const current=await signedCard(chain,{...row,revision:2,prev:await digest(chain[0]),kind:"edit",devices:[one,two]},writer);
  const emit=(key:typeof first,dev:string,entry:DeviceSyncKey,value:DeviceSyncValue,parents:string[]=[])=>
    makeDeviceSyncEvent(current,dev,entry,value,[...parents].sort(),event=>sign(DEVICE_SYNC_EVENT_TYPE,event,key));
  return {root,writer,first,second,outsider,one,two,row,initial,current,emit};
}
const trusted={mark:"trusted" as const,label:"Лично"},caution={mark:"caution" as const,label:"Проверить"};

describe("Причинный журнал своих устройств — изолированный компонент",()=>{
  it("проверяет подпись, профиль, текущую карточку и каноническую оболочку",async()=>{
    const f=await fixture(),token=await f.emit(f.first,f.one.id,mark,trusted);
    expect((await inspectDeviceSyncEvent(token,"fast",f.current)).event.value).toEqual(trusted);
    await expect(inspectDeviceSyncEvent(token,"anon",f.current)).rejects.toThrow();
    await expect(inspectDeviceSyncEvent(token,"fast",f.initial)).rejects.toThrow();
    const forged=await f.emit(f.outsider,f.one.id,mark,trusted);
    await expect(inspectDeviceSyncEvent(forged,"fast",f.current)).rejects.toThrow();
    const data=unpack("alt://device-sync/event/v1/",token) as {card:string;signature:string};
    await expect(inspectDeviceSyncEvent(envelope("alt://device-sync/event/v1/",{signature:data.signature,card:data.card}),"fast",f.current)).rejects.toThrow(/Неканоническая/);
  },30000);

  it("сохраняет удаление при повторе, разных порядках доставки и перезапуске из полной истории",async()=>{
    const f=await fixture(),old=await f.emit(f.first,f.one.id,mark,trusted),oldId=await digest(old);
    const removed=await f.emit(f.first,f.one.id,mark,null,[oldId]),head=await digest(removed);
    const persisted=JSON.parse(JSON.stringify([old,removed,old])) as string[];
    const expected=[{...mark,state:"deleted",value:null,heads:[head],missing:[]}];
    expect(await evaluateDeviceSync("fast",f.current,persisted)).toEqual(expected);
    expect(await evaluateDeviceSync("fast",f.current,persisted.reverse())).toEqual(expected);
    expect(await evaluateDeviceSync("fast",f.current,[removed])).toEqual([{...mark,state:"incomplete",value:null,heads:[head],missing:[oldId]}]);
  },30000);

  it("не теряет одновременные изменения устройств и требует явного слияния",async()=>{
    const f=await fixture(),base=await f.emit(f.first,f.one.id,mark,trusted),baseId=await digest(base);
    const left=await f.emit(f.first,f.one.id,mark,caution,[baseId]),right=await f.emit(f.second,f.two.id,mark,null,[baseId]);
    const heads=[await digest(left),await digest(right)].sort();
    expect(await evaluateDeviceSync("fast",f.current,[base,left,right])).toEqual([{...mark,state:"conflict",value:null,heads,missing:[]}]);
    const merged=await f.emit(f.first,f.one.id,mark,caution,heads);
    expect(await evaluateDeviceSync("fast",f.current,[right,base,left,merged])).toEqual([{...mark,state:"active",value:caution,heads:[await digest(merged)],missing:[]}]);
    const late=await f.emit(f.second,f.two.id,mark,trusted,[baseId]);
    expect((await evaluateDeviceSync("fast",f.current,[base,left,right,merged,late]))[0].state).toBe("conflict");
  },30000);

  it("не создаёт ложный конфликт на идентичных начальных копиях и сохраняет обе головы",async()=>{
    const f=await fixture(),a=await f.emit(f.first,f.one.id,mark,trusted),b=await f.emit(f.second,f.two.id,mark,trusted);
    const heads=[await digest(a),await digest(b)].sort();
    expect(await evaluateDeviceSync("fast",f.current,[a,b])).toEqual([{...mark,state:"active",value:trusted,heads,missing:[]}]);
    const merged=await reconcileLocalDeviceSync("fast",f.current,f.one.id,[{...mark,value:caution}],[a,b],
      event=>sign(DEVICE_SYNC_EVENT_TYPE,event,f.first));
    expect(merged.entries[0]).toMatchObject({state:"active",value:caution});
    const created=merged.documents.find(token=>token!==a && token!==b)!;
    expect((await inspectDeviceSyncEvent(created,"fast",f.current)).event.parents).toEqual(heads);
  },30000);

  it("отвергает недействительный контакт и родителя другого объекта",async()=>{
    const f=await fixture(),other:DeviceSyncKey={kind:"person",target:"b".repeat(64)};
    const token=await f.emit(f.first,f.one.id,mark,trusted);
    const bad=await f.emit(f.second,f.two.id,other,caution,[await digest(token)]);
    await expect(evaluateDeviceSync("fast",f.current,[token,bad])).rejects.toThrow(/другой записи/);
    await expect(f.emit(f.first,f.one.id,{kind:"contact",target:"b".repeat(64)},
      {token:f.current,trustedSince:1})).rejects.toThrow();
    await expect(f.emit(f.first,f.one.id,mark,trusted,["a".repeat(64),"a".repeat(64)])).rejects.toThrow();
    await expect(evaluateDeviceSync("fast",f.current,[token],AbortSignal.abort())).rejects.toThrow();
  },30000);

  it("не принимает события отозванного устройства и не подменяет профиль",async()=>{
    const f=await fixture(),token=await f.emit(f.second,f.two.id,mark,trusted);
    const chain=unpack("alt://contact/v1/",f.current) as string[];
    const revoked=await signedCard(chain,{...f.row,revision:3,prev:await digest(chain[1]),kind:"edit",
      devices:[f.one,{...f.two,revoked:true}]},f.writer);
    await expect(evaluateDeviceSync("fast",revoked,[token])).rejects.toThrow(/отозвано/);
  },30000);

  it("при продлении локальной истории не теряет конфликт удаления с правкой и сохраняет общего предка",async()=>{
    const f=await fixture(),root=await f.emit(f.first,f.one.id,mark,trusted);
    const removed=await f.emit(f.second,f.two.id,mark,null,[await digest(root)]);
    const changed=await f.emit(f.first,f.one.id,mark,caution,[await digest(root)]);
    const chain=unpack("alt://contact/v1/",f.current) as string[];
    const revoked=await signedCard(chain,{...f.row,revision:3,prev:await digest(chain[1]),kind:"edit",
      devices:[f.one,{...f.two,revoked:true}]},f.writer);
    const signal=new AbortController().signal;
    let signed=0;
    const signer=(event:DeviceSyncEvent)=>{signed++;return sign(DEVICE_SYNC_EVENT_TYPE,event,f.first);};
    const renew=(docs:string[])=>renewStoredDeviceEvents("fast",revoked,f.one.id,docs,signer,signal);
    await expect(renew([removed])).rejects.toThrow(/недостающие/);
    const invalid=await f.emit(f.outsider,f.two.id,mark,trusted);
    await expect(renew([invalid])).rejects.toThrow();
    await expect(renewStoredDeviceEvents("anon",revoked,f.one.id,[root,removed],signer,signal)).rejects.toThrow();
    await expect(renewStoredDeviceEvents("fast",revoked,f.one.id,[root,removed],signer,AbortSignal.abort())).rejects.toThrow();
    expect(signed).toBe(0);
    const next=(await renew([removed,root,changed]))!;
    expect(next).toContain(root);expect(next).toContain(changed);expect(next).not.toContain(removed);
    const fresh=next.find(t=>t!==root && t!==changed)!;
    expect((await inspectDeviceSyncEvent(fresh,"fast",revoked)).event).toMatchObject({
      value:null,device:f.one.id,parents:[await digest(root)]});
    expect((await evaluateDeviceSync("fast",revoked,next))[0].state).toBe("conflict");
    expect(await renew(next)).toBeNull();
    expect(signed).toBe(1);
    await expect(evaluateDeviceSync("fast",revoked,[...next,removed])).rejects.toThrow(/отозвано/);
  },30000);

  it("шифрует пакет конкретному устройству и проверяет подписи и текущую карточку",async()=>{
    const f=await fixture(),token=await f.emit(f.first,f.one.id,mark,trusted),
      key=await deriveOwnDeviceSyncKey(f.current,"fast",f.first,f.two.id),
      otherKey=await deriveOwnDeviceSyncKey(f.current,"fast",f.second,f.one.id);
    const packet=await sealDeviceSyncPacket("fast",f.current,f.one.id,f.two.id,[token,token],key,
      claims=>sign(DEVICE_SYNC_PACKET_TYPE,claims,f.first));
    expect(packet).not.toContain(f.one.id); expect(packet).not.toContain(f.two.id); expect(packet).not.toContain("Лично");
    const checked=await openDeviceSyncPacket(packet,"fast",f.current,f.two.id,otherKey);
    expect(checked.sender).toBe(f.one.id);expect(checked.documents).toEqual([token]);
    expect(checked.entries[0]).toMatchObject({...mark,state:"active",value:trusted});
    await expect(openDeviceSyncPacket(packet,"fast",f.current,f.one.id,key)).rejects.toThrow();
    await expect(openDeviceSyncPacket(packet,"anon",f.current,f.two.id,key)).rejects.toThrow();
    await expect(openDeviceSyncPacket(packet,"fast",f.current,f.two.id,crypto.getRandomValues(new Uint8Array(32)))).rejects.toThrow();
    await expect(sealDeviceSyncPacket("fast",f.current,f.one.id,f.two.id,[token],key,
      claims=>sign(DEVICE_SYNC_PACKET_TYPE,claims,f.outsider))).rejects.toThrow();
    const parts=packet.split(".");parts[parts.length-1]=(parts.at(-1)![0]==="A"?"B":"A")+parts.at(-1)!.slice(1);
    await expect(openDeviceSyncPacket(parts.join("."),"fast",f.current,f.two.id,key)).rejects.toThrow();
    const chain=unpack("alt://contact/v1/",f.current) as string[];
    const revoked=await signedCard(chain,{...f.row,revision:3,prev:await digest(chain[1]),kind:"edit",
      devices:[{...f.one,revoked:true},f.two]},f.writer);
    await expect(openDeviceSyncPacket(packet,"fast",revoked,f.two.id,key)).rejects.toThrow();
    key.fill(0);otherKey.fill(0);
  },30000);

  it("выводит одинаковый секрет для пары устройств и отказывает неизвестному, отозванному и чужому профилю",async()=>{
    const f=await fixture();
    const [left,right]=await Promise.all([
      deriveOwnDeviceSyncKey(f.current,"fast",f.first,f.two.id),
      deriveOwnDeviceSyncKey(f.current,"fast",f.second,f.one.id)]);
    expect(left).toEqual(right);expect(left).toHaveLength(32);
    const [transportA,transportB]=await Promise.all([
      deriveOwnDeviceTransportKey(f.current,"fast",f.first,f.two.id),
      deriveOwnDeviceTransportKey(f.current,"fast",f.second,f.one.id)]);
    expect(transportA).toEqual(transportB);expect(transportA).not.toEqual(left);
    const token=await f.emit(f.first,f.one.id,mark,trusted);
    const packet=await sealDeviceSyncPacket("fast",f.current,f.one.id,f.two.id,[token],left,
      claims=>sign(DEVICE_SYNC_PACKET_TYPE,claims,f.first));
    await expect(openDeviceSyncPacket(packet,"fast",f.current,f.two.id,transportB)).rejects.toThrow();
    transportA.fill(0);transportB.fill(0);
    await expect(deriveOwnDeviceSyncKey(f.current,"anon",f.first,f.two.id)).rejects.toThrow();
    await expect(deriveOwnDeviceSyncKey(f.current,"fast",f.outsider,f.two.id)).rejects.toThrow();
    await expect(deriveOwnDeviceSyncKey(f.current,"fast",{x:f.first.x,d:f.outsider.d},f.two.id)).rejects.toThrow();
    await expect(deriveOwnDeviceSyncKey(f.current,"fast",f.first,f.one.id)).rejects.toThrow();
    const chain=unpack("alt://contact/v1/",f.current) as string[];
    const revoked=await signedCard(chain,{...f.row,revision:3,prev:await digest(chain[1]),kind:"edit",
      devices:[f.one,{...f.two,revoked:true}]},f.writer);
    await expect(deriveOwnDeviceSyncKey(revoked,"fast",f.first,f.two.id)).rejects.toThrow(/отозвано/);
    left.fill(0);right.fill(0);
  },30000);

  it("принимает только непрерывное обновление собственной карточки от ранее известного активного устройства",async()=>{
    const f=await fixture(),third=await device(f.outsider.x,"Третье"),chain=unpack("alt://contact/v1/",f.current) as string[];
    const newer=await signedCard(chain,{...f.row,revision:3,prev:await digest(chain[1]),kind:"edit",devices:[f.one,f.two,third]},f.writer);
    const oldKey=await deriveOwnDeviceSyncKey(f.current,"fast",f.second,f.one.id),newKey=await deriveOwnDeviceSyncKey(newer,"fast",f.first,f.two.id);
    expect(oldKey).toEqual(newKey);
    const packet=await sealDeviceSyncPacket("fast",newer,f.one.id,f.two.id,[],newKey,
      claims=>sign(DEVICE_SYNC_PACKET_TYPE,claims,f.first));
    expect((await openDeviceSyncPacket(packet,"fast",f.current,f.two.id,oldKey)).updatedCard).toBe(newer);
    const selfRevoked=await signedCard(chain,{...f.row,revision:3,prev:await digest(chain[1]),kind:"edit",devices:[f.one,{...f.two,revoked:true}]},f.writer);
    // Forged sender content cannot change the root-signed device roster.
    await expect(sealDeviceSyncPacket("fast",selfRevoked,f.one.id,f.two.id,[],newKey,
      claims=>sign(DEVICE_SYNC_PACKET_TYPE,claims,f.first))).rejects.toThrow();
    const body={v:2,profile:"fast",owner:(await history(selfRevoked,"fast")).persona.id,
      sender:f.one.id,recipient:f.two.id,card:await digest(selfRevoked),documents:await digest(JSON.stringify({events:[],own:[]}))};
    const signature=await sign(DEVICE_SYNC_PACKET_TYPE,body,f.first);
    const malicious="alt-device-sync-v2."+await seal("altnet-own-device-packet-v2+jwe",JSON.stringify({card:selfRevoked,documents:[],own:[],signature}),newKey);
    await expect(openDeviceSyncPacket(malicious,"fast",f.current,f.two.id,oldKey)).rejects.toThrow(/отозвано/);
    const foreign=await fixture();
    await expect(openDeviceSyncPacket(packet,"fast",foreign.current,f.two.id,oldKey)).rejects.toThrow();
    oldKey.fill(0);newKey.fill(0);
  },30000);

  it("фиксирует локальные изменения, не повторяет одинаковые и не скрывает конфликт",async()=>{
    const f=await fixture(),signer=(event:Parameters<typeof makeDeviceSyncEvent>[5] extends (v:infer T)=>unknown?T:never)=>
      sign(DEVICE_SYNC_EVENT_TYPE,event,f.first);
    const initial=await reconcileLocalDeviceSync("fast",f.current,f.one.id,[{...mark,value:trusted}],[],signer);
    expect(initial.changed).toBe(true);expect(initial.entries[0].value).toEqual(trusted);
    const same=await reconcileLocalDeviceSync("fast",f.current,f.one.id,[{...mark,value:trusted}],initial.documents,signer);
    expect(same.changed).toBe(false);expect(same.documents).toEqual(initial.documents);
    const deleted=await reconcileLocalDeviceSync("fast",f.current,f.one.id,[],same.documents,signer);
    expect(deleted.entries[0].state).toBe("deleted");
    const branch=await f.emit(f.second,f.two.id,mark,caution,[await digest(initial.documents[0])]);
    await expect(reconcileLocalDeviceSync("fast",f.current,f.one.id,[],[...deleted.documents,branch],signer)).rejects.toThrow(/конфликт/);
  },30000);
});
