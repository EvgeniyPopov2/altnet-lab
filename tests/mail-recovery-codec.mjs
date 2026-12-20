// Только синтетическая учётная запись. Ввод и результат идут по закрытому каналу стенда.
import {readFileSync} from "node:fs";
import assert from "node:assert/strict";
import {createAccount, claimNetworkName, setMailName, exportBackup, recoverAccount,
  invitation, unlockAccount, lockAccount, activateMail, updateInvitation} from "../ui/altnet-ui/src/core/identity/account";
import {history} from "../ui/altnet-ui/src/core/identity/accountRoster";
import {digest, random} from "../ui/altnet-ui/src/core/identity/accountCrypto";

async function test({profile, name, net, kit, previous}){
  const password=random(), deviceName="Lab";
  let account, recoveryCode, ticket;
  if(!kit){
    const first=await createAccount({name:"North",callsign:"N-7",deviceName,password});
    ticket=await claimNetworkName(first.session,profile,net,name,true);
    recoveryCode=first.recoveryCode;
    account=await setMailName(first.session,profile,name);
    lockAccount(first.session);
  }else{
    account=await recoverAccount({...kit,password,deviceName});
    recoveryCode=account.recoveryCode;
    assert.notEqual(recoveryCode,kit.recoveryCode);
  }
  lockAccount(account.session);
  const session=await unlockAccount(account.vault,password);
  const card=invitation(session,profile);
  const {persona,roster}=await history(card,profile);
  assert.equal(persona.mailName,name);
  const active=persona.devices.filter(d=>!d.revoked);
  assert.equal(active.length,1);
  assert.equal(active[0].id,session.deviceIds[profile]);
  let proof;
  if(kit){
    const prior=(await history(previous,profile)).persona;
    assert.equal((await updateInvitation(previous,card,profile)).id,prior.id);
    assert.ok(prior.devices.every(d=>persona.devices.some(v=>v.id===d.id&&v.revoked)));
    const nonce=await digest(random());
    await assert.rejects(activateMail(session,profile,net,name,nonce,kit.recoveryCode));
    proof=await activateMail(session,profile,net,name,nonce,recoveryCode);
    const wire=JSON.stringify(proof);
    assert.ok(!wire.includes(session.personas[profile==="fast"?"anon":"fast"].id));
    assert.ok(!wire.includes(recoveryCode)&&!wire.includes(password));
  }
  const backup=await exportBackup(session,recoveryCode);
  lockAccount(session);
  return {kit:{backup,recoveryCode},owner:persona.id,writer:roster.writer,card,proof,ticket};
}
test(JSON.parse(readFileSync(0,"utf8"))).then(value=>process.stdout.write(JSON.stringify(value))).catch(()=>{process.exitCode=1;});
