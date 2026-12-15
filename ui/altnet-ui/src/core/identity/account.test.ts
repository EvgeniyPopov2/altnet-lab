import { beforeAll, describe, expect, it } from "vitest";
import { base64url, decodeProtectedHeader } from "jose";
import { airCard, approveEnrollment, bindFastCertificate, confirmInvitation, createAccount, createEnrollment, exportBackup,
  finishEnrollment, inspectEnrollment, inspectInvitation, invitation, isPrimaryAccount, lockAccount, openAccountData,
  recoverAccount, renameAccount, revokeDevice, sealAccountData, signDeviceVoiceProof, unlockAccount, updateInvitation, verifyDeviceVoiceProof } from "./account";
import type { VoiceProofClaims } from "./account";
import { digest, envelope, keypair, unpack } from "./accountCrypto";
import { device, history, signedCard, type Roster } from "./accountRoster";

const opts={name:"Мира",callsign:"Лира",fastName:"Север",fastCallsign:"Север-5",deviceName:"Ноутбук",password:"длинный пароль 1234"};
const pin="34".repeat(32), peerPin="cd".repeat(32);
let first:Awaited<ReturnType<typeof createAccount>>;
beforeAll(async()=>{first=await createAccount({...opts,fastCertSha256:pin});});
function changedHeader(token:string,add:Record<string,unknown>) {
  const parts=token.split(".");
  parts[0]=base64url.encode(JSON.stringify({...decodeProtectedHeader(token),...add}));
  return parts.join(".");
}

