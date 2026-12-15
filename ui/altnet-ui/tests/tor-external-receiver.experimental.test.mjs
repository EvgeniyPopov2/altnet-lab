import {describe,it,expect} from 'vitest';
import {DatabaseSync} from 'node:sqlite';
import {base64url} from 'jose';
import {prepareSyntheticSender} from '../../../tests/gecko-tor-sender-fixture.mjs';
import {prepareReceiver,runExternal,runExternalMany} from '../../../tests/gecko-tor-receiver-external-fixture.mjs';
import {verifyReopened,rejectWrongPassword} from '../../../tests/gecko-tor-persistence-fixture.mjs';
function memory(){
 const db=new DatabaseSync(':memory:');let affected=0;
 return {db,storage:{executeSimpleSQL:sql=>db.exec(sql),get affectedRows(){return affected;},createStatement(sql){const stmt=db.prepare(sql),params={};let row;
 const args=()=>Object.fromEntries(Object.entries(params).map(([k,v])=>[':'+k,v]));return {params,execute(){affected=Number(stmt.run(args()).changes);},executeStep(){row=stmt.get(args());return !!row;},get row(){return row;},finalize(){}};}}};
}
function syntheticChild(certificate){
 let data,exit,resolveExit;const ended=new Promise(resolve=>{resolveExit=resolve;});const lease='a'.repeat(64);let generation=1;
 const emit=value=>queueMicrotask(()=>data(JSON.stringify(value)+'\n'));
 return {onData:fn=>{data=fn;},onExit:fn=>{exit=fn;},kill(){},wait:()=>ended,
  async write(line){const msg=JSON.parse(line);
   if(msg.op==='open')emit({id:msg.id,status:'ready',lease,generation,peerDER:certificate,fixtureDER:certificate});
   else if(msg.op==='ack')emit({id:msg.id,status:'sent'});
   else if(msg.op==='lock'){emit({id:msg.id,status:'closed'});queueMicrotask(()=>{exit();resolveExit({terminated:true,eof:true,clean:true});});}
   else throw Error('unexpected');},
  send(wire){emit({event:'received',lease,generation,peerDER:certificate,id:wire.wireId,token:wire.token});}};
}
describe('Synthetic independently signed sender/receiver fixture',()=>{
 it('persists and checks the signed wire before ACK',async()=>{
  const a=memory(),b=memory(),prepared=await prepareReceiver(),cert=base64url.encode(crypto.getRandomValues(new Uint8Array(256)));
  const sender=await prepareSyntheticSender(prepared.recipientCard,prepared.recipientDevice,cert),child=syntheticChild(cert);
  const peer={card:sender.card,intro:sender.intro,issuer:sender.issuer,device:sender.device,wireId:sender.wireId};
  try{const result=await runExternal(a.storage,b.storage,child,globalThis,prepared,peer,()=>child.send(sender));
   expect(result.atomicCAS).toBe(true);expect(result.ackSameLease).toBe(true);
  }finally{a.db.close();b.db.close();}
 },30000);
 it('saves two independent sender statements in one receiver account',async()=>{
  const a=memory(),b=memory(),prepared=await prepareReceiver(),certs=Array.from({length:2},()=>base64url.encode(crypto.getRandomValues(new Uint8Array(256))));
  const identity=prepared.own.session.personas.anon.id;
  const senders=await Promise.all(certs.map(cert=>prepareSyntheticSender(prepared.recipientCard,prepared.recipientDevice,cert)));
  const children=certs.map(syntheticChild),peers=senders.map(sender=>({card:sender.card,intro:sender.intro,issuer:sender.issuer,device:sender.device,wireId:sender.wireId}));
  let stop,active=false;
  const panel={owner:{},inner:11,revision:1,
   attach(close){if(active||stop)throw Error('duplicate attach');active=true;stop=close;return ()=>active;},
   async lock(){if(!active)throw Error('unexpected lock');active=false;return stop();}};
  try{const result=await runExternalMany(a.storage,b.storage,async i=>children[i],globalThis,prepared,peers,i=>children[i].send(senders[i]),panel);
   expect(active).toBe(false);expect(result.lockedClaimRejected).toBe(true);
   expect(result.twoSenders).toBe(true);expect(result.oneReceiver).toBe(true);expect(a.db.prepare('SELECT revision FROM account_v1').get().revision).toBe(3);
   expect(await rejectWrongPassword(a.storage)).toBe(true);const recovered=await verifyReopened(a.storage,b.storage,identity,peers);expect(recovered.sameIdentity).toBe(true);expect(recovered.twoSignedStatements).toBe(true);expect(recovered.storedIntrosReadable).toBe(true);
  }finally{a.db.close();b.db.close();}
 },30000);
 it('rejects a TLS certificate not signed in the pre-provisioned intro',async()=>{
  const a=memory(),b=memory(),prepared=await prepareReceiver();
  const trusted=base64url.encode(crypto.getRandomValues(new Uint8Array(256)));
  const observed=base64url.encode(crypto.getRandomValues(new Uint8Array(256)));
  const sender=await prepareSyntheticSender(prepared.recipientCard,prepared.recipientDevice,trusted),child=syntheticChild(observed);
  const peer={card:sender.card,intro:sender.intro,issuer:sender.issuer,device:sender.device,wireId:sender.wireId};let ready=false;
  try{await expect(runExternal(a.storage,b.storage,child,globalThis,prepared,peer,()=>{ready=true;})).rejects.toThrow();
   expect(ready).toBe(false);expect(a.db.prepare('SELECT revision FROM account_v1').get().revision).toBe(1);
  }finally{a.db.close();b.db.close();}
 },30000);
});
