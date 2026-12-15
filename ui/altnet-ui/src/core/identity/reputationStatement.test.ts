import {describe,expect,it} from "vitest";
import {approveEnrollment,createAccount,createEnrollment,finishEnrollment,invitation,lockAccount,
  renameAccount,revokeDevice,signReputationStatement} from "./account";
import {envelope,unpack} from "./accountCrypto";
import {inspectReputationStatement} from "./reputationStatement";
import type {ReputationEntry} from "./reputation";

const opts={password:"test-password-2026",name:"Луна",callsign:"След",deviceName:"Станция"};
const entry:ReputationEntry={kind:"person",id:"a".repeat(64),mark:"caution",label:"Личный текст"};
const prefix="alt://reputation/v1/";

describe("Подписанная переносимая отметка",()=>{
  it("подтверждает подпись и профиль, не включает личную подпись и маршруты",async()=>{
    const account=await createAccount(opts);
    const token=await signReputationStatement(account.session,"anon",entry);
    const checked=await inspectReputationStatement(token,"anon");
    expect(checked).toMatchObject({profile:"anon",issuer:account.session.personas.anon.id,kind:"person",id:entry.id,mark:"caution",authority:"historical-card"});
    expect(JSON.stringify(unpack(prefix,token))).not.toContain(entry.label);
    await expect(inspectReputationStatement(token,"fast")).rejects.toThrow();
    const card=invitation(account.session,"anon");
    expect((await inspectReputationStatement(token,"anon",card)).authority).toBe("verified-contact-card");
    const later=await renameAccount(account.session,{profile:"anon",name:"Новое",callsign:"Имя"});
    expect((await inspectReputationStatement(token,"anon",invitation(later.session,"anon"))).checkedRevision).toBe(2);
    await expect(inspectReputationStatement(token,"anon",invitation(account.session,"fast"))).rejects.toThrow();
    lockAccount(account.session);
    await expect(signReputationStatement(account.session,"anon",entry)).rejects.toThrow();
  },30000);

  it("отклоняет изменения подписи и подмену карточки",async()=>{
    const a=await createAccount(opts), b=await createAccount(opts);
    const token=await signReputationStatement(a.session,"fast",entry);
    const wrapper=unpack(prefix,token) as {card:string;signature:string};
    const parts=wrapper.signature.split(".");
    parts[1]=(parts[1][0]==="A"?"B":"A")+parts[1].slice(1);
    await expect(inspectReputationStatement(envelope(prefix,{...wrapper,signature:parts.join(".")}))).rejects.toThrow();
    await expect(inspectReputationStatement(envelope(prefix,{...wrapper,card:invitation(b.session,"fast")}))).rejects.toThrow();
    await expect(signReputationStatement(a.session,"fast",{...entry,id:a.session.personas.fast.id})).rejects.toThrow();
  },30000);

  it("отклоняет отозванное устройство по проверенной более новой карточке",async()=>{
    const primary=await createAccount(opts);
    const request=await createEnrollment({password:opts.password,deviceName:"Второе"});
    const approved=await approveEnrollment(primary.session,request.request,request.pairingCode);
    const second=await finishEnrollment(request.pending,opts.password,approved.response,primary.session.personas.fast.id);
    const token=await signReputationStatement(second.session,"fast",entry);
    const historical=await inspectReputationStatement(token,"fast");
    expect(historical.authority).toBe("historical-card");
    const revoked=await revokeDevice(approved.session,"fast",second.session.deviceIds.fast);
    await expect(inspectReputationStatement(token,"fast",invitation(revoked.session,"fast"))).rejects.toThrow(/отозвано/);
    await expect(inspectReputationStatement(token,"fast",invitation(primary.session,"fast"))).rejects.toThrow(/устарела/);
  },30000);
});
