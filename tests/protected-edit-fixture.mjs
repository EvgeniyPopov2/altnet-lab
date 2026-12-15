// Отдельный одноразовый профиль, не включается в образ панели.
import {begin} from "./windows-owned-secret-fixture.mjs";
import {createAccount,invitation,createEnrollment,finishEnrollment,unlockAccount,lockAccount} from "../ui/altnet-ui/src/core/identity/account.ts";
import {AccountService,readBook} from "../ui/altnet-ui/src/core/identity/accountService.ts";
import {createEncryptedTorTable} from "../browser/tor-browser/native/EncryptedTorTable.experimental.mjs";
import {identifyFullNativeAccount} from "../browser/tor-browser/native/AccountFullVerifier.experimental.ts";

const password="synthetic-windows-qa-only-81";
function requireCheck(ok){if(!ok)throw Error("fixture check failed");}
function read(storage,table,keys) {
  const stmt=storage.createStatement("SELECT "+keys.join(",")+" FROM "+table+" WHERE slot=1");
  try {return stmt.executeStep()?Object.fromEntries(keys.map(k=>[k,stmt.row[k]])):null;}
  finally {stmt.finalize();}
}
const account=db=>read(db,"account_v1",["revision","vault","book","reputation"]);
export async function setup(storage){
  requireCheck(!account(storage));
  let valid=true,stop;
  const closed=await begin({storage,panel:{},inner:1,attach:cb=>{stop=cb;return ()=>valid;},
    restart:false,stopNetwork:async()=>{}});
  valid=false;
  await stop();
  requireCheck(await closed());
  const friend=await createAccount({password,name:"Контакт QA",callsign:"Порт",deviceName:"Стенд"});
  const own=await unlockAccount(account(storage).vault,password);
  try{
    const pair=await createEnrollment({password,deviceName:"QA Tablet"});
    return {...pair,password,token:invitation(friend.session,"anon"),id:friend.session.personas.anon.id,
      fast:own.personas.fast.id,anon:own.personas.anon.id,devices:own.deviceIds};
  }finally{lockAccount(own);lockAccount(friend.session);}
}
export async function verify(storage,input){
  if(input.roundTrip){
    let row=null;
    const profile=input.testProfile??"anon";
    requireCheck(profile==="fast"||profile==="anon");
    const peer=new AccountService({
      async read(){return row;},
      async write(expected,next){requireCheck((row?.revision??0)===expected);row=next;}
    },undefined,()=>profile);
    try {
      await peer.finishEnrollment(input.pending,password,input.response,input.fast);
      const state=peer.getSnapshot(),sender=state.profiles[profile].deviceId;
      const accepted=await peer.receiveOwnDevicePacket(profile,input.devices[profile],input.roundTrip);
      requireCheck(!accepted.conflicts.length && !accepted.incomplete.length);
      await peer.setReputation(profile,"person",(profile==="anon"?"d":"e").repeat(64),"caution","Проверка второго устройства");
      return {sender,packet:await peer.prepareOwnDevicePacket(profile,input.devices[profile])};
    } finally {peer.lock();}
  }
  const row=account(storage);
  requireCheck(row.revision===9);
  const linked=await finishEnrollment(input.pending,password,input.response,input.fast);
  const own=await unlockAccount(row.vault,password);
  try{
    const copy=JSON.parse(linked.transferredBook);
    requireCheck(copy.anon.length===1 && !copy.anon[0].removed && copy.anon[0].token===input.token &&
      copy.reputation.anon[0].id===input.id && copy.reputation.anon[0].mark==="trusted");
    const {book}=await readBook(own,row);
    requireCheck(book.anon.length===1 && book.anon[0].removed && book.anon[0].token===input.token &&
      book.reputation.anon.some(m=>m.id===input.id && m.mark==="trusted") &&
      book.reputation.anon.some(m=>m.id==="d".repeat(64) && m.mark==="caution") &&
      book.deviceSync.anon.length>1 && book.deviceSync.fast.length===1 && book.reputation.fast.length===1 &&
      book.reputation.fast[0].id==="e".repeat(64) && book.reputation.anon.every(m=>m.id!=="e".repeat(64)));
    for (const p of ["fast","anon"]){
      requireCheck(own.personas[p].id===input[p] && own.deviceIds[p]===input.devices[p]);
      const peer=own.personas[p].devices.find(device=>device.id===linked.session.deviceIds[p]);
      requireCheck(peer && peer.revoked===(p==="anon"));
    }
    const db={readAccount:()=>account(storage),readSecret:()=>read(storage,"tor_secret_v1",["revision","vault","opaque"]),
      readAnchor:()=>read(storage,"tor_anchor_v1",["counter","digest"])};
    const table=createEncryptedTorTable({db,verify:identifyFullNativeAccount,stopNetwork:async()=>{}});
    const value=await table.read(await table.unlock(password),password);
    try {requireCheck(new TextDecoder().decode(value)==="synthetic-locked-windows-check-81");}
    finally {value.fill(0);await table.lock();}
    return true;
  }finally{lockAccount(own);lockAccount(linked.session);}
}