describe("Независимая идентичность и управление устройствами",()=>{
  it("проверяет подпись адреса Эфира, устройство, профиль и ревизию карточки",async()=>{
    const device=first.session.deviceIds.fast;
    const route={device,address:"201::2",certificate:"A".repeat(200)};
    const token=await airCard(first.session,route);
    const prefix="alt://contact/v1/";
    const payload=unpack(prefix,token) as {chain:string[];air:string};
    expect((await inspectInvitation(token,"fast")).air).toEqual(route);
    await expect(inspectInvitation(token,"anon")).rejects.toThrow();
    await expect(airCard(first.session,{...route,device:first.session.deviceIds.anon})).rejects.toThrow();
    const parts=payload.air.split(".");
    const decoded=JSON.parse(new TextDecoder().decode(base64url.decode(parts[1])));
    parts[1]=base64url.encode(JSON.stringify({...decoded,address:"201::5"}));
    await expect(inspectInvitation(envelope(prefix,{...payload,air:parts.join(".")}),"fast")).rejects.toThrow();
    const renamed=await renameAccount(first.session,{profile:"fast",name:"Новое имя",callsign:"Новый позывной"});
    const updated=await airCard(renamed.session,route);
    expect((await updateInvitation(token,updated,"fast")).callsign).toBe("Новый позывной");
    await expect(updateInvitation(updated,token,"fast")).rejects.toThrow();
    const next=unpack(prefix,updated) as typeof payload;
    await expect(inspectInvitation(envelope(prefix,{...next,air:payload.air}),"fast")).rejects.toThrow();
    for (const address of ["::1","127.0.0.1","201::::1"]) {
      await expect(inspectInvitation(await airCard(first.session,{...route,address}),"fast")).rejects.toThrow();
    }
  });
  it("разделяет корни, ключи, приглашения и имена; хранилище и резервная копия имеют разные секреты",async()=>{
    const s=first.session;
    expect(s.personas.anon.id).not.toBe(s.personas.fast.id);
    expect(s.deviceIds.anon).not.toBe(s.deviceIds.fast);
    expect(s.personas.anon.devices[0].certSha256).toBeUndefined();
    expect(s.personas.anon.devices[0].name).not.toBe(opts.deviceName);
    expect(s.personas.fast.devices[0].name).toBe(opts.deviceName);
    expect(s.personas.fast.devices[0].certSha256).toBe(pin);
    expect(s.personas.anon.name).toBe("Мира"); expect(s.personas.fast.name).toBe("Север");
    const raw=JSON.stringify(s);
    expect(raw).not.toMatch(/"d":|storageKey|recoveryCode/);
    const fast=invitation(s,"fast");
    const chain: string[]=JSON.parse(new TextDecoder().decode(base64url.decode(fast.split("/").pop()!)));
    expect(new TextDecoder().decode(base64url.decode(chain[0].split(".")[1]))).not.toContain(s.personas.anon.devices[0].key);
    expect(decodeProtectedHeader(first.backup)).toMatchObject({alg:"dir",enc:"A256GCM"});
    expect(first.backup).not.toContain(s.personas.fast.name);
    await expect(unlockAccount(first.vault,"ошибочный пароль 1234")).rejects.toThrow();
    expect((await unlockAccount(first.vault,opts.password)).personas).toEqual(s.personas);
    await expect(recoverAccount({backup:first.backup,recoveryCode:"ALT-R1-"+"A".repeat(43),password:opts.password,deviceName:"Копия"})).rejects.toThrow();
  });
  it("проверяет контекст JWE до KDF, отклоняет завышенные параметры и неподдерживаемые версии",async()=>{
    await expect(unlockAccount(changedHeader(first.vault,{iterations:1e10}),opts.password)).rejects.toThrow();
    await expect(unlockAccount(changedHeader(first.vault,{salt:"bad"}),opts.password)).rejects.toThrow();
    await expect(unlockAccount(changedHeader(first.vault,{typ:"other"}),opts.password)).rejects.toThrow();
    await expect(inspectInvitation(invitation(first.session,"fast"),"anon")).rejects.toThrow();
  });
  it("требует внеполосного отпечатка, сохраняет доверие при переименовании и отклоняет форк или откат",async()=>{
    const old=invitation(first.session,"fast"), id=first.session.personas.fast.id;
    await expect(confirmInvitation(old,first.session.personas.anon.id,"fast")).rejects.toThrow();
    expect((await confirmInvitation(old,id.toUpperCase().match(/../g)!.join(":"),"fast")).id).toBe(id);
    const edit=await renameAccount(first.session,{profile:"fast",name:"Северная станция",callsign:"Север-6"});
    const newer=invitation(edit.session,"fast");
    expect(invitation(edit.session,"anon")).toBe(invitation(first.session,"anon"));
    expect(await updateInvitation(old,newer,"fast")).toMatchObject({id,name:"Северная станция",revision:2});
    expect(await updateInvitation(newer,newer,"fast")).toMatchObject({revision:2});
    await expect(updateInvitation(newer,old,"fast")).rejects.toThrow(/истори/);
    const fork=await renameAccount(first.session,{profile:"fast",name:"Другая ветвь",callsign:"Север-7"});
    await expect(updateInvitation(newer,invitation(fork.session,"fast"),"fast")).rejects.toThrow(/истори/);
  });
  it("шифрует контакты отдельным ключом конкретного локального хранилища",async()=>{
    const text="контакт изолированного теста", cipher=await sealAccountData(first.session,text);
    expect(cipher).not.toContain(text);
    const edit=await renameAccount(first.session,{name:"Лира",callsign:"Лира-2"});
    expect(await openAccountData(await unlockAccount(edit.vault,opts.password),cipher)).toBe(text);
    const other=await createAccount(opts);
    await expect(openAccountData(other.session,cipher)).rejects.toThrow();
    const ephemeral=await unlockAccount(first.vault,opts.password); lockAccount(ephemeral);
    await expect(sealAccountData(ephemeral,text)).rejects.toThrow(/разблокируйте/);
  });
  it("даже подпись действующего управляющего ключа не может воскресить отозванный ключ или подменить recovery",async()=>{
    const [root,manager,primary,stolen,newManager]=await Promise.all(Array.from({length:5},()=>keypair()));
    const mine=await device(primary.x,"Основное"), remote=await device(stolen.x,"Другой узел");
    const initial:Roster={v:1,profile:"fast",root:root.x,writer:manager.x,revision:1,prev:null,kind:"create",name:"Узел",callsign:"U",devices:[mine]};
    const genesis=await history(await signedCard([],initial,root));
    const appended={...initial,revision:2,kind:"edit" as const,prev:await digest(genesis.chain[0]),devices:[mine,remote]};
    const joined=await history(await signedCard(genesis.chain,appended,manager));
    const revoked={...appended,revision:3,prev:await digest(joined.chain[1]),devices:[mine,{...remote,revoked:true}]};
    const head=await history(await signedCard(joined.chain,revoked,manager));
    const edits={...revoked,revision:4,prev:await digest(head.chain[2]),devices:[mine,remote]};
    await expect(inspectInvitation(await signedCard(head.chain,edits,manager))).rejects.toThrow(/отозванного/);
    const illegal={...edits,writer:newManager.x,kind:"recover" as const};
    await expect(inspectInvitation(await signedCard(head.chain,illegal,manager))).rejects.toThrow();
    await expect(inspectInvitation(await signedCard(head.chain,{...edits,devices:[mine]},manager))).rejects.toThrow();
    await expect(inspectInvitation(await signedCard([],initial,stolen))).rejects.toThrow();
  });
  it("сопрягает с доказательством владения и взаимной сверкой, второму устройству не выдаёт права основного",async()=>{
    const req=await createEnrollment({password:opts.password,deviceName:"Телефон",fastCertSha256:peerPin});
    expect(await inspectEnrollment(req.request,req.pairingCode)).toEqual({deviceName:"Телефон",pairingCode:req.pairingCode});
    expect(req.pairingCode).not.toBe(await digest(req.request));
    await expect(approveEnrollment(first.session,req.request,"aa".repeat(32))).rejects.toThrow();
    const approved=await approveEnrollment(first.session,req.request,req.pairingCode);
    const root=first.session.personas.fast.id;
    await expect(finishEnrollment(req.pending,opts.password,approved.response,first.session.personas.anon.id)).rejects.toThrow();
    const secondary=await finishEnrollment(req.pending,opts.password,approved.response,root);
    expect(secondary.session.personas.fast.id).toBe(root);
    expect(secondary.session.deviceIds.fast).not.toBe(first.session.deviceIds.fast);
    expect(secondary.session.personas.anon.devices.at(-1)?.name).not.toBe("Телефон");
    expect(secondary.session.personas.fast.devices.at(-1)?.name).toBe("Телефон");
    expect(isPrimaryAccount(secondary.session)).toBe(false);
    await expect(renameAccount(secondary.session,{name:"X",callsign:"Y"})).rejects.toThrow(/основном/);
    const retried=await approveEnrollment(approved.session,req.request,req.pairingCode);
    const retryDevice=await finishEnrollment(req.pending,opts.password,retried.response,root);
    expect(retryDevice.session.deviceIds).toEqual(secondary.session.deviceIds);
    expect(retried.session.personas.fast.devices.length).toBe(approved.session.personas.fast.devices.length);
    const revoked=await revokeDevice(approved.session,"fast",secondary.session.deviceIds.fast);
    const doc=await updateInvitation(invitation(secondary.session,"fast"),invitation(revoked.session,"fast"),"fast");
    expect(doc.devices.find(d=>d.id===secondary.session.deviceIds.fast)?.revoked).toBe(true);
    await expect(approveEnrollment(revoked.session,req.request,req.pairingCode)).rejects.toThrow(/отозвано/);
  });
  it("восстанавливает оба якоря, заменяет ключи управления и отзывает прежние устройства; старая копия не продолжает новую историю",async()=>{
    const newer=await bindFastCertificate(first.session,peerPin);
    const known=invitation(newer.session,"fast"), old=invitation(first.session,"fast");
    const ticket={recoveryCode:first.recoveryCode,password:"Новый пароль 654321",deviceName:"Новая станция"};
    await expect(recoverAccount({...ticket,backup:first.backup,knownInvitations:{fast:known}})).rejects.toThrow(/истори/);
    const outdated=await recoverAccount({...ticket,backup:first.backup});
    await expect(updateInvitation(known,invitation(outdated.session,"fast"),"fast")).rejects.toThrow(/истори/);
    const freshBackup=await exportBackup(newer.session,first.recoveryCode);
    const restored=await recoverAccount({...ticket,backup:freshBackup,knownInvitations:{fast:known}});
    for(const p of ["anon","fast"] as const) {
      expect(restored.session.personas[p].id).toEqual(first.session.personas[p].id);
      expect(restored.session.deviceIds[p]).not.toEqual(first.session.deviceIds[p]);
      expect(restored.session.personas[p].devices.filter(d=>!d.revoked)).toHaveLength(1);
      expect(restored.session.personas[p].devices.find(d=>d.id===first.session.deviceIds[p])?.revoked).toBe(true);
    }
    const current=invitation(restored.session,"fast");
    expect(restored.session.personas.anon.devices.at(-1)?.name).not.toBe(ticket.deviceName);
    expect((await updateInvitation(known,current,"fast")).revision).toBe(3);
    const staleChange=await renameAccount(newer.session,{profile:"fast",name:"Вернувшееся старое устройство",callsign:"Старое"});
    await expect(updateInvitation(current,invitation(staleChange.session,"fast"),"fast")).rejects.toThrow();
    await expect(updateInvitation(current,old,"fast")).rejects.toThrow();
    expect(restored.recoveryCode).not.toEqual(first.recoveryCode);
  });
  it("проверяет вызов по fast device key, обоим nonce и TLS-привязкам",async()=>{
    const d=first.session.personas.fast.devices[0];
    const claims:VoiceProofClaims={iss:d.id,aud:"ef".repeat(32),nonce:base64url.encode(new Uint8Array(32).fill(1)),ownNonce:base64url.encode(new Uint8Array(32).fill(2)),cert:pin,peerCert:peerPin};
    const proof=await signDeviceVoiceProof(first.session,claims);
    await verifyDeviceVoiceProof(d,proof,claims);
    await expect(verifyDeviceVoiceProof(d,proof,{...claims,nonce:"z".repeat(43)})).rejects.toThrow();
    await expect(verifyDeviceVoiceProof({...d,revoked:true},proof,claims)).rejects.toThrow();
    await expect(verifyDeviceVoiceProof(first.session.personas.anon.devices[0],proof,claims)).rejects.toThrow();
    await expect(signDeviceVoiceProof(first.session,{...claims,cert:peerPin})).rejects.toThrow();
  });
});

