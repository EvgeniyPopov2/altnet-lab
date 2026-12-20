import {afterEach,describe,expect,it,vi} from "vitest";
import {AccountService} from "../identity/accountService";
import type {AccountStore,StoredAccount} from "../identity/accountStore";
import {activateMail,createAccount,invitation,recoverAccount,setMailName,updateInvitation} from "../identity/account";
import {digest,keypair,sign,readUnverified,verify} from "../identity/accountCrypto";
import * as native from "../nativeWorkspaceRecords";
import {confirmMailWriter} from "./networkNames";

const opts={password:"mail-recovery-test-phrase",name:"Север",callsign:"А-1",deviceName:"Станция"};
const name="evgeniy",nonce="1".repeat(64),root="2".repeat(64);
function memory(){
  let stored:StoredAccount|null=null;
  return {
    async read(){return structuredClone(stored);},
    async write(rev,next,signal){
      signal?.throwIfAborted();
      if(rev!==(stored?.revision??0))throw Error("CAS");
      stored=structuredClone(next);
    },
  } satisfies AccountStore;
}
afterEach(()=>vi.restoreAllMocks());

describe("Восстановление имени",()=>{
  it("принимает только собственное продолжение карточки без промежуточного восстановления",async()=>{
    const first=await createAccount(opts);
    const kit={...opts,backup:first.backup,recoveryCode:first.recoveryCode};
    const edited=await setMailName(first.session,"fast",name);
    const fast=invitation(edited.session,"fast");
    const fresh=await recoverAccount({...kit,latestCards:{fast}});
    const card=invitation(fresh.session,"fast");
    const current=await updateInvitation(fast,card,"fast");
    expect(current.mailName).toBe(name);
    expect(current.id).toBe(first.session.personas.fast.id);
    expect(current.devices.filter(d=>d.revoked).map(d=>d.id)).toEqual([first.session.deviceIds.fast]);
    await expect(recoverAccount({...kit,latestCards:{fast:card}})).rejects.toThrow("комплект");
    await expect(recoverAccount({...kit,latestCards:{anon:fast}})).rejects.toThrow();
    const foreign=await createAccount(opts);
    await expect(recoverAccount({...kit,latestCards:{fast:invitation(foreign.session,"fast")}})).rejects.toThrow();
    const next=await recoverAccount({...opts,backup:fresh.backup,recoveryCode:fresh.recoveryCode});
    const grant=await activateMail(next.session,"fast",root,name,nonce,next.recoveryCode);
    const [one,two]=grant.chain;
    expect(grant.chain).toHaveLength(2);
    const previous=readUnverified(one) as {next:string};
    await expect(verify("altnet-mail-succession-v1+jws",two,previous.next)).resolves.toMatchObject({i:2});
    await expect(activateMail(next.session,"fast",root,name,nonce,fresh.recoveryCode)).rejects.toThrow();
  },20000);

  it("не перезаписывает существующий профиль, не смешивает ключи и не работает после блокировки",async()=>{
    const first=await createAccount(opts);
    let active:"fast"|"anon"="fast";
    const service=new AccountService(memory(),undefined,()=>active);
    const kit={...opts,backup:first.backup,recoveryCode:first.recoveryCode};
    const saved=await service.recover(kit);
    await expect(service.recover(kit)).rejects.toThrow();
    service.lock();
    await service.unlock(opts.password);
    const {fast,anon}=service.getSnapshot().profiles!;
    expect(fast.canRestoreMail).toBe(true);
    const issue=()=>service.mailControl("fast",root,name,fast.id,nonce,saved.recoveryCode);
    const proof=await issue();
    for(const secret of [anon.id,kit.recoveryCode,saved.recoveryCode,opts.password])
      expect(JSON.stringify(proof.request)).not.toContain(secret);
    await expect(service.mailControl("fast",root,name,anon.id,nonce,saved.recoveryCode)).rejects.toThrow();
    active="anon";
    await expect(issue()).rejects.toThrow();
    const other=await service.mailControl("anon",root,name,anon.id,nonce,saved.recoveryCode);
    expect(other.request.chain[0]).not.toBe(proof.request.chain[0]);
    active="fast";service.lock();
    await expect(issue()).rejects.toThrow();
  },15000);

  it("проверяет пять разных свежих подписей, текущий ключ, состав, сеанс и всю цепочку",async()=>{
    const first=await createAccount(opts);
    const owner=first.session.personas.fast.id;
    const service=new AccountService(memory(),undefined,()=>"fast");
    const saved=await service.recover({...opts,backup:first.backup,recoveryCode:first.recoveryCode});
    const keys=await Promise.all(Array.from({length:8},()=>keypair()));
    const members=keys.map(k=>k.x).sort();
    const net={keys:members,period:60,root:await digest(JSON.stringify(["altnet-global-names-v3",60,members])),
      records:[{owner,name,votes:[]}]};
    const writer=(await service.mailControl("fast",net.root,name,owner,nonce)).writer;
    let mode="",cached:string[]=[];
    const batch=vi.fn(async(_bucket:string,ops:unknown[])=>{
      const {value:{control}}=ops[0] as {value:{control:{nonce:string;chain:string[]}}};
      if(mode==="replay")return [{controls:cached}];
      const mark=await digest("altnet-mail-name-v2/"+name);
      const head=await digest(JSON.stringify(control.chain));
      const controls=await Promise.all(keys.slice(0,5).map((key,i)=>sign("altnet-mail-control-v1+jws",{
        net:mode==="network"?root:net.root,owner,name:mark,nonce:control.nonce,witness:key.x,
        head:mode==="head"?nonce:mode==="empty"?"":head,
        writer:mode==="old"||mode==="mixed"&&i===4?keys[7].x:mode==="empty"?"":writer,
      },key)));
      if(mode==="duplicate")controls[4]=controls[0];
      if(mode==="four")controls.pop();
      if(mode==="lock")service.lock();
      cached=controls;
      return [{controls}];
    });
    vi.spyOn(native,"workspaceRecords").mockReturnValue({globalNames:true,batch});
    const send=(code?:string)=>confirmMailWriter("fast",net,name,owner,()=>{},service,code);
    await expect(send(saved.recoveryCode)).resolves.toBe(true);
    expect(JSON.stringify(batch.mock.calls)).not.toContain(saved.recoveryCode);
    for(mode of ["replay","old","duplicate","four","mixed","network","head"])
      await expect(send(saved.recoveryCode)).rejects.toThrow();
    mode="empty";
    await expect(send()).rejects.toThrow("Завершите");
    mode="lock";
    await expect(send()).rejects.toThrow();
  },15000);
});
