import {describe,expect,it,vi} from "vitest";
import {base64url} from "jose";
import {createAccount,invitation,lockAccount,ownDeviceSyncKey,ownTorMeeting,unlockAccount} from "./account";
import {AccountService,readBook} from "./accountService";
import type {AccountStore,StoredAccount} from "./accountStore";

const password="Protected Tor device test 2026";
const options={password,name:"Север",callsign:"Полюс",fastName:"Лада",fastCallsign:"Маяк",deviceName:"Станция"};
function memory():AccountStore {
  let value:StoredAccount|null=null;
  return {async read(){return structuredClone(value);},async write(expected,next,signal){
    signal?.throwIfAborted();if((value?.revision??0)!==expected)throw Error("конфликт");value=structuredClone(next);
  }};
}
async function pair(){
  const a=memory(),b=memory();
  const first=new AccountService(a,undefined,()=>"anon"),second=new AccountService(b,undefined,()=>"anon");
  await first.register(options);
  const request=await second.createEnrollment({password,deviceName:"Планшет"});
  const reply=await first.approveEnrollment(request.request,request.pairingCode);
  await second.finishEnrollment(request.pending,password,reply,first.getSnapshot().profiles!.fast.id);
  return {a,b,first,second,aid:first.getSnapshot().profiles!.anon.deviceId,bid:second.getSnapshot().profiles!.anon.deviceId};
}

describe("Автообмен анонимных профилей через Tor",()=>{
  it("ключи совпадают только внутри активной пары и отделены от шифрования журнала",async()=>{
    const {a,b,first,second,aid,bid}=await pair();
    const A=await unlockAccount((await a.read())!.vault,password),B=await unlockAccount((await b.read())!.vault,password);
    const keys=await ownTorMeeting(A,bid);
    expect(keys).toEqual(await ownTorMeeting(B,aid));
    const now=await ownTorMeeting(A,bid,123),next=await ownTorMeeting(B,aid,124);
    expect(now).toEqual(await ownTorMeeting(B,aid,123));
    expect(now).toMatchObject(keys);
    if(!("startup" in now) || !now.startup || !("startup" in next) || !next.startup)throw Error();
    expect(new Set([keys.key,now.startup.key,next.startup.key]).size).toBe(3);
    expect(new Set([keys.auth,now.startup.auth,next.startup.auth]).size).toBe(3);
    expect(new Set([keys.server,keys.client,now.startup.server,now.startup.client,next.startup.server,next.startup.client]).size).toBe(6);
    await expect(ownTorMeeting(A,bid,0)).rejects.toThrow();
    await expect(ownTorMeeting(A,bid,2.1)).rejects.toThrow();
    expect(new Set([keys.server,keys.client,keys.auth,base64url.encode(await ownDeviceSyncKey(A,"anon",bid))]).size).toBe(4);
    await expect(ownTorMeeting(A,aid)).rejects.toThrow();
    await expect(ownTorMeeting(A,B.deviceIds.fast)).rejects.toThrow();
    lockAccount(A);lockAccount(B);
    await expect(ownTorMeeting(B,aid)).rejects.toThrow();
    await first.revokeDevice("anon",bid);
    const row=(await a.read())!,current=await unlockAccount(row.vault,password);
    await expect(ownTorMeeting(current,bid)).rejects.toThrow();
    await expect(ownTorMeeting(current,bid,123)).rejects.toThrow();
    await expect(AccountService.stageTorDevice(current,row,bid,null,null,new AbortController().signal)).rejects.toThrow();
    lockAccount(current);first.lock();second.lock();
  },60000);
  it("контакт и отметка меняются вместе, чужие данные и прерванная запись не применяются",async()=>{
    const {a,b,first,second,aid,bid}=await pair();
    const other=await createAccount(options),id=other.session.personas.anon.id;
    await first.trustContact("anon",invitation(other.session,"anon"),id);
    await first.setReputation("anon","person",id,"trusted","Карта");
    await first.setReputation("fast","person","e".repeat(64),"blocked","Другой профиль");
    const row=(await a.read())!,peer=(await b.read())!;
    const A=await unlockAccount(row.vault,password),B=await unlockAccount(peer.vault,password);
    const ctl=new AbortController(),stage=AccountService.stageTorDevice;
    // Privileged Gecko workers have no DOM timer globals. The temporary service must still close.
    vi.stubGlobal("clearTimeout",undefined);
    const offer=await stage(A,row,bid,null,null,ctl.signal).finally(()=>vi.unstubAllGlobals());
    expect(offer.packet).toMatch(/^alt-device-sync-v2\./);
    expect(offer.packet).not.toContain("Карта");
    await expect(stage(B,peer,aid,offer.packet+"x",null,ctl.signal)).rejects.toThrow();
    const next=await stage(B,peer,aid,offer.packet,null,ctl.signal);
    expect(next.row.revision).toBe(peer.revision+1);
    expect(next.review).toBe(0);
    const loaded=await readBook(B,next.row);
    expect(loaded.cards.anon.map(c=>c.id)).toEqual([id]);
    expect(loaded.book.reputation?.anon).toEqual([{id,mark:"trusted",kind:"person",label:"Карта"}]);
    expect(loaded.book.reputation?.fast).toEqual([]);
    const idle=await stage(B,next.row,aid,null,next.version,ctl.signal);
    expect(idle.packet).toBeNull();expect(idle.row).toBe(next.row);
    const again=await stage(B,next.row,aid,offer.packet,next.version,ctl.signal);
    expect(again.row).toBe(next.row);
    ctl.abort();
    await expect(stage(A,row,bid,next.packet,null,ctl.signal)).rejects.toThrow();
    expect(await a.read()).toEqual(row);expect(await b.read()).toEqual(peer);
    for(const s of [A,B,other.session])lockAccount(s);
    first.lock();second.lock();
  },60000);
});
