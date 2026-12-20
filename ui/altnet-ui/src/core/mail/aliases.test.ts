import {describe,expect,it} from "vitest";
import {AccountService} from "../identity/accountService";
import type {StoredAccount} from "../identity/accountStore";
import {approveEnrollment,createEnrollment,finishEnrollment,airCard,createAccount,invitation,renameAccount,
  setMailName,signReputationV2,unlockAccount,updateInvitation} from "../identity/account";
import {unpack} from "../identity/accountCrypto";
import {card,history} from "../identity/accountRoster";
import {validMailName} from "../identity/mailClaim";
import {destination,shortAddress,shortDestination} from "./letter";

const settings={password:"Одноразовый пароль QA 962",name:"Север",callsign:"Полюс",
  fastName:"Юг",fastCallsign:"Маяк",deviceName:"Станция"};

describe("Подписанный адрес профиля",()=>{
  it("поддерживает адрес и ящики, запрещает смешение алфавитов, управляющие знаки и обход через Unicode",()=>{
    expect(shortDestination("Team+Evgeniy@MAIL.ALT")).toEqual({box:"team",name:"evgeniy"});
    expect(shortAddress("evgeniy","team")).toBe("team+evgeniy@mail.alt");
    for(const v of ["aa","0xx","-mine","abc+def","a".repeat(33),"еvgeniy","Key","d\u202ev","a\nb","NAME","foo.bar"]){
      expect(validMailName(v)).toBe(false);
      expect(()=>shortAddress(v)).toThrow();
    }
    for(const v of ["a+b+c@mail.alt","eve@fast.alt","eve@anon.alt","eve@mail.alt.","evе@mail.alt","e\u2066v@mail.alt","Key@mail.alt"]){
      expect(()=>{if(!shortDestination(v))destination("anon",v);}).toThrow();
    }
    expect(()=>destination("anon","Key+"+"a".repeat(64)+"@mail.alt")).toThrow();
    expect(()=>destination("anon","evgeniy@mail.alt")).toThrow();
  });

  it("не ищет в другом профиле, после удаления контакта и блокировки сеанса",async()=>{
    let row:StoredAccount|null=null,active:"fast"|"anon"="anon";
    const local=new AccountService({
      async read(){return structuredClone(row);},
      async write(expected,data){expect(row?.revision??0).toBe(expected);row=structuredClone(data);}
    },undefined,()=>active);
    await local.register(settings);
    const peer=await createAccount(settings);
    const named=await setMailName(peer.session,"anon","evgeniy");
    const id=named.session.personas.anon.id;
    const {anon,fast}=local.getSnapshot().profiles!;
    const resolve=()=>local.mailOwners("anon",anon.id,anon.deviceId,"evgeniy");
    expect(resolve()).toEqual([]);
    await local.trustContact("anon",invitation(named.session,"anon"),id);
    await expect(local.setMailName("anon","evgeniy")).rejects.toThrow("уже занято");
    expect(resolve().map(p=>p.id)).toEqual([id]);
    expect(()=>local.mailOwners("anon",fast.id,fast.deviceId,"evgeniy")).toThrow();
    active="fast";
    expect(resolve).toThrow();
    expect(local.mailOwners("fast",fast.id,fast.deviceId,"evgeniy")).toEqual([]);
    active="anon";
    await local.removeContact("anon",id);
    expect(resolve()).toEqual([]);
    local.lock();
    expect(resolve).toThrow();
  },30000);

  it("не передаёт имя в оценке, сохраняет его в полной карточке и запрещает подпись со второго устройства",async()=>{
    const base=await createAccount(settings);
    const {session}=await setMailName(base.session,"fast","evgeniy");
    const route={device:session.deviceIds.fast,address:"201::2",certificate:"A".repeat(200)};
    const {persona,chain}=await history(await airCard(session,route),"fast");
    expect(persona.mailName).toBe("evgeniy");
    const peer=await createAccount(settings);
    const vote=await signReputationV2(session,"fast",{kind:"person",id:peer.session.personas.fast.id},"trusted",[]);
    expect(unpack("alt://reputation/v2/",vote)).toMatchObject({card:card(chain)});
    const {password}=settings;
    const req=await createEnrollment({password,deviceName:"Дополнительное"});
    const approval=await approveEnrollment(session,req.request,req.pairingCode);
    const device=await finishEnrollment(req.pending,password,approval.response,session.personas.fast.id);
    expect(device.session.personas.fast.mailName).toBe("evgeniy");
    await expect(setMailName(device.session,"fast","attack")).rejects.toThrow();
  },30000);

  it("привязан к владельцу и редакции, не меняет другой профиль, сохраняется при смене витрины и отзывается",async()=>{
    const initial=await createAccount(settings);
    const untouched=invitation(initial.session,"fast");
    await expect(setMailName(initial.session,"anon","еvgeniy")).rejects.toThrow();
    const named=await setMailName(initial.session,"anon","evgeniy");
    const a=invitation(named.session,"anon");
    const {chain,presentation,persona}=await history(a,"anon");
    expect(persona.mailName).toBe("evgeniy");
    expect(invitation(named.session,"fast")).toBe(untouched);
    await expect(history(a,"fast")).rejects.toThrow();
    await expect(history(card((await history(untouched)).chain,presentation))).rejects.toThrow();
    await expect(history(card(chain,presentation!.slice(0,-6)+"broken"))).rejects.toThrow();
    await expect(updateInvitation(a,card(chain),"anon")).rejects.toThrow();
    expect((await history(card(chain))).persona.mailName).toBeUndefined();
    const view={glyph:"book" as const,palette:"frost" as const,bio:"В пути",items:[]};
    const edited=await renameAccount(named.session,{profile:"anon",callsign:"Другой",name:"Профиль",showcase:view});
    const b=invitation(edited.session,"anon");
    expect(await updateInvitation(a,b,"anon")).toMatchObject({mailName:"evgeniy",showcase:view,id:persona.id});
    await expect(history(card((await history(b)).chain,presentation))).rejects.toThrow();
    const withdrawn=await setMailName(edited.session,"anon","");
    const reopened=await unlockAccount(withdrawn.vault,settings.password);
    const c=invitation(reopened,"anon");
    const final=await updateInvitation(b,c,"anon");
    expect(final.mailName).toBeUndefined();
    expect(final.showcase).toEqual(view);
    await expect(updateInvitation(c,b,"anon")).rejects.toThrow();
    expect(invitation(reopened,"fast")).toBe(untouched);
  });
});
