import {describe,expect,it} from "vitest";
import {CID} from "multiformats/cid";
import {sha256} from "multiformats/hashes/sha2";
import {AccountService} from "./accountService";
import type {AccountStore,StoredAccount} from "./accountStore";
import {airCard,approveEnrollment,createAccount,createEnrollment,exportBackup,finishEnrollment,inspectInvitation,
  invitation,recoverAccount,renameAccount,revokeDevice,signReputationStatement,signReputationV2,unlockAccount,updateInvitation} from "./account";
import {unpack} from "./accountCrypto";
import {inspectReputationStatement} from "./reputationStatement";
import {card,history} from "./accountRoster";
import {evaluateReputationV2} from "./reputationV2";
import {showcase,parseShowcase,type Showcase} from "./profileShowcase";

const password="Тестовый пароль 40885";
const settings={password,name:"Север",callsign:"Полюс",fastName:"Лис",fastCallsign:"Маяк",deviceName:"Станция"};
const bio="Здесь начинаются маршруты.";
const cid=CID.createV1(0x55,await sha256.digest(new Uint8Array([5]))).toString();
const view:Showcase={glyph:"book",palette:"frost",bio,items:[{title:"Зимняя карта",cid}]};
const edit={profile:"anon" as const,name:"Север",callsign:"Риф",showcase:view};
function memory():AccountStore {
  let data:StoredAccount|null=null;
  return {async read(){return structuredClone(data);},async write(expected,next,signal){
    signal?.throwIfAborted();if((data?.revision??0)!==expected)throw Error();data=structuredClone(next);
  }};
}

