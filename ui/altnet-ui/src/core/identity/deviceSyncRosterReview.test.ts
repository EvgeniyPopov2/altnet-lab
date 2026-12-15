import {describe,expect,it} from "vitest";
import {AccountService} from "./accountService";
import type {AccountStore,StoredAccount} from "./accountStore";

const password="Review secure roster password 24";
const options={password,name:"Аноним",callsign:"След",fastName:"Маяк",fastCallsign:"Волна",deviceName:"Основное"};
function memory():AccountStore & {fail(value:boolean):void} {
  let value:StoredAccount|null=null,shouldFail=false;
  return {async read(){return structuredClone(value);},async write(expected,next,signal){
    signal?.throwIfAborted();if(shouldFail)throw Error("Нет места");if((value?.revision??0)!==expected)throw Error("конфликт");value=structuredClone(next);
  },fail(value){shouldFail=value;}};
}
async function enroll(primary:AccountService,label:string,store:AccountStore=memory()) {
  const secondary=new AccountService(store),req=await secondary.createEnrollment({password,deviceName:label});
  const response=await primary.approveEnrollment(req.request,req.pairingCode);
  await secondary.finishEnrollment(req.pending,password,response,primary.getSnapshot().profiles!.fast.id);
  return secondary;
}
describe("Независимая проверка распространения собственной карточки",()=>{
  it("при отказе диска не сохраняет полурезультат и не откатывает карточку повтором старого пакета",async()=>{
    const a=new AccountService(memory());await a.register(options);
    const store=memory(),b=await enroll(a,"B",store),aid=a.getSnapshot().profiles!.anon.deviceId,bid=b.getSnapshot().profiles!.anon.deviceId;
    const old=await a.prepareOwnRosterPacket("anon",bid);
    await b.setReputation("anon","person","c".repeat(64),"trusted","Нельзя терять");
    const c=await enroll(a,"C"),cid=c.getSnapshot().profiles!.anon.deviceId;
    const current=await a.prepareOwnRosterPacket("anon",bid),before=await store.read();
    store.fail(true);
    await expect(b.receiveOwnRosterPacket("anon",aid,current)).rejects.toThrow(/Нет места/);
    expect(await store.read()).toEqual(before);
    store.fail(false);await b.unlock(password);
    expect(await b.receiveOwnRosterPacket("anon",aid,current)).toEqual({changed:true});
    await expect(b.receiveOwnRosterPacket("anon",aid,old)).rejects.toThrow();
    expect(b.getSnapshot().profiles!.anon.devices.some(d=>d.id===cid)).toBe(true);
    expect(b.getSnapshot().reputation!.anon[0].label).toBe("Нельзя терять");
  },60000);
  it("обновляет только roster после отзыва, если история отправителя содержит события C",async()=>{
    const a=new AccountService(memory());await a.register(options);
    const b=await enroll(a,"B"),c=await enroll(a,"C");
    const aid=a.getSnapshot().profiles!.anon.deviceId,bid=b.getSnapshot().profiles!.anon.deviceId,cid=c.getSnapshot().profiles!.anon.deviceId;
    await b.receiveOwnDevicePacket("anon",aid,await a.prepareOwnDevicePacket("anon",bid));
    await c.setReputation("anon","person","a".repeat(64),"trusted","Ранее сохранено");
    const cpacket=await c.prepareOwnDevicePacket("anon",aid);
    await a.receiveOwnDevicePacket("anon",cid,cpacket);
    await b.receiveOwnDevicePacket("anon",cid,await c.prepareOwnDevicePacket("anon",bid));
    await b.setReputation("anon","person","b".repeat(64),"caution","Своя локальная отметка");
    await a.revokeDevice("anon",cid);
    await expect(a.prepareOwnDevicePacket("anon",bid)).rejects.toThrow();
    const roster=await a.prepareOwnRosterPacket("anon",bid);
    const parts=roster.split("."),end=parts.at(-1)!;parts[parts.length-1]=(end[0]==="A"?"B":"A")+end.slice(1);
    await expect(b.receiveOwnRosterPacket("anon",aid,parts.join("."))).rejects.toThrow();
    await expect(b.receiveOwnRosterPacket("anon",cid,roster)).rejects.toThrow();
    expect(await b.receiveOwnRosterPacket("anon",aid,roster)).toEqual({changed:true});
    expect(b.getSnapshot().profiles!.anon.devices.find(d=>d.id===cid)?.revoked).toBe(true);
    expect(b.getSnapshot().reputation!.anon.map(e=>e.label).sort()).toEqual(["Ранее сохранено","Своя локальная отметка"].sort());
    await expect(b.receiveOwnDevicePacket("anon",cid,cpacket)).rejects.toThrow();
    b.lock();await b.unlock(password);
    expect(b.getSnapshot().profiles!.anon.devices.find(d=>d.id===cid)?.revoked).toBe(true);
    expect(b.getSnapshot().reputation!.anon).toHaveLength(2);
    expect(await b.receiveOwnRosterPacket("anon",aid,roster)).toEqual({changed:false});
    // Explicit confirmation renews only the already saved anonymous journal.
    const fresh=await a.prepareOwnDevicePacket("anon",bid,true);
    await b.prepareOwnDevicePacket("anon",aid,true);
    expect((await b.receiveOwnDevicePacket("anon",aid,fresh)).conflicts).toEqual([]);
    await a.receiveOwnDevicePacket("anon",bid,await b.prepareOwnDevicePacket("anon",aid));
    expect(a.getSnapshot().reputation!.anon).toHaveLength(2);
    await expect(b.receiveOwnDevicePacket("anon",cid,cpacket)).rejects.toThrow();
  },60000);
  it("не принимает новую карточку напрямую от ещё неизвестного третьего устройства",async()=>{
    const a=new AccountService(memory());await a.register(options);
    const b=await enroll(a,"B"),c=await enroll(a,"C");
    const bid=b.getSnapshot().profiles!.anon.deviceId,cid=c.getSnapshot().profiles!.anon.deviceId;
    const packet=await c.prepareOwnRosterPacket("anon",bid);
    await expect(b.receiveOwnRosterPacket("anon",cid,packet)).rejects.toThrow();
    expect(b.getSnapshot().profiles!.anon.devices.some(d=>d.id===cid)).toBe(false);
  },60000);
  it("сохраняет уже принятую локальную отметку от C при получении подписанного отзыва C",async()=>{
    const a=new AccountService(memory());await a.register(options);
    const b=await enroll(a,"B"),c=await enroll(a,"C");
    const aid=a.getSnapshot().profiles!.anon.deviceId,bid=b.getSnapshot().profiles!.anon.deviceId,cid=c.getSnapshot().profiles!.anon.deviceId;
    await b.receiveOwnDevicePacket("anon",aid,await a.prepareOwnDevicePacket("anon",bid));
    await c.setReputation("anon","person","a".repeat(64),"trusted","Ранее сохранено");
    await b.receiveOwnDevicePacket("anon",cid,await c.prepareOwnDevicePacket("anon",bid));
    expect(b.getSnapshot().reputation!.anon[0].label).toBe("Ранее сохранено");
    await a.revokeDevice("anon",cid);
    const revoke=await a.prepareOwnDevicePacket("anon",bid);
    // Signed roster may be saved while the data packet remains unacknowledged:
    // the already accepted C event is preserved but cannot be revalidated as new.
    await expect(b.receiveOwnDevicePacket("anon",aid,revoke)).rejects.toThrow();
    expect(b.getSnapshot().profiles!.anon.devices.find(d=>d.id===cid)?.revoked).toBe(true);
    expect(b.getSnapshot().reputation!.anon[0].label).toBe("Ранее сохранено");
  },60000);
  it("передаёт только signed roster, даже если собственный журнал A содержит старые события C",async()=>{
    const a=new AccountService(memory());await a.register(options);
    const b=await enroll(a,"B"),c=await enroll(a,"C");
    const aid=a.getSnapshot().profiles!.anon.deviceId,bid=b.getSnapshot().profiles!.anon.deviceId,cid=c.getSnapshot().profiles!.anon.deviceId;
    await b.receiveOwnDevicePacket("anon",aid,await a.prepareOwnDevicePacket("anon",bid));
    await c.setReputation("anon","person","b".repeat(64),"trusted","Данные C сохранены");
    const toA=await c.prepareOwnDevicePacket("anon",aid),toB=await c.prepareOwnDevicePacket("anon",bid);
    await a.receiveOwnDevicePacket("anon",cid,toA);await b.receiveOwnDevicePacket("anon",cid,toB);
    await a.revokeDevice("anon",cid);
    await expect(a.prepareOwnDevicePacket("anon",bid)).rejects.toThrow();
    const roster=await a.prepareOwnRosterPacket("anon",bid);
    expect(await b.receiveOwnRosterPacket("anon",aid,roster)).toEqual({changed:true});
    expect(b.getSnapshot().profiles!.anon.devices.find(d=>d.id===cid)?.revoked).toBe(true);
    expect(b.getSnapshot().reputation!.anon[0].label).toBe("Данные C сохранены");
    await expect(b.receiveOwnDevicePacket("anon",cid,toB)).rejects.toThrow();
    b.lock();await b.unlock(password);
    expect(b.getSnapshot().profiles!.anon.devices.find(d=>d.id===cid)?.revoked).toBe(true);
    expect(b.getSnapshot().reputation!.anon[0].label).toBe("Данные C сохранены");
  },60000);
});