describe("Подписанное оформление",()=>{
  it("допускает только известные значки, палитры, текст и до трёх разных CID",()=>{
    expect(parseShowcase(JSON.stringify(view))).toEqual(view);
    for(const bad of [{glyph:"constructor"},{palette:"__proto__"},{url:"https://example.test"},
      {bio:"a".repeat(141)},{bio:"скрытый\u202eтекст"},{items:[...view.items,...view.items]},
      {items:[{title:"Проверка",cid:"alt://home"}]},{items:[{title:"",cid}]},
      {items:[{...view.items[0],href:"x"}]},{items:Array(4).fill(view.items[0])}]){
      expect(()=>showcase({...view,...bad})).toThrow();
    }
  });
  it("не принимает чужую подпись, подмену, повтор и потерю уже принятого оформления той же версии",async()=>{
    const initial=await createAccount(settings),changed=await renameAccount(initial.session,edit);
    const token=invitation(changed.session,"anon"),current=await history(token);
    const other=await history(invitation(changed.session,"fast"));
    expect(current.persona.showcase).toEqual(view);
    expect(other.persona.showcase).toBeUndefined();
    expect(invitation(initial.session,"fast")).toBe(invitation(changed.session,"fast"));
    const signature=current.presentation!;
    await expect(history(card(other.chain,signature))).rejects.toThrow();
    await expect(history(card(current.chain,signature.slice(0,-2)+"zz."))).rejects.toThrow();
    await expect(history(card([...current.chain,signature],signature))).rejects.toThrow();
    await expect(updateInvitation(token,card(current.chain),"anon")).rejects.toThrow();
    const removed=await renameAccount(changed.session,{...edit,showcase:null});
    const next=await history(invitation(removed.session,"anon"));
    expect(next.persona.showcase).toBeUndefined();
    expect(next.chain).not.toContain(signature);
    await expect(history(card(next.chain,signature))).rejects.toThrow();
    await expect(updateInvitation(next.persona.token,token,"anon")).rejects.toThrow();
    expect((await updateInvitation(token,next.persona.token,"anon")).id).toBe(current.persona.id);
  });
  it("оценки обоих форматов и отзыв проверяются без передачи витрины",async()=>{
    const first=await createAccount(settings);
    const {session}=await renameAccount(first.session,edit);
    const full=invitation(session,"anon"),plain=card((await history(full)).chain);
    const subject={kind:"content" as const,id:cid};
    const v1=await signReputationStatement(session,"anon",{...subject,mark:"trusted",label:"Личное"});
    expect((await inspectReputationStatement(v1,"anon",full)).card).toBe(plain);
    const vote=await signReputationV2(session,"anon",subject,"trusted",[]);
    const result=await evaluateReputationV2("anon",full,subject,[vote]);
    expect(result.mark).toBe("trusted");
    const revoke=await signReputationV2(session,"anon",subject,null,result.heads);
    for (const token of [vote,revoke])expect(unpack("alt://reputation/v2/",token)).toMatchObject({card:plain});
    expect((await evaluateReputationV2("anon",plain,subject,[revoke,vote])).state).toBe("revoked");
  });
  it("сохраняет оформление при входе, подписи материала, обновлении ведомости, отзыве и восстановлении",async()=>{
    const first=await createAccount(settings);
    const changed=await renameAccount(first.session,{...edit,profile:"fast"});
    const session=await unlockAccount(changed.vault,password);
    const route={device:session.deviceIds.fast,address:"201::2",certificate:"A".repeat(200)};
    const open=await inspectInvitation(await airCard(session,route),"fast");
    expect(open.showcase).toEqual(view);expect(open.air).toEqual(route);
    const subject={kind:"content" as const,id:cid};
    const vote=await signReputationV2(session,"fast",subject,"trusted",[]);
    const req=await createEnrollment({password,deviceName:"Дополнительное"});
    const approval=await approveEnrollment(session,req.request,req.pairingCode);
    const device=await finishEnrollment(req.pending,password,approval.response,session.personas.fast.id);
    expect(device.session.personas.fast.showcase).toEqual(view);
    await expect(renameAccount(device.session,edit)).rejects.toThrow();
    const revoked=await revokeDevice(approval.session,"fast",device.session.deviceIds.fast);
    expect(revoked.session.personas.fast.showcase).toEqual(view);
    expect((await evaluateReputationV2("fast",invitation(revoked.session,"fast"),subject,[vote])).mark).toBe("trusted");
    const backup=await exportBackup(revoked.session,first.recoveryCode);
    const result=await recoverAccount({backup,recoveryCode:first.recoveryCode,password,deviceName:"Замена"});
    expect(result.session.personas.fast.showcase).toEqual(view);
  },30000);
  it("обновляет собственные устройства и позволяет передать обычную карточку без витрины",async()=>{
    const a=new AccountService(memory()),b=new AccountService(memory());
    await a.register(settings);
    const req=await b.createEnrollment({password,deviceName:"Дополнительное"});
    const reply=await a.approveEnrollment(req.request,req.pairingCode);
    await b.finishEnrollment(req.pending,password,reply,a.getSnapshot().profiles!.fast.id);
    const aid=a.getSnapshot().profiles!.anon.deviceId,bid=b.getSnapshot().profiles!.anon.deviceId;
    await a.rename("anon",edit);
    expect((await inspectInvitation(await a.exportCard("anon",true))).showcase).toBeUndefined();
    expect((await inspectInvitation(await a.exportCard("anon"))).showcase).toEqual(view);
    await b.receiveOwnRosterPacket("anon",aid,await a.prepareOwnRosterPacket("anon",bid));
    expect(b.getSnapshot().profiles!.anon.showcase).toEqual(view);
    await a.setReputation("anon","content",cid,"trusted","Моя заметка");
    await b.receiveOwnDevicePacket("anon",aid,await a.prepareOwnDevicePacket("anon",bid));
    expect(b.getSnapshot().reputation!.anon[0].label).toBe("Моя заметка");
    await a.rename("anon",{...edit,showcase:null});
    await b.receiveOwnDevicePacket("anon",aid,await a.prepareOwnDevicePacket("anon",bid));
    expect(b.getSnapshot().profiles!.anon.showcase).toBeUndefined();
    a.lock();b.lock();
  },30000);
});
